import { ArrowUpRight, ChevronDown, ChevronUp, Flag } from "lucide-react";
import { useState } from "react";
import type { FlagItem } from "../types";

interface FlagsReportCardProps {
  flags: FlagItem[];
  humanReviewReasons: string[];
  onSelectMessages: (ids: string[]) => void;
}

export function FlagsReportCard({
  flags,
  humanReviewReasons,
  onSelectMessages,
}: FlagsReportCardProps) {
  const [open, setOpen] = useState(false);

  return (
    <section className="rounded-xl border border-line bg-surface">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-3 px-5 py-3.5 text-left transition-colors hover:bg-canvas/60"
      >
        <div className="flex items-center gap-2">
          <Flag className="h-4 w-4 text-ink" />
          <h2 className="text-sm font-semibold text-ink">Contradictions &amp; Review Flags</h2>
        </div>

        <div className="flex items-center gap-2 text-xs text-muted">
          <span className="font-mono tabular-nums">
            {flags.length} flag{flags.length === 1 ? "" : "s"}
          </span>
          {open ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </div>
      </button>

      {open && (
        <div className="border-t border-line">
          {humanReviewReasons.length > 0 && (
            <div className="border-b border-line bg-champagne px-5 py-3 text-xs text-ink">
              <p className="font-semibold">Human review required:</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 text-muted">
                {humanReviewReasons.map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>
            </div>
          )}

          {flags.length === 0 ? (
            <div className="px-5 py-4 text-xs text-muted">
              No reversals, contradictions, authority warnings, or ambiguities detected.
            </div>
          ) : (
            <ul className="divide-y divide-line">
              {flags.map((flag, idx) => {
                const isConflictOrAction = flag.severity === "action_required" || flag.severity === "warning";
                return (
                  <li key={`${flag.target}-${flag.category}-${idx}`} className="px-5 py-3.5">
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-semibold text-ink">{flag.title}</span>
                          <span
                            className={`rounded border border-line px-1.5 py-0.5 font-mono text-[10px] ${
                              isConflictOrAction
                                ? "bg-champagne text-ink"
                                : "bg-canvas text-muted"
                            }`}
                          >
                            {flag.category}
                          </span>
                          {flag.content_version && (
                            <span className="rounded border border-line bg-canvas px-1.5 py-0.5 font-mono text-[10px] text-ink">
                              {flag.content_version}
                            </span>
                          )}
                        </div>
                        <p className="mt-1 text-xs leading-relaxed text-muted">
                          {flag.description}
                        </p>
                      </div>

                      {flag.source_message_ids.length > 0 && (
                        <button
                          type="button"
                          onClick={() => onSelectMessages(flag.source_message_ids)}
                          className="inline-flex shrink-0 items-center gap-0.5 rounded-md border border-line bg-sage px-2 py-0.5 font-mono text-[10px] text-forest hover:opacity-80"
                        >
                          {flag.source_message_ids.join(", ")}
                          <ArrowUpRight className="h-2.5 w-2.5" />
                        </button>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
