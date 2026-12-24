export type ExecutionMode = "gemini" | "groq" | "demo";
export type RequestedMode = "auto" | "gemini" | "groq" | "demo";

export type SpeakerRole = "client" | "agency" | "editor" | "unknown";

export type ApprovalState =
  | "approved"
  | "changes_requested"
  | "pending_approval"
  | "conditional_approval"
  | "approval_withdrawn"
  | "conflicting_instructions"
  | "unresolved_ambiguous";

export type FlagCategory =
  | "resolved_reversal"
  | "revision"
  | "contradiction"
  | "ambiguity"
  | "approval_conflict"
  | "approval_withdrawn"
  | "speaker_authority_unclear"
  | "version_boundary"
  | "missing_version"
  | "low_confidence"
  | "unclear_reference";

export type FlagSeverity = "info" | "warning" | "action_required";

export interface ParsedMessage {
  message_id: string;
  index: number;
  timestamp: string;
  speaker: string;
  speaker_role: SpeakerRole;
  has_approval_authority: boolean;
  content_version: string | null;
  text: string;
  raw_line: string;
}

export interface EditorChangeItem {
  number: number;
  target: string;
  target_label: string;
  instruction: string;
  status: "active" | "withdrawn" | "completed" | "superseded" | "needs_clarification";
  action_required: boolean;
  source_message_ids: string[];
  primary_source_message_id: string | null;
  original_text: string | null;
  speaker: string | null;
  speaker_role: SpeakerRole;
  timestamp: string | null;
  content_version: string | null;
  supersedes_message_ids: string[];
  supersedes_change_number: number | null;
  confidence: number | null;
  needs_human_review: boolean;
}

export interface FlagItem {
  target: string;
  target_label: string;
  category: FlagCategory;
  severity: FlagSeverity;
  resolution_kind: string | null;
  title: string;
  description: string;
  source_message_ids: string[];
  content_version: string | null;
  requires_clarification: boolean;
}

export interface ApprovalStatusDetail {
  status: ApprovalState;
  label: string;
  is_final_approved: boolean;
  approval_present: boolean;
  approved_version: string | null;
  latest_version: string | null;
  version_boundary_blocked: boolean;
  authority_uncertain: boolean;
  approval_message_ids: string[];
  pending_change_targets: string[];
  summary: string;
}

export interface SummaryCounts {
  total_messages: number;
  active_changes: number;
  withdrawn_requests: number;
  revisions: number;
  contradictions: number;
  ambiguities: number;
  human_review_flags: number;
  total_flags: number;
}

export interface TokenUsage {
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
}

export interface ProviderMetadata {
  provider_used: ExecutionMode;
  model_used: string;
  fallback_occurred: boolean;
  fallback_reason: string | null;
  attempted_providers: string[];
  latency_ms: number;
  retry_count: number;
  validation_outcome: "passed" | "repaired" | "failed";
  token_usage: TokenUsage | null;
  estimated_cost_usd: number | null;
}

export interface TargetHistoryEntry {
  source_message_id: string;
  timestamp: string;
  speaker: string;
  speaker_role: SpeakerRole;
  has_approval_authority: boolean;
  content_version: string | null;
  event_type: string;
  instruction: string | null;
  summary: string;
  quote: string | null;
  confidence: number | null;
  superseded_by_message_id: string | null;
}

export interface TargetState {
  target: string;
  target_label: string;
  first_seen_index: number;
  status: "active" | "withdrawn" | "completed" | "contradiction" | "ambiguous";
  resolution_kind: string | null;
  content_version: string | null;
  active_instruction: string | null;
  withdrawn_summary: string | null;
  clarification_question: string | null;
  conflict_details: string | null;
  had_revision: boolean;
  had_withdrawal: boolean;
  superseded_message_ids: string[];
  confidence: number | null;
  needs_human_review: boolean;
  history: TargetHistoryEntry[];
}

export interface AnalyzeResponse {
  analysis_status: "resolved" | "needs_human_review";
  mode: ExecutionMode;
  is_demo: boolean;
  model_name: string;
  prompt_version: string;
  editor_changes: EditorChangeItem[];
  client_reply: string;
  flags: FlagItem[];
  approval_status: ApprovalStatusDetail;
  message_count: number;
  needs_human_review: boolean;
  human_review_reasons: string[];
  detected_versions: string[];
  summary: SummaryCounts;
  parsed_messages: ParsedMessage[];
  resolved_targets: TargetState[];
  provider_metadata: ProviderMetadata | null;
}

export interface HealthResponse {
  status: "ok";
  mode: ExecutionMode;
  demo_mode: boolean;
  gemini_configured: boolean;
  groq_configured: boolean;
  fallback_enabled: boolean;
  model: string;
  fallback_model: string | null;
  prompt_version: string;
}

export interface ApiErrorPayload {
  error_code: string;
  message: string;
  details?: string | null;
  attempted_providers?: string[];
}
