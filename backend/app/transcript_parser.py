"""Deterministic WhatsApp transcript parser preserving chronological order and raw messages."""

from __future__ import annotations

import re

from app.schemas import ParsedMessage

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


class TranscriptParseError(ValueError):
    """Raised when the input transcript cannot be parsed as a valid conversation."""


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

            msg_index = len(messages)
            messages.append(
                ParsedMessage(
                    message_id=f"msg_{msg_index + 1}",
                    index=msg_index,
                    timestamp=timestamp,
                    speaker=speaker,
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
        messages[-1] = previous.model_copy(
            update={
                "text": f"{previous.text}\n{stripped}",
                "raw_line": f"{previous.raw_line}\n{raw_line.rstrip(chr(13) + chr(10))}",
            }
        )

    if not messages:
        raise TranscriptParseError("No valid messages were found in the transcript.")

    return messages
