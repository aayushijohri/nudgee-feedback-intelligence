"""Deterministic WhatsApp transcript parser preserving chronological order, speaker authority, and version cues."""

from __future__ import annotations

import re

from app.schemas import ParsedMessage, SpeakerRole

MAX_TRANSCRIPT_CHARS = 50_000

# Matches: [Mon 10:02] Client: message
_BRACKET_PATTERN = re.compile(
    r"^\[(?P<timestamp>[^\]]+)\]\s*(?P<speaker>[^:\n]*?)\s*:\s*(?P<text>.*)$"
)

# Matches: 16/12/2026, 10:02 AM - Client: message  OR  Mon 10:02 - Client: message
_DASH_PATTERN = re.compile(
    r"^(?P<timestamp>"
    r"(?:\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?,?\s*)?\d{1,2}:\d{2}(?:\s?[APap][Mm])?"
    r"|(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)(?:day)?\s+\d{1,2}:\d{2}(?:\s?[APap][Mm])?"
    r")\s*[-–]\s*(?P<speaker>[^:\n]*?)\s*:\s*(?P<text>.*)$"
)

# Matches: Client [Mon 10:02]: message
_SPEAKER_FIRST_PATTERN = re.compile(
    r"^(?P<speaker>[^\[\n:]+?)\s*\[(?P<timestamp>[^\]]+)\]\s*:\s*(?P<text>.*)$"
)

# Explicit role keywords matched conservatively against speaker name.
_EDITOR_ROLE_RE = re.compile(
    r"\b(editor|video\s*editor|post\s*production|colorist|colourist|motion\s*designer|vfx|cut\s*team)\b",
    re.IGNORECASE,
)
_AGENCY_ROLE_RE = re.compile(
    r"\b(agency|account\s*manager|account\s*lead|am|producer|pm|project\s*manager|strategist|nudgee|creative\s*team|team)\b",
    re.IGNORECASE,
)
_CLIENT_ROLE_RE = re.compile(
    r"\b(client|brand\s*(?:manager|lead|owner|head)?|founder|ceo|cmo|marketing\s*(?:lead|head|manager|director)?|owner|stakeholder)\b",
    re.IGNORECASE,
)

# Explicit content version mentions (e.g. "v1", "v2", "version 3", "cut 2", "draft 4", "reel v2")
_VERSION_RE = re.compile(
    r"\b(?:version|ver|cut|draft|edit|rev(?:ision)?)\s*[-_#]?\s*(\d{1,2})\b|\bv(\d{1,2})\b",
    re.IGNORECASE,
)


class TranscriptParseError(ValueError):
    """Raised when the input transcript cannot be parsed as a valid conversation."""


def classify_speaker_role(speaker: str) -> tuple[SpeakerRole, bool]:
    """Conservatively infer speaker role and approval authority from explicit speaker labels.

    Only unambiguous client-side roles receive `has_approval_authority=True`.
    Ambiguous names (e.g. bare first names like "Rahul" or "Priya") default to
    `("unknown", False)` so the system never invents approval authority.
    """
    cleaned = speaker.strip()
    if not cleaned:
        return "unknown", False

    # Check explicit non-client roles first so "Client Editor" does not accidentally get authority.
    if _EDITOR_ROLE_RE.search(cleaned):
        return "editor", False
    if _AGENCY_ROLE_RE.search(cleaned):
        return "agency", False
    if _CLIENT_ROLE_RE.search(cleaned):
        return "client", True

    return "unknown", False


def detect_content_version(text: str) -> str | None:
    """Detect an explicit content version marker (e.g. 'v2', 'version 3', 'cut 2').

    Returns None when no explicit version is mentioned; never fabricates versions.
    """
    matches = list(_VERSION_RE.finditer(text))
    if not matches:
        return None
    # Use the last explicit version mentioned in the message if multiple appear (e.g. "v1 approved, check v2").
    last = matches[-1]
    num = last.group(1) or last.group(2)
    return f"v{int(num)}" if num else None


def detect_all_content_versions(text: str) -> list[str]:
    """Return all distinct explicit version markers mentioned in a text string, in order."""
    versions: list[str] = []
    for match in _VERSION_RE.finditer(text):
        num = match.group(1) or match.group(2)
        if num:
            tag = f"v{int(num)}"
            if tag not in versions:
                versions.append(tag)
    return versions


def parse_transcript(raw_transcript: str) -> list[ParsedMessage]:
    """Parse a raw WhatsApp transcript into ordered ParsedMessage records.

    Supports standard bracketed timestamps (`[Mon 10:02] Client: ...`),
    WhatsApp export dash timestamps (`12/16/26, 10:02 AM - Client: ...`),
    speaker-first bracketed timestamps (`Client [Mon 10:02]: ...`),
    blank lines, Hinglish/UTF-8 text, and multi-line message continuations.
    """
    if not isinstance(raw_transcript, str):
        raise TranscriptParseError("Transcript must be a string.")

    cleaned = raw_transcript.strip()
    if not cleaned:
        raise TranscriptParseError("Transcript is empty. Paste a WhatsApp conversation to analyze.")

    if len(cleaned) > MAX_TRANSCRIPT_CHARS:
        raise TranscriptParseError(
            f"Transcript exceeds maximum supported length of {MAX_TRANSCRIPT_CHARS:,} characters."
        )

    messages: list[ParsedMessage] = []
    lines = raw_transcript.splitlines()

    for line_num, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue

        matched = (
            _BRACKET_PATTERN.match(stripped)
            or _DASH_PATTERN.match(stripped)
            or _SPEAKER_FIRST_PATTERN.match(stripped)
        )

        if matched:
            timestamp = matched.group("timestamp").strip()
            speaker = matched.group("speaker").strip()
            text = matched.group("text").strip()

            if not timestamp:
                raise TranscriptParseError(
                    f"Line {line_num} is missing a timestamp before the speaker name."
                )
            if not speaker:
                raise TranscriptParseError(
                    f"Line {line_num} is missing a speaker name (e.g., 'Client: ...')."
                )
            if not text:
                raise TranscriptParseError(
                    f"Line {line_num} has no message text after '{speaker}:'."
                )

            role, has_authority = classify_speaker_role(speaker)
            version = detect_content_version(text)
            msg_index = len(messages)
            messages.append(
                ParsedMessage(
                    message_id=f"msg_{msg_index + 1}",
                    index=msg_index,
                    timestamp=timestamp,
                    speaker=speaker,
                    speaker_role=role,
                    has_approval_authority=has_authority,
                    content_version=version,
                    text=text,
                    raw_line=raw_line.rstrip("\r\n"),
                )
            )
            continue

        # Reject lines that look like broken bracketed headers
        if stripped.startswith("["):
            raise TranscriptParseError(
                f"Line {line_num} has an invalid header format. Expected '[Timestamp] Speaker: message'."
            )

        # If we don't have any parsed message yet, the transcript is malformed
        if not messages:
            raise TranscriptParseError(
                f"Line {line_num} is malformed. Expected '[Timestamp] Speaker: message' "
                "(for example: '[Mon 10:02] Client: logo thoda bada karo')."
            )

        # Reject lines that look like 'Speaker:' without timestamp on a new line
        if re.match(r"^[A-Za-z][A-Za-z0-9 _-]{0,30}:\s*$", stripped):
            raise TranscriptParseError(
                f"Line {line_num} appears to start a message without a timestamp or message text."
            )

        # Otherwise treat as a multi-line continuation of the preceding WhatsApp message
        previous = messages[-1]
        combined_text = f"{previous.text}\n{stripped}"
        messages[-1] = previous.model_copy(
            update={
                "text": combined_text,
                "content_version": detect_content_version(combined_text) or previous.content_version,
                "raw_line": f"{previous.raw_line}\n{raw_line.rstrip(chr(13) + chr(10))}",
            }
        )

    if not messages:
        raise TranscriptParseError("No valid messages were found in the transcript.")

    return messages
