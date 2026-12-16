"""Tests for llm_extractor.py covering JSON validation, bounded repair, invalid references, timeouts, and Demo mode."""

from types import SimpleNamespace

import pytest

from app.llm_extractor import (
    DemoFeedbackExtractor,
    GeminiFeedbackExtractor,
    LLMExtractionError,
)
from app.transcript_parser import parse_transcript


class _FakeModels:
    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(text=item)


class _FakeClient:
    def __init__(self, responses: list[object]) -> None:
        self.models = _FakeModels(responses)


def test_gemini_extractor_repairs_invalid_json_within_retry_budget() -> None:
    """Test 7a: Invalid model JSON triggers bounded repair and succeeds when repaired."""
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    valid_json = """{
      "events": [
        {
          "source_message_id": "msg_1",
          "target": "logo",
          "target_label": "Logo",
          "event_type": "request",
          "instruction": "Increase the logo size.",
          "summary": "Make logo bigger.",
          "requires_clarification": false
        }
      ],
      "notes": []
    }"""
    fake_client = _FakeClient(["{not valid json", valid_json])

    extractor = GeminiFeedbackExtractor(
        api_key="dummy-test-key",
        model="gemini-2.5-flash",
        max_retries=1,
        client=fake_client,
    )
    result = extractor.extract(messages)
    assert len(result.events) == 1
    assert result.events[0].source_message_id == "msg_1"
    assert len(fake_client.models.calls) == 2


def test_gemini_extractor_fails_explicitly_after_bounded_retries_on_bad_json() -> None:
    """Test 7b: Persistent malformed JSON fails explicitly without fabricating results."""
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    fake_client = _FakeClient(["not-json-1", "not-json-2", "not-json-3"])

    extractor = GeminiFeedbackExtractor(
        api_key="dummy-test-key",
        model="gemini-2.5-flash",
        max_retries=2,
        client=fake_client,
    )
    with pytest.raises(LLMExtractionError) as exc_info:
        extractor.extract(messages)

    assert exc_info.value.error_code == "llm_invalid_output"
    assert exc_info.value.status_code == 502
    assert len(fake_client.models.calls) == 3


def test_gemini_extractor_rejects_hallucinated_source_message_ids() -> None:
    """Test 8b: Hallucinated source_message_id fails validation after repair budget."""
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    bad_ref_json = """{
      "events": [
        {
          "source_message_id": "msg_404",
          "target": "logo",
          "target_label": "Logo",
          "event_type": "request",
          "instruction": "Increase logo size.",
          "summary": "Make logo bigger."
        }
      ]
    }"""
    fake_client = _FakeClient([bad_ref_json, bad_ref_json])

    extractor = GeminiFeedbackExtractor(
        api_key="dummy-test-key",
        max_retries=1,
        client=fake_client,
    )
    with pytest.raises(LLMExtractionError) as exc_info:
        extractor.extract(messages)

    assert exc_info.value.error_code == "llm_invalid_output"
    assert "msg_404" in (exc_info.value.details or "")


def test_gemini_extractor_handles_timeout() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    fake_client = _FakeClient([TimeoutError("request timed out")])

    extractor = GeminiFeedbackExtractor(
        api_key="dummy-test-key",
        timeout_seconds=1.0,
        max_retries=0,
        client=fake_client,
    )
    with pytest.raises(LLMExtractionError) as exc_info:
        extractor.extract(messages)

    assert exc_info.value.error_code == "llm_timeout"
    assert exc_info.value.status_code == 504


def test_demo_extractor_handles_preloaded_sample() -> None:
    messages = parse_transcript(
        "[Mon 10:02] Client: logo thoda bada karo\n"
        "[Mon 10:03] Client: and the music is too loud\n"
        "[Mon 14:30] Client: actually music is fine, keep it as is\n"
        "[Mon 14:31] Client: caption mein offer date galat hai, it's 15th not 12th\n"
        "[Tue 09:10] Client: approved. just change the end card colour to brand green"
    )
    extractor = DemoFeedbackExtractor()
    result = extractor.extract(messages)
    assert extractor.mode == "demo"
    assert [e.event_type for e in result.events] == [
        "request",
        "request",
        "withdrawal",
        "request",
        "approval",
        "request",
    ]
