"""Deterministic response generator producing editor changes, client reply, and summary from ResolvedState."""

from __future__ import annotations

from app.schemas import (
    AnalyzeResponse,
    EditorChangeItem,
    ExecutionMode,
    ParsedMessage,
    ProviderMetadata,
    ResolvedState,
    SummaryCounts,
    TargetState,
)


def _format_sentence(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        return cleaned
    cleaned = cleaned[0].upper() + cleaned[1:]
    if cleaned[-1] not in ".!?":
        cleaned += "."
    return cleaned


def _format_withdrawn_instruction(target: TargetState) -> str:
    label_lower = target.target_label.lower()
    raw_summary = (target.withdrawn_summary or "").strip().rstrip(".")
    lower_summary = raw_summary.lower()

    if target.target == "music" and any(
        kw in lower_summary for kw in ("loud", "volume", "quieter", "lower", "reduce")
    ):
        return "Keep music unchanged; the earlier volume-reduction request was withdrawn."

    if raw_summary:
        desc = raw_summary[0].lower() + raw_summary[1:] if len(raw_summary) > 1 else raw_summary.lower()
        return f"Keep {label_lower} unchanged; the earlier request ({desc}) was withdrawn."

    return f"Keep {label_lower} unchanged; the earlier request was withdrawn."


def build_editor_changes(resolved: ResolvedState) -> list[EditorChangeItem]:
    """Build the numbered consolidated editor change list strictly from ResolvedState.

    Active tasks appear as actionable items with full source provenance.
    Withdrawn targets appear as explicit non-actionable 'keep unchanged' notes so
    the editor does not act on cancelled requests.
    Contradictions and ambiguities are never turned into guessed edits.
    """
    items: list[EditorChangeItem] = []

    for target in resolved.targets:
        source_ids = list(dict.fromkeys(h.source_message_id for h in target.history))
        latest_entry = target.history[-1] if target.history else None

        if target.status == "active" and target.active_instruction and not target.needs_human_review:
            # Find the entry carrying the latest active instruction for accurate provenance.
            active_entry = latest_entry
            for entry in reversed(target.history):
                if entry.event_type in ("request", "revision") and entry.instruction:
                    active_entry = entry
                    break

            items.append(
                EditorChangeItem(
                    number=len(items) + 1,
                    target=target.target,
                    target_label=target.target_label,
                    instruction=_format_sentence(target.active_instruction),
                    status="active",
                    action_required=True,
                    source_message_ids=source_ids,
                    primary_source_message_id=active_entry.source_message_id if active_entry else None,
                    original_text=active_entry.quote if active_entry else None,
                    speaker=active_entry.speaker if active_entry else None,
                    speaker_role=active_entry.speaker_role if active_entry else "unknown",
                    timestamp=active_entry.timestamp if active_entry else None,
                    content_version=target.content_version,
                    supersedes_message_ids=target.superseded_message_ids,
                    confidence=target.confidence,
                    needs_human_review=target.needs_human_review,
                )
            )
        elif target.status == "completed":
            items.append(
                EditorChangeItem(
                    number=len(items) + 1,
                    target=target.target,
                    target_label=target.target_label,
                    instruction=_format_sentence(
                        f"Client confirmed completed: {target.withdrawn_summary or target.active_instruction or target.target_label}"
                    ),
                    status="completed",
                    action_required=False,
                    source_message_ids=source_ids,
                    primary_source_message_id=latest_entry.source_message_id if latest_entry else None,
                    original_text=latest_entry.quote if latest_entry else None,
                    speaker=latest_entry.speaker if latest_entry else None,
                    speaker_role=latest_entry.speaker_role if latest_entry else "unknown",
                    timestamp=latest_entry.timestamp if latest_entry else None,
                    content_version=target.content_version,
                    supersedes_message_ids=target.superseded_message_ids,
                    confidence=target.confidence,
                    needs_human_review=False,
                )
            )
        elif target.status == "withdrawn":
            items.append(
                EditorChangeItem(
                    number=len(items) + 1,
                    target=target.target,
                    target_label=target.target_label,
                    instruction=_format_withdrawn_instruction(target),
                    status="withdrawn",
                    action_required=False,
                    source_message_ids=source_ids,
                    primary_source_message_id=latest_entry.source_message_id if latest_entry else None,
                    original_text=latest_entry.quote if latest_entry else None,
                    speaker=latest_entry.speaker if latest_entry else None,
                    speaker_role=latest_entry.speaker_role if latest_entry else "unknown",
                    timestamp=latest_entry.timestamp if latest_entry else None,
                    content_version=target.content_version,
                    supersedes_message_ids=target.superseded_message_ids,
                    confidence=target.confidence,
                    needs_human_review=target.needs_human_review,
                )
            )

    return items


def _strip_trailing_period(text: str) -> str:
    return text.strip().rstrip(".")


def build_client_reply(resolved: ResolvedState) -> str:
    """Generate a polite, accurate client confirmation message from ResolvedState.

    Never claims requested edits are already completed or that final approval exists
    when pending changes, version boundaries, authority gaps, or unresolved questions remain.
    """
    active = resolved.active_tasks
    withdrawn = resolved.withdrawn_targets
    needs_clarification = resolved.contradictions + resolved.ambiguities
    approval = resolved.approval

    # Case 1: Pure final approval with zero pending changes, questions, or review blockers
    if approval.is_final_approved and not active and not needs_clarification:
        version_note = f" for {approval.approved_version}" if approval.approved_version else ""
        if withdrawn:
            kept = ", ".join(t.target_label.lower() for t in withdrawn)
            return (
                f"Thanks for confirming! We've noted your final approval{version_note} and will keep "
                f"the {kept} as is with no further edits."
            )
        return (
            f"Thanks for confirming! Your final approval{version_note} is noted, and we're ready "
            "to lock this cut."
        )

    parts: list[str] = ["Thanks for the feedback!"]

    if active:
        action_clauses = []
        for t in active:
            inst = _strip_trailing_period(t.active_instruction or "")
            if inst:
                action_clauses.append(inst[0].lower() + inst[1:] if len(inst) > 1 else inst.lower())
        if len(action_clauses) == 1:
            parts.append(f"We've noted your request to {action_clauses[0]}.")
        else:
            joined = "; ".join(action_clauses)
            parts.append(f"We've noted these requested updates: {joined}.")

    if withdrawn:
        kept_items = ", ".join(t.target_label.lower() for t in withdrawn)
        parts.append(f"We'll keep the {kept_items} unchanged as requested.")

    if needs_clarification:
        questions = [
            t.clarification_question or f"Please clarify the update for {t.target_label.lower()}."
            for t in needs_clarification
        ]
        if len(questions) == 1:
            parts.append(f"Before we proceed on the remaining item, could you clarify: {questions[0]}")
        else:
            numbered = " ".join(f"({idx}) {q}" for idx, q in enumerate(questions, start=1))
            parts.append(
                f"Before we proceed on the {len(questions)} remaining items, could you clarify: {numbered}"
            )

    if approval.version_boundary_blocked:
        if approval.approved_version and approval.latest_version:
            parts.append(
                f"We've noted approval for {approval.approved_version}, and will need your separate "
                f"confirmation before locking {approval.latest_version}."
            )
        else:
            parts.append("Could you confirm which version of the cut you're approving?")
    elif approval.authority_uncertain:
        parts.append("Could the main client contact please confirm final approval so we can lock this cut?")
    elif approval.status == "conditional_approval":
        parts.append(
            "Since there are still pending edits, we'll apply these changes and share the updated reel for your final approval."
        )
    elif approval.status == "approval_withdrawn":
        parts.append(
            "We've paused final approval and will share the updated reel for fresh confirmation once these edits are applied."
        )
    elif approval.status in ("conflicting_instructions", "unresolved_ambiguous"):
        parts.append(
            "Once you confirm the unclear items above, we'll update the reel and send it back for your final approval."
        )
    elif active and not needs_clarification:
        parts.append("We'll share the updated cut for your review once these edits are applied.")
    elif not active and not needs_clarification and withdrawn:
        parts.append("No edits are queued right now—let us know when you'd like to give final approval.")

    return " ".join(parts)


def build_summary_counts(resolved: ResolvedState) -> SummaryCounts:
    """Compute summary counts directly from resolved state."""
    return SummaryCounts(
        total_messages=resolved.message_count,
        active_changes=len(resolved.active_tasks),
        withdrawn_requests=len(resolved.withdrawn_targets),
        revisions=sum(1 for t in resolved.targets if t.had_revision),
        contradictions=len(resolved.contradictions),
        ambiguities=len(resolved.ambiguities),
        human_review_flags=sum(1 for f in resolved.flags if f.requires_clarification),
        total_flags=len(resolved.flags),
    )


def build_analyze_response(
    *,
    resolved: ResolvedState,
    parsed_messages: list[ParsedMessage],
    mode: ExecutionMode,
    model_name: str,
    prompt_version: str,
    provider_metadata: ProviderMetadata | None = None,
) -> AnalyzeResponse:
    """Assemble the complete API response from resolved deterministic state."""
    editor_changes = build_editor_changes(resolved)
    client_reply = build_client_reply(resolved)
    summary = build_summary_counts(resolved)

    return AnalyzeResponse(
        analysis_status="needs_human_review" if resolved.needs_human_review else "resolved",
        mode=mode,
        is_demo=(mode == "demo"),
        model_name=model_name,
        prompt_version=prompt_version,
        editor_changes=editor_changes,
        client_reply=client_reply,
        flags=resolved.flags,
        approval_status=resolved.approval,
        message_count=resolved.message_count,
        needs_human_review=resolved.needs_human_review,
        human_review_reasons=resolved.human_review_reasons,
        detected_versions=resolved.detected_versions,
        summary=summary,
        parsed_messages=parsed_messages,
        resolved_targets=resolved.targets,
        provider_metadata=provider_metadata,
    )
