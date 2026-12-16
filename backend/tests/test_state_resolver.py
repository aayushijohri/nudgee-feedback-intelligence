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
    """Test 1: Original sample — 4 consolidated items, music reversal resolved, end-card pending, no false final approval."""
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
    assert changes[1].instruction == "Keep music unchanged; the earlier volume-reduction request was withdrawn."
    assert changes[1].status == "withdrawn"
    assert changes[1].action_required is False
    assert changes[2].instruction == "Correct caption offer date from 12th to 15th."
    assert changes[3].instruction == "Change end-card colour to brand green."

    # Music must not appear in active_tasks
    assert [t.target for t in resolved.active_tasks] == ["logo", "caption", "end_card"]
    assert [t.target for t in resolved.withdrawn_targets] == ["music"]

    # Approval must NOT be final
    assert resolved.approval.is_final_approved is False
    assert resolved.approval.status == "conditional_pending_changes"
    assert resolved.needs_human_review is False

    flag_categories = {(f.target, f.category) for f in resolved.flags}
    assert ("music", "resolved_reversal") in flag_categories
    assert ("end_card", "approval_conflict") in flag_categories

    # Reply must not claim completed or final approval
    assert "final approval" in reply.lower()
    assert "pending" in reply.lower()
    assert "already completed" not in reply.lower()


def test_multiple_revisions_only_latest_instruction_active() -> None:
    """Test 2: Multiple revisions — only latest instruction active, full history retained."""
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
    assert len(caption_state.history) == 3

    changes = build_editor_changes(resolved)
    assert len(changes) == 1
    assert changes[0].instruction == "Change offer date to 18th."
    assert any(f.category == "revision" for f in resolved.flags)


def test_explicit_withdrawal_removed_from_active_tasks() -> None:
    """Test 3: Explicit withdrawal — withdrawn request removed from active tasks."""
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
    assert resolved.withdrawn_targets[0].active_instruction is None
    assert any(f.category == "resolved_reversal" for f in resolved.flags)

    changes = build_editor_changes(resolved)
    assert all(c.action_required is False for c in changes)


def test_unresolved_contradiction_flagged_not_guessed() -> None:
    """Test 4: Unresolved contradiction — flagged for clarification, not silently guessed."""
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
    assert resolved.needs_human_review is True
    assert any(f.category == "contradiction" and f.requires_clarification for f in resolved.flags)

    changes = build_editor_changes(resolved)
    assert changes == []


def test_approval_followed_by_new_change_not_final_approved() -> None:
    """Test 5: Approval followed by another change — final approval not confirmed."""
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
    assert resolved.approval.status == "conditional_pending_changes"
    assert any(f.category == "approval_conflict" for f in resolved.flags)

    reply = build_client_reply(resolved)
    assert "final sign-off" in reply.lower() or "pending" in reply.lower()


def test_ambiguous_feedback_requires_clarification_without_inventing_edit() -> None:
    """Test 6: Ambiguous feedback — clarification required, no invented edit."""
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
    assert resolved.needs_human_review is True
    assert any(f.category == "ambiguity" and f.requires_clarification for f in resolved.flags)
    assert build_editor_changes(resolved) == []

    reply = build_client_reply(resolved)
    assert "clarify" in reply.lower()


def test_invalid_source_message_references_rejected() -> None:
    """Test 8: Invalid message references rejected deterministically."""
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
