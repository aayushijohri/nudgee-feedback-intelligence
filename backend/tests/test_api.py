"""End-to-end FastAPI tests covering /health, /analyze, error handling, and provider metadata."""

from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.llm_extractor import LLMExtractionError
from app.main import create_app

SAMPLE_TRANSCRIPT = """[Mon 10:02] Client: logo thoda bada karo
[Mon 10:03] Client: and the music is too loud
[Mon 14:30] Client: actually music is fine, keep it as is
[Mon 14:31] Client: caption mein offer date galat hai, it's 15th not 12th
[Tue 09:10] Client: approved. just change the end card colour to brand green"""


def _isolated_settings(**overrides) -> Settings:
    """Create Settings that never read local .env files or ambient provider keys during tests."""
    defaults = {"GEMINI_API_KEY": None, "GROQ_API_KEY": None}
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


def test_health_endpoint_reports_demo_mode_without_keys() -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _isolated_settings()
    client = TestClient(app)

    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["mode"] == "demo"
    assert body["demo_mode"] is True
    assert body["gemini_configured"] is False
    assert body["groq_configured"] is False
    assert body["fallback_enabled"] is False


def test_health_endpoint_reports_groq_primary_with_optional_gemini_fallback() -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _isolated_settings(
        GROQ_API_KEY="test-groq",
        GEMINI_API_KEY="test-gemini",
        GEMINI_FALLBACK_ENABLED=False,
    )
    client = TestClient(app)

    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["mode"] == "groq"
    assert body["demo_mode"] is False
    assert body["groq_configured"] is True
    assert body["gemini_configured"] is True
    assert body["fallback_enabled"] is False
    assert body["model"] == "openai/gpt-oss-120b"
    assert body["fallback_model"] is None

    # Now explicitly enable Gemini secondary fallback
    app.dependency_overrides[get_settings] = lambda: _isolated_settings(
        GROQ_API_KEY="test-groq",
        GEMINI_API_KEY="test-gemini",
        GEMINI_FALLBACK_ENABLED=True,
    )
    res2 = client.get("/health")
    assert res2.status_code == 200
    body2 = res2.json()
    assert body2["mode"] == "groq"
    assert body2["fallback_enabled"] is True
    assert body2["fallback_model"] == "gemini-2.5-flash"


def test_analyze_sample_in_demo_mode() -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _isolated_settings()
    client = TestClient(app)

    res = client.post("/analyze", json={"transcript": SAMPLE_TRANSCRIPT})
    assert res.status_code == 200
    data = res.json()

    assert data["mode"] == "demo"
    assert data["is_demo"] is True
    assert data["message_count"] == 5
    assert data["needs_human_review"] is False
    assert data["analysis_status"] == "resolved"
    assert data["provider_metadata"]["provider_used"] == "demo"

    instructions = [item["instruction"] for item in data["editor_changes"]]
    assert instructions == [
        "Increase the logo size.",
        "Keep music unchanged; the earlier volume-reduction request was withdrawn.",
        "Correct caption offer date from 12th to 15th.",
        "Change end-card colour to brand green.",
    ]
    assert data["editor_changes"][0]["primary_source_message_id"] == "msg_1"
    assert data["editor_changes"][0]["speaker_role"] == "client"
    assert data["editor_changes"][0]["original_text"] == "logo thoda bada karo"

    assert data["approval_status"]["is_final_approved"] is False
    assert data["approval_status"]["status"] == "conditional_approval"
    assert data["summary"]["active_changes"] == 3
    assert data["summary"]["withdrawn_requests"] == 1

    categories = {f["category"] for f in data["flags"]}
    assert "resolved_reversal" in categories
    assert "approval_conflict" in categories


def test_analyze_rejects_malformed_transcript() -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _isolated_settings()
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
                attempted_providers=["gemini"],
            )

    def _failing_factory(_cfg: Settings, _mode: str):
        return _FailingExtractor()

    app = create_app(extractor_factory=_failing_factory)
    app.dependency_overrides[get_settings] = lambda: _isolated_settings()
    client = TestClient(app)

    res = client.post("/analyze", json={"transcript": "[Mon 10:02] Client: logo thoda bada karo"})
    assert res.status_code == 502
    body = res.json()
    assert body["error_code"] == "llm_invalid_output"
    assert body["attempted_providers"] == ["gemini"]


def test_analyze_exact_nudgee_jd_transcript_end_to_end() -> None:
    """Exact JD transcript: 3 active edits, 1 withdrawn music note, conditional approval, polite reply."""
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: _isolated_settings()
    client = TestClient(app)

    jd_transcript = (
        "[Mon 10:02] Client: logo thoda bada karo\n"
        "[Mon 10:03] Client: and the music is too loud\n"
        "[Mon 14:30] Client: actually music is fine, keep it as is\n"
        "[Mon 14:31] Client: caption mein offer date galat hai, it's 15th not 12th\n"
        "[Tue 09:10] Client: approved. just change the end card colour to brand green"
    )
    res = client.post("/analyze", json={"transcript": jd_transcript, "mode": "demo"})
    assert res.status_code == 200
    data = res.json()

    active_edits = [c for c in data["editor_changes"] if c["action_required"]]
    withdrawn_edits = [c for c in data["editor_changes"] if not c["action_required"]]
    assert [c["target"] for c in active_edits] == ["logo", "caption", "end_card"]
    assert [c["target"] for c in withdrawn_edits] == ["music"]
    assert withdrawn_edits[0]["status"] == "withdrawn"

    # Conditional approval — never unconditionally final approved
    assert data["approval_status"]["status"] == "conditional_approval"
    assert data["approval_status"]["is_final_approved"] is False

    # Reply must not claim edits are already completed
    reply_lower = data["client_reply"].lower()
    assert "final approval" in reply_lower
    assert "pending" in reply_lower
    assert "already completed" not in reply_lower

    # Audit distinguishes music withdrawal from genuine contradiction
    flag_cats = {f["category"] for f in data["flags"]}
    assert "resolved_reversal" in flag_cats
    assert "approval_conflict" in flag_cats
    assert "contradiction" not in flag_cats
