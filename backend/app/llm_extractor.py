"""LLM feedback extractor using google-genai with bounded retry/repair, timeouts, and Demo mode."""

from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path
from typing import Any, Protocol

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import ValidationError

from app.config import PROMPT_PATH, Settings
from app.schemas import ExtractedEvent, ExtractionResult, ParsedMessage
from app.state_resolver import InvalidSourceReferenceError, validate_source_references

logger = logging.getLogger(__name__)

PROMPT_VERSION = "feedback_extraction_v1"
DEMO_MODEL_NAME = "demo-rule-extractor-v1"


class LLMExtractionError(RuntimeError):
    """Explicit failure raised when Gemini extraction fails or returns invalid output."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "llm_extraction_failed",
        status_code: int = 502,
        details: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code
        self.details = details


class FeedbackExtractor(Protocol):
    """Protocol implemented by both GeminiFeedbackExtractor and DemoFeedbackExtractor."""

    mode: str
    model_name: str

    def extract(self, messages: list[ParsedMessage]) -> ExtractionResult:
        """Extract atomic feedback events from parsed messages."""
        ...


def load_extraction_prompt(prompt_path: Path = PROMPT_PATH) -> str:
    """Load the versioned markdown extraction prompt."""
    return prompt_path.read_text(encoding="utf-8").strip()


def format_messages_for_prompt(messages: list[ParsedMessage]) -> str:
    """Format parsed messages with explicit message_id labels for grounded extraction."""
    lines = [
        f"{msg.message_id} | [{msg.timestamp}] {msg.speaker}: {msg.text}"
        for msg in messages
    ]
    return "\n".join(lines)


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _sanitize_error_text(text: str) -> str:
    """Scrub any accidental API-key-like tokens from logs or error messages."""
    return re.sub(r"AIza[0-9A-Za-z_\-]{20,}", "[REDACTED_API_KEY]", str(text))


class GeminiFeedbackExtractor:
    """Gemini-backed structured event extractor using google-genai."""

    mode = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash",
        timeout_seconds: float = 20.0,
        max_retries: int = 2,
        client: Any | None = None,
        prompt_path: Path = PROMPT_PATH,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LLMExtractionError(
                "GEMINI_API_KEY is not configured.",
                error_code="llm_not_configured",
                status_code=503,
            )
        self._api_key = api_key.strip()
        self.model_name = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.prompt_text = load_extraction_prompt(prompt_path)
        self._client = client or genai.Client(
            api_key=self._api_key,
            http_options=genai_types.HttpOptions(timeout=int(timeout_seconds * 1000)),
        )

    def _call_model(self, contents: str) -> str:
        """Execute a single bounded-timeout Gemini generate_content call."""
        config = genai_types.GenerateContentConfig(
            system_instruction=self.prompt_text,
            temperature=0.1,
            response_mime_type="application/json",
            response_schema=ExtractionResult,
        )

        def _invoke() -> Any:
            return self._client.models.generate_content(
                model=self.model_name,
                contents=contents,
                config=config,
            )

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(_invoke)
            try:
                response = future.result(timeout=self.timeout_seconds)
            except FutureTimeoutError as exc:
                raise LLMExtractionError(
                    f"Gemini request timed out after {self.timeout_seconds}s.",
                    error_code="llm_timeout",
                    status_code=504,
                ) from exc
            except genai_errors.APIError as exc:
                code = getattr(exc, "code", None)
                safe_msg = _sanitize_error_text(str(exc))
                if code == 429:
                    raise LLMExtractionError(
                        "Gemini API rate limit reached. Please retry shortly.",
                        error_code="llm_rate_limited",
                        status_code=429,
                        details=safe_msg,
                    ) from exc
                if code in (401, 403):
                    raise LLMExtractionError(
                        "Gemini API authentication failed. Check GEMINI_API_KEY.",
                        error_code="llm_auth_error",
                        status_code=502,
                        details=safe_msg,
                    ) from exc
                raise LLMExtractionError(
                    "Gemini API returned an upstream error.",
                    error_code="llm_upstream_error",
                    status_code=502,
                    details=safe_msg,
                ) from exc
            except TimeoutError as exc:
                raise LLMExtractionError(
                    f"Gemini request timed out after {self.timeout_seconds}s.",
                    error_code="llm_timeout",
                    status_code=504,
                ) from exc
            except LLMExtractionError:
                raise
            except Exception as exc:
                raise LLMExtractionError(
                    "Unexpected error while calling Gemini API.",
                    error_code="llm_upstream_error",
                    status_code=502,
                    details=_sanitize_error_text(str(exc)),
                ) from exc

        text = getattr(response, "text", None)
        if not text or not str(text).strip():
            raise LLMExtractionError(
                "Gemini returned an empty response.",
                error_code="llm_invalid_output",
                status_code=502,
            )
        return str(text)

    def extract(self, messages: list[ParsedMessage]) -> ExtractionResult:
        """Extract and validate atomic events with bounded retry/repair on invalid JSON or references."""
        formatted_transcript = format_messages_for_prompt(messages)
        valid_ids = [msg.message_id for msg in messages]

        base_prompt = (
            "Extract all atomic feedback events from this WhatsApp transcript.\n"
            f"Valid source_message_id values: {', '.join(valid_ids)}\n\n"
            "Transcript:\n"
            f"{formatted_transcript}"
        )

        current_prompt = base_prompt
        last_error_detail = ""

        total_attempts = 1 + self.max_retries
        for attempt in range(1, total_attempts + 1):
            logger.info(
                "Gemini extraction attempt %d/%d (model=%s, messages=%d)",
                attempt,
                total_attempts,
                self.model_name,
                len(messages),
            )
            raw_output = self._call_model(current_prompt)
            cleaned_json = _strip_json_fences(raw_output)

            try:
                payload = json.loads(cleaned_json)
                result = ExtractionResult.model_validate(payload)
                validate_source_references(messages, result)
                return result
            except (json.JSONDecodeError, ValidationError, InvalidSourceReferenceError) as exc:
                last_error_detail = _sanitize_error_text(str(exc))
                logger.warning(
                    "Invalid Gemini structured output on attempt %d/%d: %s",
                    attempt,
                    total_attempts,
                    last_error_detail,
                )
                if attempt >= total_attempts:
                    break

                # Bounded repair prompt with exact validation error
                current_prompt = (
                    f"{base_prompt}\n\n"
                    "Your previous JSON output failed validation with this error:\n"
                    f"{last_error_detail}\n\n"
                    "Previous invalid output:\n"
                    f"{cleaned_json[:2000]}\n\n"
                    "Return ONLY corrected, valid JSON matching the ExtractionResult schema "
                    f"and referencing only valid source_message_id values ({', '.join(valid_ids)})."
                )

        raise LLMExtractionError(
            "Gemini returned invalid structured output after bounded retry attempts.",
            error_code="llm_invalid_output",
            status_code=502,
            details=last_error_detail,
        )


class DemoFeedbackExtractor:
    """Clearly labelled rule-based demo extractor that runs without a Gemini API key.

    Produces the same ExtractionResult schema so all downstream state resolution and
    response generation remain identical to live Gemini inference.
    """

    mode = "demo"
    model_name = DEMO_MODEL_NAME

    _TARGET_RULES: list[tuple[str, str, tuple[str, ...]]] = [
        ("end_card", "End card", ("end card", "end-card", "endcard", "outro", "end screen")),
        ("logo", "Logo", ("logo", "brand mark", "watermark")),
        ("music", "Music", ("music", "bgm", "bg music", "background audio", "soundtrack", "song")),
        ("caption", "Caption", ("caption", "offer date", "date", "copy")),
        ("subtitles", "Subtitles", ("subtitle", "subtitles", "cc")),
        ("voiceover", "Voiceover", ("voiceover", "voice over", "vo", "narration")),
        ("intro", "Intro", ("intro", "opening", "hook")),
        ("cta", "CTA", ("cta", "call to action", "button", "link in bio")),
        ("color_grading", "Color grading", ("color grading", "colour grading", "exposure", "saturation", "grade")),
        ("pacing", "Pacing", ("pacing", "speed", "faster", "slower", "trim", "cut")),
        ("text_overlay", "Text overlay", ("text overlay", "headline", "font", "on-screen text")),
    ]

    _APPROVAL_CUES = (
        "approved",
        "approve",
        "looks good",
        "good to go",
        "finalised",
        "finalized",
        "locked",
        "ship it",
        "ok to post",
    )

    _WITHDRAWAL_CUES = (
        "keep it as is",
        "keep as is",
        "as it is",
        "leave it as is",
        "music is fine",
        "is fine",
        "fine hai",
        "theek hai",
        "rehne do",
        "ignore that",
        "never mind",
        "nevermind",
        "cancel that",
        "drop that",
        "no need to change",
        "skip that",
    )

    _REVISION_CUES = (
        "actually",
        "instead",
        "make it",
        "change it to",
        "update to",
        "nahi",
        "rather",
        "switch to",
    )

    _AMBIGUOUS_CUES = (
        "something feels off",
        "doesn't feel right",
        "doesnt feel right",
        "vibe",
        "not feeling",
        "make it better",
        "punchier",
        "more engaging",
        "fix it",
        "change something",
        "not sure",
        "kuch missing",
        "thoda better",
    )

    def _detect_target(self, text_lower: str) -> tuple[str, str]:
        for slug, label, keywords in self._TARGET_RULES:
            if any(kw in text_lower for kw in keywords):
                return slug, label
        return "general", "General"

    def _translate_instruction(self, target: str, text: str) -> str | None:
        t = text.strip()
        lower = t.lower()

        # Specific Hinglish / sample rules for high-clarity demo output
        if target == "logo":
            if any(k in lower for k in ("bada", "bigger", "larger", "increase")):
                if "thoda" in lower or "slightly" in lower:
                    return "Increase the logo size."
                return "Increase the logo size."
            if any(k in lower for k in ("chhota", "smaller", "reduce", "decrease")):
                return "Decrease the logo size."
            if any(k in lower for k in ("remove", "hata", "delete")):
                return "Remove the logo."

        if target == "music":
            if any(k in lower for k in ("too loud", "loud", "volume down", "lower", "kam karo", "reduce")):
                return "Lower the music volume."
            if any(k in lower for k in ("louder", "increase volume", "badhao")):
                return "Increase the music volume."
            if "upbeat" in lower:
                return "Use upbeat music."
            if "slow" in lower or "soft" in lower:
                return "Use slow/soft music."

        if target == "caption":
            date_fix = re.search(r"it'?s\s+([A-Za-z0-9]+)\s+not\s+([A-Za-z0-9]+)", lower)
            if date_fix and "offer" in lower and "date" in lower:
                new_val = t[date_fix.start(1):date_fix.end(1)]
                old_val = t[date_fix.start(2):date_fix.end(2)]
                return f"Correct caption offer date from {old_val} to {new_val}."
            if date_fix:
                new_val = t[date_fix.start(1):date_fix.end(1)]
                old_val = t[date_fix.start(2):date_fix.end(2)]
                return f"Update caption from {old_val} to {new_val}."

        if target == "end_card":
            color_match = re.search(
                r"(?:colou?r\s+to\s+|to\s+)([a-zA-Z0-9 #_-]+?)(?:[.!?]|$)",
                t,
                flags=re.IGNORECASE,
            )
            if color_match and any(k in lower for k in ("colour", "color")):
                color_val = color_match.group(1).strip()
                return f"Change end-card colour to {color_val}."

        # General cleanup: strip leading filler like "just ", "actually ", "please "
        cleaned = re.sub(
            r"^(?:actually|just|please|pls|wait|hey|also|and)\b[,:\s]*",
            "",
            t,
            flags=re.IGNORECASE,
        ).strip()
        if not cleaned:
            return None
        return cleaned[0].upper() + cleaned[1:]

    def extract(self, messages: list[ParsedMessage]) -> ExtractionResult:
        """Heuristically extract atomic events in Demo Mode."""
        events: list[ExtractedEvent] = []
        seen_targets: set[str] = set()

        for msg in messages:
            # Split compound sentences such as "approved. just change the end card colour to brand green"
            clauses = [c.strip() for c in re.split(r"(?<=[.!?])\s+|\s*;\s*", msg.text) if c.strip()]
            if not clauses:
                clauses = [msg.text.strip()]

            for clause in clauses:
                lower = clause.lower()
                has_approval = any(cue in lower for cue in self._APPROVAL_CUES)
                target, target_label = self._detect_target(lower)

                # Handle pure or leading approval clause (e.g. "approved." or "looks good, just change...")
                if has_approval:
                    # If the clause ONLY approves (no specific target edit inside the same clause)
                    if target == "general" and not any(
                        kw in lower for kw in ("change ", "fix ", "make ", "update ", "remove ", "add ")
                    ):
                        events.append(
                            ExtractedEvent(
                                source_message_id=msg.message_id,
                                target="general",
                                target_label="General",
                                event_type="approval",
                                instruction=None,
                                summary="Client expressed approval.",
                                requires_clarification=False,
                                quote=clause,
                            )
                        )
                        continue
                    # Compound single clause like "approved, just change end card colour to brand green"
                    events.append(
                        ExtractedEvent(
                            source_message_id=msg.message_id,
                            target="general",
                            target_label="General",
                            event_type="approval",
                            instruction=None,
                            summary="Client expressed conditional approval.",
                            requires_clarification=False,
                            quote=clause,
                        )
                    )
                    # Strip leading approval phrase before extracting the accompanying edit
                    clause = re.sub(
                        r"^.*?\b(?:approved|approve|looks good|good to go)\b[,.\s\-]*",
                        "",
                        clause,
                        flags=re.IGNORECASE,
                    ).strip()
                    if not clause:
                        continue
                    lower = clause.lower()
                    target, target_label = self._detect_target(lower)

                if any(cue in lower for cue in self._AMBIGUOUS_CUES):
                    events.append(
                        ExtractedEvent(
                            source_message_id=msg.message_id,
                            target=target,
                            target_label=target_label,
                            event_type="ambiguous",
                            instruction=None,
                            summary=f"Vague feedback on {target_label.lower()}: '{clause}'.",
                            requires_clarification=True,
                            clarification_question=(
                                f"What specific change would you like for {target_label.lower()}?"
                            ),
                            quote=clause,
                        )
                    )
                    seen_targets.add(target)
                    continue

                if any(cue in lower for cue in self._WITHDRAWAL_CUES) and target in seen_targets:
                    events.append(
                        ExtractedEvent(
                            source_message_id=msg.message_id,
                            target=target,
                            target_label=target_label,
                            event_type="withdrawal",
                            instruction=None,
                            summary=f"Withdrew earlier {target_label.lower()} change request.",
                            requires_clarification=False,
                            quote=clause,
                        )
                    )
                    continue

                if any(cue in lower for cue in self._WITHDRAWAL_CUES) and target == "general":
                    # Handle "actually keep it as is" referencing most recent target if unambiguous
                    events.append(
                        ExtractedEvent(
                            source_message_id=msg.message_id,
                            target="general",
                            target_label="General",
                            event_type="ambiguous",
                            instruction=None,
                            summary=f"Unclear which prior change to keep as is: '{clause}'.",
                            requires_clarification=True,
                            clarification_question="Which earlier change request should we keep as is?",
                            quote=clause,
                        )
                    )
                    continue

                instruction = self._translate_instruction(target, clause)
                if not instruction or len(instruction.split()) < 2:
                    events.append(
                        ExtractedEvent(
                            source_message_id=msg.message_id,
                            target=target,
                            target_label=target_label,
                            event_type="ambiguous",
                            instruction=None,
                            summary=f"Incomplete or unclear feedback: '{clause}'.",
                            requires_clarification=True,
                            clarification_question=(
                                f"Could you clarify the exact change for {target_label.lower()}?"
                            ),
                            quote=clause,
                        )
                    )
                    seen_targets.add(target)
                    continue

                is_revision = target in seen_targets and any(
                    cue in lower for cue in self._REVISION_CUES
                )
                event_type = "revision" if is_revision else "request"
                events.append(
                    ExtractedEvent(
                        source_message_id=msg.message_id,
                        target=target,
                        target_label=target_label,
                        event_type=event_type,  # type: ignore[arg-type]
                        instruction=instruction,
                        summary=instruction,
                        requires_clarification=False,
                        quote=clause,
                    )
                )
                seen_targets.add(target)

        return ExtractionResult(
            events=events,
            notes=["Extracted using Demo Mode rule-based parser (no Gemini API key configured)."],
        )


def build_extractor(settings: Settings, requested_mode: str = "auto") -> FeedbackExtractor:
    """Instantiate either GeminiFeedbackExtractor or DemoFeedbackExtractor explicitly."""
    if requested_mode == "demo":
        return DemoFeedbackExtractor()

    if requested_mode == "gemini":
        if not settings.has_gemini_key:
            raise LLMExtractionError(
                "Gemini mode was requested, but GEMINI_API_KEY is not configured.",
                error_code="llm_not_configured",
                status_code=503,
            )
        return GeminiFeedbackExtractor(
            api_key=settings.gemini_api_key or "",
            model=settings.gemini_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
        )

    # requested_mode == "auto"
    if settings.has_gemini_key:
        return GeminiFeedbackExtractor(
            api_key=settings.gemini_api_key or "",
            model=settings.gemini_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
        )

    return DemoFeedbackExtractor()
