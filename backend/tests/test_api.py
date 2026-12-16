"""End-to-end FastAPI tests covering /health, /analyze in demo mode, and error handling."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.llm_extractor import LLMExtractionError
from app.main import create_app

SAMPLE_TRANSCRIPT = """[Mon 10:02] Client: logo thoda bada karo
[Mon 10:03] Client: and the music is too loud
[Mon 14:30] Client: actually music is fine, keep it as is
[Mon 14:31] Client: caption mein offer date galat hai, it's 15th not 12th
[Tue 09:10] Client: approved. just change the end card colour to brand green"""


def test_health_endpoint_reports_demo_mode_without_key(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    client = TestClient(app)

    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["mode"] == "demo"
    assert body["demo_mode"] is True
    assert body["gemini_configured"] is False


def test_analyze_sample_in_demo_mode(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    client = TestClient(app)

    res = client.post("/analyze", json={"transcript": SAMPLE_TRANSCRIPT})
    assert res.status_code == 200
    data = res.json()

    assert data["mode"] == "demo"
    assert data["is_demo"] is True
    assert data["message_count"] == 5
    assert data["needs_human_review"] is False
    assert data["analysis_status"] == "resolved"

    instructions = [item["instruction"] for item in data["editor_changes"]]
    assert instructions == [
        "Increase the logo size.",
        "Keep music unchanged; the earlier volume-reduction request was withdrawn.",
        "Correct caption offer date from 12th to 15th.",
        "Change end-card colour to brand green.",
    ]

    assert data["approval_status"]["is_final_approved"] is False
    assert data["approval_status"]["status"] == "conditional_pending_changes"
    assert data["summary"]["active_changes"] == 3
    assert data["summary"]["withdrawn_requests"] == 1

    categories = {f["category"] for f in data["flags"]}
    assert "resolved_reversal" in categories
    assert "approval_conflict" in categories


def test_analyze_rejects_malformed_transcript() -> None:
    app = create_app()
    client = TestClient(app)

    res = client.post("/analyze", json={"transcript": "no timestamps here at all"})
    assert res.status_code == 400
    body = res.json()
    assert body["error_code"] == "invalid_transcript"


def test_analyze_propagates_llm_failure_without_silent_fallback() -> None:
    class _FailingExtractor:
        mode = "gemini"
        model_name = "gemini-2.5-flash"

        def extract(self, _messages):
            raise LLMExtractionError(
                "Simulated upstream invalid output",
                error_code="llm_invalid_output",
                status_code=502,
            )

    def _failing_factory(_cfg: Settings, _mode: str):
        return _FailingExtractor()

    app = create_app(extractor_factory=_failing_factory)
    client = TestClient(app)

    res = client.post("/analyze", json={"transcript": "[Mon 10:02] Client: logo thoda bada karo"})
    assert res.status_code == 502
    body = res.json()
    assert body["error_code"] == "llm_invalid_output"
