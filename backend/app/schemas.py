"""Pydantic v2 schemas for transcript parsing, LLM extraction, state resolution, and API responses."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

EventType = Literal[
    "request",
    "revision",
    "withdrawal",
    "approval",
    "contradiction",
    "ambiguous",
]

TargetStatus = Literal[
    "active",
    "withdrawn",
    "contradiction",
    "ambiguous",
]

ApprovalState = Literal[
    "approved",
    "conditional_pending_changes",
    "blocked_needs_clarification",
    "not_approved",
]

FlagCategory = Literal[
    "resolved_reversal",
    "revision",
    "contradiction",
    "ambiguity",
    "approval_conflict",
]

FlagSeverity = Literal["info", "warning", "action_required"]

ExecutionMode = Literal["gemini", "demo"]


class ParsedMessage(BaseModel):
    """Single parsed WhatsApp message in chronological order."""

    message_id: str
    index: int = Field(ge=0)
    timestamp: str
    speaker: str
    text: str
    raw_line: str


class ExtractedEvent(BaseModel):
    """Atomic feedback event extracted by the LLM (or demo extractor) and grounded to a source message."""

    source_message_id: str = Field(..., min_length=1)
    target: str = Field(..., min_length=1)
    target_label: str = Field(..., min_length=1)
    event_type: EventType
    instruction: str | None = None
    summary: str = Field(..., min_length=1)
    requires_clarification: bool = False
    clarification_question: str | None = None
    quote: str | None = None

    @field_validator("target")
    @classmethod
    def normalize_target_slug(cls, value: str) -> str:
        cleaned = value.strip().lower().replace("-", "_").replace(" ", "_")
        while "__" in cleaned:
            cleaned = cleaned.replace("__", "_")
        return cleaned.strip("_") or "general"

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


class TargetHistoryEntry(BaseModel):
    """Chronological event record preserved in target state history."""

    source_message_id: str
    timestamp: str
    speaker: str
    event_type: EventType
    instruction: str | None = None
    summary: str
    quote: str | None = None


class TargetState(BaseModel):
    """Deterministic resolved state for a single editing target."""

    target: str
    target_label: str
    first_seen_index: int
    status: TargetStatus
    active_instruction: str | None = None
    withdrawn_summary: str | None = None
    clarification_question: str | None = None
    conflict_details: str | None = None
    had_revision: bool = False
    had_withdrawal: bool = False
    history: list[TargetHistoryEntry] = Field(default_factory=list)


class FlagItem(BaseModel):
    """Structured diagnostic flag for reversals, revisions, contradictions, ambiguity, or approval conflicts."""

    target: str
    target_label: str
    category: FlagCategory
    severity: FlagSeverity
    title: str
    description: str
    source_message_ids: list[str] = Field(default_factory=list)
    requires_clarification: bool = False


class ApprovalStatusDetail(BaseModel):
    """Deterministic approval tracking independent of raw editing tasks."""

    status: ApprovalState
    label: str
    is_final_approved: bool
    approval_present: bool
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
    needs_human_review: bool = False
    message_count: int = Field(ge=0)


class EditorChangeItem(BaseModel):
    """Numbered line item in the consolidated editor change list."""

    number: int = Field(ge=1)
    target: str
    target_label: str
    instruction: str
    status: Literal["active", "withdrawn"]
    action_required: bool
    source_message_ids: list[str] = Field(default_factory=list)


class AnalyzeRequest(BaseModel):
    """POST /analyze payload."""

    transcript: str = Field(..., min_length=1, description="WhatsApp conversation transcript")
    mode: Literal["auto", "gemini", "demo"] = Field(
        default="auto",
        description="Execution mode: auto uses Gemini when GEMINI_API_KEY is set, otherwise demo.",
    )


class SummaryCounts(BaseModel):
    """Counts derived directly from resolved state and generated output."""

    total_messages: int
    active_changes: int
    withdrawn_requests: int
    revisions: int
    contradictions: int
    ambiguities: int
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
    summary: SummaryCounts
    parsed_messages: list[ParsedMessage]
    resolved_targets: list[TargetState]


class HealthResponse(BaseModel):
    """GET /health structured response."""

    status: Literal["ok"]
    mode: ExecutionMode
    demo_mode: bool
    gemini_configured: bool
    model: str
    prompt_version: str


class ErrorDetail(BaseModel):
    """Consistent structured error payload."""

    error_code: str
    message: str
    details: str | None = None
