"""Tests for llm_extractor.py covering Gemini, Groq, transient-only fallback, circuit breaker, key scrubbing, and Demo mode."""

from types import SimpleNamespace

import httpx
import pytest

from app.llm_extractor import (
    CircuitBreaker,
    DemoFeedbackExtractor,
    FallbackFeedbackExtractor,
    GeminiFeedbackExtractor,
    GroqFeedbackExtractor,
    LLMExtractionError,
    _sanitize_error_text,
)
from app.schemas import ExtractionResult
from app.transcript_parser import parse_transcript

VALID_JSON = """{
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


class _StubExtractor:
    def __init__(self, mode: str, model_name: str, outcome: ExtractionResult | Exception) -> None:
        self.mode = mode
        self.model_name = model_name
        self._outcome = outcome
        self.calls = 0
        self.last_metadata = None

    def extract(self, _messages):
        self.calls += 1
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def test_gemini_extractor_repairs_invalid_json_within_retry_budget() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    fake_client = _FakeClient(["{not valid json", VALID_JSON])

    extractor = GeminiFeedbackExtractor(
        api_key="dummy-test-key",
        model="gemini-2.5-flash",
        max_retries=1,
        backoff_base_seconds=0.0,
        client=fake_client,
    )
    result = extractor.extract(messages)
    assert len(result.events) == 1
    assert result.events[0].source_message_id == "msg_1"
    assert len(fake_client.models.calls) == 2
    assert extractor.last_metadata is not None
    assert extractor.last_metadata.validation_outcome == "repaired"
    assert extractor.last_metadata.retry_count == 1


def test_gemini_extractor_fails_explicitly_after_bounded_retries_on_bad_json() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    fake_client = _FakeClient(["not-json-1", "not-json-2", "not-json-3"])

    extractor = GeminiFeedbackExtractor(
        api_key="dummy-test-key",
        model="gemini-2.5-flash",
        max_retries=2,
        backoff_base_seconds=0.0,
        client=fake_client,
    )
    with pytest.raises(LLMExtractionError) as exc_info:
        extractor.extract(messages)

    assert exc_info.value.error_code == "llm_invalid_output"
    assert exc_info.value.status_code == 502
    assert exc_info.value.retryable is False
    assert len(fake_client.models.calls) == 3


def test_gemini_extractor_rejects_hallucinated_source_message_ids() -> None:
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
        backoff_base_seconds=0.0,
        client=fake_client,
    )
    with pytest.raises(LLMExtractionError) as exc_info:
        extractor.extract(messages)

    assert exc_info.value.error_code == "llm_invalid_output"
    assert "msg_404" in (exc_info.value.details or "")


def test_gemini_extractor_handles_timeout_as_retryable() -> None:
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
    assert exc_info.value.retryable is True


def test_groq_extractor_success_with_mocked_transport() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/openai/v1/chat/completions"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": VALID_JSON}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    extractor = GroqFeedbackExtractor(
        api_key="gsk_test_secret_1234567890",
        max_retries=0,
        http_client=client,
    )
    result = extractor.extract(messages)
    assert len(result.events) == 1
    assert extractor.last_metadata is not None
    assert extractor.last_metadata.provider_used == "groq"
    assert extractor.last_metadata.token_usage is not None
    assert extractor.last_metadata.token_usage.total_tokens == 165


def test_groq_extractor_classifies_auth_vs_rate_limit() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")

    auth_client = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(401, text="invalid key gsk_abcdefghijklmnop"))
    )
    auth_ext = GroqFeedbackExtractor(api_key="gsk_abcdefghijklmnop", max_retries=0, http_client=auth_client)
    with pytest.raises(LLMExtractionError) as exc_auth:
        auth_ext.extract(messages)
    assert exc_auth.value.error_code == "llm_auth_error"
    assert exc_auth.value.retryable is False
    assert "gsk_abcdefghijklmnop" not in (exc_auth.value.details or "")

    rl_client = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(429, text="rate limited"))
    )
    rl_ext = GroqFeedbackExtractor(api_key="gsk_abcdefghijklmnop", max_retries=0, http_client=rl_client)
    with pytest.raises(LLMExtractionError) as exc_rl:
        rl_ext.extract(messages)
    assert exc_rl.value.error_code == "llm_rate_limited"
    assert exc_rl.value.retryable is True


def test_fallback_triggers_on_transient_gemini_error() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    expected = ExtractionResult.model_validate_json(VALID_JSON)
    primary = _StubExtractor(
        "gemini",
        "gemini-2.5-flash",
        LLMExtractionError("Rate limit", error_code="llm_rate_limited", status_code=429, retryable=True),
    )
    secondary = _StubExtractor("groq", "llama-3.3-70b-versatile", expected)

    orchestrator = FallbackFeedbackExtractor(primary=primary, secondary=secondary)
    result = orchestrator.extract(messages)
    assert len(result.events) == 1
    assert primary.calls == 1
    assert secondary.calls == 1
    assert orchestrator.mode == "groq"
    assert orchestrator.last_metadata is not None
    assert orchestrator.last_metadata.fallback_occurred is True
    assert orchestrator.last_metadata.attempted_providers == ["gemini", "groq"]
    assert "llm_rate_limited" in (orchestrator.last_metadata.fallback_reason or "")


def test_fallback_does_not_trigger_on_auth_error() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    expected = ExtractionResult.model_validate_json(VALID_JSON)
    primary = _StubExtractor(
        "gemini",
        "gemini-2.5-flash",
        LLMExtractionError("Bad key", error_code="llm_auth_error", status_code=502, retryable=False),
    )
    secondary = _StubExtractor("groq", "llama-3.3-70b-versatile", expected)

    orchestrator = FallbackFeedbackExtractor(primary=primary, secondary=secondary)
    with pytest.raises(LLMExtractionError) as exc:
        orchestrator.extract(messages)

    assert exc.value.error_code == "llm_auth_error"
    assert primary.calls == 1
    assert secondary.calls == 0


def test_fallback_fails_honestly_when_both_providers_fail() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    primary = _StubExtractor(
        "gemini",
        "gemini-2.5-flash",
        LLMExtractionError("Timeout", error_code="llm_timeout", status_code=504, retryable=True),
    )
    secondary = _StubExtractor(
        "groq",
        "llama-3.3-70b-versatile",
        LLMExtractionError("Groq 503", error_code="llm_upstream_error", status_code=502, retryable=True),
    )

    orchestrator = FallbackFeedbackExtractor(primary=primary, secondary=secondary)
    with pytest.raises(LLMExtractionError) as exc:
        orchestrator.extract(messages)

    assert exc.value.error_code == "llm_all_providers_failed"
    assert exc.value.attempted_providers == ["gemini", "groq"]


def test_circuit_breaker_opens_after_threshold() -> None:
    breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=60.0)
    assert breaker.allow_request() is True
    breaker.record_failure()
    assert breaker.allow_request() is True
    breaker.record_failure()
    assert breaker.is_open is True
    assert breaker.allow_request() is False
    breaker.record_success()
    assert breaker.is_open is False


def test_sanitize_error_text_scrubs_all_key_formats() -> None:
    raw = "key=AIzaSyA1234567890123456789012345 groq=gsk_1234567890abcdef1234 auth=Bearer supersecrettoken12345"
    scrubbed = _sanitize_error_text(raw)
    assert "AIza" not in scrubbed
    assert "gsk_" not in scrubbed
    assert "supersecrettoken12345" not in scrubbed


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


def test_build_extractor_defaults_to_groq_primary_with_gemini_disabled() -> None:
    from app.config import Settings
    from app.llm_extractor import build_extractor

    cfg = Settings(
        _env_file=None,
        GROQ_API_KEY="gsk_test_key_1234567890",
        GEMINI_API_KEY="AIza_test_key_12345678901234567890",
        GEMINI_FALLBACK_ENABLED=False,
    )
    ext = build_extractor(cfg, "auto")
    assert isinstance(ext, FallbackFeedbackExtractor)
    assert ext.mode == "groq"
    assert ext.model_name == "openai/gpt-oss-120b"
    assert ext._secondary is None


def test_build_extractor_enables_gemini_secondary_when_opted_in() -> None:
    from app.config import Settings
    from app.llm_extractor import build_extractor

    cfg = Settings(
        _env_file=None,
        GROQ_API_KEY="gsk_test_key_1234567890",
        GEMINI_API_KEY="AIza_test_key_12345678901234567890",
        GEMINI_FALLBACK_ENABLED=True,
    )
    ext = build_extractor(cfg, "auto")
    assert isinstance(ext, FallbackFeedbackExtractor)
    assert ext.mode == "groq"
    assert ext._secondary is not None
    assert ext._secondary.mode == "gemini"


def test_groq_primary_does_not_call_gemini_on_success() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    expected = ExtractionResult.model_validate_json(VALID_JSON)
    primary = _StubExtractor("groq", "openai/gpt-oss-120b", expected)
    secondary = _StubExtractor("gemini", "gemini-2.5-flash", expected)

    orch = FallbackFeedbackExtractor(primary=primary, secondary=secondary)
    result = orch.extract(messages)
    assert len(result.events) == 1
    assert primary.calls == 1
    assert secondary.calls == 0
    assert orch.last_metadata is not None
    assert orch.last_metadata.provider_used == "groq"
    assert orch.last_metadata.fallback_occurred is False


def test_groq_primary_falls_back_to_gemini_only_on_transient_failure() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    expected = ExtractionResult.model_validate_json(VALID_JSON)
    primary = _StubExtractor(
        "groq",
        "openai/gpt-oss-120b",
        LLMExtractionError("Groq 503", error_code="llm_upstream_error", status_code=502, retryable=True),
    )
    secondary = _StubExtractor("gemini", "gemini-2.5-flash", expected)

    orch = FallbackFeedbackExtractor(primary=primary, secondary=secondary)
    result = orch.extract(messages)
    assert len(result.events) == 1
    assert primary.calls == 1
    assert secondary.calls == 1
    assert orch.last_metadata is not None
    assert orch.last_metadata.provider_used == "gemini"
    assert orch.last_metadata.fallback_occurred is True
    assert orch.last_metadata.attempted_providers == ["groq", "gemini"]
