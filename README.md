# Nudgee Feedback Intelligence

Convert messy WhatsApp reel-review threads into a **numbered editor change list**, a **polite client confirmation reply**, and a **source-grounded audit report** of reversals, contradictions, speaker-authority gaps, version boundaries, and approval states.

---

## 1. Project Overview

Marketing agencies receive client feedback in fast-moving WhatsApp threads mixing English, Hinglish, partial approvals, mid-thread reversals (*"actually music is fine, keep it as is"*), multiple reel versions (`v1`, `v2`), and multiple speakers (client, agency, editor). Summarizing those threads naively with an LLM leaves withdrawn edits in the editor's queue, invents details for vague feedback, and grants false final approval when an approval message includes a pending change.

**Nudgee Feedback Intelligence** solves this by splitting responsibilities cleanly:
> **The LLM extracts atomic, source-grounded feedback events; deterministic Python resolves chronology, revisions, withdrawals, conflicts, speaker authority, version boundaries, and approval state.**

---

## 2. Features

- **WhatsApp transcript parsing** — supports bracketed timestamps (`[Mon 10:02] Client: ...`), WhatsApp dash exports, speaker-first lines, and multi-line continuations, rejecting oversized inputs (`> 50,000` chars) instead of silently truncating context.
- **Numbered editor change list** — separates `ACTION REQUIRED`, `WITHDRAWN · NO ACTION`, and client-confirmed `COMPLETED` items with clickable source-message links, speaker roles, timestamps, confidence, and verbatim quotes.
- **Client confirmation reply** — generated strictly from resolved state; never claims unapplied edits are finished or promises final lock when edits remain open.
- **Revision & withdrawal detection** — handles same-speaker chronological supersession (`blue → black → blue`), explicit withdrawals (`"actually music is fine"`), Hinglish preservation constraints (`"music same rehne do"`), and reaffirmations (`"Keep the white background. That is final."`).
- **Contradiction & ambiguity detection** — flags incompatible peer-stakeholder instructions (e.g., Marketing Manager vs. Brand Manager), vague creative feedback, low-confidence extractions (`< 0.70`), and unclear back-references for human review.
- **Approval-state resolution (7 states)** — `approved`, `changes_requested`, `pending_approval`, `conditional_approval`, `approval_withdrawn` (including publication holds like `"do not publish yet"`), `conflicting_instructions`, and `unresolved_ambiguous`.
- **Source-message traceability** — every extracted event must reference an existing `msg_X` in the parsed transcript; invalid IDs are rejected deterministically.
- **Structured output & validation** — Pydantic v2 schema validation with a bounded repair loop (`LLM_MAX_RETRIES=2`) and explicit HTTP `502` failure on persistent invalid output.
- **Groq-first LLM extraction** — uses Groq (`openai/gpt-oss-120b`) as the default primary provider via `httpx`.
- **Optional secondary provider** — Google Gemini (`google-genai`) remains implemented behind `GEMINI_FALLBACK_ENABLED=false` (disabled by default) with bounded retries (`attempts=2`), non-blocking timeout cleanup, and a thread-safe circuit breaker.

---

## 3. Architecture

```mermaid
flowchart LR
    UI["React + Vite + TypeScript UI"] -->|POST /analyze| API["FastAPI Backend (app/main.py)"]
    API --> Parser["Transcript Parser<br/>(roles, authority, versions)"]
    Parser --> Orch["Provider Orchestrator<br/>(Circuit Breaker + Retry)"]
    Orch -->|"Primary (default)"| Groq["Groq (openai/gpt-oss-120b)"]
    Orch -->|"Optional Fallback (disabled by default)"| Gemini["Gemini (google-genai)"]
    Orch -->|"Explicit / No Live Keys"| Demo["Demo Mode Extractor<br/>(labelled is_demo=true)"]
    Groq --> Validate["Pydantic v2 + Source ID Validator"]
    Gemini --> Validate
    Demo --> Validate
    Validate --> Resolver["Deterministic State Resolver<br/>(zero LLM deps)"]
    Resolver --> Generator["Response Generator<br/>(provenance + safe reply)"]
    Generator --> API
```

| Layer | File | Responsibility |
| :--- | :--- | :--- |
| **Transcript parser** | `backend/app/transcript_parser.py` | Chronological parsing, conservative speaker role/authority inference, explicit version detection (`v1`, `v2`). |
| **LLM extraction** | `backend/app/llm_extractor.py` | Groq primary (`httpx`), optional Gemini secondary (`google-genai`), bounded retries, circuit breaker, key scrubbing. |
| **Structured schema** | `backend/app/schemas.py` | Strict Pydantic v2 contracts for `ExtractedEvent`, `ExtractionResult`, `TargetState`, `ApprovalStatusDetail`, `ProviderMetadata`. |
| **State resolver** | `backend/app/state_resolver.py` | Pure deterministic state machine: supersession, withdrawals, preservation safeguards, version-scoped buckets, peer conflicts, 7 approval states. |
| **Response generator** | `backend/app/response_generator.py` | Builds `editor_changes`, `client_reply`, `summary`, and `provider_metadata` strictly from `ResolvedState`. |
| **FastAPI API** | `backend/app/main.py` | Exposes `GET /health` and `POST /analyze` with structured error handling and configurable CORS. |
| **React frontend** | `frontend/src/` | Minimalist two-column workspace with Raw/Timeline toggle, click-to-trace provenance, stale-analysis banner, and collapsible audit/telemetry panels. |

---

## 4. Prompt Engineering *(JD Question 1: How I prompted the model)*

The active prompt is [`backend/prompts/feedback_extraction_v2.md`](backend/prompts/feedback_extraction_v2.md) (the original `feedback_extraction_v1.md` is retained in `backend/prompts/` to preserve prompt-iteration history).

### Design decisions in the prompt
1. **Atomic event extraction (no cross-message conflict resolution)** — the prompt explicitly forbids the model from resolving contradictions or deciding which message wins. Compound messages (e.g., `"approved. just change the end card colour to brand green"`) are split into separate events referencing the same `source_message_id`.
2. **Explicit event taxonomy** — distinguishes `request`, `revision`, `withdrawal`, `completion`, `approval`, `approval_withdrawal`, `contradiction`, `ambiguous`, and `non_feedback`. Added targeted rules based on live test failures:
   - Chronological updates from the **same authorized client** → `revision`, not `contradiction`.
   - Preservation constraints (`"music volume same rehne do, usko change mat karna"`) → `withdrawal`.
   - Reaffirming an already-requested edit (`"Keep the white background. That is final."`) → keep active, not `withdrawal`.
   - Publication holds (`"Wait, do not publish yet."`) → `approval_withdrawal`.
   - Hinglish conditional approval (`"Changes ke baad approval milega."`) → `approval`.
   - Subjective creative notes (`"more premium"`, `"something feels off"`, `"needs more impact"`) → `ambiguous` with `instruction: null` and a clarification question.
3. **Structured JSON enforcement** — Groq uses `response_format={"type": "json_object"}` and Gemini uses `response_schema=ExtractionResult`, both validated after parsing with Pydantic v2. Non-null `target`/`target_label` strings (`"general"`/`"General"` for thread-wide events) are explicitly required to avoid unnecessary repair retries.
4. **Source grounding & hallucination constraints** — every event must cite an exact `source_message_id` from the transcript list injected at runtime, and `validate_source_references()` rejects fabricated IDs. The model is instructed never to invent dates, colours, percentages, fonts, animations, or completed edits.
5. **Post-output validation** — malformed JSON, missing fields, unsupported event types, or invalid `source_message_id` values trigger a bounded repair loop (`LLM_MAX_RETRIES=2`) feeding the exact validation error back to the model; persistent failure returns HTTP `502` rather than fabricating output.

### Prompt trade-offs
- Sharing one prompt between Groq and Gemini keeps fallback semantics consistent, though each model occasionally shows slight wording variance (e.g., `"update to 15th"` vs. `"correct from 12th to 15th"`).
- Conservative ambiguity/authority rules reduce silent mistakes at the cost of routing borderline items to human review.

---

## 5. Example Input and Output (Exact Nudgee JD Sample)

### Input
```text
[Mon 10:02] Client: logo thoda bada karo
[Mon 10:03] Client: and the music is too loud
[Mon 14:30] Client: actually music is fine, keep it as is
[Mon 14:31] Client: caption mein offer date galat hai, it's 15th not 12th
[Tue 09:10] Client: approved. just change the end card colour to brand green
```

### Actual Output (Verified Live on Groq `openai/gpt-oss-120b`)
- **Provider metadata**: `provider_used: "groq"`, `model_used: "openai/gpt-oss-120b"`, `fallback_occurred: false`, `attempted_providers: ["groq"]`, `latency_ms: 4156`, `retry_count: 0`, `validation_outcome: "passed"`.
- **Editor Change List** (`3 actionable / 4 total`):
  1. **Logo** (`ACTION REQUIRED`, `msg_1`) — Increase the logo size.
  2. **Music** (`WITHDRAWN · NO ACTION`, `msg_2, msg_3`) — Keep music unchanged; the earlier volume-reduction request was withdrawn.
  3. **Caption** (`ACTION REQUIRED`, `msg_4`) — Update the offer date in the caption to 15th.
  4. **End card** (`ACTION REQUIRED`, `msg_5`) — Change the end card colour to brand green.
- **Approval Status**: `conditional_approval` (`is_final_approved: false`) — conditional approval noted at `Tue 09:10`, pending requested changes.
- **Client Confirmation Reply**:
  > *"Thanks for the feedback! We've noted these requested updates: increase the logo size; update the offer date in the caption to 15th; change the end card colour to brand green. We'll keep the music unchanged as requested. Since there are still pending edits, we'll apply these changes and share the updated reel for your final approval."*
- **Review Flags**: `resolved_reversal` (`music`) and `approval_conflict` (`end_card` / pending edits accompanying approval).

---

## 6. Where It Still Gets Things Wrong / Limitations *(JD Question 2)*

1. **Ambiguous instructions & vague references**
   - *What goes wrong*: Pronouns like *"make that part smaller"* or *"change the colour"* lack a concrete element.
   - *How it is handled*: Routed out of `editor_changes` into `ambiguities` with clarification questions when flagged as `ambiguous`, `unclear_reference`, `requires_clarification`, or `confidence < 0.70`.
   - *Needs improvement*: Multi-element scenes (e.g., multiple text layers sharing the single `text_overlay` target) can still be treated as one clear edit if the model reports high confidence.
2. **Multi-cut / version-specific feedback**
   - *What goes wrong*: Threads referencing implicit cuts without saying `v1`/`v2` (*"in the new upload"*) cannot be segmented automatically.
   - *How it is handled*: Explicit version tags (`v1`, `v2`, `version 3`, `cut 2`) are strictly scoped into separate `(target, content_version)` buckets and block cross-version approval carry-over.
   - *Needs improvement*: Needs deliverable metadata from Nudgee's upload system rather than text regexes alone.
3. **Multiple reviewers & authority hierarchy**
   - *What goes wrong*: Bare first names (`Rahul: approved`) or peer titles (`Marketing Manager` vs. `Brand Manager`) do not encode org hierarchy.
   - *How it is handled*: Unknown names default conservatively to `has_approval_authority=False`; peer conflicts remain unresolved contradictions requiring human review.
   - *Needs improvement*: Integrate with workspace member roles/permissions.
4. **LLM extraction mistakes & non-determinism**
   - *What goes wrong*: Live models occasionally classify a preservation line (`"Keep the original music."`) as `request`/`revision` or a reaffirmation (`"Keep the white background. That is final."`) as `withdrawal`.
   - *How it is handled*: Targeted deterministic safeguards in `state_resolver.py` catch these recurring patterns without weakening explicit contradiction safety.
   - *Needs improvement*: Broader live regression benchmarks across real agency conversations.
5. **Provider outages, rate limits & latency**
   - *What goes wrong*: Free/shared tiers hit `429 RESOURCE_EXHAUSTED` or `503`/`504` (observed repeatedly on Gemini during live testing).
   - *How it is handled*: Groq is now primary (`~1–4s` observed), Gemini fallback is opt-in and disabled by default, retries are bounded, and failures return explicit `502`/`503`/`504` errors (never silent demo output).
6. **Stateless prototype**
   - Conversations are analyzed per request with no persistent database, audit storage, or WhatsApp webhook integration.

---

## 7. What I Would Do With Another Week *(JD Question 3)*

**Immediate priorities**
1. **Live evaluation suite** — run the 52-case corpus (plus real anonymized agency threads) against Groq and Gemini side-by-side to measure true end-to-end extraction precision/recall and latency.
2. **Workspace role directory** — replace display-name role guessing with explicit member roles (`owner`, `client_approver`, `agency_am`, `editor`).
3. **Deliverable-scoped versions** — bind messages to uploaded reel version IDs from storage rather than relying solely on text markers.

**Longer-term improvements**
4. **Persistent audit history** — store parsed transcripts, extracted events, resolved states, and user overrides for full traceability.
5. **Human-in-the-loop clarification UI** — let editors resolve flagged ambiguities/contradictions inline and approve replies before sending.
6. **WhatsApp Cloud API integration** — ingest real group review threads directly into the review pipeline.
7. **Observability** — track extraction quality, repair-retry rates, fallback frequency, and human-override rate over time.

---

## 8. Technical Stack

- **Frontend**: React `18.3.1`, TypeScript `5.6.3`, Vite `5.4.11`, Tailwind CSS `3.4.15`, `lucide-react` `0.460.0`
- **Backend**: Python `3.11+`, FastAPI (`>=0.111.0`), Uvicorn (`>=0.30.1`), Pydantic v2 (`>=2.7.4`), `pydantic-settings` (`>=2.3.4`), `httpx` (`>=0.27.0`)
- **Primary LLM**: Groq (`openai/gpt-oss-120b` via OpenAI-compatible REST endpoint)
- **Optional Secondary LLM**: Google Gemini (`google-genai >=1.0.0`, disabled by default via `GEMINI_FALLBACK_ENABLED=false`)
- **Testing**: `pytest` (`>=8.2.2`), `pytest-asyncio` (`>=0.23.7`), FastAPI `TestClient`

---

## 9. Local Setup & Running Instructions

### Backend
```bash
cd backend
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### Frontend
```bash
cd frontend
npm install
npm run dev
```

### Verification Commands
```bash
# Backend tests (from backend/)
python -m pytest -q

# 52-case deterministic evaluation benchmark (from backend/)
python -m evals.run_eval

# Frontend production build (from frontend/)
npm run build
```

---

## 10. Configuration

Copy `.env.example` to `backend/.env` (never commit `.env` files):

| Variable | Required | Default | Purpose |
| :--- | :---: | :--- | :--- |
| `GROQ_API_KEY` | Yes (live) | — | Server-side API key for primary Groq extraction. |
| `GROQ_MODEL` | No | `openai/gpt-oss-120b` | Groq model identifier. |
| `GROQ_BASE_URL` | No | `https://api.groq.com/openai/v1` | Groq OpenAI-compatible endpoint. |
| `GEMINI_FALLBACK_ENABLED` | No | `false` | Enables optional Gemini secondary fallback on transient Groq failure. |
| `GEMINI_API_KEY` | No | — | Server-side API key for optional Gemini fallback. |
| `GEMINI_MODEL` | No | `gemini-2.5-flash` | Gemini model identifier (if enabled). |
| `LLM_TIMEOUT_SECONDS` | No | `20` | Per-provider request timeout. |
| `LLM_MAX_RETRIES` | No | `2` | Bounded schema-repair attempts. |
| `LLM_BACKOFF_BASE_SECONDS` | No | `0.25` | Exponential backoff base for repair retries. |
| `LLM_CIRCUIT_BREAKER_THRESHOLD` | No | `3` | Consecutive transient failures before opening breaker. |
| `LLM_CIRCUIT_BREAKER_COOLDOWN_SECONDS` | No | `30` | Cooldown before half-open probe. |
| `CORS_ORIGINS` | No | `http://localhost:5173,...` | Comma-separated allowed frontend origins. |
| `VITE_API_BASE_URL` | No | `http://127.0.0.1:8000` | Backend URL used by the Vite frontend at build time. |

---

## 11. API Documentation

### `GET /health`
Returns service readiness, active primary provider, configured flags, and `fallback_enabled` status (`mode`: `"groq" | "gemini" | "demo"`).

### `POST /analyze`
Request body:
```json
{
  "transcript": "[Mon 10:02] Client: logo thoda bada karo",
  "mode": "auto"
}
```
Response includes: `analysis_status`, `mode`, `is_demo`, `model_name`, `prompt_version`, `editor_changes`, `client_reply`, `flags`, `approval_status`, `message_count`, `needs_human_review`, `human_review_reasons`, `detected_versions`, `summary`, `parsed_messages`, `resolved_targets`, and `provider_metadata`.

Errors return structured JSON (`error_code`, `message`, `details`, `attempted_providers`): `400` invalid/oversized transcript, `422` payload validation error, `429` rate limited, `502`/`503`/`504` upstream/auth/timeout/all-provider failure.

---

## 12. Evaluation & Testing

- **Backend pytest suite**: **`60 passed in 3.71s`**, **0 failed**.
- **52-case deterministic evaluation benchmark** (`backend/evals/dataset.json`):
  - **Deterministic resolver (gold events)**: `100.0%` schema validity, source grounding, change precision/recall, target exact accuracy, approval-state accuracy, human-review accuracy, contradiction precision/recall; **`0.0%` false approval rate (`0/45`)**.
  - **Demo rule-based baseline**: `58.5%` / `88.9%` change P/R, `67.3%` target exact accuracy, `80.8%` approval-state accuracy, `86.5%` human-review accuracy, **`0.0%` false approval rate (`0/45`)**.
  - **Simulated provider fallback**: `100.0%` transient fallback success, `100.0%` non-retryable blocked.
- **Frontend production build**: `tsc -b && vite build` passed (`dist/assets/index-Bjdcknob.js` 180.27 kB / 54.50 kB gzip).

> **Important honesty note**: Deterministic gold-event resolver accuracy (`100.0%`) measures the Python state machine given accurate atomic events — it does **not** mean live LLM extraction is 100% accurate. A live 52-case head-to-head comparison between Groq and Gemini has **not** been completed.

---

## 13. Vercel Deployment Guide (Not Yet Deployed)

Two separate Vercel projects keep deployment simple and avoid Next.js migration:

1. **Backend project**
   - Root Directory: `backend` (`backend/vercel.json` routes `/(.*)` to `app/main.py`).
   - Environment Variables: `GROQ_API_KEY`, `GROQ_MODEL=openai/gpt-oss-120b`, `GEMINI_FALLBACK_ENABLED=false`, `CORS_ORIGINS=https://<your-frontend-domain>.vercel.app`.
2. **Frontend project**
   - Root Directory: `frontend` (`frontend/vercel.json` configures Vite build → `dist` + SPA rewrite fallback).
   - Environment Variable: `VITE_API_BASE_URL=https://<your-backend-domain>.vercel.app`.

Additional walkthrough notes for a 30-minute technical review are in [`CODE_WALKTHROUGH.md`](CODE_WALKTHROUGH.md).
