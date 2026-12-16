# Nudgee Feedback Intelligence

Turn messy WhatsApp reel-review threads into a deterministic, editor-ready change list, a safe client confirmation reply, and an audit report of reversals, contradictions, ambiguities, and approval edge cases.

---

## 1. Problem & Solution

### Problem
Post-production and creative agencies receive client feedback in fast-moving WhatsApp threads mixing English, Hinglish, partial approvals, mid-thread reversals (*"actually music is fine, keep it as is"*), and contradictory follow-ups (*"approved. just change the end card colour to brand green"*). Asking an LLM directly to summarize or rewrite the thread often:
- Keeps withdrawn tasks in the editor's to-do list.
- Hallucinates edits for vague feedback (*"make it punchier"*).
- Grants false final approval when an approval message is paired with a new change.

### Solution
**Nudgee Feedback Intelligence** enforces a strict architectural split:

> **LLM interprets messages; deterministic code resolves the client's latest intent.**

1. **Transcript Parser** parses raw WhatsApp lines into chronologically ordered, ID-tagged messages (`msg_1`, `msg_2`, ...).
2. **Gemini Extractor (`google-genai`)** extracts atomic, source-grounded feedback events (`request`, `revision`, `withdrawal`, `approval`, `contradiction`, `ambiguous`) without resolving conflicts across messages.
3. **Deterministic State Resolver** groups events by canonical editing target, walks chronological state transitions, drops withdrawn requests from active tasks, flags contradictions/ambiguities for human review, and computes approval state separately.
4. **Response Generator** builds all outputs (`editor_changes`, `client_reply`, `flags`, `approval_status`) strictly from resolved state—never from raw LLM prose.

---

## 2. Features & Tech Stack

### Key Features
- **Hinglish & English understanding** with source-message grounding (`source_message_id` validation).
- **Deterministic state machine** for requests, revisions, explicit withdrawals, contradictions, and ambiguities.
- **Approval-state protection**: approvals accompanied or followed by edits never become unconditional final approval.
- **Reliability controls**: Pydantic v2 structured output validation, bounded retry/repair loop, configurable timeouts, HTTP error handling, and secret-safe logging.
- **Clearly labelled Demo Mode**: runs without a Gemini API key using a rule-based extractor through the exact same deterministic resolver and response generator.
- **SaaS Operations UI**: transcript editor, preloaded sample, live mode badge, summary metrics, numbered editor tasks, copyable client reply, and color-coded diagnostic flags.

### Stack
- **Backend**: Python 3.11+, FastAPI, Pydantic v2, `google-genai`, Uvicorn
- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS, Lucide Icons
- **Testing**: Pytest, FastAPI `TestClient`

---

## 3. Architecture

```mermaid
flowchart LR
    UI["React + TypeScript UI"] -->|POST /analyze| API["FastAPI Backend"]
    API --> Parser["Transcript Parser"]
    Parser -->|"Ordered ParsedMessages (msg_1..msg_N)"| Extractor{"Mode Selector"}
    Extractor -->|"GEMINI_API_KEY set"| Gemini["Gemini Extractor (google-genai)"]
    Extractor -->|"No API key"| Demo["Demo Mode Extractor"]
    Gemini -->|"Structured JSON + Retry/Repair"| Validate["Pydantic + Source ID Validator"]
    Demo --> Validate
    Validate -->|"ExtractionResult"| Resolver["Deterministic State Resolver"]
    Resolver -->|"ResolvedState"| Generator["Response Generator"]
    Generator -->|"editor_changes, client_reply, flags, approval_status"| API
    API -->|JSON Response| UI
```

---

## 4. Project Structure

```text
nudgee-feedback-intelligence/
├── .env.example
├── .gitignore
├── README.md
├── backend/
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── app/
│   │   ├── __init__.py
│   │   ├── config.py
│   │   ├── main.py
│   │   ├── schemas.py
│   │   ├── transcript_parser.py
│   │   ├── llm_extractor.py
│   │   ├── state_resolver.py
│   │   └── response_generator.py
│   ├── prompts/
│   │   └── feedback_extraction_v1.md
│   └── tests/
│       ├── __init__.py
│       ├── test_transcript_parser.py
│       ├── test_state_resolver.py
│       ├── test_llm_extractor.py
│       └── test_api.py
└── frontend/
    ├── index.html
    ├── package.json
    ├── postcss.config.js
    ├── tailwind.config.js
    ├── tsconfig.json
    ├── tsconfig.node.json
    ├── vite.config.ts
    └── src/
        ├── App.tsx
        ├── api.ts
        ├── constants.ts
        ├── index.css
        ├── main.tsx
        ├── types.ts
        └── components/
            ├── ApprovalStatusCard.tsx
            ├── ClientReplyCard.tsx
            ├── EditorChangesCard.tsx
            ├── FlagsReportCard.tsx
            ├── Header.tsx
            ├── SummaryBar.tsx
            └── TranscriptInput.tsx
```

---

## 5. Setup & Run Commands

### Backend Setup

```bash
cd nudgee-feedback-intelligence/backend
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

pip install -r requirements.txt
```

Start the FastAPI server (from `backend/`):

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### Frontend Setup

```bash
cd nudgee-feedback-intelligence/frontend
npm install
npm run dev
```

Open `http://127.0.0.1:5173` in your browser.

For a production frontend build:

```bash
npm run build
```

---

## 6. Environment Configuration

Copy `.env.example` to `.env` in `nudgee-feedback-intelligence/` (or `backend/.env`):

```env
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash
LLM_TIMEOUT_SECONDS=20
```

- When `GEMINI_API_KEY` is blank or unset, the backend automatically starts in **Demo Mode** (`demo_mode: true`) and labels all responses with `mode: "demo"` and `is_demo: true`.
- When `GEMINI_API_KEY` is provided, the backend uses `google-genai` against `GEMINI_MODEL`. If Gemini fails (timeout, rate limit, auth error, or persistent invalid JSON), the API returns an explicit `5xx`/`429` error and **never** falls back silently to mock results.
- Never commit `.env` or API keys to version control.

---

## 7. API Usage & Example Output

### `GET /health`

```json
{
  "status": "ok",
  "mode": "demo",
  "demo_mode": true,
  "gemini_configured": false,
  "model": "demo-rule-extractor-v1",
  "prompt_version": "feedback_extraction_v1"
}
```

### `POST /analyze`

Request:

```json
{
  "transcript": "[Mon 10:02] Client: logo thoda bada karo\n[Mon 10:03] Client: and the music is too loud\n[Mon 14:30] Client: actually music is fine, keep it as is\n[Mon 14:31] Client: caption mein offer date galat hai, it's 15th not 12th\n[Tue 09:10] Client: approved. just change the end card colour to brand green"
}
```

Response (abbreviated):

```json
{
  "analysis_status": "resolved",
  "mode": "demo",
  "is_demo": true,
  "model_name": "demo-rule-extractor-v1",
  "prompt_version": "feedback_extraction_v1",
  "editor_changes": [
    {
      "number": 1,
      "target": "logo",
      "target_label": "Logo",
      "instruction": "Increase the logo size.",
      "status": "active",
      "action_required": true,
      "source_message_ids": ["msg_1"]
    },
    {
      "number": 2,
      "target": "music",
      "target_label": "Music",
      "instruction": "Keep music unchanged; the earlier volume-reduction request was withdrawn.",
      "status": "withdrawn",
      "action_required": false,
      "source_message_ids": ["msg_2", "msg_3"]
    },
    {
      "number": 3,
      "target": "caption",
      "target_label": "Caption",
      "instruction": "Correct caption offer date from 12th to 15th.",
      "status": "active",
      "action_required": true,
      "source_message_ids": ["msg_4"]
    },
    {
      "number": 4,
      "target": "end_card",
      "target_label": "End card",
      "instruction": "Change end-card colour to brand green.",
      "status": "active",
      "action_required": true,
      "source_message_ids": ["msg_5"]
    }
  ],
  "client_reply": "Thanks for the feedback! We've noted these requested updates: increase the logo size; correct caption offer date from 12th to 15th; change end-card colour to brand green. We'll keep the music unchanged as requested. Since there are still pending edits, we'll apply these changes and share the updated reel for your final approval.",
  "approval_status": {
    "status": "conditional_pending_changes",
    "label": "Conditional Approval — Pending Requested Changes",
    "is_final_approved": false,
    "approval_present": true,
    "approval_message_ids": ["msg_5"],
    "pending_change_targets": ["Logo", "Caption", "End card"],
    "summary": "Client signaled conditional approval at Tue 09:10, but 3 requested change(s) remain pending (Logo, Caption, End card). Final approval is NOT complete."
  },
  "message_count": 5,
  "needs_human_review": false
}
```

---

## 8. Prompting & Extraction Strategy

The prompt lives in [`backend/prompts/feedback_extraction_v1.md`](backend/prompts/feedback_extraction_v1.md) and enforces:
- **Atomic decomposition**: compound messages (like `"approved. just change the end card colour to brand green"`) are split into separate `approval` and `request` events linked to the same `source_message_id`.
- **No cross-message conflict resolution**: Gemini reports each statement faithfully (`request`, `revision`, `withdrawal`, `approval`, `contradiction`, `ambiguous`) instead of guessing which one wins.
- **Structured JSON enforcement**: uses `response_mime_type="application/json"` and `response_schema=ExtractionResult`, followed by Pydantic validation, `source_message_id` membership verification, and a bounded repair loop (`LLM_MAX_RETRIES=2`) if malformed JSON or hallucinated IDs occur.

---

## 9. Deterministic Resolution Logic

Implemented in [`backend/app/state_resolver.py`](backend/app/state_resolver.py) with zero LLM dependency:
1. **Reference Validation**: Rejects any event whose `source_message_id` is absent from the parsed transcript.
2. **Chronological Ordering**: Sorts events by `(message.index, intra_message_order)`.
3. **Target Canonicalization**: Normalizes variants (`endcard` / `end-card` -> `end_card`, `bg_music` -> `music`, etc.).
4. **Per-Target State Machine**:
   - `request` -> sets `active` (or flags `contradiction` if an unreconciled conflicting `request` already exists on that target; downgrades to `ambiguous` if `instruction` is missing).
   - `revision` -> replaces prior `active_instruction`, records history, and logs a `revision` flag.
   - `withdrawal` -> clears `active_instruction`, removes the target from `active_tasks`, and logs a `resolved_reversal` flag.
   - `contradiction` / `ambiguous` -> clears `active_instruction`, sets `needs_human_review = True`, and never invents an edit.
5. **Independent Approval Resolver**:
   - Tracks `approval` events separately from editing targets.
   - If any active edits, contradictions, or ambiguities remain (especially at or after the approval timestamp), `is_final_approved` stays `false` (`conditional_pending_changes` or `blocked_needs_clarification`).

---

## 10. Testing Instructions

All backend tests run offline without a Gemini API key by testing `state_resolver` directly and mocking the `google-genai` client:

```bash
cd nudgee-feedback-intelligence/backend
python -m pytest -v
```

Covered scenarios:
1. Preloaded sample (4 consolidated items, music reversal resolved, end-card pending, no false final approval).
2. Multiple revisions (only latest instruction active, full history retained).
3. Explicit withdrawal (removed from active tasks).
4. Unresolved contradiction (flagged for human clarification, not guessed).
5. Approval followed by another change (final approval not confirmed).
6. Ambiguous feedback (clarification required, no invented edit).
7. Invalid model JSON (bounded repair retry and explicit failure when unrecoverable).
8. Invalid `source_message_id` references (rejected deterministically).

---

## 11. Known Limitations & Failure Cases

- **Ambiguous language & implicit references**: Pronouns like *"keep that as is"* without naming the target depend on extractor accuracy; when unclear, the system intentionally flags ambiguity rather than guessing.
- **Hinglish & code-mixed slang**: Live Gemini handles broad Hinglish nuances well, whereas Demo Mode uses deterministic heuristics tailored to common reel-review phrases and the sample patterns.
- **Multiple reviewers / stakeholder authority**: Two different speakers giving conflicting instructions are flagged as a contradiction; the system does not yet model role hierarchy (e.g., Creative Director overriding Brand Coordinator).
- **Complex multi-cut / multi-version approvals**: The parser treats the transcript as feedback on a single cut. If a thread spans multiple uploaded reel versions (*"v2 approved, but on v3 fix..."*), version boundaries are not yet tracked separately.
- **Video-timecode grounding**: Feedback referencing timestamps like *"at 0:04–0:06"* is preserved in text but not validated against actual video duration.

---

## 12. What Would Be Improved With Another Week

1. **Multi-reviewer authority & mention resolution**: Track speaker roles and `@mentions` so final decision-makers can supersede junior reviewers cleanly.
2. **Cut-version segmentation**: Detect version markers (`v1`, `v2`, `updated cut`) to scope approvals and withdrawals to the right deliverable.
3. **Evaluation harness**: Build a 50+ Hinglish/English WhatsApp reel-review benchmark dataset to measure extraction precision/recall across Gemini prompt versions.
4. **Interactive inline message provenance in UI**: Click any editor change or flag to highlight the exact WhatsApp message(s) in a side-by-side message timeline.
5. **Timecode extraction & validation**: Parse `MM:SS` ranges and attach them as structured metadata for Premiere/Resolve/Frame.io export.
