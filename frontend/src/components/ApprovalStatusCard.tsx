import { AlertTriangle, CheckCircle2, Clock, Info } from "lucide-react";
import type { ApprovalStatusDetail } from "../types";

interface ApprovalStatusCardProps {
  approval: ApprovalStatusDetail;
  actionableCount: number;
  onSelectMessages: (ids: string[]) => void;
}

export function ApprovalStatusCard({
  approval,
  actionableCount,
  onSelectMessages,
}: ApprovalStatusCardProps) {
  const isApproved = approval.is_final_approved;
  const badgeLabel = isApproved
    ? "Approved"
    : approval.status === "conditional_approval"
      ? "Conditional"
      : approval.status === "approval_withdrawn"
        ? "On Hold"
        : approval.status === "conflicting_instructions"
          ? "Conflict"
          : approval.status === "unresolved_ambiguous"
            ? "Needs Review"
            : approval.status === "changes_requested"
              ? "Changes Open"
              : "Pending";

  const nextStep = isApproved
    ? "Final approval recorded. Ready to lock and deliver this cut."
    : approval.status === "conditional_approval"
      ? `Apply the ${actionableCount} actionable change${actionableCount === 1 ? "" : "s"} and send for final approval.`
      : approval.status === "approval_withdrawn"
        ? "Do not publish yet. Resolve open items and request fresh confirmation."
        : approval.status === "conflicting_instructions"
          ? "Pause conflicting edits and confirm direction with the client."
          : approval.status === "unresolved_ambiguous"
            ? "Request clarification on the flagged items before executing edits."
            : actionableCount > 0
              ? `Apply the ${actionableCount} requested change${actionableCount === 1 ? "" : "s"} and share the updated cut.`
              : "Await client confirmation before finalizing.";

  const Icon = isApproved
    ? CheckCircle2
    : approval.status === "pending_approval" || approval.status === "changes_requested"
      ? Clock
      : AlertTriangle;

  return (
    <section className="rounded-xl border border-line bg-surface p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-start gap-2.5">
          <Icon
            className={`mt-0.5 h-4 w-4 shrink-0 ${isApproved ? "text-forest" : "text-ink"}`}
          />
          <div>
            <h2 className="text-sm font-semibold text-ink">Approval Status</h2>
            <p className="mt-1 text-xs leading-relaxed text-muted">{approval.summary}</p>
          </div>
        </div>

        <span
          className={`shrink-0 rounded-full border border-line px-2.5 py-0.5 text-[11px] font-medium ${
            isApproved ? "bg-sage text-forest" : "bg-champagne text-ink"
          }`}
        >
          {badgeLabel}
        </span>
      </div>

      {(approval.approved_version ||
        approval.latest_version ||
        approval.version_boundary_blocked ||
        approval.authority_uncertain) && (
        <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[11px]">
          {approval.approved_version && (
            <span className="rounded border border-line bg-canvas px-2 py-0.5 font-mono text-ink">
              Approved: {approval.approved_version}
            </span>
          )}
          {approval.latest_version && (
            <span className="rounded border border-line bg-canvas px-2 py-0.5 font-mono text-ink">
              Latest: {approval.latest_version}
            </span>
          )}
          {approval.version_boundary_blocked && (
            <span className="rounded border border-line bg-champagne px-2 py-0.5 font-medium text-ink">
              Version boundary blocked
            </span>
          )}
          {approval.authority_uncertain && (
            <span className="rounded border border-line bg-champagne px-2 py-0.5 font-medium text-ink">
              Authority unconfirmed
            </span>
          )}
        </div>
      )}

      <div
        className={`mt-3.5 flex items-start gap-2 rounded-lg border border-line px-3.5 py-2.5 text-xs ${
          isApproved ? "bg-sage text-forest" : "bg-champagne text-ink"
        }`}
      >
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        <div className="min-w-0 flex-1 leading-relaxed">
          <div className="font-semibold">Next step</div>
          <div className={isApproved ? "text-forest" : "text-muted"}>{nextStep}</div>
        </div>
      </div>

      {approval.approval_message_ids.length > 0 && (
        <div className="mt-3 flex justify-end">
          <button
            type="button"
            onClick={() => onSelectMessages(approval.approval_message_ids)}
            className="font-mono text-[11px] text-forest hover:underline underline-offset-2"
          >
            Source: {approval.approval_message_ids.join(", ")}
          </button>
        </div>
      )}
    </section>
  );
}
