"""Pydantic v2 schemas for transcript parsing, LLM extraction, state resolution, and API responses."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

SpeakerRole = Literal["client", "agency", "editor", "unknown"]

EventType = Literal[
    "request",
    "revision",
    "withdrawal",
    "completion",
    "approval",
    "approval_withdrawal",
    "contradiction",
    "ambiguous",
    "non_feedback",
]

TargetStatus = Literal[
    "active",
    "withdrawn",
    "completed",
    "contradiction",
    "ambiguous",
]

ResolutionKind = Literal[
    "active_request",
    "normal_revision",
    "explicit_reversal",
    "genuine_contradiction",
    "unresolved_conflict",
    "ambiguous_instruction",
]

ApprovalState = Literal[
    "approved",
    "changes_requested",
    "pending_approval",
    "conditional_approval",
    "approval_withdrawn",
    "conflicting_instructions",
    "unresolved_ambiguous",
]

FlagCategory = Literal[
    "resolved_reversal",
    "revision",
    "contradiction",
    "ambiguity",
    "approval_conflict",
    "approval_withdrawn",
    "speaker_authority_unclear",
    "version_boundary",
    "missing_version",
    "low_confidence",
    "unclear_reference",
]

FlagSeverity = Literal["info", "warning", "action_required"]

ExecutionMode = Literal["gemini", "groq", "demo"]

RequestedMode = Literal["auto", "gemini", "groq", "demo"]


class ParsedMessage(BaseModel):
    """Single parsed WhatsApp message in chronological order."""

    message_id: str
    index: int = Field(ge=0)
    timestamp: str
    speaker: str
    speaker_role: SpeakerRole = "unknown"
    has_approval_authority: bool = False
    content_version: str | None = None
    text: str
    raw_line: str


class ExtractedEvent(BaseModel):
    """Atomic feedback event extracted by an LLM (or demo extractor) and grounded to a source message."""

    source_message_id: str = Field(..., min_length=1)
    target: str = Field(..., min_length=1)
    target_label: str = Field(..., min_length=1)
    event_type: EventType
    instruction: str | None = None
    summary: str = Field(..., min_length=1)
    requires_clarification: bool = False
    clarification_question: str | None = None
    quote: str | None = None
    content_version: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    unclear_reference: bool = False

    @field_validator("target")
    @classmethod
    def normalize_target_slug(cls, value: str) -> str:
        cleaned = value.strip().lower().replace("-", "_").replace(" ", "_")
        while "__" in cleaned:
            cleaned = cleaned.replace("__", "_")
        return cleaned.strip("_") or "general"

    @field_validator("content_version", mode="before")
    @classmethod
    def normalize_version(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip().lower().replace(" ", "_")
        return cleaned or None

    @field_validator("instruction", "clarification_question", "quote", mode="before")
    @classmethod
    def strip_optional_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = str(value).strip()
        return stripped or None


class ExtractionResult(BaseModel):
    """Structured output returned by the LLM extraction step."""

    events: list[ExtractedEvent] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class TokenUsage(BaseModel):
    """Token counts returned by the LLM provider when available."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class ProviderMetadata(BaseModel):
    """Observability metadata captured for every extraction request."""

    provider_used: ExecutionMode
    model_used: str
    fallback_occurred: bool = False
    fallback_reason: str | None = None
    attempted_providers: list[str] = Field(default_factory=list)
    latency_ms: int = Field(default=0, ge=0)
    retry_count: int = Field(default=0, ge=0)
    validation_outcome: Literal["passed", "repaired", "failed"] = "passed"
    token_usage: TokenUsage | None = None
    estimated_cost_usd: float | None = None


class TargetHistoryEntry(BaseModel):
    """Chronological event record preserved in target state history."""

    source_message_id: str
    timestamp: str
    speaker: str
    speaker_role: SpeakerRole = "unknown"
    has_approval_authority: bool = False
    content_version: str | None = None
    event_type: EventType
    instruction: str | None = None
    summary: str
    quote: str | None = None
    confidence: float | None = None
    superseded_by_message_id: str | None = None


class TargetState(BaseModel):
    """Deterministic resolved state for a single editing target."""

    target: str
    target_label: str
    first_seen_index: int
    status: TargetStatus
    resolution_kind: ResolutionKind | None = None
    content_version: str | None = None
    active_instruction: str | None = None
    withdrawn_summary: str | None = None
    clarification_question: str | None = None
    conflict_details: str | None = None
    had_revision: bool = False
    had_withdrawal: bool = False
    superseded_message_ids: list[str] = Field(default_factory=list)
    confidence: float | None = None
    needs_human_review: bool = False
    history: list[TargetHistoryEntry] = Field(default_factory=list)


class FlagItem(BaseModel):
    """Structured diagnostic flag for reversals, revisions, contradictions, ambiguity, authority, or versions."""

    target: str
    target_label: str
    category: FlagCategory
    severity: FlagSeverity
    resolution_kind: ResolutionKind | None = None
    title: str
    description: str
    source_message_ids: list[str] = Field(default_factory=list)
    content_version: str | None = None
    requires_clarification: bool = False


class ApprovalStatusDetail(BaseModel):
    """Deterministic approval tracking independent of raw editing tasks."""

    status: ApprovalState
    label: str
    is_final_approved: bool
    approval_present: bool
    approved_version: str | None = None
    latest_version: str | None = None
    version_boundary_blocked: bool = False
    authority_uncertain: bool = False
    approval_message_ids: list[str] = Field(default_factory=list)
    pending_change_targets: list[str] = Field(default_factory=list)
    summary: str


class ResolvedState(BaseModel):
    """Complete deterministic state produced by state_resolver."""

    targets: list[TargetState] = Field(default_factory=list)
    active_tasks: list[TargetState] = Field(default_factory=list)
    withdrawn_targets: list[TargetState] = Field(default_factory=list)
    contradictions: list[TargetState] = Field(default_factory=list)
    ambiguities: list[TargetState] = Field(default_factory=list)
    approval: ApprovalStatusDetail
    flags: list[FlagItem] = Field(default_factory=list)
    detected_versions: list[str] = Field(default_factory=list)
    needs_human_review: bool = False
    human_review_reasons: list[str] = Field(default_factory=list)
    message_count: int = Field(ge=0)


class EditorChangeItem(BaseModel):
    """Numbered line item in the consolidated editor change list with full provenance."""

    number: int = Field(ge=1)
    target: str
    target_label: str
    instruction: str
    status: Literal["active", "withdrawn", "completed", "superseded", "needs_clarification"]
    action_required: bool
    source_message_ids: list[str] = Field(default_factory=list)
    primary_source_message_id: str | None = None
    original_text: str | None = None
    speaker: str | None = None
    speaker_role: SpeakerRole = "unknown"
    timestamp: str | None = None
    content_version: str | None = None
    supersedes_message_ids: list[str] = Field(default_factory=list)
    supersedes_change_number: int | None = None
    confidence: float | None = None
    needs_human_review: bool = False


class AnalyzeRequest(BaseModel):
    """POST /analyze payload."""

    transcript: str = Field(..., min_length=1, description="WhatsApp conversation transcript")
    mode: RequestedMode = Field(
        default="auto",
        description=(
            "Execution mode: auto uses primary provider (Gemini) with transient fallback to Groq; "
            "gemini/groq force a specific live provider; demo uses the labelled rule-based extractor."
        ),
    )


class SummaryCounts(BaseModel):
    """Counts derived directly from resolved state and generated output."""

    total_messages: int
    active_changes: int
    withdrawn_requests: int
    revisions: int
    contradictions: int
    ambiguities: int
    human_review_flags: int = 0
    total_flags: int


class AnalyzeResponse(BaseModel):
    """POST /analyze structured response."""

    analysis_status: Literal["resolved", "needs_human_review"]
    mode: ExecutionMode
    is_demo: bool
    model_name: str
    prompt_version: str
    editor_changes: list[EditorChangeItem]
    client_reply: str
    flags: list[FlagItem]
    approval_status: ApprovalStatusDetail
    message_count: int
    needs_human_review: bool
    human_review_reasons: list[str] = Field(default_factory=list)
    detected_versions: list[str] = Field(default_factory=list)
    summary: SummaryCounts
    parsed_messages: list[ParsedMessage]
    resolved_targets: list[TargetState]
    provider_metadata: ProviderMetadata | None = None


class HealthResponse(BaseModel):
    """GET /health structured response."""

    status: Literal["ok"]
    mode: ExecutionMode
    demo_mode: bool
    gemini_configured: bool
    groq_configured: bool = False
    fallback_enabled: bool = False
    model: str
    fallback_model: str | None = None
    prompt_version: str


class ErrorDetail(BaseModel):
    """Consistent structured error payload."""

    error_code: str
    message: str
    details: str | None = None
    attempted_providers: list[str] = Field(default_factory=list)
