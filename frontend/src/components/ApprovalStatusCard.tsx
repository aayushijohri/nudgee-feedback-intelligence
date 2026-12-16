import { AlertTriangle, CheckCircle2, Clock, ShieldAlert } from "lucide-react";
import type { ApprovalStatusDetail } from "../types";

interface ApprovalStatusCardProps {
  approval: ApprovalStatusDetail;
}

export function ApprovalStatusCard({ approval }: ApprovalStatusCardProps) {
  const styleMap = {
    approved: {
      container: "border-emerald-200 bg-emerald-50/70",
      badge: "bg-emerald-100 text-emerald-800 border-emerald-200",
      icon: <CheckCircle2 className="h-4 w-4 text-emerald-600" />,
    },
    conditional_pending_changes: {
      container: "border-amber-200 bg-amber-50/70",
      badge: "bg-amber-100 text-amber-900 border-amber-200",
      icon: <AlertTriangle className="h-4 w-4 text-amber-600" />,
    },
    blocked_needs_clarification: {
      container: "border-rose-200 bg-rose-50/70",
      badge: "bg-rose-100 text-rose-800 border-rose-200",
      icon: <ShieldAlert className="h-4 w-4 text-rose-600" />,
    },
    not_approved: {
      container: "border-slate-200 bg-slate-50",
      badge: "bg-slate-200 text-slate-800 border-slate-300",
      icon: <Clock className="h-4 w-4 text-slate-600" />,
    },
  } as const;

  const current = styleMap[approval.status];

  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5 sm:px-5">
        <h2 className="text-sm font-semibold text-slate-900">Approval State</h2>
        <span
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${current.badge}`}
        >
          {current.icon}
          {approval.is_final_approved ? "Final Approved" : "Not Final Approved"}
        </span>
      </div>

      <div className="p-4 sm:p-5">
        <div className={`rounded-lg border px-4 py-3 ${current.container}`}>
          <div className="text-sm font-semibold text-slate-900">{approval.label}</div>
          <p className="mt-1 text-xs leading-relaxed text-slate-700">{approval.summary}</p>

          {approval.pending_change_targets.length > 0 && (
            <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Open targets:
              </span>
              {approval.pending_change_targets.map((target) => (
                <span
                  key={target}
                  className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-xs font-medium text-slate-700"
                >
                  {target}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
