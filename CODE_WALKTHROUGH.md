# 30-Minute Code Walkthrough Guide — Nudgee Feedback Intelligence

Use this guide during the technical walkthrough call. Every file and line concept maps directly to the running codebase.

## 1. Architecture (3 min)
- **Split design**: `transcript_parser.py` → `llm_extractor.py` (Gemini primary + Groq fallback) → Pydantic + `validate_source_references` → `state_resolver.py` (zero LLM deps) → `response_generator.py` → FastAPI (`main.py`) → React workspace (`App.tsx`).
- **Core thesis**: LLMs interpret messy natural language; deterministic Python resolves state, authority, versions, and approvals.

## 2. Transcript Parsing & Authority (`backend/app/transcript_parser.py`, 3 min)
- Supports bracketed (`[Mon 10:02] Client: ...`), WhatsApp dash export, and speaker-first lines plus multi-line continuations.
- Enforces `MAX_TRANSCRIPT_CHARS = 50_000` (fails explicitly instead of truncating early context).
- `classify_speaker_role()`: maps explicit labels conservatively (`client` gets `has_approval_authority=True`; `agency`, `editor`, and bare unknown names get `False`).
- `detect_content_version()`: extracts explicit markers (`v1`, `v2`, `version 3`, `cut 2`) without fabricating versions.

## 3. Prompt Design & Structured Output (`backend/prompts/feedback_extraction_v2.md`, 4 min)
- Shared prompt for both Gemini and Groq so fallback behaves consistently.
- Rules: atomic decomposition of compound messages, English/Hinglish glossary, strict `source_message_id` grounding, explicit `revision` vs. `contradiction` distinction, and canonical target slugs (including `background`).
- **Validation**: Pydantic v2 `ExtractionResult` + `validate_source_references()`. Malformed JSON or hallucinated IDs trigger a bounded repair loop (`LLM_MAX_RETRIES=2`), then fail with HTTP `502`.

## 4. Provider Fallback & Resilience (`backend/app/llm_extractor.py`, 4 min)
- `GeminiFeedbackExtractor` (primary, `google-genai` SDK) + `GroqFeedbackExtractor` (secondary, `httpx` REST).
- `FallbackFeedbackExtractor` falls back **only** on transient errors (`429`, timeouts, `5xx`, network). Permanent errors (`401`/`403`, `400`, invalid output after retries) fail immediately without hiding configuration bugs.
- Thread-safe `CircuitBreaker` opens after consecutive transient failures and probes again after cooldown.
- Secret scrubbing strips `AIza...`, `gsk_...`, and `Bearer ...` tokens.
- `get_gemini_key_diagnostic()` in `config.py` safely identifies which source (`os_env`, `backend_dotenv`, `root_dotenv`) is active and flags OS-env shadowing.

## 5. Deterministic State Resolution (`backend/app/state_resolver.py`, 6 min)
- Sorts chronologically by `(message.index, intra_message_order)`.
- **Same-speaker supersession**: consecutive updates from the same authorized client on the same target and version replace the prior instruction and record `superseded_message_ids` / `superseded_by_message_id`.
- **Ambiguity gating**: `request`/`revision` with missing instruction, `requires_clarification=True`, `unclear_reference=True`, or `confidence < 0.70` moves to `status="ambiguous"` and never enters `editor_changes`. Redundant `unclear_reference` flags on the same `(target, msg_id)` are deduplicated.
- **7 approval states** + speaker-authority gating + strict version boundaries (`v1` approval never carries over to `v2`).

## 6. Response Generation & UI Traceability (`response_generator.py`, `frontend/src/`, 3 min)
- `EditorChangeItem` carries `primary_source_message_id`, `original_text`, `speaker`, `speaker_role`, `timestamp`, `content_version`, and `supersedes_message_ids`.
- `build_client_reply()` numbers multiple clarification questions and never claims unapplied edits are finished.
- Frontend lets editors click any `msg_X` badge to highlight and scroll to the source line in the parsed Timeline, flags stale analyses when the transcript is edited, and surfaces provider telemetry in a collapsible panel.

## 7. Failure Case, Fix & Trade-offs (4 min)
- **Failure**: Live Gemini returned `event_type="contradiction"` on `msg_3` of `blue → black → blue`, leaving 0 active edits. Also, an OS-level `GEMINI_API_KEY` (`AQ.A...`) shadowed `backend/.env` (`AIza...`), causing `401`.
- **Fix**: Tightened prompt rules for `revision` vs. `contradiction`, added `background` target slug, added same-speaker supersession, deduplicated redundant review flags, and added `get_gemini_key_diagnostic()`.
- **Trade-off**: Zero false approvals (`0/45` on the 52-case benchmark) is prioritized over automatic approval recall.

## 8. Evals & Next Steps (3 min)
- Explain the split in `backend/evals/run_eval.py`: gold-event deterministic resolver metrics vs. Demo baseline vs. simulated fallback fault injection.
- Next steps: live Gemini vs. Groq benchmark across all 52 cases, persistent DB + contact directory for speaker roles, multi-element text grounding, and video timecode validation.
