"""Deterministic response generator producing editor changes, client reply, and summary from ResolvedState."""

from __future__ import annotations

from app.schemas import (
    AnalyzeResponse,
    EditorChangeItem,
    ExecutionMode,
    ParsedMessage,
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
        # Lowercase first character unless acronym
        desc = raw_summary[0].lower() + raw_summary[1:] if len(raw_summary) > 1 else raw_summary.lower()
        return f"Keep {label_lower} unchanged; the earlier request ({desc}) was withdrawn."

    return f"Keep {label_lower} unchanged; the earlier request was withdrawn."


def build_editor_changes(resolved: ResolvedState) -> list[EditorChangeItem]:
    """Build the numbered consolidated editor change list strictly from ResolvedState.

    Active tasks appear as actionable items. Withdrawn targets appear as explicit
    non-actionable 'keep unchanged' notes so the editor does not act on cancelled requests.
    Contradictions and ambiguities are never turned into guessed edits.
    """
    items: list[EditorChangeItem] = []

    for target in resolved.targets:
        source_ids = [h.source_message_id for h in target.history]

        if target.status == "active" and target.active_instruction:
            items.append(
                EditorChangeItem(
                    number=len(items) + 1,
                    target=target.target,
                    target_label=target.target_label,
                    instruction=_format_sentence(target.active_instruction),
                    status="active",
                    action_required=True,
                    source_message_ids=source_ids,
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
                )
            )

    return items


def _strip_trailing_period(text: str) -> str:
    return text.strip().rstrip(".")


def build_client_reply(resolved: ResolvedState) -> str:
    """Generate a polite, accurate client confirmation message from ResolvedState.

    Never claims requested edits are already completed or that final approval exists
    when pending changes or unresolved questions remain.
    """
    active = resolved.active_tasks
    withdrawn = resolved.withdrawn_targets
    needs_clarification = resolved.contradictions + resolved.ambiguities

    # Case 1: Pure final approval with zero pending changes or questions
    if resolved.approval.is_final_approved and not active and not needs_clarification:
        if withdrawn:
            kept = ", ".join(t.target_label.lower() for t in withdrawn)
            return (
                f"Thanks for confirming! We've noted your final approval and will keep the {kept} "
                "as is with no further edits."
            )
        return "Thanks for confirming! Your final approval is noted, and we're ready to lock this cut."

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
        parts.append("Before we proceed on the remaining item(s), could you clarify: " + " ".join(questions))

    if resolved.approval.status == "conditional_pending_changes":
        parts.append(
            "Since there are still pending edits, we'll apply these changes and share the updated reel for your final approval."
        )
    elif resolved.approval.status == "blocked_needs_clarification":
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
        total_flags=len(resolved.flags),
    )


def build_analyze_response(
    *,
    resolved: ResolvedState,
    parsed_messages: list[ParsedMessage],
    mode: ExecutionMode,
    model_name: str,
    prompt_version: str,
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
        summary=summary,
        parsed_messages=parsed_messages,
        resolved_targets=resolved.targets,
    )
