# Code Walkthrough — Nudgee Feedback Intelligence

Technical reference for navigating the implementation. Core design split: LLMs extract grounded atomic events from unstructured WhatsApp messages; deterministic Python resolves state, authority, version boundaries, and approval status.

## Pipeline Overview

```text
POST /analyze (backend/app/main.py)
  └─ parse_transcript()                  (backend/app/transcript_parser.py)
  └─ build_extractor().extract()         (backend/app/llm_extractor.py)
       ├─ GroqFeedbackExtractor          (default primary when GROQ_API_KEY is set)
       ├─ GeminiFeedbackExtractor        (optional secondary; disabled by default)
       ├─ FallbackFeedbackExtractor      (transient-only routing + circuit breakers)
       └─ DemoFeedbackExtractor          (used when no live keys exist or mode="demo")
       └─ ExtractionResult.model_validate() + validate_source_references()
  └─ resolve_feedback_state()            (backend/app/state_resolver.py)
  └─ build_analyze_response()            (backend/app/response_generator.py)
       └─ AnalyzeResponse → React workspace (frontend/src/App.tsx)
```

`create_app()` in `backend/app/main.py` wires FastAPI exception handlers so `RequestValidationError` returns HTTP `422` (`error_code="validation_error"`), `TranscriptParseError` returns HTTP `400` (`invalid_transcript`), `InvalidSourceReferenceError` returns HTTP `502`, and `LLMExtractionError` propagates its `status_code` (`429`, `502`, `503`, `504`) with `attempted_providers`.

## 1. Transcript Parsing (`backend/app/transcript_parser.py`)

`parse_transcript(raw_transcript)` converts raw text into chronologically indexed `ParsedMessage` records (`message_id` = `msg_1`, `msg_2`, ...; `index` = 0-based order).

- **Length guard**: Rejects inputs exceeding `MAX_TRANSCRIPT_CHARS = 50_000` with `TranscriptParseError` rather than silently truncating earlier context.
- **Line formats**: Matches three compiled regex patterns in order:
  1. `_BRACKET_PATTERN`: `[Mon 10:02] Client: message`
  2. `_DASH_PATTERN`: `16/12/2026, 10:02 AM - Client: message` or `Mon 10:02 - Client: message`
  3. `_SPEAKER_FIRST_PATTERN`: `Client [Mon 10:02]: message`
- **Multi-line continuations**: Non-header lines after a parsed message are appended to the preceding `ParsedMessage.text` and `raw_line`; `content_version` is recomputed on the combined text if no version was previously detected. Broken bracketed headers (`[` prefix), leading malformed lines, or bare `Speaker:` lines raise `TranscriptParseError`.
- **Speaker authority** (`classify_speaker_role()`): Uses conservative regex checks in strict order: `_EDITOR_ROLE_RE` (`("editor", False)`) → `_AGENCY_ROLE_RE` (`("agency", False)`) → `_CLIENT_ROLE_RE` (`("client", True)`). Checking non-client patterns first ensures labels like `"Client Editor"` do not receive approval authority. Bare names default to `("unknown", False)`.
- **Version extraction** (`detect_content_version()`): Matches explicit markers (`v1`, `v2`, `version 3`, `cut 2`, `draft 4`, `edit 2`, `rev 2`) normalized to `v<int>`. When multiple versions appear in one message, it returns the **last** match. Returns `None` if absent.

## 2. Prompt & Structured Validation (`backend/prompts/feedback_extraction_v2.md`, `backend/app/schemas.py`)

Both live providers share `feedback_extraction_v2.md` (`PROMPT_VERSION = "feedback_extraction_v2"`), loaded via `load_extraction_prompt()`. Each parsed message is formatted by `format_messages_for_prompt()` with its `message_id`, timestamp, speaker, inferred role, authority flag (`yes`/`no`), and optional `[version=vN]`.

Key prompt rules enforced upstream of deterministic resolution:
- Atomic event decomposition: compound messages emit multiple `ExtractedEvent` items sharing the same `source_message_id`.
- English/Hinglish glossary (`thoda bada karo`, `chhota karo`, `galat hai`, `rehne do`, `hata do`, `nahi, pehle wala hi rakho`).
- Explicit separation of `revision` (same authorized client updating chronologically, or client overriding agency/editor), `withdrawal` (cancelling or preserving an original target — **not** reaffirming an active edit), `completion` (explicit client confirmation), `approval` (always `target="general"`, including conditional Hinglish phrasing), `approval_withdrawal` (including publication holds), `contradiction` (peer-stakeholder or intra-message conflicts), `ambiguous` (`instruction=null`, `requires_clarification=true`), and `non_feedback`.
- Canonical `target` slug list (including `background`, `logo`, `music`, `caption`, `end_card`, `general`, etc.).

**Validation chain** (inside each extractor's `extract()`):
1. `_strip_json_fences()` removes markdown code fences.
2. `json.loads()` parses raw text.
3. `ExtractionResult.model_validate(payload)` validates Pydantic v2 constraints (`target` slug normalization, `content_version` normalization, `confidence` in `[0.0, 1.0]`, literal `EventType`).
4. `validate_source_references(messages, result)` (in `state_resolver.py`) checks every `ev.source_message_id` against `{msg.message_id}` and raises `InvalidSourceReferenceError` on hallucinated IDs.

Any `JSONDecodeError`, `ValidationError`, or `InvalidSourceReferenceError` triggers `_build_repair_prompt()` (feeding the validation error, truncated prior output, and valid IDs back to the model) within the bounded schema-repair loop (`1 + max_retries`, default `LLM_MAX_RETRIES=2`). Exhausting the budget raises `LLMExtractionError` (`error_code="llm_invalid_output"`, HTTP `502`, `retryable=False`).

## 3. Provider Selection, Retries, Circuit Breakers & Fallback (`backend/app/llm_extractor.py`, `backend/app/config.py`)

### Provider Selection (`build_extractor()`)
- Explicit `requested_mode` values (`"demo"`, `"gemini"`, `"groq"`) return that single extractor directly; missing keys raise `LLMExtractionError` (`503`, `llm_not_configured`).
- When `requested_mode == "auto"`:
  - If `GROQ_API_KEY` is set: **`GroqFeedbackExtractor` (`openai/gpt-oss-120b`) is primary**. **`GeminiFeedbackExtractor` (`gemini-2.5-flash`) is optional secondary fallback** only when **both** `GEMINI_FALLBACK_ENABLED=true` (defaults to `false`) and `GEMINI_API_KEY` is set.
  - Else if `GEMINI_API_KEY` is set: `GeminiFeedbackExtractor` runs as primary with no secondary fallback.
  - Else: returns `DemoFeedbackExtractor` (`mode="demo"`, `model_name="demo-rule-extractor-v1"`).

> Note: A few older docstrings/comments (`llm_extractor.py` lines 1 & 719, `schemas.py` line 270) and the fallback stub in `evals/run_eval.py` still mention Gemini → Groq order; the actual runtime selection in `build_extractor()` and `health()` in `main.py` is Groq-primary with opt-in Gemini fallback.

### Provider Transport & Retry Behavior
- **`GroqFeedbackExtractor`**: Calls `{groq_base_url}/chat/completions` via `httpx.Client` with `temperature=0.1` and `response_format={"type": "json_object"}`. Network/timeout errors, `429`, and `>= 500` raise `retryable=True`; `401`/`403`/`400` and other `4xx` raise `retryable=False`. Only the schema-repair loop retries (no separate HTTP retry loop).
- **`GeminiFeedbackExtractor`**: Uses `google-genai` with `response_mime_type="application/json"` and `response_schema=ExtractionResult`. Two distinct retry layers exist:
  1. SDK HTTP layer: `HttpRetryOptions(attempts=2, initial_delay=0.3, max_delay=1.0, exp_base=2.0, jitter=0.2, http_status_codes=[408, 429, 500, 502, 503, 504, 529])` inside `HttpOptions(timeout=int(timeout_seconds * 1000))`.
  2. Schema-repair loop: `1 + max_retries` attempts with jittered exponential backoff (`_compute_backoff_delay()`, capped at `8.0s`).
  - `_call_model()` wraps `generate_content` in a single-worker `ThreadPoolExecutor` and calls `executor.shutdown(wait=False, cancel_futures=True)` in `finally` so a timed-out SDK worker thread cannot block the caller.
- **Secret handling**: `_sanitize_error_text()` scrubs `AIza...`, `gsk_...`, and `Bearer ...` tokens before storing error details. `get_gemini_key_diagnostic()` in `config.py` reports which config source (`os_env`, `backend_dotenv`, `root_dotenv`, or `unset`) supplies `GEMINI_API_KEY` and flags `os_env_shadows_dotenv` without logging secret values.

### Fallback Orchestration & Circuit Breaker (`FallbackFeedbackExtractor`, `CircuitBreaker`)
- Process-level `CircuitBreaker` instances are keyed by `f"{provider}:{threshold}:{cooldown_seconds}"` (`LLM_CIRCUIT_BREAKER_THRESHOLD=3`, `LLM_CIRCUIT_BREAKER_COOLDOWN_SECONDS=30.0`). After `threshold` consecutive retryable failures, `allow_request()` returns `False` until cooldown elapses (allowing a probe request).
- **Transient-only fallback**: `FallbackFeedbackExtractor.extract()` records failures and routes to `self._secondary` **only** when `exc.retryable` is `True` or the primary breaker is open. Permanent errors (`401`/`403`, `400`, `llm_invalid_output`) re-raise immediately with `attempted_providers=[primary]`.
- `ProviderMetadata` records `provider_used`, `model_used`, `fallback_occurred`, `fallback_reason`, `attempted_providers`, `latency_ms`, `retry_count`, `validation_outcome`, and `token_usage`.

## 4. Deterministic State Resolution (`backend/app/state_resolver.py`)

This module has zero LLM dependencies. `resolve_feedback_state(messages, extraction)` validates source IDs, then processes events strictly in chronological order using `(message.index, intra_message_position)`.

### Version Resolution & Target Bucketing
- `_resolve_event_version()` resolves version in order: explicit `event.content_version` → explicit `msg.content_version` → running thread version (marked implicit).
- When `len(detected_versions) > 1` (`is_multi_version=True`), target buckets are keyed by `(canonical_target, eff_version)` so instructions for `v1` and `v2` never collide or trigger false contradictions. `canonicalize_target()` merges aliases via `_TARGET_ALIASES` (e.g., `bg`/`backdrop` → `background`, `offer_date` → `caption`).
- Publication holds emitted as `withdrawal` on `general` (e.g., `"do not publish"`, `"don't post"`, `"hold publishing"`) are rerouted to `approval_withdrawals` instead of target buckets.

### Per-Target State Machine (`_resolve_single_target()`)
Each bucket produces a `TargetState` (`active`, `withdrawn`, `completed`, `contradiction`, or `ambiguous`) and diagnostic `FlagItem` entries:
- **Ambiguity gating**: For both `request` and `revision`, if `not event.instruction`, `requires_clarification=True`, `unclear_reference=True`, or `confidence < LOW_CONFIDENCE_THRESHOLD (0.70)`, the target moves to `status="ambiguous"` with `active_instruction=None` and `needs_human_review=True`. It never enters actionable editor edits.
- **Speaker authority & supersession**:
  - Same speaker updating the same target on the same version supersedes the prior instruction chronologically, recording `superseded_message_ids` and setting `superseded_by_message_id` on the prior `TargetHistoryEntry`.
  - An authorized `client` (`has_approval_authority=True`) overrides a non-client (`agency`, `editor`, `unknown`).
  - Incompatible instructions from different peer stakeholders (same authority level, e.g. Marketing Manager vs. Brand Manager) transition to `status="contradiction"` and cannot be cleared by a repeated request from one stakeholder.
- **Reversal & reaffirmation safeguards**:
  - On `request` and `revision`, cues like `"keep the original"`, `"keep it as is"`, `"same rehne do"`, or `"do not alter"` against an active edit resolve as `status="withdrawn"` (`explicit_reversal`).
  - On `withdrawal`, reaffirmations containing `"keep"` and `"final"` without cancellation cues leave the active edit intact.
- **Client-confirmed completions**: `completion` events apply only when `comp_msg.has_approval_authority` is `True`, transitioning matching prior `active` targets on the same version to `status="completed"` (storing the original instruction in `withdrawn_summary`).
- **Flag deduplication**: `ambiguous_covered_pairs` suppresses duplicate `unclear_reference` flags when an `ambiguity` flag already covers the same `(target, message_id)`.

### Approval Resolution (`_resolve_approval_state()`)
Approval is resolved separately into one of 7 `ApprovalState` values (`approved`, `changes_requested`, `pending_approval`, `conditional_approval`, `approval_withdrawn`, `conflicting_instructions`, `unresolved_ambiguous`). Priority order:
1. No approvals → `approval_withdrawn` (if withdrawal present), `conflicting_instructions`, `unresolved_ambiguous`, `changes_requested`, or `pending_approval`.
2. Only unauthorized approvals → `unresolved_ambiguous` (`authority_uncertain=True`, `is_final_approved=False`).
3. Explicit `approval_withdrawal` at or after latest authorized approval → `approval_withdrawn`.
4. Hedged approval (`requires_clarification=True`) → `unresolved_ambiguous`.
5. Multi-version boundary checks: missing version on approval (`missing_version` flag) → `unresolved_ambiguous`; approval version older than `latest_version` (`version_boundary` flag) → `pending_approval` (`version_boundary_blocked=True`).
6. Open contradictions → `conflicting_instructions`; open ambiguities → `unresolved_ambiguous`.
7. Open `active_tasks`: if any task was introduced in a strictly later message than the approval → `approval_withdrawn`; if same message or earlier → `conditional_approval`.
8. Unconditional `approved` (`is_final_approved=True`) only when none of the above apply.

## 5. Response Generation & Frontend Traceability

### Backend (`backend/app/response_generator.py`)
- `build_editor_changes()` emits `EditorChangeItem` entries only for `active` (with `not needs_human_review`), `completed`, and `withdrawn` targets. Contradictions and ambiguities are never turned into guessed edits. Each item preserves `source_message_ids` (ordered deduplicated history IDs), `primary_source_message_id`, `original_text`, `speaker`, `speaker_role`, `timestamp`, `content_version`, `supersedes_message_ids`, and `confidence`.
- `build_client_reply()` builds a deterministic confirmation message that numbers multiple clarification questions, confirms withdrawn items stay unchanged, and avoids claiming unapplied edits are done or final approval exists when blocked.
- `build_summary_counts()` computes `SummaryCounts` directly from `ResolvedState`; `build_analyze_response()` returns the full `AnalyzeResponse` including `parsed_messages`, `resolved_targets`, and `provider_metadata`.

### Frontend (`frontend/src/`)
- `frontend/src/api.ts` centralizes `API_BASE_URL` (reads `VITE_API_BASE_URL`, strips trailing slashes, defaults to `http://127.0.0.1:8000` in dev and `https://nudgee-feedback-backend.vercel.app` in production builds).
- `App.tsx` maintains `inFlightRef` to prevent duplicate concurrent submissions, tracks `analyzedTranscript` to flag stale results after edits, and passes `setHighlightedIds` as `onSelectMessages` to `EditorChangesCard.tsx`, `FlagsReportCard.tsx`, and `ApprovalStatusCard.tsx`.
- Clicking any `msg_X` badge triggers `useEffect` in `TranscriptInput.tsx`, which switches the view to `timeline`, highlights matching message cards, and calls `scrollIntoView({ behavior: "smooth", block: "nearest" })` on `transcript-${firstId}`.
- `TechnicalTransparencyPanel.tsx` renders `provider_metadata` (`provider_used`, `model_used`, `latency_ms`, `retry_count`, `validation_outcome`, `attempted_providers`, `token_usage.total_tokens`, and `fallback_reason`) alongside `prompt_version`.
- Header/summary counts (`actionableCount`, `reviewFlagCount`, `contradictionCount`) are derived directly from rendered arrays in `App.tsx`.

## 6. Evaluation Suite (`backend/evals/run_eval.py`)

Run from `backend/` with `python -m evals.run_eval`. It reads the 52-case synthetic benchmark in `backend/evals/dataset.json` and emits three separate sections:

1. **`deterministic_resolver_gold_events`**: Feeds `case["gold_events"]` through `ExtractionResult.model_validate()` and `resolve_feedback_state()`. Isolates resolver correctness; does **not** evaluate live LLM extraction.
2. **`demo_rule_extractor_baseline`**: Runs `DemoFeedbackExtractor` end-to-end as a deterministic non-LLM baseline.
3. **`provider_fallback_simulation`**: Uses in-memory `_Stub` extractors inside `FallbackFeedbackExtractor` to verify fallback triggers on retryable errors (`429`, timeout, `503`) and is blocked on non-retryable errors (`401`, `400`).

Metric definitions in `_evaluate_mode()`:
- `schema_validity_rate`: fraction of cases validating against `ExtractionResult`.
- `source_grounding_accuracy`: fraction of extracted events whose `source_message_id` exists in parsed messages.
- `change_precision` / `change_recall`: set-level micro precision/recall of `resolved.active_tasks` target slugs vs. `expected_active_targets`.
- `target_exact_accuracy`: fraction of cases matching both active and withdrawn target sets exactly.
- `approval_state_accuracy`: exact match on `resolved.approval.status`.
- `human_review_accuracy`: exact match on `resolved.needs_human_review`.
- `contradiction_precision` / `contradiction_recall`: set-level micro precision/recall on `resolved.contradictions`.
- `false_approval_rate`: `false_approvals / non_approved_cases` (cases where `expected_is_final_approved` is `False` yet `is_final_approved` was `True`).

The script exits `0` only when `gold_metrics["failures"]` is empty and `gold_metrics["false_approvals"] == 0`.
