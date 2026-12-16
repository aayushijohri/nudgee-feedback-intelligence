export type ExecutionMode = "gemini" | "demo";

export type ApprovalState =
  | "approved"
  | "conditional_pending_changes"
  | "blocked_needs_clarification"
  | "not_approved";

export type FlagCategory =
  | "resolved_reversal"
  | "revision"
  | "contradiction"
  | "ambiguity"
  | "approval_conflict";

export type FlagSeverity = "info" | "warning" | "action_required";

export interface ParsedMessage {
  message_id: string;
  index: number;
  timestamp: string;
  speaker: string;
  text: string;
  raw_line: string;
}

export interface EditorChangeItem {
  number: number;
  target: string;
  target_label: string;
  instruction: string;
  status: "active" | "withdrawn";
  action_required: boolean;
  source_message_ids: string[];
}

export interface FlagItem {
  target: string;
  target_label: string;
  category: FlagCategory;
  severity: FlagSeverity;
  title: string;
  description: string;
  source_message_ids: string[];
  requires_clarification: boolean;
}

export interface ApprovalStatusDetail {
  status: ApprovalState;
  label: string;
  is_final_approved: boolean;
  approval_present: boolean;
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
  total_flags: number;
}

export interface TargetHistoryEntry {
  source_message_id: string;
  timestamp: string;
  speaker: string;
  event_type: string;
  instruction: string | null;
  summary: string;
  quote: string | null;
}

export interface TargetState {
  target: string;
  target_label: string;
  first_seen_index: number;
  status: "active" | "withdrawn" | "contradiction" | "ambiguous";
  active_instruction: string | null;
  withdrawn_summary: string | null;
  clarification_question: string | null;
  conflict_details: string | null;
  had_revision: boolean;
  had_withdrawal: boolean;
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
  summary: SummaryCounts;
  parsed_messages: ParsedMessage[];
  resolved_targets: TargetState[];
}

export interface HealthResponse {
  status: "ok";
  mode: ExecutionMode;
  demo_mode: boolean;
  gemini_configured: boolean;
  model: string;
  prompt_version: string;
}

export interface ApiErrorPayload {
  error_code: string;
  message: string;
  details?: string | null;
}
