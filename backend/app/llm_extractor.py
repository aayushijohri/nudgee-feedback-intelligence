"""LLM feedback extractors with Gemini primary + Groq fallback, bounded retries, circuit breaker, and Demo mode."""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path
from typing import Any, Protocol

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import ValidationError

from app.config import PROMPT_PATH, Settings, get_gemini_key_diagnostic
from app.schemas import (
    ExtractedEvent,
    ExtractionResult,
    ParsedMessage,
    ProviderMetadata,
    TokenUsage,
)
from app.state_resolver import InvalidSourceReferenceError, validate_source_references

logger = logging.getLogger(__name__)

PROMPT_VERSION = "feedback_extraction_v2"
DEMO_MODEL_NAME = "demo-rule-extractor-v1"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"


class LLMExtractionError(RuntimeError):
    """Explicit failure raised when LLM extraction fails or returns invalid output."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "llm_extraction_failed",
        status_code: int = 502,
        details: str | None = None,
        retryable: bool = False,
        provider: str | None = None,
        attempted_providers: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code
        self.details = details
        self.retryable = retryable
        self.provider = provider
        self.attempted_providers = list(attempted_providers or [])


class FeedbackExtractor(Protocol):
    """Protocol implemented by Gemini, Groq, Fallback, and Demo extractors."""

    mode: str
    model_name: str

    def extract(self, messages: list[ParsedMessage]) -> ExtractionResult:
        """Extract atomic feedback events from parsed messages."""
        ...


class CircuitBreaker:
    """Lightweight thread-safe circuit breaker for transient provider outages."""

    def __init__(self, failure_threshold: int = 3, cooldown_seconds: float = 30.0) -> None:
        self._threshold = max(1, failure_threshold)
        self._cooldown = max(0.0, cooldown_seconds)
        self._consecutive_failures = 0
        self._opened_at: float | None = None
        self._lock = threading.Lock()

    def allow_request(self) -> bool:
        """Return False while the breaker is open and still within cooldown."""
        with self._lock:
            if self._opened_at is None:
                return True
            if (time.monotonic() - self._opened_at) >= self._cooldown:
                # Half-open: allow a single probe attempt.
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self._consecutive_failures = 0
            self._opened_at = None

    def record_failure(self) -> None:
        with self._lock:
            self._consecutive_failures += 1
            if self._consecutive_failures >= self._threshold:
                self._opened_at = time.monotonic()

    @property
    def is_open(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return False
            return (time.monotonic() - self._opened_at) < self._cooldown


# Process-level circuit breakers keyed by provider name so repeated outages fail fast.
_PROVIDER_BREAKERS: dict[str, CircuitBreaker] = {}
_BREAKERS_LOCK = threading.Lock()


def get_provider_breaker(provider: str, threshold: int = 3, cooldown_seconds: float = 30.0) -> CircuitBreaker:
    with _BREAKERS_LOCK:
        key = f"{provider}:{threshold}:{cooldown_seconds}"
        breaker = _PROVIDER_BREAKERS.get(key)
        if breaker is None:
            breaker = CircuitBreaker(failure_threshold=threshold, cooldown_seconds=cooldown_seconds)
            _PROVIDER_BREAKERS[key] = breaker
        return breaker


def reset_provider_breakers() -> None:
    """Clear process-level circuit breakers (useful for tests)."""
    with _BREAKERS_LOCK:
        _PROVIDER_BREAKERS.clear()


def load_extraction_prompt(prompt_path: Path = PROMPT_PATH) -> str:
    """Load the versioned markdown extraction prompt."""
    return prompt_path.read_text(encoding="utf-8").strip()


def format_messages_for_prompt(messages: list[ParsedMessage]) -> str:
    """Format parsed messages with explicit message_id, speaker role, and version labels."""
    lines = []
    for msg in messages:
        ver = f" [version={msg.content_version}]" if msg.content_version else ""
        lines.append(
            f"{msg.message_id} | [{msg.timestamp}] {msg.speaker} "
            f"(role={msg.speaker_role}, authority={'yes' if msg.has_approval_authority else 'no'})"
            f"{ver}: {msg.text}"
        )
    return "\n".join(lines)


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _sanitize_error_text(text: str) -> str:
    """Scrub API-key-like tokens (Gemini, Groq, Bearer) from logs or error messages."""
    scrubbed = str(text)
    scrubbed = re.sub(r"AIza[0-9A-Za-z_\-]{20,}", "[REDACTED_GEMINI_KEY]", scrubbed)
    scrubbed = re.sub(r"gsk_[0-9A-Za-z_\-]{16,}", "[REDACTED_GROQ_KEY]", scrubbed)
    scrubbed = re.sub(r"(?i)bearer\s+[0-9A-Za-z._\-]{16,}", "Bearer [REDACTED_TOKEN]", scrubbed)
    return scrubbed


def _compute_backoff_delay(attempt: int, base_seconds: float) -> float:
    """Bounded exponential backoff with jitter."""
    if base_seconds <= 0:
        return 0.0
    cap = min(8.0, base_seconds * (2 ** max(0, attempt - 1)))
    return cap * (0.5 + random.random() * 0.5)


def _is_transient_network_error(exc: Exception) -> bool:
    return isinstance(
        exc,
        (
            TimeoutError,
            ConnectionError,
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
        ),
    )


def _build_base_prompt(messages: list[ParsedMessage]) -> str:
    valid_ids = [msg.message_id for msg in messages]
    formatted_transcript = format_messages_for_prompt(messages)
    return (
        "Extract all atomic feedback events from this WhatsApp transcript.\n"
        f"Valid source_message_id values: {', '.join(valid_ids)}\n\n"
        "Transcript:\n"
        f"{formatted_transcript}"
    )


def _build_repair_prompt(
    base_prompt: str,
    last_error_detail: str,
    cleaned_json: str,
    valid_ids: list[str],
) -> str:
    return (
        f"{base_prompt}\n\n"
        "Your previous JSON output failed validation with this error:\n"
        f"{last_error_detail}\n\n"
        "Previous invalid output:\n"
        f"{cleaned_json[:2000]}\n\n"
        "Return ONLY corrected, valid JSON matching the ExtractionResult schema "
        f"and referencing only valid source_message_id values ({', '.join(valid_ids)})."
    )


def _extract_gemini_usage(response: Any) -> TokenUsage | None:
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return None
    prompt_t = getattr(usage, "prompt_token_count", None)
    completion_t = getattr(usage, "candidates_token_count", None)
    total_t = getattr(usage, "total_token_count", None)
    if prompt_t is None and completion_t is None and total_t is None:
        return None
    return TokenUsage(
        prompt_tokens=prompt_t,
        completion_tokens=completion_t,
        total_tokens=total_t,
    )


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
        backoff_base_seconds: float = 0.25,
        client: Any | None = None,
        prompt_path: Path = PROMPT_PATH,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LLMExtractionError(
                "GEMINI_API_KEY is not configured.",
                error_code="llm_not_configured",
                status_code=503,
                retryable=False,
                provider="gemini",
            )
        self._api_key = api_key.strip()
        self.model_name = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_base_seconds = backoff_base_seconds
        self.prompt_text = load_extraction_prompt(prompt_path)
        diag = get_gemini_key_diagnostic()
        if diag["os_env_shadows_dotenv"]:
            logger.warning(
                "GEMINI_API_KEY in OS environment is overriding a different value in .env "
                "(source=%s, google_api_key_in_os_env=%s).",
                diag["source"],
                diag["google_api_key_in_os_env"],
            )
        else:
            logger.info(
                "Gemini client initialized (model=%s, key_source=%s, google_api_key_in_os_env=%s).",
                self.model_name,
                diag["source"],
                diag["google_api_key_in_os_env"],
            )
        self._client = client or genai.Client(
            api_key=self._api_key,
            http_options=genai_types.HttpOptions(
                timeout=int(timeout_seconds * 1000),
                retry_options=genai_types.HttpRetryOptions(
                    attempts=2,  # 1 initial HTTP attempt + 1 retry max for transient statuses
                    initial_delay=0.3,
                    max_delay=1.0,
                    exp_base=2.0,
                    jitter=0.2,
                    http_status_codes=[408, 429, 500, 502, 503, 504, 529],
                ),
            ),
        )
        self.last_metadata: ProviderMetadata | None = None

    def _call_model(self, contents: str) -> tuple[str, TokenUsage | None]:
        """Execute a single bounded-timeout Gemini generate_content call (SDK allows max 2 HTTP attempts)."""
        call_start = time.monotonic()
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

        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(_invoke)
        try:
            response = future.result(timeout=self.timeout_seconds)
        except (FutureTimeoutError, TimeoutError) as exc:
            future.cancel()
            elapsed_ms = int((time.monotonic() - call_start) * 1000)
            logger.warning(
                "Gemini HTTP call timed out (model=%s, latency_ms=%d)",
                self.model_name,
                elapsed_ms,
            )
            raise LLMExtractionError(
                f"Gemini request timed out after {self.timeout_seconds}s.",
                error_code="llm_timeout",
                status_code=504,
                retryable=True,
                provider="gemini",
            ) from exc
        except genai_errors.APIError as exc:
            code = getattr(exc, "code", None)
            elapsed_ms = int((time.monotonic() - call_start) * 1000)
            logger.warning(
                "Gemini HTTP call failed (model=%s, status=%s, latency_ms=%d)",
                self.model_name,
                code,
                elapsed_ms,
            )
            safe_msg = _sanitize_error_text(str(exc))
            if code == 429:
                raise LLMExtractionError(
                    "Gemini API rate limit or quota reached.",
                    error_code="llm_rate_limited",
                    status_code=429,
                    details=safe_msg,
                    retryable=True,
                    provider="gemini",
                ) from exc
            if code in (401, 403):
                raise LLMExtractionError(
                    "Gemini API authentication failed. Check GEMINI_API_KEY.",
                    error_code="llm_auth_error",
                    status_code=502,
                    details=safe_msg,
                    retryable=False,
                    provider="gemini",
                ) from exc
            if code == 400:
                raise LLMExtractionError(
                    "Gemini API rejected the request as invalid.",
                    error_code="llm_bad_request",
                    status_code=502,
                    details=safe_msg,
                    retryable=False,
                    provider="gemini",
                ) from exc
            is_transient = isinstance(code, int) and code >= 500
            raise LLMExtractionError(
                "Gemini API returned an upstream error.",
                error_code="llm_upstream_error",
                status_code=502,
                details=safe_msg,
                retryable=is_transient,
                provider="gemini",
            ) from exc
        except LLMExtractionError:
            raise
        except Exception as exc:
            transient = _is_transient_network_error(exc)
            raise LLMExtractionError(
                "Unexpected error while calling Gemini API.",
                error_code="llm_upstream_error",
                status_code=502,
                details=_sanitize_error_text(str(exc)),
                retryable=transient,
                provider="gemini",
            ) from exc
        finally:
            # Never block on a hung SDK worker thread after timeout.
            executor.shutdown(wait=False, cancel_futures=True)

        elapsed_ms = int((time.monotonic() - call_start) * 1000)
        logger.info(
            "Gemini HTTP call succeeded (model=%s, status=200, latency_ms=%d)",
            self.model_name,
            elapsed_ms,
        )
        text = getattr(response, "text", None)
        if not text or not str(text).strip():
            raise LLMExtractionError(
                "Gemini returned an empty response.",
                error_code="llm_invalid_output",
                status_code=502,
                retryable=False,
                provider="gemini",
            )
        return str(text), _extract_gemini_usage(response)

    def extract(self, messages: list[ParsedMessage]) -> ExtractionResult:
        """Extract and validate atomic events with bounded retry/repair."""
        start = time.monotonic()
        base_prompt = _build_base_prompt(messages)
        valid_ids = [msg.message_id for msg in messages]
        current_prompt = base_prompt
        last_error_detail = ""
        repaired = False
        token_usage: TokenUsage | None = None

        total_attempts = 1 + self.max_retries
        for attempt in range(1, total_attempts + 1):
            logger.info(
                "Gemini schema-repair attempt %d/%d (model=%s, messages=%d)",
                attempt,
                total_attempts,
                self.model_name,
                len(messages),
            )
            raw_output, usage = self._call_model(current_prompt)
            if usage is not None:
                token_usage = usage
            cleaned_json = _strip_json_fences(raw_output)

            try:
                payload = json.loads(cleaned_json)
                result = ExtractionResult.model_validate(payload)
                validate_source_references(messages, result)
                self.last_metadata = ProviderMetadata(
                    provider_used="gemini",
                    model_used=self.model_name,
                    fallback_occurred=False,
                    attempted_providers=["gemini"],
                    latency_ms=int((time.monotonic() - start) * 1000),
                    retry_count=attempt - 1,
                    validation_outcome="repaired" if repaired else "passed",
                    token_usage=token_usage,
                )
                return result
            except (json.JSONDecodeError, ValidationError, InvalidSourceReferenceError) as exc:
                last_error_detail = _sanitize_error_text(str(exc))
                repaired = True
                logger.warning(
                    "Invalid Gemini structured output on attempt %d/%d: %s",
                    attempt,
                    total_attempts,
                    last_error_detail,
                )
                if attempt >= total_attempts:
                    break
                delay = _compute_backoff_delay(attempt, self.backoff_base_seconds)
                if delay > 0:
                    time.sleep(delay)
                current_prompt = _build_repair_prompt(
                    base_prompt, last_error_detail, cleaned_json, valid_ids
                )

        raise LLMExtractionError(
            "Gemini returned invalid structured output after bounded retry attempts.",
            error_code="llm_invalid_output",
            status_code=502,
            details=last_error_detail,
            retryable=False,
            provider="gemini",
            attempted_providers=["gemini"],
        )


class GroqFeedbackExtractor:
    """Groq-backed structured event extractor using OpenAI-compatible chat completions via httpx."""

    mode = "groq"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_GROQ_MODEL,
        base_url: str = DEFAULT_GROQ_BASE_URL,
        timeout_seconds: float = 20.0,
        max_retries: int = 2,
        backoff_base_seconds: float = 0.25,
        http_client: httpx.Client | None = None,
        prompt_path: Path = PROMPT_PATH,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LLMExtractionError(
                "GROQ_API_KEY is not configured.",
                error_code="llm_not_configured",
                status_code=503,
                retryable=False,
                provider="groq",
            )
        self._api_key = api_key.strip()
        self.model_name = model
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_base_seconds = backoff_base_seconds
        self.prompt_text = load_extraction_prompt(prompt_path)
        self._http_client = http_client
        self.last_metadata: ProviderMetadata | None = None

    def _call_model(self, user_prompt: str) -> tuple[str, TokenUsage | None]:
        """Execute a single bounded-timeout Groq chat completion request."""
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.model_name,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": self.prompt_text},
                {"role": "user", "content": user_prompt},
            ],
        }

        try:
            if self._http_client is not None:
                response = self._http_client.post(
                    url, headers=headers, json=body, timeout=self.timeout_seconds
                )
            else:
                with httpx.Client(timeout=self.timeout_seconds) as client:
                    response = client.post(url, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise LLMExtractionError(
                f"Groq request timed out after {self.timeout_seconds}s.",
                error_code="llm_timeout",
                status_code=504,
                retryable=True,
                provider="groq",
            ) from exc
        except httpx.NetworkError as exc:
            raise LLMExtractionError(
                "Network error while contacting Groq API.",
                error_code="llm_network_error",
                status_code=502,
                details=_sanitize_error_text(str(exc)),
                retryable=True,
                provider="groq",
            ) from exc
        except Exception as exc:
            raise LLMExtractionError(
                "Unexpected error while calling Groq API.",
                error_code="llm_upstream_error",
                status_code=502,
                details=_sanitize_error_text(str(exc)),
                retryable=_is_transient_network_error(exc),
                provider="groq",
            ) from exc

        status = response.status_code
        if status == 429:
            raise LLMExtractionError(
                "Groq API rate limit or quota reached.",
                error_code="llm_rate_limited",
                status_code=429,
                details=_sanitize_error_text(response.text[:400]),
                retryable=True,
                provider="groq",
            )
        if status in (401, 403):
            raise LLMExtractionError(
                "Groq API authentication failed. Check GROQ_API_KEY.",
                error_code="llm_auth_error",
                status_code=502,
                details=_sanitize_error_text(response.text[:400]),
                retryable=False,
                provider="groq",
            )
        if status == 400:
            raise LLMExtractionError(
                "Groq API rejected the request as invalid.",
                error_code="llm_bad_request",
                status_code=502,
                details=_sanitize_error_text(response.text[:400]),
                retryable=False,
                provider="groq",
            )
        if status >= 500:
            raise LLMExtractionError(
                f"Groq API returned HTTP {status}.",
                error_code="llm_upstream_error",
                status_code=502,
                details=_sanitize_error_text(response.text[:400]),
                retryable=True,
                provider="groq",
            )
        if status >= 400:
            raise LLMExtractionError(
                f"Groq API returned HTTP {status}.",
                error_code="llm_upstream_error",
                status_code=502,
                details=_sanitize_error_text(response.text[:400]),
                retryable=False,
                provider="groq",
            )

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMExtractionError(
                "Groq returned an unexpected response envelope.",
                error_code="llm_invalid_output",
                status_code=502,
                details=_sanitize_error_text(str(exc)),
                retryable=False,
                provider="groq",
            ) from exc

        if not content or not str(content).strip():
            raise LLMExtractionError(
                "Groq returned an empty response.",
                error_code="llm_invalid_output",
                status_code=502,
                retryable=False,
                provider="groq",
            )

        raw_usage = data.get("usage") if isinstance(data, dict) else None
        usage = None
        if isinstance(raw_usage, dict):
            usage = TokenUsage(
                prompt_tokens=raw_usage.get("prompt_tokens"),
                completion_tokens=raw_usage.get("completion_tokens"),
                total_tokens=raw_usage.get("total_tokens"),
            )
        return str(content), usage

    def extract(self, messages: list[ParsedMessage]) -> ExtractionResult:
        """Extract and validate atomic events via Groq with bounded retry/repair."""
        start = time.monotonic()
        base_prompt = _build_base_prompt(messages)
        valid_ids = [msg.message_id for msg in messages]
        current_prompt = base_prompt
        last_error_detail = ""
        repaired = False
        token_usage: TokenUsage | None = None

        total_attempts = 1 + self.max_retries
        for attempt in range(1, total_attempts + 1):
            logger.info(
                "Groq schema-repair attempt %d/%d (model=%s, messages=%d)",
                attempt,
                total_attempts,
                self.model_name,
                len(messages),
            )
            raw_output, usage = self._call_model(current_prompt)
            if usage is not None:
                token_usage = usage
            cleaned_json = _strip_json_fences(raw_output)

            try:
                payload = json.loads(cleaned_json)
                result = ExtractionResult.model_validate(payload)
                validate_source_references(messages, result)
                latency_ms = int((time.monotonic() - start) * 1000)
                logger.info(
                    "Groq extraction succeeded (model=%s, latency_ms=%d, repair_retries=%d)",
                    self.model_name,
                    latency_ms,
                    attempt - 1,
                )
                self.last_metadata = ProviderMetadata(
                    provider_used="groq",
                    model_used=self.model_name,
                    fallback_occurred=False,
                    attempted_providers=["groq"],
                    latency_ms=latency_ms,
                    retry_count=attempt - 1,
                    validation_outcome="repaired" if repaired else "passed",
                    token_usage=token_usage,
                )
                return result
            except (json.JSONDecodeError, ValidationError, InvalidSourceReferenceError) as exc:
                last_error_detail = _sanitize_error_text(str(exc))
                repaired = True
                logger.warning(
                    "Invalid Groq structured output on attempt %d/%d: %s",
                    attempt,
                    total_attempts,
                    last_error_detail,
                )
                if attempt >= total_attempts:
                    break
                delay = _compute_backoff_delay(attempt, self.backoff_base_seconds)
                if delay > 0:
                    time.sleep(delay)
                current_prompt = _build_repair_prompt(
                    base_prompt, last_error_detail, cleaned_json, valid_ids
                )

        raise LLMExtractionError(
            "Groq returned invalid structured output after bounded retry attempts.",
            error_code="llm_invalid_output",
            status_code=502,
            details=last_error_detail,
            retryable=False,
            provider="groq",
            attempted_providers=["groq"],
        )


class FallbackFeedbackExtractor:
    """Orchestrates primary (Gemini) -> secondary (Groq) with transient-only fallback and circuit breaker."""

    def __init__(
        self,
        *,
        primary: FeedbackExtractor,
        secondary: FeedbackExtractor | None = None,
        primary_breaker: CircuitBreaker | None = None,
        secondary_breaker: CircuitBreaker | None = None,
    ) -> None:
        self._primary = primary
        self._secondary = secondary
        self._primary_breaker = primary_breaker or CircuitBreaker()
        self._secondary_breaker = secondary_breaker or CircuitBreaker()
        self.mode: str = primary.mode
        self.model_name: str = primary.model_name
        self.last_metadata: ProviderMetadata | None = None

    def extract(self, messages: list[ParsedMessage]) -> ExtractionResult:
        start = time.monotonic()
        attempted: list[str] = []
        fallback_reason: str | None = None

        # Step 1: Try primary provider unless circuit breaker is open.
        if self._primary_breaker.allow_request():
            attempted.append(self._primary.mode)
            try:
                result = self._primary.extract(messages)
                self._primary_breaker.record_success()
                self.mode = self._primary.mode
                self.model_name = self._primary.model_name
                primary_meta = getattr(self._primary, "last_metadata", None)
                if isinstance(primary_meta, ProviderMetadata):
                    self.last_metadata = primary_meta.model_copy(
                        update={
                            "attempted_providers": attempted,
                            "fallback_occurred": False,
                            "latency_ms": int((time.monotonic() - start) * 1000),
                        }
                    )
                else:
                    self.last_metadata = ProviderMetadata(
                        provider_used=self._primary.mode,  # type: ignore[arg-type]
                        model_used=self._primary.model_name,
                        attempted_providers=attempted,
                        latency_ms=int((time.monotonic() - start) * 1000),
                    )
                return result
            except LLMExtractionError as exc:
                if exc.retryable:
                    self._primary_breaker.record_failure()
                # CRITICAL: Never fall back on non-retryable errors (401/403/400/schema bugs).
                if not exc.retryable or self._secondary is None:
                    exc.attempted_providers = list(attempted)
                    raise
                fallback_reason = f"{exc.error_code}: {str(exc)}"
                logger.warning(
                    "Primary provider '%s' failed transiently (%s); attempting fallback to '%s'.",
                    self._primary.mode,
                    exc.error_code,
                    self._secondary.mode,
                )
        else:
            fallback_reason = f"circuit_open: {self._primary.mode} circuit breaker is open"
            logger.warning(
                "Primary provider '%s' circuit breaker is open; routing to '%s'.",
                self._primary.mode,
                self._secondary.mode if self._secondary else "none",
            )
            if self._secondary is None:
                raise LLMExtractionError(
                    f"Primary provider '{self._primary.mode}' is temporarily unavailable (circuit open) and no fallback is configured.",
                    error_code="llm_circuit_open",
                    status_code=503,
                    retryable=True,
                    provider=self._primary.mode,
                    attempted_providers=attempted,
                )

        # Step 2: Attempt secondary provider.
        assert self._secondary is not None
        if not self._secondary_breaker.allow_request():
            raise LLMExtractionError(
                f"Both providers are unavailable ({self._primary.mode}: {fallback_reason}; "
                f"{self._secondary.mode}: circuit open).",
                error_code="llm_all_providers_failed",
                status_code=503,
                retryable=True,
                provider=self._secondary.mode,
                attempted_providers=attempted,
            )

        attempted.append(self._secondary.mode)
        try:
            result = self._secondary.extract(messages)
            self._secondary_breaker.record_success()
            self.mode = self._secondary.mode
            self.model_name = self._secondary.model_name
            sec_meta = getattr(self._secondary, "last_metadata", None)
            if isinstance(sec_meta, ProviderMetadata):
                self.last_metadata = sec_meta.model_copy(
                    update={
                        "fallback_occurred": True,
                        "fallback_reason": _sanitize_error_text(fallback_reason or ""),
                        "attempted_providers": attempted,
                        "latency_ms": int((time.monotonic() - start) * 1000),
                    }
                )
            else:
                self.last_metadata = ProviderMetadata(
                    provider_used=self._secondary.mode,  # type: ignore[arg-type]
                    model_used=self._secondary.model_name,
                    fallback_occurred=True,
                    fallback_reason=_sanitize_error_text(fallback_reason or ""),
                    attempted_providers=attempted,
                    latency_ms=int((time.monotonic() - start) * 1000),
                )
            return result
        except LLMExtractionError as sec_exc:
            if sec_exc.retryable:
                self._secondary_breaker.record_failure()
            raise LLMExtractionError(
                f"Both primary ({self._primary.mode}) and fallback ({self._secondary.mode}) providers failed.",
                error_code="llm_all_providers_failed",
                status_code=sec_exc.status_code,
                details=_sanitize_error_text(
                    f"primary_reason={fallback_reason} | secondary_error={sec_exc.error_code}: {sec_exc}"
                ),
                retryable=sec_exc.retryable,
                provider=self._secondary.mode,
                attempted_providers=attempted,
            ) from sec_exc


class DemoFeedbackExtractor:
    """Clearly labelled rule-based demo extractor that runs without live API keys.

    Produces the same ExtractionResult schema so all downstream state resolution and
    response generation remain identical to live LLM inference.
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

    _APPROVAL_WITHDRAWAL_CUES = (
        "don't approve",
        "dont approve",
        "hold off on approval",
        "retract approval",
        "withdraw approval",
        "cancel approval",
        "not approved yet",
        "pause approval",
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

    def __init__(self) -> None:
        self.last_metadata: ProviderMetadata | None = None

    def _detect_target(self, text_lower: str) -> tuple[str, str]:
        for slug, label, keywords in self._TARGET_RULES:
            if any(kw in text_lower for kw in keywords):
                return slug, label
        return "general", "General"

    def _translate_instruction(self, target: str, text: str) -> str | None:
        t = text.strip()
        lower = t.lower()

        if target == "logo":
            if any(k in lower for k in ("bada", "bigger", "larger", "increase")):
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
        """Heuristically extract atomic events in clearly labelled Demo Mode."""
        start = time.monotonic()
        events: list[ExtractedEvent] = []
        seen_targets: set[str] = set()

        for msg in messages:
            clauses = [c.strip() for c in re.split(r"(?<=[.!?])\s+|\s*;\s*", msg.text) if c.strip()]
            if not clauses:
                clauses = [msg.text.strip()]

            for clause in clauses:
                lower = clause.lower()
                if any(cue in lower for cue in self._APPROVAL_WITHDRAWAL_CUES):
                    events.append(
                        ExtractedEvent(
                            source_message_id=msg.message_id,
                            target="general",
                            target_label="General",
                            event_type="approval_withdrawal",
                            instruction=None,
                            summary="Approval withdrawn or paused.",
                            requires_clarification=False,
                            quote=clause,
                            content_version=msg.content_version,
                        )
                    )
                    continue

                has_approval = any(cue in lower for cue in self._APPROVAL_CUES)
                target, target_label = self._detect_target(lower)

                if has_approval:
                    hedged = any(h in lower for h in ("maybe", "probably", "i think", "tentative", "?"))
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
                                summary="Speaker expressed approval.",
                                requires_clarification=hedged,
                                clarification_question="Please confirm if this is final approval." if hedged else None,
                                quote=clause,
                                content_version=msg.content_version,
                            )
                        )
                        continue
                    events.append(
                        ExtractedEvent(
                            source_message_id=msg.message_id,
                            target="general",
                            target_label="General",
                            event_type="approval",
                            instruction=None,
                            summary="Speaker expressed conditional approval.",
                            requires_clarification=hedged,
                            quote=clause,
                            content_version=msg.content_version,
                        )
                    )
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
                            content_version=msg.content_version,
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
                            content_version=msg.content_version,
                        )
                    )
                    continue

                if any(cue in lower for cue in self._WITHDRAWAL_CUES) and target == "general":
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
                            content_version=msg.content_version,
                            unclear_reference=True,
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
                            content_version=msg.content_version,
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
                        content_version=msg.content_version,
                    )
                )
                seen_targets.add(target)

        self.last_metadata = ProviderMetadata(
            provider_used="demo",
            model_used=DEMO_MODEL_NAME,
            fallback_occurred=False,
            attempted_providers=["demo"],
            latency_ms=int((time.monotonic() - start) * 1000),
            retry_count=0,
            validation_outcome="passed",
        )
        return ExtractionResult(
            events=events,
            notes=["Extracted using clearly labelled Demo Mode rule-based parser (no live LLM API called)."],
        )


def build_extractor(settings: Settings, requested_mode: str = "auto") -> FeedbackExtractor:
    """Instantiate the configured extractor explicitly without silent demo fallback on live errors."""
    if requested_mode == "demo":
        return DemoFeedbackExtractor()

    if requested_mode == "gemini":
        if not settings.has_gemini_key:
            raise LLMExtractionError(
                "Gemini mode was requested, but GEMINI_API_KEY is not configured.",
                error_code="llm_not_configured",
                status_code=503,
                retryable=False,
                provider="gemini",
            )
        return GeminiFeedbackExtractor(
            api_key=settings.gemini_api_key or "",
            model=settings.gemini_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            backoff_base_seconds=settings.llm_backoff_base_seconds,
        )

    if requested_mode == "groq":
        if not settings.has_groq_key:
            raise LLMExtractionError(
                "Groq mode was requested, but GROQ_API_KEY is not configured.",
                error_code="llm_not_configured",
                status_code=503,
                retryable=False,
                provider="groq",
            )
        return GroqFeedbackExtractor(
            api_key=settings.groq_api_key or "",
            model=settings.groq_model,
            base_url=settings.groq_base_url,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            backoff_base_seconds=settings.llm_backoff_base_seconds,
        )

    # requested_mode == "auto": Groq is primary; Gemini is optional secondary fallback
    # (disabled by default via GEMINI_FALLBACK_ENABLED=false).
    primary: FeedbackExtractor | None = None
    secondary: FeedbackExtractor | None = None

    if settings.has_groq_key:
        primary = GroqFeedbackExtractor(
            api_key=settings.groq_api_key or "",
            model=settings.groq_model,
            base_url=settings.groq_base_url,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            backoff_base_seconds=settings.llm_backoff_base_seconds,
        )
        if settings.gemini_fallback_enabled and settings.has_gemini_key:
            secondary = GeminiFeedbackExtractor(
                api_key=settings.gemini_api_key or "",
                model=settings.gemini_model,
                timeout_seconds=settings.llm_timeout_seconds,
                max_retries=settings.llm_max_retries,
                backoff_base_seconds=settings.llm_backoff_base_seconds,
            )
    elif settings.has_gemini_key:
        # Legacy Gemini-only configuration when GROQ_API_KEY is not provided.
        primary = GeminiFeedbackExtractor(
            api_key=settings.gemini_api_key or "",
            model=settings.gemini_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            backoff_base_seconds=settings.llm_backoff_base_seconds,
        )

    if primary is None:
        # No live provider keys configured at all — return clearly labelled Demo Mode.
        return DemoFeedbackExtractor()

    primary_breaker = get_provider_breaker(
        primary.mode,
        threshold=settings.llm_circuit_breaker_threshold,
        cooldown_seconds=settings.llm_circuit_breaker_cooldown_seconds,
    )
    secondary_breaker = (
        get_provider_breaker(
            secondary.mode,
            threshold=settings.llm_circuit_breaker_threshold,
            cooldown_seconds=settings.llm_circuit_breaker_cooldown_seconds,
        )
        if secondary is not None
        else None
    )

    return FallbackFeedbackExtractor(
        primary=primary,
        secondary=secondary,
        primary_breaker=primary_breaker,
        secondary_breaker=secondary_breaker,
    )
