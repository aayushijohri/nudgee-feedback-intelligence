import { AlertCircle, AlertTriangle, CheckCircle2, Info, RefreshCw, ShieldAlert } from "lucide-react";
import type { FlagCategory, FlagItem } from "../types";

interface FlagsReportCardProps {
  flags: FlagItem[];
}

const CATEGORY_META: Record<
  FlagCategory,
  { label: string; badgeClass: string; borderClass: string }
> = {
  resolved_reversal: {
    label: "Resolved Reversal",
    badgeClass: "bg-slate-100 text-slate-700 border-slate-200",
    borderClass: "border-l-slate-400",
  },
  revision: {
    label: "Revision Applied",
    badgeClass: "bg-indigo-50 text-indigo-700 border-indigo-200",
    borderClass: "border-l-indigo-500",
  },
  approval_conflict: {
    label: "Approval Conflict",
    badgeClass: "bg-amber-50 text-amber-800 border-amber-200",
    borderClass: "border-l-amber-500",
  },
  contradiction: {
    label: "Contradiction",
    badgeClass: "bg-rose-50 text-rose-800 border-rose-200",
    borderClass: "border-l-rose-500",
  },
  ambiguity: {
    label: "Ambiguity",
    badgeClass: "bg-rose-50 text-rose-800 border-rose-200",
    borderClass: "border-l-rose-500",
  },
};

function FlagIcon({ category }: { category: FlagCategory }) {
  switch (category) {
    case "resolved_reversal":
      return <Info className="h-4 w-4 text-slate-500" />;
    case "revision":
      return <RefreshCw className="h-4 w-4 text-indigo-600" />;
    case "approval_conflict":
      return <AlertTriangle className="h-4 w-4 text-amber-600" />;
    case "contradiction":
      return <ShieldAlert className="h-4 w-4 text-rose-600" />;
    case "ambiguity":
      return <AlertCircle className="h-4 w-4 text-rose-600" />;
  }
}

export function FlagsReportCard({ flags }: FlagsReportCardProps) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5 sm:px-5">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">
            Contradictions, Revisions &amp; State Flags
          </h2>
          <p className="text-xs text-slate-500">
            Audit trail of reversals, superseding edits, ambiguities, and approval edge cases
          </p>
        </div>
        <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
          {flags.length} {flags.length === 1 ? "flag" : "flags"}
        </span>
      </div>

      <div className="p-4 sm:p-5">
        {flags.length === 0 ? (
          <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50/60 px-4 py-3 text-xs text-emerald-800">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
            No contradictions, withdrawals, ambiguities, or approval conflicts detected.
          </div>
        ) : (
          <div className="space-y-3">
            {flags.map((flag, idx) => {
              const meta = CATEGORY_META[flag.category];
              return (
                <div
                  key={`${flag.target}-${flag.category}-${idx}`}
                  className={`rounded-lg border border-slate-200 border-l-4 ${meta.borderClass} bg-white px-4 py-3`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <FlagIcon category={flag.category} />
                      <span className="text-sm font-semibold text-slate-900">{flag.title}</span>
                    </div>

                    <div className="flex items-center gap-2">
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${meta.badgeClass}`}
                      >
                        {meta.label}
                      </span>
                      {flag.requires_clarification && (
                        <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[11px] font-semibold text-rose-800">
                          Human Review
                        </span>
                      )}
                    </div>
                  </div>

                  <p className="mt-1.5 text-xs leading-relaxed text-slate-700">
                    {flag.description}
                  </p>

                  {flag.source_message_ids.length > 0 && (
                    <div className="mt-2 font-mono text-[11px] text-slate-400">
                      Sources: {flag.source_message_ids.join(", ")}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
