import { CheckCircle2, ListChecks, MinusCircle } from "lucide-react";
import type { EditorChangeItem } from "../types";

interface EditorChangesCardProps {
  changes: EditorChangeItem[];
}

export function EditorChangesCard({ changes }: EditorChangesCardProps) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5 sm:px-5">
        <div className="flex items-center gap-2">
          <ListChecks className="h-4 w-4 text-indigo-600" />
          <h2 className="text-sm font-semibold text-slate-900">Consolidated Editor Changes</h2>
        </div>
        <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
          {changes.length} {changes.length === 1 ? "item" : "items"}
        </span>
      </div>

      <div className="p-4 sm:p-5">
        {changes.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50 px-4 py-6 text-center text-xs text-slate-500">
            No resolved editing instructions yet. Check the diagnostic flags below for items awaiting client clarification.
          </div>
        ) : (
          <ol className="space-y-2.5">
            {changes.map((item) => {
              const isWithdrawn = item.status === "withdrawn";
              return (
                <li
                  key={`${item.number}-${item.target}`}
                  className={`flex items-start gap-3 rounded-lg border px-3.5 py-3 ${
                    isWithdrawn
                      ? "border-slate-200 bg-slate-50/80 text-slate-600"
                      : "border-slate-200 bg-white text-slate-900"
                  }`}
                >
                  <span
                    className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-xs font-semibold tabular-nums ${
                      isWithdrawn
                        ? "bg-slate-200 text-slate-700"
                        : "bg-indigo-50 text-indigo-700"
                    }`}
                  >
                    {item.number}
                  </span>

                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                        {item.target_label}
                      </span>
                      {isWithdrawn ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-slate-200/80 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                          <MinusCircle className="h-3 w-3" />
                          Withdrawn · No Edit
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700">
                          <CheckCircle2 className="h-3 w-3" />
                          Active Edit
                        </span>
                      )}
                      <span className="font-mono text-[11px] text-slate-400">
                        {item.source_message_ids.join(", ")}
                      </span>
                    </div>
                    <p
                      className={`mt-1 text-sm leading-relaxed ${
                        isWithdrawn ? "text-slate-600" : "text-slate-800"
                      }`}
                    >
                      {item.instruction}
                    </p>
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </section>
  );
}
