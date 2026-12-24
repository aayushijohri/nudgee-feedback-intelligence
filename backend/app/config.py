"""Application configuration loaded from environment variables without leaking secrets."""

from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]
PROMPT_PATH = BACKEND_DIR / "prompts" / "feedback_extraction_v2.md"


def _read_dotenv_var(path: Path, key: str) -> str | None:
    """Read a single key from a .env file without modifying os.environ or logging values."""
    if not path.exists():
        return None
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, _, v = stripped.partition("=")
            if k.strip() == key:
                cleaned = v.strip().strip('"').strip("'")
                return cleaned or None
    except OSError:
        return None
    return None


def get_gemini_key_diagnostic() -> dict[str, object]:
    """Return a secret-free diagnostic showing which GEMINI_API_KEY source is selected."""
    os_val = (os.getenv("GEMINI_API_KEY") or "").strip() or None
    root_val = _read_dotenv_var(PROJECT_ROOT / ".env", "GEMINI_API_KEY")
    backend_val = _read_dotenv_var(BACKEND_DIR / ".env", "GEMINI_API_KEY")
    google_key_set = bool((os.getenv("GOOGLE_API_KEY") or "").strip())

    # Standard pydantic-settings precedence: os.environ > backend/.env > root/.env
    if os_val:
        source = "os_env"
    elif backend_val:
        source = "backend_dotenv"
    elif root_val:
        source = "root_dotenv"
    else:
        source = "unset"

    dotenv_val = backend_val or root_val
    os_env_shadows_dotenv = bool(os_val and dotenv_val and os_val != dotenv_val)

    return {
        "source": source,
        "google_api_key_in_os_env": google_key_set,
        "os_env_gemini_key_set": bool(os_val),
        "backend_dotenv_gemini_key_set": bool(backend_val),
        "root_dotenv_gemini_key_set": bool(root_val),
        "os_env_shadows_dotenv": os_env_shadows_dotenv,
    }


class Settings(BaseSettings):
    """Runtime settings for Nudgee Feedback Intelligence."""

    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Primary provider: Groq (OpenAI-compatible REST API via httpx)
    groq_api_key: str | None = Field(default=None, alias="GROQ_API_KEY")
    groq_model: str = Field(default="openai/gpt-oss-120b", alias="GROQ_MODEL")
    groq_base_url: str = Field(
        default="https://api.groq.com/openai/v1",
        alias="GROQ_BASE_URL",
    )

    # Optional secondary fallback provider: Google Gemini (disabled by default)
    gemini_api_key: str | None = Field(default=None, alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash", alias="GEMINI_MODEL")
    gemini_fallback_enabled: bool = Field(
        default=False,
        alias="GEMINI_FALLBACK_ENABLED",
    )

    # Resilience & retry controls
    llm_timeout_seconds: float = Field(default=20.0, gt=0.0, le=120.0, alias="LLM_TIMEOUT_SECONDS")
    llm_max_retries: int = Field(default=2, ge=0, le=5, alias="LLM_MAX_RETRIES")
    llm_backoff_base_seconds: float = Field(
        default=0.25, ge=0.0, le=10.0, alias="LLM_BACKOFF_BASE_SECONDS"
    )
    llm_circuit_breaker_threshold: int = Field(
        default=3, ge=1, le=20, alias="LLM_CIRCUIT_BREAKER_THRESHOLD"
    )
    llm_circuit_breaker_cooldown_seconds: float = Field(
        default=30.0, ge=0.0, le=300.0, alias="LLM_CIRCUIT_BREAKER_COOLDOWN_SECONDS"
    )

    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
        ],
        alias="CORS_ORIGINS",
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        if isinstance(value, list):
            return [str(origin).strip() for origin in value if str(origin).strip()]
        return []

    @property
    def has_gemini_key(self) -> bool:
        """Return True when a non-empty Gemini API key is configured."""
        return bool(self.gemini_api_key and self.gemini_api_key.strip())

    @property
    def gemini_key_source(self) -> str:
        """Return the secret-free name of the source providing GEMINI_API_KEY."""
        return str(get_gemini_key_diagnostic()["source"])

    @property
    def has_groq_key(self) -> bool:
        """Return True when a non-empty Groq API key is configured."""
        return bool(self.groq_api_key and self.groq_api_key.strip())

    @property
    def fallback_enabled(self) -> bool:
        """Return True when Groq primary and optional Gemini secondary fallback are both enabled and configured."""
        return self.has_groq_key and self.has_gemini_key and self.gemini_fallback_enabled


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
