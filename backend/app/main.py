"""FastAPI entrypoint for Nudgee Feedback Intelligence."""

from __future__ import annotations

import logging
from typing import Callable

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.llm_extractor import (
    DEMO_MODEL_NAME,
    PROMPT_VERSION,
    FeedbackExtractor,
    LLMExtractionError,
    build_extractor,
)
from app.response_generator import build_analyze_response
from app.schemas import AnalyzeRequest, AnalyzeResponse, ErrorDetail, HealthResponse, ProviderMetadata
from app.state_resolver import InvalidSourceReferenceError, resolve_feedback_state
from app.transcript_parser import TranscriptParseError, parse_transcript

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


def create_app(
    extractor_factory: Callable[[Settings, str], FeedbackExtractor] | None = None,
) -> FastAPI:
    """Application factory enabling clean dependency injection during tests."""
    app = FastAPI(
        title="Nudgee Feedback Intelligence API",
        version="2.0.0",
        description="WhatsApp reel feedback interpreter with deterministic intent resolution and Gemini/Groq fallback.",
    )

    settings = get_settings()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    factory = extractor_factory or build_extractor

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        detail = ErrorDetail(
            error_code="validation_error",
            message="Invalid request payload.",
            details=str(exc.errors()),
        )
        return JSONResponse(status_code=422, content=detail.model_dump())

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict):
            content = exc.detail
        else:
            content = ErrorDetail(
                error_code="http_error",
                message=str(exc.detail),
            ).model_dump()
        return JSONResponse(status_code=exc.status_code, content=content)

    @app.get("/health", response_model=HealthResponse)
    def health(cfg: Settings = Depends(get_settings)) -> HealthResponse:
        """Report service readiness, configured providers, and active execution mode."""
        is_groq = cfg.has_groq_key
        is_gemini = cfg.has_gemini_key
        if is_groq:
            mode = "groq"
            model = cfg.groq_model
            fallback_model = cfg.gemini_model if cfg.fallback_enabled else None
        elif is_gemini:
            mode = "gemini"
            model = cfg.gemini_model
            fallback_model = None
        else:
            mode = "demo"
            model = DEMO_MODEL_NAME
            fallback_model = None

        return HealthResponse(
            status="ok",
            mode=mode,  # type: ignore[arg-type]
            demo_mode=(mode == "demo"),
            gemini_configured=is_gemini,
            groq_configured=is_groq,
            fallback_enabled=cfg.fallback_enabled,
            model=model,
            fallback_model=fallback_model,
            prompt_version=PROMPT_VERSION,
        )

    @app.post("/analyze", response_model=AnalyzeResponse)
    def analyze_feedback(
        payload: AnalyzeRequest,
        cfg: Settings = Depends(get_settings),
    ) -> AnalyzeResponse:
        """Parse transcript, extract atomic feedback events, resolve state deterministically, and respond."""
        try:
            messages = parse_transcript(payload.transcript)
        except TranscriptParseError as exc:
            raise HTTPException(
                status_code=400,
                detail=ErrorDetail(
                    error_code="invalid_transcript",
                    message=str(exc),
                ).model_dump(),
            ) from exc

        try:
            extractor = factory(cfg, payload.mode)
            extraction = extractor.extract(messages)
            resolved = resolve_feedback_state(messages, extraction)
        except LLMExtractionError as exc:
            logger.error(
                "Extraction failed [%s] providers=%s: %s",
                exc.error_code,
                exc.attempted_providers,
                exc,
            )
            raise HTTPException(
                status_code=exc.status_code,
                detail=ErrorDetail(
                    error_code=exc.error_code,
                    message=str(exc),
                    details=exc.details,
                    attempted_providers=exc.attempted_providers,
                ).model_dump(),
            ) from exc
        except InvalidSourceReferenceError as exc:
            logger.error("Source reference validation failed: %s", exc)
            raise HTTPException(
                status_code=502,
                detail=ErrorDetail(
                    error_code="invalid_source_reference",
                    message="Model output referenced invalid source message IDs.",
                    details=str(exc),
                ).model_dump(),
            ) from exc

        raw_meta = getattr(extractor, "last_metadata", None)
        provider_metadata = raw_meta if isinstance(raw_meta, ProviderMetadata) else None

        return build_analyze_response(
            resolved=resolved,
            parsed_messages=messages,
            mode=extractor.mode,  # type: ignore[arg-type]
            model_name=extractor.model_name,
            prompt_version=PROMPT_VERSION,
            provider_metadata=provider_metadata,
        )

    return app


app = create_app()
