"""Deterministic state resolver: LLM interprets messages; code resolves latest client intent.

This module has zero dependency on Gemini or any LLM client and can be tested independently.
"""

from __future__ import annotations

from app.schemas import (
    ApprovalStatusDetail,
    ExtractedEvent,
    ExtractionResult,
    FlagItem,
    ParsedMessage,
    ResolvedState,
    TargetHistoryEntry,
    TargetState,
)

# Canonical target normalization so slight naming differences converge deterministically.
_TARGET_ALIASES: dict[str, tuple[str, str]] = {
    "logo": ("logo", "Logo"),
    "logos": ("logo", "Logo"),
    "brand_logo": ("logo", "Logo"),
    "music": ("music", "Music"),
    "bg_music": ("music", "Music"),
    "background_music": ("music", "Music"),
    "audio": ("music", "Music"),
    "soundtrack": ("music", "Music"),
    "caption": ("caption", "Caption"),
    "captions": ("caption", "Caption"),
    "offer_date": ("caption", "Caption"),
    "end_card": ("end_card", "End card"),
    "endcard": ("end_card", "End card"),
    "end_screen": ("end_card", "End card"),
    "outro": ("end_card", "End card"),
    "subtitle": ("subtitles", "Subtitles"),
    "subtitles": ("subtitles", "Subtitles"),
    "voiceover": ("voiceover", "Voiceover"),
    "vo": ("voiceover", "Voiceover"),
    "color_grading": ("color_grading", "Color grading"),
    "colour_grading": ("color_grading", "Color grading"),
    "general": ("general", "General"),
    "reel": ("general", "General"),
}


class InvalidSourceReferenceError(ValueError):
    """Raised when an extracted event references a non-existent source message ID."""


def canonicalize_target(target: str, fallback_label: str) -> tuple[str, str]:
    """Normalize target slug and human-readable label."""
    slug = target.strip().lower().replace("-", "_").replace(" ", "_")
    while "__" in slug:
        slug = slug.replace("__", "_")
    slug = slug.strip("_") or "general"

    if slug in _TARGET_ALIASES:
        return _TARGET_ALIASES[slug]

    clean_label = fallback_label.strip() or slug.replace("_", " ").capitalize()
    return slug, clean_label


def validate_source_references(
    messages: list[ParsedMessage],
    extraction: ExtractionResult,
) -> dict[str, ParsedMessage]:
    """Ensure every extracted event links to an actual parsed message."""
    message_by_id = {msg.message_id: msg for msg in messages}
    invalid_ids = [
        ev.source_message_id
        for ev in extraction.events
        if ev.source_message_id not in message_by_id
    ]
    if invalid_ids:
        unique_invalid = ", ".join(dict.fromkeys(invalid_ids))
        raise InvalidSourceReferenceError(
            f"Extraction referenced unknown source_message_id(s): {unique_invalid}"
        )
    return message_by_id


def _normalize_instruction_for_compare(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(text.lower().strip().rstrip(".").split())


def resolve_feedback_state(
    messages: list[ParsedMessage],
    extraction: ExtractionResult,
) -> ResolvedState:
    """Deterministically resolve latest editing intent, flags, and approval state."""
    message_by_id = validate_source_references(messages, extraction)

    # Sort events strictly by chronological source message index, preserving intra-message order.
    indexed_events: list[tuple[int, int, ExtractedEvent]] = [
        (message_by_id[ev.source_message_id].index, pos, ev)
        for pos, ev in enumerate(extraction.events)
    ]
    indexed_events.sort(key=lambda item: (item[0], item[1]))

    approval_records: list[tuple[int, ParsedMessage, ExtractedEvent]] = []
    target_buckets: dict[str, dict] = {}

    for msg_index, _pos, event in indexed_events:
        msg = message_by_id[event.source_message_id]
        canon_target, canon_label = canonicalize_target(event.target, event.target_label)

        if event.event_type == "approval":
            approval_records.append((msg_index, msg, event))
            continue

        if canon_target not in target_buckets:
            target_buckets[canon_target] = {
                "target": canon_target,
                "target_label": canon_label,
                "first_seen_index": msg_index,
                "events": [],
            }
        target_buckets[canon_target]["events"].append((msg_index, msg, event))

    resolved_targets: list[TargetState] = []
    flags: list[FlagItem] = []

    ordered_buckets = sorted(target_buckets.values(), key=lambda b: b["first_seen_index"])

    for bucket in ordered_buckets:
        state, target_flags = _resolve_single_target(bucket)
        resolved_targets.append(state)
        flags.extend(target_flags)

    active_tasks = [t for t in resolved_targets if t.status == "active"]
    withdrawn_targets = [t for t in resolved_targets if t.status == "withdrawn"]
    contradictions = [t for t in resolved_targets if t.status == "contradiction"]
    ambiguities = [t for t in resolved_targets if t.status == "ambiguous"]

    approval_detail, approval_flags = _resolve_approval_state(
        approval_records=approval_records,
        active_tasks=active_tasks,
        contradictions=contradictions,
        ambiguities=ambiguities,
        message_by_id=message_by_id,
    )
    flags.extend(approval_flags)

    needs_human_review = bool(contradictions or ambiguities)

    return ResolvedState(
        targets=resolved_targets,
        active_tasks=active_tasks,
        withdrawn_targets=withdrawn_targets,
        contradictions=contradictions,
        ambiguities=ambiguities,
        approval=approval_detail,
        flags=flags,
        needs_human_review=needs_human_review,
        message_count=len(messages),
    )


def _resolve_single_target(
    bucket: dict,
) -> tuple[TargetState, list[FlagItem]]:
    """Apply deterministic state machine transitions for one editing target."""
    target: str = bucket["target"]
    target_label: str = bucket["target_label"]
    first_seen_index: int = bucket["first_seen_index"]
    events: list[tuple[int, ParsedMessage, ExtractedEvent]] = bucket["events"]

    history: list[TargetHistoryEntry] = []
    status = "active"
    active_instruction: str | None = None
    active_speaker: str | None = None
    withdrawn_summary: str | None = None
    withdrawn_from_instruction: str | None = None
    clarification_question: str | None = None
    conflict_details: str | None = None
    had_revision = False
    had_withdrawal = False
    target_flags: list[FlagItem] = []
    revision_history_notes: list[str] = []

    for _msg_index, msg, event in events:
        history.append(
            TargetHistoryEntry(
                source_message_id=msg.message_id,
                timestamp=msg.timestamp,
                speaker=msg.speaker,
                event_type=event.event_type,
                instruction=event.instruction,
                summary=event.summary,
                quote=event.quote or msg.text,
            )
        )

        ev_type = event.event_type

        if ev_type == "request":
            if not event.instruction or event.requires_clarification:
                # Never invent a missing edit instruction
                status = "ambiguous"
                active_instruction = None
                clarification_question = (
                    event.clarification_question
                    or f"Could you clarify the requested change for {target_label.lower()}?"
                )
                continue

            if active_instruction is not None and status == "active":
                same_instruction = _normalize_instruction_for_compare(
                    active_instruction
                ) == _normalize_instruction_for_compare(event.instruction)
                if same_instruction:
                    continue
                # Two distinct un-reconciled requests on the same target without an explicit
                # revision or withdrawal must be flagged rather than silently guessed.
                speaker_note = (
                    f" ({active_speaker} vs {msg.speaker})"
                    if active_speaker and active_speaker != msg.speaker
                    else ""
                )
                conflict_details = (
                    f"Conflicting instructions{speaker_note}: '{active_instruction}' "
                    f"vs '{event.instruction}'."
                )
                status = "contradiction"
                active_instruction = None
                clarification_question = (
                    event.clarification_question
                    or f"Which instruction should we follow for {target_label.lower()}: "
                    f"'{history[-2].instruction or history[-2].summary}' or '{event.instruction}'?"
                )
            else:
                status = "active"
                active_instruction = event.instruction
                active_speaker = msg.speaker
                clarification_question = None
                conflict_details = None

        elif ev_type == "revision":
            if not event.instruction or event.requires_clarification:
                status = "ambiguous"
                active_instruction = None
                clarification_question = (
                    event.clarification_question
                    or f"What exact revision should be applied to {target_label.lower()}?"
                )
                continue

            prior = active_instruction or "initial request"
            had_revision = True
            revision_history_notes.append(
                f"Replaced '{prior}' with '{event.instruction}' ({msg.timestamp})."
            )
            status = "active"
            active_instruction = event.instruction
            active_speaker = msg.speaker
            clarification_question = None
            conflict_details = None

        elif ev_type == "withdrawal":
            had_withdrawal = True
            withdrawn_from_instruction = active_instruction or withdrawn_from_instruction
            withdrawn_summary = event.summary
            active_instruction = None
            active_speaker = None
            clarification_question = None
            conflict_details = None
            status = "withdrawn"

        elif ev_type == "contradiction":
            prior = active_instruction or (history[-2].summary if len(history) > 1 else None)
            incoming = event.instruction or event.summary
            conflict_details = (
                f"Conflicting feedback: '{prior}' vs '{incoming}'."
                if prior
                else event.summary
            )
            status = "contradiction"
            active_instruction = None
            clarification_question = (
                event.clarification_question
                or f"Please confirm the intended direction for {target_label.lower()} "
                f"due to conflicting instructions."
            )

        elif ev_type == "ambiguous":
            status = "ambiguous"
            active_instruction = None
            clarification_question = (
                event.clarification_question
                or f"Please clarify what specific change you want for {target_label.lower()}."
            )

    source_ids = [h.source_message_id for h in history]

    if status == "withdrawn":
        prior_label = withdrawn_from_instruction or withdrawn_summary or "earlier request"
        withdrawal_msg = history[-1]
        target_flags.append(
            FlagItem(
                target=target,
                target_label=target_label,
                category="resolved_reversal",
                severity="info",
                title=f"{target_label}: Resolved reversal (not an active task)",
                description=(
                    f"Earlier request ({prior_label}) was withdrawn at "
                    f"{withdrawal_msg.timestamp} (\"{withdrawal_msg.quote}\"). "
                    f"Keep {target_label.lower()} unchanged."
                ),
                source_message_ids=source_ids,
                requires_clarification=False,
            )
        )
    elif status == "contradiction":
        target_flags.append(
            FlagItem(
                target=target,
                target_label=target_label,
                category="contradiction",
                severity="action_required",
                title=f"{target_label}: Unresolved contradiction",
                description=(
                    f"{conflict_details or 'Conflicting instructions detected.'} "
                    "Hold edit and clarify with the client before proceeding."
                ),
                source_message_ids=source_ids,
                requires_clarification=True,
            )
        )
    elif status == "ambiguous":
        target_flags.append(
            FlagItem(
                target=target,
                target_label=target_label,
                category="ambiguity",
                severity="action_required",
                title=f"{target_label}: Ambiguous feedback requires clarification",
                description=(
                    f"Feedback is not specific enough to execute safely without guessing. "
                    f"Suggested question: {clarification_question}"
                ),
                source_message_ids=source_ids,
                requires_clarification=True,
            )
        )
    elif had_revision and status == "active":
        target_flags.append(
            FlagItem(
                target=target,
                target_label=target_label,
                category="revision",
                severity="info",
                title=f"{target_label}: Revised instruction applied",
                description=" ".join(revision_history_notes)
                + f" Latest active instruction: {active_instruction}",
                source_message_ids=source_ids,
                requires_clarification=False,
            )
        )

    state = TargetState(
        target=target,
        target_label=target_label,
        first_seen_index=first_seen_index,
        status=status,  # type: ignore[arg-type]
        active_instruction=active_instruction,
        withdrawn_summary=withdrawn_from_instruction or withdrawn_summary,
        clarification_question=clarification_question,
        conflict_details=conflict_details,
        had_revision=had_revision,
        had_withdrawal=had_withdrawal,
        history=history,
    )
    return state, target_flags


def _resolve_approval_state(
    approval_records: list[tuple[int, ParsedMessage, ExtractedEvent]],
    active_tasks: list[TargetState],
    contradictions: list[TargetState],
    ambiguities: list[TargetState],
    message_by_id: dict[str, ParsedMessage],
) -> tuple[ApprovalStatusDetail, list[FlagItem]]:
    """Resolve approval state separately from editing tasks; never grant false final approval."""
    approval_msg_ids = [msg.message_id for _idx, msg, _ev in approval_records]
    pending_labels = [t.target_label for t in active_tasks]
    blocked_labels = [t.target_label for t in contradictions + ambiguities]
    flags: list[FlagItem] = []

    if not approval_records:
        return (
            ApprovalStatusDetail(
                status="not_approved",
                label="Not Approved (Revisions Requested)" if pending_labels or blocked_labels else "Pending Approval",
                is_final_approved=False,
                approval_present=False,
                approval_message_ids=[],
                pending_change_targets=pending_labels + blocked_labels,
                summary=(
                    "No client approval has been given yet."
                    if not (pending_labels or blocked_labels)
                    else "Client has not approved the reel; requested edits or clarifications remain open."
                ),
            ),
            flags,
        )

    latest_approval_index, latest_approval_msg, _latest_ev = approval_records[-1]

    # Identify active/unresolved items introduced at or after the latest approval message
    post_or_same_targets: list[TargetState] = []
    for task in active_tasks + contradictions + ambiguities:
        latest_task_idx = max(message_by_id[h.source_message_id].index for h in task.history)
        if latest_task_idx >= latest_approval_index:
            post_or_same_targets.append(task)

    if contradictions or ambiguities:
        detail = ApprovalStatusDetail(
            status="blocked_needs_clarification",
            label="Not Final Approved — Clarification Required",
            is_final_approved=False,
            approval_present=True,
            approval_message_ids=approval_msg_ids,
            pending_change_targets=pending_labels + blocked_labels,
            summary=(
                f"Approval phrasing appeared at {latest_approval_msg.timestamp}, but unresolved "
                f"contradictions or ambiguities ({', '.join(blocked_labels)}) prevent final approval."
            ),
        )
        for item in post_or_same_targets:
            flags.append(
                FlagItem(
                    target=item.target,
                    target_label=item.target_label,
                    category="approval_conflict",
                    severity="warning",
                    title=f"{item.target_label}: Approval accompanied by unresolved feedback",
                    description=(
                        f"Client mentioned approval at {latest_approval_msg.timestamp}, but "
                        f"{item.target_label.lower()} still needs clarification. Do not treat as final approval."
                    ),
                    source_message_ids=list(
                        dict.fromkeys([latest_approval_msg.message_id] + [h.source_message_id for h in item.history])
                    ),
                    requires_clarification=True,
                )
            )
        return detail, flags

    if active_tasks:
        # Either the approval was accompanied by a new change (e.g. same message or later),
        # or earlier active edits remain pending in the feedback batch.
        flag_targets = post_or_same_targets or active_tasks
        for item in flag_targets:
            if post_or_same_targets:
                desc = (
                    f"Approval at {latest_approval_msg.timestamp} was accompanied by an additional "
                    f"change ({item.active_instruction}). Treat the requested change as pending and "
                    "do not claim unconditional final approval."
                )
            else:
                desc = (
                    f"Approval appeared at {latest_approval_msg.timestamp}, while earlier requested "
                    f"changes ({item.active_instruction}) remain open. Confirm pending edits before final sign-off."
                )
            flags.append(
                FlagItem(
                    target=item.target,
                    target_label=item.target_label,
                    category="approval_conflict",
                    severity="warning",
                    title=f"{item.target_label}: Approval accompanied by pending change",
                    description=desc,
                    source_message_ids=list(
                        dict.fromkeys([latest_approval_msg.message_id] + [h.source_message_id for h in item.history])
                    ),
                    requires_clarification=False,
                )
            )

        return (
            ApprovalStatusDetail(
                status="conditional_pending_changes",
                label="Conditional Approval — Pending Requested Changes",
                is_final_approved=False,
                approval_present=True,
                approval_message_ids=approval_msg_ids,
                pending_change_targets=pending_labels,
                summary=(
                    f"Client signaled conditional approval at {latest_approval_msg.timestamp}, "
                    f"but {len(active_tasks)} requested change(s) remain pending "
                    f"({', '.join(pending_labels)}). Final approval is NOT complete."
                ),
            ),
            flags,
        )

    # Approval present and zero active edits, contradictions, or ambiguities remain
    return (
        ApprovalStatusDetail(
            status="approved",
            label="Approved (Final)",
            is_final_approved=True,
            approval_present=True,
            approval_message_ids=approval_msg_ids,
            pending_change_targets=[],
            summary=f"Client gave unconditional approval at {latest_approval_msg.timestamp} with no remaining pending changes.",
        ),
        flags,
    )
