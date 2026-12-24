"""Independent unit tests for deterministic state_resolver.py (zero LLM dependency)."""

import pytest

from app.response_generator import build_client_reply, build_editor_changes
from app.schemas import ExtractedEvent, ExtractionResult
from app.state_resolver import InvalidSourceReferenceError, resolve_feedback_state
from app.transcript_parser import parse_transcript

SAMPLE_TRANSCRIPT = """[Mon 10:02] Client: logo thoda bada karo
[Mon 10:03] Client: and the music is too loud
[Mon 14:30] Client: actually music is fine, keep it as is
[Mon 14:31] Client: caption mein offer date galat hai, it's 15th not 12th
[Tue 09:10] Client: approved. just change the end card colour to brand green"""


def test_sample_resolution_exact_expectations() -> None:
    """Original sample — 4 consolidated items, music reversal resolved, end-card pending, no false final approval."""
    messages = parse_transcript(SAMPLE_TRANSCRIPT)
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="logo",
                target_label="Logo",
                event_type="request",
                instruction="Increase the logo size.",
                summary="Make logo slightly larger.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="music",
                target_label="Music",
                event_type="request",
                instruction="Lower the music volume.",
                summary="Music is too loud.",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="music",
                target_label="Music",
                event_type="withdrawal",
                instruction=None,
                summary="Music is fine, keep it as is.",
            ),
            ExtractedEvent(
                source_message_id="msg_4",
                target="caption",
                target_label="Caption",
                event_type="request",
                instruction="Correct caption offer date from 12th to 15th.",
                summary="Offer date in caption should be 15th instead of 12th.",
            ),
            ExtractedEvent(
                source_message_id="msg_5",
                target="general",
                target_label="General",
                event_type="approval",
                instruction=None,
                summary="Client said approved.",
            ),
            ExtractedEvent(
                source_message_id="msg_5",
                target="end_card",
                target_label="End card",
                event_type="request",
                instruction="Change end-card colour to brand green.",
                summary="Change end card colour to brand green.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)
    reply = build_client_reply(resolved)

    assert len(changes) == 4
    assert changes[0].instruction == "Increase the logo size."
    assert changes[0].primary_source_message_id == "msg_1"
    assert changes[0].original_text == "logo thoda bada karo"
    assert changes[0].speaker == "Client"
    assert changes[0].speaker_role == "client"
    assert changes[0].timestamp == "Mon 10:02"
    assert changes[1].instruction == "Keep music unchanged; the earlier volume-reduction request was withdrawn."
    assert changes[1].status == "withdrawn"
    assert changes[1].action_required is False
    assert changes[2].instruction == "Correct caption offer date from 12th to 15th."
    assert changes[3].instruction == "Change end-card colour to brand green."

    assert [t.target for t in resolved.active_tasks] == ["logo", "caption", "end_card"]
    assert [t.target for t in resolved.withdrawn_targets] == ["music"]

    assert resolved.approval.is_final_approved is False
    assert resolved.approval.status == "conditional_approval"
    assert resolved.needs_human_review is False

    flag_categories = {(f.target, f.category) for f in resolved.flags}
    assert ("music", "resolved_reversal") in flag_categories
    assert ("end_card", "approval_conflict") in flag_categories

    assert "final approval" in reply.lower()
    assert "pending" in reply.lower()
    assert "already completed" not in reply.lower()


def test_multiple_revisions_only_latest_instruction_active() -> None:
    messages = parse_transcript(
        "[Mon 10:00] Client: change offer date to 14th\n"
        "[Mon 10:05] Client: actually make the offer date 16th\n"
        "[Mon 10:12] Client: sorry, final offer date is 18th instead"
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="caption",
                target_label="Caption",
                event_type="request",
                instruction="Change offer date to 14th.",
                summary="Set date to 14th.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="caption",
                target_label="Caption",
                event_type="revision",
                instruction="Change offer date to 16th.",
                summary="Revised date to 16th.",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="caption",
                target_label="Caption",
                event_type="revision",
                instruction="Change offer date to 18th.",
                summary="Final revision to 18th.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert len(resolved.active_tasks) == 1
    caption_state = resolved.active_tasks[0]
    assert caption_state.active_instruction == "Change offer date to 18th."
    assert caption_state.had_revision is True
    assert caption_state.resolution_kind == "normal_revision"
    assert caption_state.superseded_message_ids == ["msg_1", "msg_2"]
    assert len(caption_state.history) == 3

    changes = build_editor_changes(resolved)
    assert len(changes) == 1
    assert changes[0].instruction == "Change offer date to 18th."
    assert changes[0].supersedes_message_ids == ["msg_1", "msg_2"]
    assert any(f.category == "revision" for f in resolved.flags)


def test_explicit_withdrawal_removed_from_active_tasks() -> None:
    messages = parse_transcript(
        "[Mon 10:00] Client: remove the watermark from top right\n"
        "[Mon 10:10] Client: actually keep the watermark as is, ignore that"
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="logo",
                target_label="Logo",
                event_type="request",
                instruction="Remove the watermark from top right.",
                summary="Remove watermark.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="logo",
                target_label="Logo",
                event_type="withdrawal",
                instruction=None,
                summary="Keep watermark as is.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.active_tasks == []
    assert len(resolved.withdrawn_targets) == 1
    assert resolved.withdrawn_targets[0].resolution_kind == "explicit_reversal"
    assert any(f.category == "resolved_reversal" for f in resolved.flags)
    changes = build_editor_changes(resolved)
    assert all(c.action_required is False for c in changes)


def test_unresolved_contradiction_flagged_not_guessed() -> None:
    messages = parse_transcript(
        "[Mon 10:00] Client: use fast upbeat hip-hop music\n"
        "[Mon 10:04] Marketing Lead: keep the music slow and acoustic"
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="music",
                target_label="Music",
                event_type="request",
                instruction="Use fast upbeat hip-hop music.",
                summary="Upbeat hip-hop music.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="music",
                target_label="Music",
                event_type="request",
                instruction="Keep the music slow and acoustic.",
                summary="Slow acoustic music.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.active_tasks == []
    assert len(resolved.contradictions) == 1
    assert resolved.contradictions[0].resolution_kind == "unresolved_conflict"
    assert resolved.approval.status == "conflicting_instructions"
    assert resolved.needs_human_review is True
    assert any(f.category == "contradiction" and f.requires_clarification for f in resolved.flags)
    assert build_editor_changes(resolved) == []


def test_approval_followed_by_new_change_withdraws_final_approval() -> None:
    """Later change request after approval pauses/withdraws final approval."""
    messages = parse_transcript(
        "[Tue 09:00] Client: looks great, approved!\n"
        "[Tue 09:05] Client: oh wait, change the CTA button colour to yellow"
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="general",
                target_label="General",
                event_type="approval",
                instruction=None,
                summary="Approved cut.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="cta",
                target_label="CTA",
                event_type="request",
                instruction="Change CTA button colour to yellow.",
                summary="Change CTA colour to yellow.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.approval.is_final_approved is False
    assert resolved.approval.status == "approval_withdrawn"
    assert any(f.category == "approval_withdrawn" for f in resolved.flags)


def test_explicit_approval_withdrawal_event() -> None:
    messages = parse_transcript(
        "[Tue 09:00] Client: looks great, approved!\n"
        "[Tue 09:05] Client: hold on, don't approve yet"
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="general",
                target_label="General",
                event_type="approval",
                instruction=None,
                summary="Approved cut.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="general",
                target_label="General",
                event_type="approval_withdrawal",
                instruction=None,
                summary="Client paused approval.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.approval.is_final_approved is False
    assert resolved.approval.status == "approval_withdrawn"
    assert any(f.category == "approval_withdrawn" for f in resolved.flags)


def test_agency_and_editor_cannot_grant_client_approval() -> None:
    messages = parse_transcript(
        "[Tue 09:00] Video Editor: v2 is approved from my end\n"
        "[Tue 09:02] Agency AM: looks good to go!"
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="general",
                target_label="General",
                event_type="approval",
                summary="Editor said approved.",
                content_version="v2",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="general",
                target_label="General",
                event_type="approval",
                summary="Agency said good to go.",
                content_version="v2",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.approval.is_final_approved is False
    assert resolved.approval.authority_uncertain is True
    assert resolved.approval.status == "unresolved_ambiguous"
    assert resolved.needs_human_review is True
    assert any(f.category == "speaker_authority_unclear" for f in resolved.flags)


def test_version_boundary_never_carries_v1_approval_to_v2() -> None:
    messages = parse_transcript(
        "[Mon 10:00] Client: v1 approved!\n"
        "[Tue 11:00] Agency AM: uploaded v2 with new end card"
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="general",
                target_label="General",
                event_type="approval",
                summary="Client approved v1.",
                content_version="v1",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="general",
                target_label="General",
                event_type="non_feedback",
                summary="Agency uploaded v2.",
                content_version="v2",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.detected_versions == ["v1", "v2"]
    assert resolved.approval.is_final_approved is False
    assert resolved.approval.version_boundary_blocked is True
    assert resolved.approval.approved_version == "v1"
    assert resolved.approval.latest_version == "v2"
    assert resolved.needs_human_review is True
    assert any(f.category == "version_boundary" for f in resolved.flags)


def test_missing_version_on_multi_version_thread_flags_review() -> None:
    messages = parse_transcript(
        "[Mon 10:00] Client: make logo bigger\n"
        "[Mon 10:05] Client: approved!"
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="logo",
                target_label="Logo",
                event_type="request",
                instruction="Increase logo size.",
                summary="Bigger logo on v1.",
                content_version="v1",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="general",
                target_label="General",
                event_type="approval",
                summary="Approved without version.",
                content_version=None,
            ),
        ]
    )
    # Force a second version present in transcript so multi-version ambiguity applies.
    messages_v2 = parse_transcript(
        "[Mon 10:00] Client: approved!\n"
        "[Mon 10:05] Agency AM: uploaded v1\n"
        "[Mon 10:10] Agency AM: uploaded v2"
    )
    extraction_v2 = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="general",
                target_label="General",
                event_type="approval",
                summary="Approved without version.",
                content_version=None,
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="general",
                target_label="General",
                event_type="non_feedback",
                summary="Uploaded v1.",
                content_version="v1",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="general",
                target_label="General",
                event_type="non_feedback",
                summary="Uploaded v2.",
                content_version="v2",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages_v2, extraction_v2)
    assert resolved.approval.is_final_approved is False
    assert resolved.approval.version_boundary_blocked is True
    assert resolved.needs_human_review is True
    assert any(f.category == "missing_version" for f in resolved.flags)


def test_low_confidence_and_unclear_reference_trigger_human_review() -> None:
    messages = parse_transcript("[Mon 10:00] Client: keep that as is")
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="general",
                target_label="General",
                event_type="request",
                instruction="Keep referenced item as is.",
                summary="Keep that as is.",
                confidence=0.45,
                unclear_reference=True,
            )
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.needs_human_review is True
    assert resolved.active_tasks == []
    cats = {f.category for f in resolved.flags}
    assert "ambiguity" in cats
    assert "low_confidence" in cats
    # Redundant unclear_reference flag on the same (target, msg_1) is deduplicated.
    assert "unclear_reference" not in cats


def test_single_ambiguous_message_flag_not_double_counted() -> None:
    from app.response_generator import build_summary_counts

    messages = parse_transcript("[Mon 10:00] Client: Change the colour.")
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="color_grading",
                target_label="Color",
                event_type="request",
                instruction="Change the colour.",
                summary="Change colour without specifying element or colour.",
                requires_clarification=True,
                clarification_question="Which element's colour should we change, and to what?",
                unclear_reference=True,
            )
        ]
    )
    resolved = resolve_feedback_state(messages, extraction)
    summary = build_summary_counts(resolved)
    assert resolved.active_tasks == []
    assert summary.ambiguities == 1
    assert summary.human_review_flags == 1
    assert [f.category for f in resolved.flags] == ["ambiguity"]


def test_background_target_canonicalizes_consistently() -> None:
    from app.state_resolver import canonicalize_target

    assert canonicalize_target("background", "Background") == ("background", "Background")
    assert canonicalize_target("bg", "BG") == ("background", "Background")
    assert canonicalize_target("backdrop", "Backdrop") == ("background", "Background")


def test_hinglish_compound_and_reversal_phrases() -> None:
    messages = parse_transcript(
        "[Mon 10:00] Client: logo thoda bada karo, music kam karo\n"
        "[Mon 10:10] Client: rehne do, music theek hai"
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="logo",
                target_label="Logo",
                event_type="request",
                instruction="Increase logo size.",
                summary="Make logo slightly larger.",
            ),
            ExtractedEvent(
                source_message_id="msg_1",
                target="music",
                target_label="Music",
                event_type="request",
                instruction="Lower music volume.",
                summary="Reduce music volume.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="music",
                target_label="Music",
                event_type="withdrawal",
                summary="Music is fine, keep as is.",
            ),
        ]
    )
    resolved = resolve_feedback_state(messages, extraction)
    assert [t.target for t in resolved.active_tasks] == ["logo"]
    assert [t.target for t in resolved.withdrawn_targets] == ["music"]
    assert resolved.contradictions == []
    assert resolved.needs_human_review is False


def test_ambiguous_feedback_requires_clarification_without_inventing_edit() -> None:
    messages = parse_transcript("[Mon 11:00] Client: intro vibe doesn't feel right, make it punchier")
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="intro",
                target_label="Intro",
                event_type="ambiguous",
                instruction=None,
                summary="Intro vibe feels off; wants it punchier.",
                requires_clarification=True,
                clarification_question="Would you like faster pacing, stronger music, or a different opening clip in the intro?",
            )
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.active_tasks == []
    assert len(resolved.ambiguities) == 1
    assert resolved.approval.status == "unresolved_ambiguous"
    assert resolved.needs_human_review is True
    assert any(f.category == "ambiguity" and f.requires_clarification for f in resolved.flags)
    assert build_editor_changes(resolved) == []

    reply = build_client_reply(resolved)
    assert "clarify" in reply.lower()


def test_non_feedback_messages_yield_pending_approval() -> None:
    messages = parse_transcript(
        "[Mon 10:00] Client: thanks, checking this tonight\n"
        "[Mon 10:01] Agency AM: sounds good!"
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="general",
                target_label="General",
                event_type="non_feedback",
                summary="Will review tonight.",
            )
        ]
    )
    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.active_tasks == []
    assert resolved.approval.status == "pending_approval"
    assert resolved.approval.is_final_approved is False
    assert resolved.needs_human_review is False


def test_invalid_source_message_references_rejected() -> None:
    messages = parse_transcript("[Mon 10:02] Client: logo thoda bada karo")
    bad_extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_99",
                target="logo",
                target_label="Logo",
                event_type="request",
                instruction="Increase logo size.",
                summary="Make logo bigger.",
            )
        ]
    )

    with pytest.raises(InvalidSourceReferenceError, match="msg_99"):
        resolve_feedback_state(messages, bad_extraction)


def test_three_successive_same_speaker_changes_supersede_cleanly() -> None:
    """Test 1 regression: 3 successive requests from the same authorized client on the same property."""
    messages = parse_transcript(
        "[Mon 10:00] Client: Make the background blue.\n"
        "[Mon 10:05] Client: Actually keep it black.\n"
        "[Mon 10:06] Client: Use the blue version."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Make the background blue.",
                summary="Blue background.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Keep the background black.",
                summary="Black background.",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Use the blue version for the background.",
                summary="Back to blue background.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)

    assert resolved.contradictions == []
    assert resolved.needs_human_review is False
    assert len(resolved.active_tasks) == 1
    bg = resolved.active_tasks[0]
    assert bg.active_instruction == "Use the blue version for the background."
    assert bg.superseded_message_ids == ["msg_1", "msg_2"]
    assert bg.history[0].superseded_by_message_id == "msg_2"
    assert bg.history[1].superseded_by_message_id == "msg_3"
    assert bg.history[2].superseded_by_message_id is None
    assert resolved.approval.status == "changes_requested"
    assert resolved.approval.is_final_approved is False

    assert len(changes) == 1
    assert changes[0].action_required is True
    assert changes[0].source_message_ids == ["msg_1", "msg_2", "msg_3"]
    assert changes[0].supersedes_message_ids == ["msg_1", "msg_2"]
    assert changes[0].primary_source_message_id == "msg_3"


def test_same_speaker_instructions_on_different_properties_stay_independent() -> None:
    messages = parse_transcript(
        "[Mon 10:00] Client: Make the background blue.\n"
        "[Mon 10:05] Client: Make the logo larger."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Make the background blue.",
                summary="Blue background.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="logo",
                target_label="Logo",
                event_type="request",
                instruction="Make the logo larger.",
                summary="Bigger logo.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)
    assert [t.target for t in resolved.active_tasks] == ["background", "logo"]
    assert all(t.superseded_message_ids == [] for t in resolved.active_tasks)
    assert len(changes) == 2
    assert all(c.action_required for c in changes)


def test_conflicting_instructions_from_different_speakers_remain_contradiction() -> None:
    messages = parse_transcript(
        "[Mon 10:00] Client: Make the background blue.\n"
        "[Mon 10:05] Marketing Lead: Keep the background black."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Make the background blue.",
                summary="Blue background.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Keep the background black.",
                summary="Black background.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.active_tasks == []
    assert len(resolved.contradictions) == 1
    assert resolved.needs_human_review is True
    assert build_editor_changes(resolved) == []


def test_ambiguous_request_with_unclear_reference_excluded_from_actionable_edits() -> None:
    messages = parse_transcript("[Mon 10:01] Client: Make the text bigger.")
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="text_overlay",
                target_label="Text overlay",
                event_type="request",
                instruction="Make the text bigger.",
                summary="Increase text size.",
                unclear_reference=True,
            )
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)
    assert resolved.active_tasks == []
    assert len(resolved.ambiguities) == 1
    assert resolved.needs_human_review is True
    assert changes == []
    assert resolved.ambiguities[0].clarification_question is not None


def test_multiple_ambiguous_items_generate_separate_clarification_questions() -> None:
    """Test 4 regression: neither unresolved item enters actionable edits; reply covers both."""
    from app.response_generator import build_summary_counts

    messages = parse_transcript(
        "[Mon 10:00] Client: Change the colour.\n"
        "[Mon 10:01] Client: Make the text bigger."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="color_grading",
                target_label="Color",
                event_type="ambiguous",
                instruction=None,
                summary="Change the colour without specifying which element or colour.",
                requires_clarification=True,
                clarification_question="Which element's colour should we change, and to what colour?",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="text_overlay",
                target_label="Text overlay",
                event_type="request",
                instruction="Make the text bigger.",
                summary="Make text bigger without specifying which text.",
                unclear_reference=True,
                clarification_question="Which text overlay should we enlarge, and by roughly how much?",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)
    summary = build_summary_counts(resolved)
    reply = build_client_reply(resolved)

    assert resolved.active_tasks == []
    assert changes == []
    assert summary.active_changes == 0
    assert len(resolved.ambiguities) == 2
    assert resolved.needs_human_review is True
    assert "Which element's colour should we change" in reply
    assert "Which text overlay should we enlarge" in reply


def test_ambiguous_item_becomes_actionable_only_after_clear_clarification() -> None:
    messages = parse_transcript(
        "[Mon 10:00] Client: Change the colour.\n"
        "[Mon 10:04] Client: Change the end card background colour to brand green #245C46."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="end_card",
                target_label="End card",
                event_type="ambiguous",
                instruction=None,
                summary="Unclear colour change.",
                requires_clarification=True,
                clarification_question="Which colour should we use?",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="end_card",
                target_label="End card",
                event_type="revision",
                instruction="Change the end card background colour to #245C46.",
                summary="Clarified end card colour.",
                confidence=0.95,
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)
    assert resolved.ambiguities == []
    assert resolved.needs_human_review is False
    assert len(resolved.active_tasks) == 1
    assert len(changes) == 1
    assert changes[0].action_required is True
    assert changes[0].instruction == "Change the end card background colour to #245C46."


def test_peer_stakeholder_conflict_persists_despite_recency_and_approval() -> None:
    """Test 2 regression: Marketing Manager (red) vs Brand Manager (white) vs Marketing Manager (red) + Client approval."""
    messages = parse_transcript(
        "[Tue 09:00] Marketing Manager: The campaign must use a red background.\n"
        "[Tue 09:05] Brand Manager: Do not use red. The background must be white.\n"
        "[Tue 09:10] Marketing Manager: Red is mandatory. Do not change it.\n"
        "[Tue 09:15] Client: Everything else looks good. Approved."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Use a red background.",
                summary="Marketing Manager requested red background.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="background",
                target_label="Background",
                event_type="revision",
                instruction="Use a white background.",
                summary="Brand Manager requested white background.",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Use a red background.",
                summary="Marketing Manager repeated red is mandatory.",
            ),
            ExtractedEvent(
                source_message_id="msg_4",
                target="general",
                target_label="General",
                event_type="approval",
                summary="Client approved everything else.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)

    # Must NOT pick red or white silently; must preserve contradiction and block final approval.
    assert resolved.active_tasks == []
    assert changes == []
    assert len(resolved.contradictions) == 1
    assert resolved.needs_human_review is True
    assert resolved.approval.is_final_approved is False
    assert resolved.approval.status == "conflicting_instructions"

    contra_flags = [f for f in resolved.flags if f.category == "contradiction"]
    assert len(contra_flags) == 1
    assert set(contra_flags[0].source_message_ids) == {"msg_1", "msg_2", "msg_3"}
    assert contra_flags[0].requires_clarification is True


def test_authorized_client_can_override_non_client_speakers() -> None:
    """When existing authority model clearly distinguishes client vs non-client (agency/editor), client prevails."""
    messages = parse_transcript(
        "[Tue 09:00] Agency AM: Let's use a red background.\n"
        "[Tue 09:05] Video Editor: I think white background looks cleaner.\n"
        "[Tue 09:10] Client: Please use a white background."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Use a red background.",
                summary="Agency suggested red.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Use a white background.",
                summary="Editor suggested white.",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="background",
                target_label="Background",
                event_type="revision",
                instruction="Use a white background.",
                summary="Authorized client resolved to white.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)

    assert resolved.contradictions == []
    assert resolved.needs_human_review is False
    assert len(resolved.active_tasks) == 1
    assert resolved.active_tasks[0].active_instruction == "Use a white background."
    assert len(changes) == 1
    assert changes[0].action_required is True
    assert changes[0].primary_source_message_id == "msg_3"


def test_authorized_client_request_overrides_agency_and_editor() -> None:
    """QA 1: Client `request` (not just `revision`) overrides non-authorized agency/editor instructions."""
    messages = parse_transcript(
        "[Tue 09:00] Agency AM: Use a blue background.\n"
        "[Tue 09:02] Video Editor: I have prepared a blue background.\n"
        "[Tue 09:05] Client: Change the background to white instead.\n"
        "[Tue 09:10] Client: Keep the white background. That is final."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Use a blue background.",
                summary="Agency suggested blue background.",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Change the background to white instead.",
                summary="Client requested white background.",
            ),
            ExtractedEvent(
                source_message_id="msg_4",
                target="general",
                target_label="General",
                event_type="approval",
                summary="Client confirmed white background is final.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)

    assert resolved.contradictions == []
    assert resolved.needs_human_review is False
    assert len(resolved.active_tasks) == 1
    assert resolved.active_tasks[0].active_instruction == "Change the background to white instead."
    assert resolved.active_tasks[0].superseded_message_ids == ["msg_1"]
    assert len(changes) == 1
    assert changes[0].source_message_ids == ["msg_1", "msg_3"]
    assert changes[0].primary_source_message_id == "msg_3"


def test_explicit_client_completion_and_final_approval() -> None:
    """QA 2: Client confirms both prior changes are done and approves updated version."""
    messages = parse_transcript(
        "[Mon 10:00] Client: Change the end card to green.\n"
        "[Mon 10:05] Client: Increase the logo size.\n"
        "[Tue 11:00] Client: Both changes are done. I reviewed the updated version and approve it."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="end_card",
                target_label="End card",
                event_type="request",
                instruction="Change the end card to green.",
                summary="Green end card.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="logo",
                target_label="Logo",
                event_type="request",
                instruction="Increase the logo size.",
                summary="Bigger logo.",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="general",
                target_label="General",
                event_type="completion",
                summary="Client confirmed both requested changes are done.",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="general",
                target_label="General",
                event_type="approval",
                summary="Client reviewed and approved the updated version.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)

    assert resolved.active_tasks == []
    assert resolved.approval.status == "approved"
    assert resolved.approval.is_final_approved is True
    assert len(changes) == 2
    assert all(c.status == "completed" and not c.action_required for c in changes)
    assert changes[0].source_message_ids == ["msg_1", "msg_3"]
    assert changes[1].source_message_ids == ["msg_2", "msg_3"]


def test_version_scoped_instructions_do_not_contradict() -> None:
    """QA 3: v1 black background and v2 white background are separate version buckets with no contradiction."""
    messages = parse_transcript(
        "[Mon 10:00] Client: On version 1, make the background black.\n"
        "[Mon 12:00] Agency AM: We have shared version 2.\n"
        "[Mon 13:00] Client: Version 2 looks good. Make the background white.\n"
        "[Mon 13:05] Client: Keep the old version unchanged."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Make the background black.",
                summary="Black background on v1.",
                content_version="v1",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="general",
                target_label="General",
                event_type="non_feedback",
                summary="Shared v2.",
                content_version="v2",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Make the background white.",
                summary="White background on v2.",
                content_version="v2",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)

    assert resolved.contradictions == []
    assert resolved.detected_versions == ["v1", "v2"]
    by_ver = {c.content_version: c.instruction for c in changes if c.action_required}
    assert by_ver == {
        "v1": "Make the background black.",
        "v2": "Make the background white.",
    }


def test_preservation_constraint_does_not_inflate_active_edits() -> None:
    """QA 4: Hinglish preservation constraint keeps music non-actionable without inflating active count."""
    messages = parse_transcript(
        "[Mon 10:00] Client: Logo thoda bada karo aur heading ko center mein rakho.\n"
        "[Mon 10:02] Client: Background halka sa lighter kar do.\n"
        "[Mon 10:04] Client: Music volume same rehne do, usko change mat karna.\n"
        "[Mon 10:06] Client: End card ka colour brand green hona chahiye."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="logo",
                target_label="Logo",
                event_type="request",
                instruction="Increase logo size.",
                summary="Bigger logo.",
            ),
            ExtractedEvent(
                source_message_id="msg_1",
                target="heading",
                target_label="Heading",
                event_type="request",
                instruction="Center the heading.",
                summary="Center heading.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Lighten the background slightly.",
                summary="Lighter background.",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="music",
                target_label="Music",
                event_type="withdrawal",
                summary="Keep music volume unchanged.",
            ),
            ExtractedEvent(
                source_message_id="msg_4",
                target="end_card",
                target_label="End card",
                event_type="request",
                instruction="Change end card colour to brand green.",
                summary="Brand green end card.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)

    assert [t.target for t in resolved.active_tasks] == ["logo", "heading", "background", "end_card"]
    assert [t.target for t in resolved.withdrawn_targets] == ["music"]
    active = [c for c in changes if c.action_required]
    non_active = [c for c in changes if not c.action_required]
    assert len(active) == 4
    assert [c.target for c in non_active] == ["music"]
    assert non_active[0].status == "withdrawn"


def test_vague_creative_feedback_stays_ambiguous_with_clarifications() -> None:
    """QA 5: Vague creative statements are preserved for clarification with zero actionable edits."""
    messages = parse_transcript(
        "[Mon 10:00] Client: Make the opening more premium.\n"
        "[Mon 10:02] Client: Something feels off in the middle section.\n"
        "[Mon 10:04] Client: The ending needs more impact."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="intro",
                target_label="Intro",
                event_type="ambiguous",
                instruction=None,
                summary="Opening should feel more premium.",
                requires_clarification=True,
                clarification_question="What specific change would make the opening feel more premium?",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="middle_section",
                target_label="Middle section",
                event_type="ambiguous",
                instruction=None,
                summary="Something feels off in the middle section.",
                requires_clarification=True,
                clarification_question="What specifically feels off in the middle section?",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="end_card",
                target_label="End card",
                event_type="ambiguous",
                instruction=None,
                summary="Ending needs more impact.",
                requires_clarification=True,
                clarification_question="What specific change would add impact to the ending?",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)
    reply = build_client_reply(resolved)

    assert resolved.active_tasks == []
    assert changes == []
    assert len(resolved.ambiguities) == 3
    assert resolved.needs_human_review is True
    assert "middle section" in reply.lower()
    assert "premium" in reply.lower()
    assert "impact" in reply.lower()


def test_case_11_reaffirmation_keeps_active_instruction() -> None:
    """Case 11 regression: 'Keep the white background. That is final.' must not withdraw active white edit."""
    messages = parse_transcript(
        "[Mon 10:00] Client: Make background white.\n"
        "[Mon 10:01] Client: Keep the white background. That is final."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="background",
                target_label="Background",
                event_type="request",
                instruction="Make background white.",
                summary="White background.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="background",
                target_label="Background",
                event_type="withdrawal",
                summary="Reaffirmed white background is final.",
                quote="Keep the white background. That is final.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)

    assert len(resolved.active_tasks) == 1
    assert resolved.active_tasks[0].target == "background"
    assert resolved.active_tasks[0].active_instruction == "Make background white."
    assert resolved.withdrawn_targets == []
    assert len(changes) == 1
    assert changes[0].action_required is True


def test_case_18_publication_hold_blocks_final_approval() -> None:
    """Case 18 regression: 'Wait, do not publish yet.' blocks final approval even if emitted as general withdrawal."""
    messages = parse_transcript(
        "[Mon 10:00] Client: Approved.\n"
        "[Mon 10:02] Client: Wait, do not publish yet."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="general",
                target_label="General",
                event_type="approval",
                summary="Client approved.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="general",
                target_label="General",
                event_type="withdrawal",
                summary="Client requested not to publish yet.",
                quote="Wait, do not publish yet.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    assert resolved.approval.is_final_approved is False
    assert resolved.approval.status == "approval_withdrawn"
    assert any(f.category == "approval_withdrawn" for f in resolved.flags)


def test_case_20_hinglish_conditional_approval_with_preserved_music() -> None:
    """Case 20 regression: Hinglish edits + preservation + conditional approval."""
    messages = parse_transcript(
        "[Mon 10:00] Client: Logo bada karo, actually 20% enough hai.\n"
        "[Mon 10:01] Client: Music original rehne do.\n"
        "[Mon 10:02] Client: Heading centre kar do.\n"
        "[Mon 10:03] Client: Changes ke baad approval milega."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="logo",
                target_label="Logo",
                event_type="request",
                instruction="Increase logo size by 20%.",
                summary="Increase logo by 20%.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="music",
                target_label="Music",
                event_type="withdrawal",
                summary="Keep original music unchanged.",
            ),
            ExtractedEvent(
                source_message_id="msg_3",
                target="heading",
                target_label="Heading",
                event_type="request",
                instruction="Centre the heading.",
                summary="Centre heading.",
            ),
            ExtractedEvent(
                source_message_id="msg_4",
                target="general",
                target_label="General",
                event_type="approval",
                summary="Approval will be given after changes.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)
    active = [c for c in changes if c.action_required]
    assert [c.target for c in active] == ["logo", "heading"]
    assert "20%" in active[0].instruction
    assert [t.target for t in resolved.withdrawn_targets] == ["music"]
    assert resolved.approval.status == "conditional_approval"
    assert resolved.approval.is_final_approved is False


def test_case_3_keep_original_request_resolves_as_withdrawal() -> None:
    """Case 3 regression: 'Actually keep the original music.' emitted as `request` still withdraws music."""
    messages = parse_transcript(
        "[Mon 10:00] Client: Remove music.\n"
        "[Mon 10:01] Client: Actually keep the original music."
    )
    extraction = ExtractionResult(
        events=[
            ExtractedEvent(
                source_message_id="msg_1",
                target="music",
                target_label="Music",
                event_type="request",
                instruction="Remove music.",
                summary="Remove the music.",
            ),
            ExtractedEvent(
                source_message_id="msg_2",
                target="music",
                target_label="Music",
                event_type="request",
                instruction="Keep the original music.",
                summary="Keep original music unchanged.",
                quote="Actually keep the original music.",
            ),
        ]
    )

    resolved = resolve_feedback_state(messages, extraction)
    changes = build_editor_changes(resolved)

    assert resolved.active_tasks == []
    assert [t.target for t in resolved.withdrawn_targets] == ["music"]
    assert len(changes) == 1
    assert changes[0].status == "withdrawn"
    assert changes[0].action_required is False
    assert resolved.contradictions == []
    assert resolved.approval.status == "pending_approval"
    assert resolved.approval.is_final_approved is False
