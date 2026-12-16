"""Tests for transcript_parser.py."""

import pytest

from app.transcript_parser import TranscriptParseError, parse_transcript

SAMPLE_TRANSCRIPT = """[Mon 10:02] Client: logo thoda bada karo
[Mon 10:03] Client: and the music is too loud
[Mon 14:30] Client: actually music is fine, keep it as is
[Mon 14:31] Client: caption mein offer date galat hai, it's 15th not 12th
[Tue 09:10] Client: approved. just change the end card colour to brand green"""


def test_parse_sample_transcript_preserves_order_and_fields() -> None:
    messages = parse_transcript(SAMPLE_TRANSCRIPT)
    assert len(messages) == 5
    assert [m.message_id for m in messages] == ["msg_1", "msg_2", "msg_3", "msg_4", "msg_5"]
    assert [m.index for m in messages] == [0, 1, 2, 3, 4]
    assert messages[0].timestamp == "Mon 10:02"
    assert messages[0].speaker == "Client"
    assert messages[0].text == "logo thoda bada karo"
    assert messages[3].text == "caption mein offer date galat hai, it's 15th not 12th"
    assert messages[4].timestamp == "Tue 09:10"


def test_parse_handles_blank_lines_and_whatsapp_dash_format() -> None:
    raw = """

16/12/2026, 10:02 AM - Client: Make intro faster

16/12/2026, 10:04 AM - Brand Manager: Keep the CTA at the end
Also add subtitles
"""
    messages = parse_transcript(raw)
    assert len(messages) == 2
    assert messages[0].timestamp == "16/12/2026, 10:02 AM"
    assert messages[0].speaker == "Client"
    assert messages[1].speaker == "Brand Manager"
    assert messages[1].text == "Keep the CTA at the end\nAlso add subtitles"


def test_parse_rejects_empty_and_malformed_inputs() -> None:
    with pytest.raises(TranscriptParseError, match="empty"):
        parse_transcript("   \n  ")

    with pytest.raises(TranscriptParseError, match="Line 1 is malformed"):
        parse_transcript("logo thoda bada karo without header")

    with pytest.raises(TranscriptParseError, match="missing a speaker"):
        parse_transcript("[Mon 10:02] : missing speaker")

    with pytest.raises(TranscriptParseError, match="no message text"):
        parse_transcript("[Mon 10:02] Client:   ")

    with pytest.raises(TranscriptParseError, match="invalid header format"):
        parse_transcript("[Mon 10:02] Client: ok\n[broken header without colon")
