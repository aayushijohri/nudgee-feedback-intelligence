import type { SummaryCounts } from "../types";

interface SummaryBarProps {
  summary: SummaryCounts;
  needsHumanReview: boolean;
}

export function SummaryBar({ summary, needsHumanReview }: SummaryBarProps) {
  const stats = [
    { label: "Messages", value: summary.total_messages, tone: "text-slate-900" },
    { label: "Active Edits", value: summary.active_changes, tone: "text-indigo-700" },
    { label: "Withdrawn", value: summary.withdrawn_requests, tone: "text-slate-700" },
    { label: "Revisions", value: summary.revisions, tone: "text-slate-700" },
    {
      label: "Contradictions",
      value: summary.contradictions,
      tone: summary.contradictions > 0 ? "text-rose-700" : "text-slate-700",
    },
    {
      label: "Ambiguities",
      value: summary.ambiguities,
      tone: summary.ambiguities > 0 ? "text-rose-700" : "text-slate-700",
    },
    {
      label: "Flags",
      value: summary.total_flags,
      tone: summary.total_flags > 0 ? "text-amber-700" : "text-slate-700",
    },
  ];

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-sm">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-8">
        {stats.map((stat) => (
          <div key={stat.label} className="rounded-lg bg-slate-50 px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
              {stat.label}
            </div>
            <div className={`mt-0.5 text-lg font-semibold tabular-nums ${stat.tone}`}>
              {stat.value}
            </div>
          </div>
        ))}

        <div className="rounded-lg bg-slate-50 px-3 py-2">
          <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
            Review Gate
          </div>
          <div className="mt-1">
            {needsHumanReview ? (
              <span className="inline-flex items-center rounded-md bg-rose-100 px-2 py-0.5 text-xs font-semibold text-rose-800">
                Needs Review
              </span>
            ) : (
              <span className="inline-flex items-center rounded-md bg-emerald-100 px-2 py-0.5 text-xs font-semibold text-emerald-800">
                Clear to Edit
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
