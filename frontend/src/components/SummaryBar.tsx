import { CheckCircle2, Info } from "lucide-react";
import type { ApprovalStatusDetail, SummaryCounts } from "../types";

interface SummaryBarProps {
  summary: SummaryCounts;
  actionableCount: number;
  reviewFlagCount: number;
  contradictionCount: number;
  needsHumanReview: boolean;
  detectedVersions: string[];
  approval: ApprovalStatusDetail;
}

export function SummaryBar({
  summary,
  actionableCount,
  reviewFlagCount,
  contradictionCount,
  needsHumanReview,
  detectedVersions,
  approval,
}: SummaryBarProps) {
  const shortApproval = approval.is_final_approved
    ? "Approved"
    : approval.status === "conditional_approval"
      ? "Conditional"
      : approval.status === "approval_withdrawn"
        ? "On Hold"
        : approval.status === "conflicting_instructions"
          ? "Conflicting"
          : approval.status === "unresolved_ambiguous"
            ? "Needs Review"
            : approval.status === "changes_requested"
              ? "Changes Open"
              : "Pending";

  const metrics = [
    { label: "Messages", value: summary.total_messages },
    { label: "Active edits", value: actionableCount },
    { label: "Withdrawn", value: summary.withdrawn_requests },
    { label: "Revisions", value: summary.revisions },
    { label: "Contradictions", value: contradictionCount },
    { label: "Ambiguities", value: summary.ambiguities },
    { label: "Review flags", value: reviewFlagCount },
  ];

  return (
    <section
      aria-label="Analysis summary"
      className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-line bg-sage px-4 py-3"
    >
      <div className="flex min-w-0 items-center gap-3">
        <div
          className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${
            needsHumanReview ? "bg-champagne text-ink border border-line" : "bg-forest text-surface"
          }`}
        >
          {needsHumanReview ? (
            <Info className="h-4 w-4" />
          ) : (
            <CheckCircle2 className="h-4 w-4" />
          )}
        </div>
        <div className="min-w-0">
          <div className="text-sm font-semibold text-ink">
            {needsHumanReview ? "Review Required" : "Analysis Processed"}
          </div>
          <p className="truncate text-xs text-muted">
            {needsHumanReview
              ? "Unresolved items require confirmation before final approval."
              : "Feedback extracted, conflicts resolved, and editor changes generated."}
            {detectedVersions.length > 0 ? ` · ${detectedVersions.join(", ")}` : ""}
          </p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-line lg:border-l lg:pl-4">
          {metrics.map((m) => (
            <div key={m.label} className="flex flex-col items-start">
              <span className="font-mono text-sm font-semibold leading-tight tabular-nums text-ink">
                {m.value}
              </span>
              <span className="text-[11px] leading-tight text-muted">{m.label}</span>
            </div>
          ))}
        </div>

        <div
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-xs ${
            approval.is_final_approved ? "bg-surface text-forest" : "bg-champagne text-ink"
          }`}
        >
          <div className="leading-tight">
            <div className="text-[10px] text-muted">Approval</div>
            <div className="font-semibold">{shortApproval}</div>
          </div>
        </div>
      </div>
    </section>
  );
}
