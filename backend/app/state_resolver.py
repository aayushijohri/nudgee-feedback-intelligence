"""Deterministic state resolver: LLM interprets messages; code resolves latest client intent.

This module has zero dependency on Gemini, Groq, or any LLM client and can be tested independently.
"""

from __future__ import annotations

from app.schemas import (
    ApprovalState,
    ApprovalStatusDetail,
    ExtractedEvent,
    ExtractionResult,
    FlagItem,
    ParsedMessage,
    ResolutionKind,
    ResolvedState,
    SpeakerRole,
    TargetHistoryEntry,
    TargetState,
)

LOW_CONFIDENCE_THRESHOLD = 0.70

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
    "background": ("background", "Background"),
    "bg": ("background", "Background"),
    "backdrop": ("background", "Background"),
    "heading": ("heading", "Heading"),
    "middle_section": ("middle_section", "Middle section"),
    "cta": ("cta", "CTA"),
    "intro": ("intro", "Intro"),
    "pacing": ("pacing", "Pacing"),
    "text_overlay": ("text_overlay", "Text overlay"),
    "thumbnail": ("thumbnail", "Thumbnail"),
    "footage": ("footage", "Footage"),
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


def _version_sort_key(version: str | None) -> int:
    if not version:
        return -1
    digits = "".join(ch for ch in version if ch.isdigit())
    return int(digits) if digits else -1


def _resolve_event_version(
    event: ExtractedEvent,
    msg: ParsedMessage,
    active_thread_version: str | None,
) -> tuple[str | None, bool]:
    """Return (effective_version, is_explicit) for an event.

    Uses explicit event version first, then explicit message version,
    then inherits the latest established thread version (while marking it implicit).
    Never fabricates a version when no version exists in the transcript.
    """
    if event.content_version:
        return event.content_version, True
    if msg.content_version:
        return msg.content_version, True
    return active_thread_version, False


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

    # Collect all explicit versions mentioned anywhere in messages or extracted events.
    detected_versions: list[str] = []
    for msg in messages:
        if msg.content_version and msg.content_version not in detected_versions:
            detected_versions.append(msg.content_version)
    for _idx, _pos, ev in indexed_events:
        if ev.content_version and ev.content_version not in detected_versions:
            detected_versions.append(ev.content_version)
    detected_versions.sort(key=_version_sort_key)
    latest_version: str | None = detected_versions[-1] if detected_versions else None
    is_multi_version = len(detected_versions) > 1

    # Track active thread version chronologically as events arrive.
    running_version: str | None = None
    approval_records: list[tuple[int, ParsedMessage, ExtractedEvent, str | None]] = []
    approval_withdrawals: list[tuple[int, ParsedMessage, ExtractedEvent, str | None]] = []
    completion_records: list[tuple[int, ParsedMessage, ExtractedEvent, str | None]] = []
    target_buckets: dict[tuple[str, str | None], dict] = {}
    all_change_events: list[tuple[int, ParsedMessage, ExtractedEvent, str | None]] = []
    resolved_events: list[tuple[int, ParsedMessage, ExtractedEvent, str | None]] = []

    for msg_index, _pos, event in indexed_events:
        msg = message_by_id[event.source_message_id]
        eff_version, is_explicit = _resolve_event_version(event, msg, running_version)
        if is_explicit and eff_version:
            running_version = eff_version

        resolved_events.append((msg_index, msg, event, eff_version))

        if event.event_type == "non_feedback":
            continue

        canon_target, canon_label = canonicalize_target(event.target, event.target_label)

        if event.event_type == "approval":
            approval_records.append((msg_index, msg, event, eff_version))
            continue

        if event.event_type == "approval_withdrawal":
            approval_withdrawals.append((msg_index, msg, event, eff_version))
            continue

        # Case 18 safeguard: a publication hold on `general` is an approval/publication hold,
        # never an edit withdrawal (so approval cannot remain final=True).
        if event.event_type == "withdrawal" and canon_target == "general":
            hold_text = f"{event.quote or ''} {event.summary or ''} {msg.text}".lower()
            if any(
                phrase in hold_text
                for phrase in (
                    "do not publish",
                    "don't publish",
                    "dont publish",
                    "not publish yet",
                    "hold publishing",
                    "do not post",
                    "don't post",
                    "dont post",
                    "hold off on publishing",
                )
            ):
                approval_withdrawals.append((msg_index, msg, event, eff_version))
                continue

        if event.event_type == "completion":
            completion_records.append((msg_index, msg, event, eff_version))
            continue

        all_change_events.append((msg_index, msg, event, eff_version))

        # Scope buckets by (canonical_target, content_version) in multi-version threads so
        # instructions on v1 (e.g. black background) and v2 (e.g. white background) never
        # collide or falsely contradict each other.
        bucket_version = eff_version if is_multi_version else None
        bucket_key = (canon_target, bucket_version)
        if bucket_key not in target_buckets:
            target_buckets[bucket_key] = {
                "target": canon_target,
                "target_label": canon_label,
                "content_version": eff_version,
                "first_seen_index": msg_index,
                "events": [],
            }
        target_buckets[bucket_key]["events"].append((msg_index, msg, event, eff_version))

    resolved_targets: list[TargetState] = []
    flags: list[FlagItem] = []

    ordered_buckets = sorted(target_buckets.values(), key=lambda b: b["first_seen_index"])

    for bucket in ordered_buckets:
        state, target_flags = _resolve_single_target(bucket)
        resolved_targets.append(state)
        flags.extend(target_flags)

    # Apply authorized client-confirmed `completion` events to prior active edits on the same version.
    # Never fabricate completion from agency/editor/unknown speakers.
    for comp_idx, comp_msg, comp_ev, comp_ver in completion_records:
        if not comp_msg.has_approval_authority:
            continue
        comp_target, _ = canonicalize_target(comp_ev.target, comp_ev.target_label)
        for idx, t in enumerate(resolved_targets):
            if t.status != "active":
                continue
            latest_task_idx = max(message_by_id[h.source_message_id].index for h in t.history)
            if latest_task_idx > comp_idx:
                continue
            same_ver = (comp_ver is None or t.content_version is None or comp_ver == t.content_version)
            target_match = (comp_target == "general" or comp_target == t.target)
            if same_ver and target_match:
                new_history = list(t.history) + [
                    TargetHistoryEntry(
                        source_message_id=comp_msg.message_id,
                        timestamp=comp_msg.timestamp,
                        speaker=comp_msg.speaker,
                        speaker_role=comp_msg.speaker_role,
                        has_approval_authority=comp_msg.has_approval_authority,
                        content_version=comp_ver or t.content_version,
                        event_type="completion",
                        instruction=None,
                        summary=comp_ev.summary,
                        quote=comp_ev.quote or comp_msg.text,
                        confidence=comp_ev.confidence,
                    )
                ]
                resolved_targets[idx] = t.model_copy(
                    update={
                        "status": "completed",
                        "withdrawn_summary": t.active_instruction,
                        "history": new_history,
                    }
                )

    # Deduplicate review flags: if a target is already flagged `ambiguity` covering msg_id,
    # avoid emitting a redundant `unclear_reference` flag for the exact same (target, msg_id)
    # so `human_review_flags` stays aligned with distinct ambiguous items.
    ambiguous_covered_pairs: set[tuple[str, str]] = {
        (f.target, mid)
        for f in flags
        if f.category == "ambiguity"
        for mid in f.source_message_ids
    }

    # Flag low-confidence events or unclear back-references even on active targets.
    human_review_reasons: list[str] = []
    for _msg_index, msg, event, eff_version in resolved_events:
        if event.event_type == "non_feedback":
            continue
        canon_target, canon_label = canonicalize_target(event.target, event.target_label)
        if event.confidence is not None and event.confidence < LOW_CONFIDENCE_THRESHOLD:
            flags.append(
                FlagItem(
                    target=canon_target,
                    target_label=canon_label,
                    category="low_confidence",
                    severity="warning",
                    title=f"{canon_label}: Low-confidence extraction ({int(event.confidence * 100)}%)",
                    description=(
                        f"Extractor reported confidence {event.confidence:.2f} for {msg.message_id} "
                        f"(\"{msg.text[:120]}\"). Verify interpretation before applying."
                    ),
                    source_message_ids=[msg.message_id],
                    content_version=eff_version,
                    requires_clarification=True,
                )
            )
            reason = f"Low-confidence extraction on {canon_label} ({msg.message_id})."
            if reason not in human_review_reasons:
                human_review_reasons.append(reason)
        if event.unclear_reference and (canon_target, msg.message_id) not in ambiguous_covered_pairs:
            flags.append(
                FlagItem(
                    target=canon_target,
                    target_label=canon_label,
                    category="unclear_reference",
                    severity="action_required",
                    title=f"{canon_label}: Unclear reference to earlier message",
                    description=(
                        f"Message {msg.message_id} references an earlier item without clear target "
                        f"grounding (\"{msg.text[:120]}\"). Confirm with the client."
                    ),
                    source_message_ids=[msg.message_id],
                    content_version=eff_version,
                    requires_clarification=True,
                )
            )
            reason = f"Unclear reference in {msg.message_id}."
            if reason not in human_review_reasons:
                human_review_reasons.append(reason)

    active_tasks = [t for t in resolved_targets if t.status == "active"]
    withdrawn_targets = [t for t in resolved_targets if t.status == "withdrawn"]
    contradictions = [t for t in resolved_targets if t.status == "contradiction"]
    ambiguities = [t for t in resolved_targets if t.status == "ambiguous"]

    approval_detail, approval_flags = _resolve_approval_state(
        approval_records=approval_records,
        approval_withdrawals=approval_withdrawals,
        active_tasks=active_tasks,
        contradictions=contradictions,
        ambiguities=ambiguities,
        message_by_id=message_by_id,
        detected_versions=detected_versions,
        latest_version=latest_version,
        is_multi_version=is_multi_version,
    )
    flags.extend(approval_flags)

    if contradictions:
        human_review_reasons.append(
            f"Unresolved contradiction(s) on: {', '.join(t.target_label for t in contradictions)}."
        )
    if ambiguities:
        human_review_reasons.append(
            f"Ambiguous instruction(s) on: {', '.join(t.target_label for t in ambiguities)}."
        )
    if approval_detail.authority_uncertain:
        human_review_reasons.append("Approval came from a speaker without confirmed client authority.")
    if approval_detail.version_boundary_blocked:
        human_review_reasons.append(
            f"Approval was for {approval_detail.approved_version or 'an earlier version'}, "
            f"not latest version {approval_detail.latest_version}."
        )
    if any(f.category == "missing_version" for f in approval_flags):
        human_review_reasons.append("Approval did not specify which content version it applies to.")
    if approval_detail.status == "unresolved_ambiguous" and not (
        contradictions or ambiguities or approval_detail.authority_uncertain or approval_detail.version_boundary_blocked
    ):
        human_review_reasons.append("Approval intent is ambiguous and requires human confirmation.")

    needs_human_review = bool(
        human_review_reasons
        or contradictions
        or ambiguities
        or any(f.requires_clarification for f in flags)
    )

    return ResolvedState(
        targets=resolved_targets,
        active_tasks=active_tasks,
        withdrawn_targets=withdrawn_targets,
        contradictions=contradictions,
        ambiguities=ambiguities,
        approval=approval_detail,
        flags=flags,
        detected_versions=detected_versions,
        needs_human_review=needs_human_review,
        human_review_reasons=human_review_reasons,
        message_count=len(messages),
    )


def _resolve_single_target(
    bucket: dict,
) -> tuple[TargetState, list[FlagItem]]:
    """Apply deterministic state machine transitions for one editing target."""
    target: str = bucket["target"]
    target_label: str = bucket["target_label"]
    first_seen_index: int = bucket["first_seen_index"]
    events: list[tuple[int, ParsedMessage, ExtractedEvent, str | None]] = bucket["events"]

    history: list[TargetHistoryEntry] = []
    status = "active"
    resolution_kind: ResolutionKind | None = None
    active_instruction: str | None = None
    active_speaker: str | None = None
    active_role: SpeakerRole = "unknown"
    active_msg_id: str | None = None
    active_version: str | None = None
    active_confidence: float | None = None
    withdrawn_summary: str | None = None
    withdrawn_from_instruction: str | None = None
    clarification_question: str | None = None
    conflict_details: str | None = None
    had_revision = False
    had_withdrawal = False
    superseded_message_ids: list[str] = []
    target_flags: list[FlagItem] = []
    revision_history_notes: list[str] = []
    needs_human_review = False

    for _msg_index, msg, event, eff_version in events:
        entry = TargetHistoryEntry(
            source_message_id=msg.message_id,
            timestamp=msg.timestamp,
            speaker=msg.speaker,
            speaker_role=msg.speaker_role,
            has_approval_authority=msg.has_approval_authority,
            content_version=eff_version,
            event_type=event.event_type,
            instruction=event.instruction,
            summary=event.summary,
            quote=event.quote or msg.text,
            confidence=event.confidence,
        )
        history.append(entry)

        ev_type = event.event_type
        if event.confidence is not None and event.confidence < LOW_CONFIDENCE_THRESHOLD:
            needs_human_review = True
        if event.unclear_reference:
            needs_human_review = True

        if ev_type == "request":
            if (
                not event.instruction
                or event.requires_clarification
                or event.unclear_reference
                or (event.confidence is not None and event.confidence < LOW_CONFIDENCE_THRESHOLD)
            ):
                status = "ambiguous"
                resolution_kind = "ambiguous_instruction"
                active_instruction = None
                needs_human_review = True
                if event.clarification_question:
                    clarification_question = event.clarification_question
                elif event.unclear_reference:
                    clarification_question = (
                        f"Which specific {target_label.lower()} should we update for "
                        f"\"{event.instruction or msg.text}\"?"
                    )
                else:
                    clarification_question = (
                        f"Could you clarify the requested change for {target_label.lower()} "
                        f"(\"{event.instruction or msg.text}\")?"
                    )
                continue

            if active_instruction is not None and status == "active":
                same_instruction = _normalize_instruction_for_compare(
                    active_instruction
                ) == _normalize_instruction_for_compare(event.instruction)
                if same_instruction:
                    # Repeated identical instruction — preserve history without false contradiction.
                    continue

                # Case 3 safeguard: "Keep the original <target>." / "Keep <target> as is"
                # after an active edit request is a reversal/withdrawal, never a new active edit.
                raw_text = f"{event.quote or ''} {event.instruction or ''} {msg.text}".lower()
                is_keep_original = any(
                    cue in raw_text
                    for cue in (
                        "keep the original",
                        "keep original",
                        "keep it as is",
                        "keep as is",
                        "leave it as is",
                        "same rehne do",
                        "original rehne do",
                        "do not alter",
                        "don't alter",
                        "don't change",
                        "do not change",
                    )
                )
                if is_keep_original:
                    if active_msg_id and active_msg_id != msg.message_id:
                        superseded_message_ids.append(active_msg_id)
                        for prev in history[:-1]:
                            if prev.source_message_id == active_msg_id and prev.superseded_by_message_id is None:
                                prev.superseded_by_message_id = msg.message_id
                    had_withdrawal = True
                    withdrawn_from_instruction = active_instruction or withdrawn_from_instruction
                    withdrawn_summary = event.summary
                    active_instruction = None
                    active_speaker = None
                    active_role = "unknown"
                    active_msg_id = None
                    active_version = eff_version
                    active_confidence = event.confidence
                    clarification_question = None
                    conflict_details = None
                    status = "withdrawn"
                    resolution_kind = "explicit_reversal"
                    continue

                same_authorized_client = (
                    msg.has_approval_authority
                    and msg.speaker_role == "client"
                    and active_role == "client"
                    and active_speaker == msg.speaker
                )
                client_overrides_non_client = (
                    msg.has_approval_authority
                    and msg.speaker_role == "client"
                    and active_role != "client"
                )
                same_version = eff_version == active_version

                if (same_authorized_client or client_overrides_non_client) and same_version:
                    # Same authorized client updating the same target on the same version,
                    # OR an authorized client overriding a non-client (agency/editor/unknown) suggestion:
                    # treat chronologically as supersession/revision, preserving provenance.
                    if active_msg_id and active_msg_id != msg.message_id:
                        superseded_message_ids.append(active_msg_id)
                        for prev in history[:-1]:
                            if prev.source_message_id == active_msg_id and prev.superseded_by_message_id is None:
                                prev.superseded_by_message_id = msg.message_id

                    prior = active_instruction
                    had_revision = True
                    resolution_kind = "normal_revision"
                    revision_history_notes.append(
                        f"Replaced '{prior}' with '{event.instruction}' ({msg.timestamp})."
                    )
                    status = "active"
                    active_instruction = event.instruction
                    active_speaker = msg.speaker
                    active_role = msg.speaker_role
                    active_msg_id = msg.message_id
                    active_version = eff_version
                    active_confidence = event.confidence
                    clarification_question = None
                    conflict_details = None
                    continue

                speaker_note = (
                    f" ({active_speaker} [{active_role}] vs {msg.speaker} [{msg.speaker_role}])"
                    if active_speaker and active_speaker != msg.speaker
                    else ""
                )
                conflict_details = (
                    f"Conflicting instructions{speaker_note}: '{active_instruction}' "
                    f"vs '{event.instruction}'."
                )
                status = "contradiction"
                resolution_kind = "unresolved_conflict"
                active_instruction = None
                needs_human_review = True
                clarification_question = (
                    event.clarification_question
                    or f"Which instruction should we follow for {target_label.lower()}: "
                    f"'{history[-2].instruction or history[-2].summary}' or '{event.instruction}'?"
                )
            elif status == "contradiction":
                # Do NOT let one stakeholder's repeated request silently clear an existing contradiction.
                conflict_speakers = sorted({h.speaker for h in history if h.event_type in ("request", "revision", "contradiction")})
                if conflict_details:
                    conflict_details = (
                        f"{conflict_details} Additional instruction from {msg.speaker} "
                        f"[{msg.speaker_role}] ({msg.message_id}): '{event.instruction}'."
                    )
                else:
                    conflict_details = (
                        f"Conflicting instructions across {', '.join(conflict_speakers)}: "
                        f"latest from {msg.speaker} is '{event.instruction}'."
                    )
                active_instruction = None
                needs_human_review = True
                clarification_question = (
                    event.clarification_question
                    or f"Unresolved conflict between {', '.join(conflict_speakers)} on "
                    f"{target_label.lower()}. Please confirm which instruction to follow."
                )
            else:
                status = "active"
                resolution_kind = "active_request"
                active_instruction = event.instruction
                active_speaker = msg.speaker
                active_role = msg.speaker_role
                active_msg_id = msg.message_id
                active_version = eff_version
                active_confidence = event.confidence
                clarification_question = None
                conflict_details = None
                needs_human_review = False

        elif ev_type == "revision":
            if (
                not event.instruction
                or event.requires_clarification
                or event.unclear_reference
                or (event.confidence is not None and event.confidence < LOW_CONFIDENCE_THRESHOLD)
            ):
                status = "ambiguous"
                resolution_kind = "ambiguous_instruction"
                active_instruction = None
                needs_human_review = True
                if event.clarification_question:
                    clarification_question = event.clarification_question
                elif event.unclear_reference:
                    clarification_question = (
                        f"Which specific {target_label.lower()} should this revision apply to "
                        f"(\"{event.instruction or msg.text}\")?"
                    )
                else:
                    clarification_question = (
                        f"What exact revision should be applied to {target_label.lower()} "
                        f"(\"{event.instruction or msg.text}\")?"
                    )
                continue

            # Check existing authority metadata without inventing a peer hierarchy:
            # - Same speaker may supersede chronologically.
            # - A speaker with approval authority (client) may supersede a non-authorized speaker (agency/editor/unknown).
            # - Two different speakers at equal authority (e.g. Marketing Manager vs Brand Manager)
            #   MUST NOT silently overwrite each other by recency — flag a genuine contradiction.
            prior_entries = [h for h in history[:-1] if h.event_type in ("request", "revision", "contradiction")]
            strictly_higher_authority = (
                msg.has_approval_authority
                and bool(prior_entries)
                and all(not h.has_approval_authority for h in prior_entries)
            )
            different_peer_active = (
                status == "active"
                and active_instruction is not None
                and active_speaker is not None
                and active_speaker != msg.speaker
                and not (msg.has_approval_authority and active_role != "client")
            )
            unresolved_peer_conflict = (
                status == "contradiction"
                and not strictly_higher_authority
            )

            if different_peer_active or unresolved_peer_conflict:
                prior_label = active_instruction or (
                    prior_entries[-1].instruction or prior_entries[-1].summary if prior_entries else "earlier instruction"
                )
                conflict_speakers = sorted({h.speaker for h in history if h.event_type in ("request", "revision", "contradiction")})
                if status == "contradiction" and conflict_details:
                    conflict_details = (
                        f"{conflict_details} Additional instruction from {msg.speaker} "
                        f"[{msg.speaker_role}] ({msg.message_id}): '{event.instruction}'."
                    )
                else:
                    conflict_details = (
                        f"Conflicting instructions ({' vs '.join(conflict_speakers)}): "
                        f"'{prior_label}' vs '{event.instruction}'."
                    )
                status = "contradiction"
                resolution_kind = "genuine_contradiction"
                active_instruction = None
                needs_human_review = True
                clarification_question = (
                    event.clarification_question
                    or f"Unresolved conflict between {', '.join(conflict_speakers)} on "
                    f"{target_label.lower()}. Please confirm which instruction to follow."
                )
                continue

            # Case 3 safeguard: if an LLM emits "Keep the original <target>." as a `revision`
            # rather than `withdrawal`, treat it as an explicit withdrawal (no active edit).
            rev_raw_text = f"{event.quote or ''} {event.instruction or ''} {msg.text}".lower()
            if status == "active" and active_instruction is not None and any(
                cue in rev_raw_text
                for cue in (
                    "keep the original",
                    "keep original",
                    "keep it as is",
                    "keep as is",
                    "leave it as is",
                    "same rehne do",
                    "original rehne do",
                    "do not alter",
                    "don't alter",
                    "don't change",
                    "do not change",
                )
            ):
                if active_msg_id and active_msg_id != msg.message_id:
                    superseded_message_ids.append(active_msg_id)
                    for prev in history[:-1]:
                        if prev.source_message_id == active_msg_id and prev.superseded_by_message_id is None:
                            prev.superseded_by_message_id = msg.message_id
                had_withdrawal = True
                withdrawn_from_instruction = active_instruction or withdrawn_from_instruction
                withdrawn_summary = event.summary
                active_instruction = None
                active_speaker = None
                active_role = "unknown"
                active_msg_id = None
                active_version = eff_version
                active_confidence = event.confidence
                clarification_question = None
                conflict_details = None
                status = "withdrawn"
                resolution_kind = "explicit_reversal"
                continue

            # Mark prior active entry as superseded by this message.
            if active_msg_id and active_msg_id != msg.message_id:
                superseded_message_ids.append(active_msg_id)
                for prev in history[:-1]:
                    if prev.source_message_id == active_msg_id and prev.superseded_by_message_id is None:
                        prev.superseded_by_message_id = msg.message_id

            prior = active_instruction or "initial request"
            had_revision = True
            resolution_kind = "normal_revision"
            revision_history_notes.append(
                f"Replaced '{prior}' with '{event.instruction}' ({msg.timestamp})."
            )
            status = "active"
            active_instruction = event.instruction
            active_speaker = msg.speaker
            active_role = msg.speaker_role
            active_msg_id = msg.message_id
            active_version = eff_version
            active_confidence = event.confidence
            clarification_question = None
            conflict_details = None
            needs_human_review = False

        elif ev_type == "withdrawal":
            # Case 11 safeguard: reaffirming an already-active instruction ("Keep the white
            # background. That is final.") must NOT withdraw it when no cancellation cue exists.
            if status == "active" and active_instruction is not None:
                raw_text = f"{event.quote or ''} {msg.text}".lower()
                has_cancel_cue = any(
                    cue in raw_text
                    for cue in (
                        "original",
                        "as is",
                        "as it is",
                        "cancel",
                        "ignore",
                        "never mind",
                        "nevermind",
                        "rehne do",
                        "don't alter",
                        "do not alter",
                        "don't change",
                        "do not change",
                        "no need",
                        "skip",
                        "actually",
                        "is fine",
                        "theek hai",
                        "same ",
                        "unchanged",
                    )
                )
                reaffirms_final = ("keep" in raw_text and "final" in raw_text)
                if reaffirms_final and not has_cancel_cue:
                    continue

            if active_msg_id and active_msg_id != msg.message_id:
                superseded_message_ids.append(active_msg_id)
                for prev in history[:-1]:
                    if prev.source_message_id == active_msg_id and prev.superseded_by_message_id is None:
                        prev.superseded_by_message_id = msg.message_id

            had_withdrawal = True
            withdrawn_from_instruction = active_instruction or withdrawn_from_instruction
            withdrawn_summary = event.summary
            active_instruction = None
            active_speaker = None
            active_role = "unknown"
            active_msg_id = None
            active_version = eff_version
            active_confidence = event.confidence
            clarification_question = None
            conflict_details = None
            status = "withdrawn"
            resolution_kind = "explicit_reversal"

        elif ev_type == "contradiction":
            prior = active_instruction or (history[-2].summary if len(history) > 1 else None)
            incoming = event.instruction or event.summary
            conflict_details = (
                f"Conflicting feedback: '{prior}' vs '{incoming}'."
                if prior
                else event.summary
            )
            status = "contradiction"
            resolution_kind = "genuine_contradiction"
            active_instruction = None
            active_version = eff_version or active_version
            needs_human_review = True
            clarification_question = (
                event.clarification_question
                or f"Please confirm the intended direction for {target_label.lower()} "
                "due to conflicting instructions."
            )

        elif ev_type == "ambiguous":
            status = "ambiguous"
            resolution_kind = "ambiguous_instruction"
            active_instruction = None
            active_version = eff_version or active_version
            needs_human_review = True
            clarification_question = (
                event.clarification_question
                or f"Please clarify what specific change you want for {target_label.lower()}."
            )

    source_ids = list(dict.fromkeys(h.source_message_id for h in history))

    if status == "withdrawn":
        prior_label = withdrawn_from_instruction or withdrawn_summary or "earlier request"
        withdrawal_msg = history[-1]
        target_flags.append(
            FlagItem(
                target=target,
                target_label=target_label,
                category="resolved_reversal",
                severity="info",
                resolution_kind="explicit_reversal",
                title=f"{target_label}: Resolved reversal (not an active task)",
                description=(
                    f"Earlier request ({prior_label}) was withdrawn at "
                    f"{withdrawal_msg.timestamp} (\"{withdrawal_msg.quote}\"). "
                    f"Keep {target_label.lower()} unchanged."
                ),
                source_message_ids=source_ids,
                content_version=active_version,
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
                resolution_kind=resolution_kind or "genuine_contradiction",
                title=f"{target_label}: Unresolved contradiction",
                description=(
                    f"{conflict_details or 'Conflicting instructions detected.'} "
                    "Hold edit and clarify with the client before proceeding."
                ),
                source_message_ids=source_ids,
                content_version=active_version,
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
                resolution_kind="ambiguous_instruction",
                title=f"{target_label}: Ambiguous feedback requires clarification",
                description=(
                    f"Feedback is not specific enough to execute safely without guessing. "
                    f"Suggested question: {clarification_question}"
                ),
                source_message_ids=source_ids,
                content_version=active_version,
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
                resolution_kind="normal_revision",
                title=f"{target_label}: Revised instruction applied",
                description=" ".join(revision_history_notes)
                + f" Latest active instruction: {active_instruction}",
                source_message_ids=source_ids,
                content_version=active_version,
                requires_clarification=False,
            )
        )

    state = TargetState(
        target=target,
        target_label=target_label,
        first_seen_index=first_seen_index,
        status=status,  # type: ignore[arg-type]
        resolution_kind=resolution_kind,
        content_version=active_version,
        active_instruction=active_instruction,
        withdrawn_summary=withdrawn_from_instruction or withdrawn_summary,
        clarification_question=clarification_question,
        conflict_details=conflict_details,
        had_revision=had_revision,
        had_withdrawal=had_withdrawal,
        superseded_message_ids=list(dict.fromkeys(superseded_message_ids)),
        confidence=active_confidence,
        needs_human_review=needs_human_review,
        history=history,
    )
    return state, target_flags


def _resolve_approval_state(
    approval_records: list[tuple[int, ParsedMessage, ExtractedEvent, str | None]],
    approval_withdrawals: list[tuple[int, ParsedMessage, ExtractedEvent, str | None]],
    active_tasks: list[TargetState],
    contradictions: list[TargetState],
    ambiguities: list[TargetState],
    message_by_id: dict[str, ParsedMessage],
    detected_versions: list[str],
    latest_version: str | None,
    is_multi_version: bool,
) -> tuple[ApprovalStatusDetail, list[FlagItem]]:
    """Resolve approval state separately from editing tasks; never grant false final approval."""
    flags: list[FlagItem] = []
    pending_labels = [t.target_label for t in active_tasks]
    blocked_labels = [t.target_label for t in contradictions + ambiguities]
    all_approval_ids = [msg.message_id for _idx, msg, _ev, _v in approval_records]

    # Split approvals by speaker authority.
    authorized_approvals = [
        rec for rec in approval_records if rec[1].has_approval_authority
    ]
    unauthorized_approvals = [
        rec for rec in approval_records if not rec[1].has_approval_authority
    ]

    for _idx, msg, _ev, eff_ver in unauthorized_approvals:
        flags.append(
            FlagItem(
                target="general",
                target_label="Approval authority",
                category="speaker_authority_unclear",
                severity="action_required",
                title=f"Approval from {msg.speaker} ({msg.speaker_role}) cannot confirm final approval",
                description=(
                    f"Message {msg.message_id} at {msg.timestamp} expressed approval, but "
                    f"speaker '{msg.speaker}' has role '{msg.speaker_role}' without confirmed "
                    "client approval authority. Confirm directly with the client."
                ),
                source_message_ids=[msg.message_id],
                content_version=eff_ver,
                requires_clarification=True,
            )
        )

    # Case A: No approvals at all (possibly explicit withdrawal without prior approval)
    if not approval_records:
        if approval_withdrawals:
            w_idx, w_msg, _w_ev, w_ver = approval_withdrawals[-1]
            flags.append(
                FlagItem(
                    target="general",
                    target_label="General",
                    category="approval_withdrawn",
                    severity="warning",
                    title="Approval withdrawn",
                    description=f"Approval was explicitly withdrawn at {w_msg.timestamp}.",
                    source_message_ids=[w_msg.message_id],
                    content_version=w_ver,
                    requires_clarification=False,
                )
            )
            return (
                ApprovalStatusDetail(
                    status="approval_withdrawn",
                    label="Approval Withdrawn",
                    is_final_approved=False,
                    approval_present=False,
                    latest_version=latest_version,
                    approval_message_ids=[],
                    pending_change_targets=pending_labels + blocked_labels,
                    summary=f"Approval was explicitly withdrawn at {w_msg.timestamp}.",
                ),
                flags,
            )

        if contradictions:
            return (
                ApprovalStatusDetail(
                    status="conflicting_instructions",
                    label="Conflicting Instructions — Needs Clarification",
                    is_final_approved=False,
                    approval_present=False,
                    latest_version=latest_version,
                    approval_message_ids=[],
                    pending_change_targets=pending_labels + blocked_labels,
                    summary="Conflicting instructions remain unresolved; no approval has been granted.",
                ),
                flags,
            )

        if ambiguities:
            return (
                ApprovalStatusDetail(
                    status="unresolved_ambiguous",
                    label="Unresolved / Ambiguous Feedback",
                    is_final_approved=False,
                    approval_present=False,
                    latest_version=latest_version,
                    approval_message_ids=[],
                    pending_change_targets=pending_labels + blocked_labels,
                    summary="Ambiguous feedback requires clarification before work can proceed or be approved.",
                ),
                flags,
            )

        if active_tasks:
            return (
                ApprovalStatusDetail(
                    status="changes_requested",
                    label="Changes Requested",
                    is_final_approved=False,
                    approval_present=False,
                    latest_version=latest_version,
                    approval_message_ids=[],
                    pending_change_targets=pending_labels,
                    summary=f"Client requested {len(active_tasks)} change(s) ({', '.join(pending_labels)}); approval is pending.",
                ),
                flags,
            )

        return (
            ApprovalStatusDetail(
                status="pending_approval",
                label="Pending Approval",
                is_final_approved=False,
                approval_present=False,
                latest_version=latest_version,
                approval_message_ids=[],
                pending_change_targets=[],
                summary="No client approval has been given yet.",
            ),
            flags,
        )

    # Case B: Only unauthorized (agency/editor/unknown) speaker gave approval
    if not authorized_approvals:
        return (
            ApprovalStatusDetail(
                status="unresolved_ambiguous",
                label="Approval Unconfirmed — Speaker Authority Uncertain",
                is_final_approved=False,
                approval_present=True,
                latest_version=latest_version,
                authority_uncertain=True,
                approval_message_ids=all_approval_ids,
                pending_change_targets=pending_labels + blocked_labels,
                summary=(
                    "Approval phrasing came from a speaker without confirmed client authority. "
                    "Do NOT treat this cut as approved until an authorized client confirms."
                ),
            ),
            flags,
        )

    # Use the latest AUTHORIZED client approval.
    latest_app_idx, latest_app_msg, latest_app_ev, latest_app_version = authorized_approvals[-1]

    # Check if an explicit approval withdrawal occurred at or after the latest client approval.
    later_withdrawals = [
        w for w in approval_withdrawals if w[0] >= latest_app_idx
    ]
    if later_withdrawals:
        w_idx, w_msg, _w_ev, w_ver = later_withdrawals[-1]
        flags.append(
            FlagItem(
                target="general",
                target_label="General",
                category="approval_withdrawn",
                severity="warning",
                title="Prior client approval was withdrawn",
                description=(
                    f"Client approved at {latest_app_msg.timestamp} ({latest_app_msg.message_id}), "
                    f"then explicitly withdrew approval at {w_msg.timestamp} ({w_msg.message_id})."
                ),
                source_message_ids=[latest_app_msg.message_id, w_msg.message_id],
                content_version=w_ver or latest_app_version,
                requires_clarification=False,
            )
        )
        return (
            ApprovalStatusDetail(
                status="approval_withdrawn",
                label="Approval Withdrawn",
                is_final_approved=False,
                approval_present=True,
                approved_version=latest_app_version,
                latest_version=latest_version,
                approval_message_ids=all_approval_ids,
                pending_change_targets=pending_labels + blocked_labels,
                summary=(
                    f"Client approval at {latest_app_msg.timestamp} was withdrawn at {w_msg.timestamp}. "
                    "Final approval is NOT active."
                ),
            ),
            flags,
        )

    # Check ambiguous approval phrasing (e.g., "maybe looks good?", "probably approved").
    if latest_app_ev.requires_clarification:
        flags.append(
            FlagItem(
                target="general",
                target_label="General",
                category="ambiguity",
                severity="action_required",
                title="Ambiguous client approval",
                description=(
                    latest_app_ev.clarification_question
                    or f"Approval message {latest_app_msg.message_id} was hedged or unclear. Confirm explicitly."
                ),
                source_message_ids=[latest_app_msg.message_id],
                content_version=latest_app_version,
                requires_clarification=True,
            )
        )
        return (
            ApprovalStatusDetail(
                status="unresolved_ambiguous",
                label="Ambiguous Approval — Needs Confirmation",
                is_final_approved=False,
                approval_present=True,
                approved_version=latest_app_version,
                latest_version=latest_version,
                approval_message_ids=all_approval_ids,
                pending_change_targets=pending_labels + blocked_labels,
                summary=f"Approval wording at {latest_app_msg.timestamp} is ambiguous and cannot confirm final sign-off.",
            ),
            flags,
        )

    # CRITICAL RULE: Version boundary check.
    # Never mark a newer version approved because an older version was approved.
    if is_multi_version and latest_version:
        if latest_app_version is None:
            flags.append(
                FlagItem(
                    target="general",
                    target_label="Version boundary",
                    category="missing_version",
                    severity="action_required",
                    title="Approval missing content version in multi-version thread",
                    description=(
                        f"Multiple versions ({', '.join(detected_versions)}) appear in this thread, "
                        f"but approval {latest_app_msg.message_id} does not specify which version is approved."
                    ),
                    source_message_ids=[latest_app_msg.message_id],
                    content_version=latest_version,
                    requires_clarification=True,
                )
            )
            return (
                ApprovalStatusDetail(
                    status="unresolved_ambiguous",
                    label="Approval Version Unclear — Needs Confirmation",
                    is_final_approved=False,
                    approval_present=True,
                    approved_version=None,
                    latest_version=latest_version,
                    version_boundary_blocked=True,
                    approval_message_ids=all_approval_ids,
                    pending_change_targets=pending_labels + blocked_labels,
                    summary=(
                        f"Multiple versions detected ({', '.join(detected_versions)}), and approval at "
                        f"{latest_app_msg.timestamp} did not specify a version."
                    ),
                ),
                flags,
            )

        if _version_sort_key(latest_app_version) < _version_sort_key(latest_version):
            flags.append(
                FlagItem(
                    target="general",
                    target_label="Version boundary",
                    category="version_boundary",
                    severity="action_required",
                    title=f"Approval for {latest_app_version} does not cover {latest_version}",
                    description=(
                        f"Client approved {latest_app_version} at {latest_app_msg.timestamp} "
                        f"({latest_app_msg.message_id}), but newer version {latest_version} appears "
                        "in this thread. Obtain fresh approval for the latest version."
                    ),
                    source_message_ids=[latest_app_msg.message_id],
                    content_version=latest_version,
                    requires_clarification=True,
                )
            )
            return (
                ApprovalStatusDetail(
                    status="pending_approval",
                    label=f"{latest_app_version.upper()} Approved — {latest_version.upper()} Pending Approval",
                    is_final_approved=False,
                    approval_present=True,
                    approved_version=latest_app_version,
                    latest_version=latest_version,
                    version_boundary_blocked=True,
                    approval_message_ids=all_approval_ids,
                    pending_change_targets=pending_labels + blocked_labels,
                    summary=(
                        f"Approval applies only to {latest_app_version}. Newer version {latest_version} "
                        "is NOT approved."
                    ),
                ),
                flags,
            )

    # Identify active/unresolved items introduced at or after the latest authorized approval
    post_or_same_targets: list[TargetState] = []
    strictly_later_targets: list[TargetState] = []
    for task in active_tasks + contradictions + ambiguities:
        latest_task_idx = max(message_by_id[h.source_message_id].index for h in task.history)
        if latest_task_idx >= latest_app_idx:
            post_or_same_targets.append(task)
        if latest_task_idx > latest_app_idx:
            strictly_later_targets.append(task)

    if contradictions:
        for item in (post_or_same_targets or contradictions):
            flags.append(
                FlagItem(
                    target=item.target,
                    target_label=item.target_label,
                    category="approval_conflict",
                    severity="action_required",
                    title=f"{item.target_label}: Approval blocked by conflicting instructions",
                    description=(
                        f"Client mentioned approval at {latest_app_msg.timestamp}, but unresolved "
                        f"contradictions on {item.target_label.lower()} prevent final approval."
                    ),
                    source_message_ids=list(
                        dict.fromkeys([latest_app_msg.message_id] + [h.source_message_id for h in item.history])
                    ),
                    content_version=latest_app_version,
                    requires_clarification=True,
                )
            )
        return (
            ApprovalStatusDetail(
                status="conflicting_instructions",
                label="Not Approved — Conflicting Instructions",
                is_final_approved=False,
                approval_present=True,
                approved_version=latest_app_version,
                latest_version=latest_version,
                approval_message_ids=all_approval_ids,
                pending_change_targets=pending_labels + blocked_labels,
                summary=(
                    f"Approval phrasing appeared at {latest_app_msg.timestamp}, but unresolved "
                    f"contradictions ({', '.join(t.target_label for t in contradictions)}) block final approval."
                ),
            ),
            flags,
        )

    if ambiguities:
        for item in (post_or_same_targets or ambiguities):
            flags.append(
                FlagItem(
                    target=item.target,
                    target_label=item.target_label,
                    category="approval_conflict",
                    severity="warning",
                    title=f"{item.target_label}: Approval accompanied by unresolved feedback",
                    description=(
                        f"Client mentioned approval at {latest_app_msg.timestamp}, but "
                        f"{item.target_label.lower()} still needs clarification. Do not treat as final approval."
                    ),
                    source_message_ids=list(
                        dict.fromkeys([latest_app_msg.message_id] + [h.source_message_id for h in item.history])
                    ),
                    content_version=latest_app_version,
                    requires_clarification=True,
                )
            )
        return (
            ApprovalStatusDetail(
                status="unresolved_ambiguous",
                label="Not Final Approved — Clarification Required",
                is_final_approved=False,
                approval_present=True,
                approved_version=latest_app_version,
                latest_version=latest_version,
                approval_message_ids=all_approval_ids,
                pending_change_targets=pending_labels + blocked_labels,
                summary=(
                    f"Approval phrasing appeared at {latest_app_msg.timestamp}, but unresolved "
                    f"ambiguities ({', '.join(t.target_label for t in ambiguities)}) prevent final approval."
                ),
            ),
            flags,
        )

    if active_tasks:
        # Distinguish approval in the SAME message / with earlier pending edits (conditional_approval)
        # vs. a STRICTLY LATER message introducing a new change request (approval_withdrawn / superseded).
        if strictly_later_targets:
            for item in strictly_later_targets:
                flags.append(
                    FlagItem(
                        target=item.target,
                        target_label=item.target_label,
                        category="approval_withdrawn",
                        severity="warning",
                        title=f"{item.target_label}: New change requested after approval",
                        description=(
                            f"Client approved at {latest_app_msg.timestamp}, then later requested "
                            f"'{item.active_instruction}'. Prior approval is no longer final."
                        ),
                        source_message_ids=list(
                            dict.fromkeys([latest_app_msg.message_id] + [h.source_message_id for h in item.history])
                        ),
                        content_version=item.content_version or latest_app_version,
                        requires_clarification=False,
                    )
                )
            return (
                ApprovalStatusDetail(
                    status="approval_withdrawn",
                    label="Approval Superseded — New Changes Requested",
                    is_final_approved=False,
                    approval_present=True,
                    approved_version=latest_app_version,
                    latest_version=latest_version,
                    approval_message_ids=all_approval_ids,
                    pending_change_targets=pending_labels,
                    summary=(
                        f"Client approved at {latest_app_msg.timestamp}, but subsequently requested "
                        f"{len(strictly_later_targets)} new change(s) "
                        f"({', '.join(t.target_label for t in strictly_later_targets)}). Final approval is NOT active."
                    ),
                ),
                flags,
            )

        flag_targets = post_or_same_targets or active_tasks
        for item in flag_targets:
            if post_or_same_targets:
                desc = (
                    f"Approval at {latest_app_msg.timestamp} was accompanied by an additional "
                    f"change ({item.active_instruction}). Treat the requested change as pending and "
                    "do not claim unconditional final approval."
                )
            else:
                desc = (
                    f"Approval appeared at {latest_app_msg.timestamp}, while earlier requested "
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
                        dict.fromkeys([latest_app_msg.message_id] + [h.source_message_id for h in item.history])
                    ),
                    content_version=latest_app_version,
                    requires_clarification=False,
                )
            )

        return (
            ApprovalStatusDetail(
                status="conditional_approval",
                label="Conditional Approval — Pending Requested Changes",
                is_final_approved=False,
                approval_present=True,
                approved_version=latest_app_version,
                latest_version=latest_version,
                approval_message_ids=all_approval_ids,
                pending_change_targets=pending_labels,
                summary=(
                    f"Client signaled conditional approval at {latest_app_msg.timestamp}, "
                    f"but {len(active_tasks)} requested change(s) remain pending "
                    f"({', '.join(pending_labels)}). Final approval is NOT complete."
                ),
            ),
            flags,
        )

    # Approval present from authorized client, version matches latest, zero open edits/conflicts/ambiguities
    version_note = f" for {latest_app_version}" if latest_app_version else ""
    return (
        ApprovalStatusDetail(
            status="approved",
            label="Approved (Final)" if not latest_app_version else f"Approved (Final — {latest_app_version.upper()})",
            is_final_approved=True,
            approval_present=True,
            approved_version=latest_app_version,
            latest_version=latest_version,
            approval_message_ids=all_approval_ids,
            pending_change_targets=[],
            summary=(
                f"Authorized client ({latest_app_msg.speaker}) gave unconditional approval{version_note} "
                f"at {latest_app_msg.timestamp} with no remaining pending changes."
            ),
        ),
        flags,
    )
