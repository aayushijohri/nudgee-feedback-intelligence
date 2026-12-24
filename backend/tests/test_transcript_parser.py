"""Tests for transcript_parser.py including speaker authority and content version detection."""

import pytest

from app.transcript_parser import (
    TranscriptParseError,
    classify_speaker_role,
    detect_content_version,
    parse_transcript,
)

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
    assert messages[0].speaker_role == "client"
    assert messages[0].has_approval_authority is True
    assert messages[0].content_version is None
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
    assert messages[0].speaker_role == "client"
    assert messages[1].speaker == "Brand Manager"
    assert messages[1].speaker_role == "client"
    assert messages[1].has_approval_authority is True
    assert messages[1].text == "Keep the CTA at the end\nAlso add subtitles"


def test_classify_speaker_role_conservative() -> None:
    assert classify_speaker_role("Client") == ("client", True)
    assert classify_speaker_role("Brand Lead") == ("client", True)
    assert classify_speaker_role("Marketing Manager") == ("client", True)
    assert classify_speaker_role("Agency AM") == ("agency", False)
    assert classify_speaker_role("Account Manager") == ("agency", False)
    assert classify_speaker_role("Video Editor") == ("editor", False)
    assert classify_speaker_role("Client Editor") == ("editor", False)
    assert classify_speaker_role("Rahul") == ("unknown", False)


def test_detect_content_version() -> None:
    assert detect_content_version("v1 looks approved") == "v1"
    assert detect_content_version("Please check version 2") == "v2"
    assert detect_content_version("on cut 3 fix the logo") == "v3"
    assert detect_content_version("v1 approved, now check v2") == "v2"
    assert detect_content_version("logo thoda bada karo") is None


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
