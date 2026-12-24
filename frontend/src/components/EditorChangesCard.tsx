import { ArrowUpRight, CheckSquare } from "lucide-react";
import type { EditorChangeItem } from "../types";

interface EditorChangesCardProps {
  changes: EditorChangeItem[];
  onSelectMessages: (ids: string[]) => void;
}

export function EditorChangesCard({ changes, onSelectMessages }: EditorChangesCardProps) {
  const actionableCount = changes.filter((c) => c.action_required).length;

  return (
    <section className="rounded-xl border border-line bg-surface">
      <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
        <div className="flex items-center gap-2">
          <CheckSquare className="h-4 w-4 text-forest" />
          <h2 className="text-sm font-semibold text-ink">Editor Change List</h2>
        </div>
        <span className="font-mono text-xs tabular-nums text-muted">
          {actionableCount} actionable / {changes.length} total
        </span>
      </div>

      {changes.length === 0 ? (
        <div className="p-6 text-center text-xs text-muted">
          No unambiguous actionable edits queued. Expand Contradictions &amp; Review Flags below to inspect pending items.
        </div>
      ) : (
        <ol className="divide-y divide-line">
          {changes.map((item) => {
            const isWithdrawn = item.status === "withdrawn";
            const isCompleted = item.status === "completed";
            const statusLabel = isWithdrawn
              ? "Withdrawn · No action"
              : isCompleted
                ? "Completed"
                : item.action_required
                  ? "Action required"
                  : item.status;

            return (
              <li key={`${item.number}-${item.target}`} className="px-5 py-4">
                <div className="flex items-start gap-3.5">
                  <span
                    className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-line font-mono text-xs font-semibold tabular-nums ${
                      item.action_required
                        ? "bg-sage text-forest"
                        : "bg-canvas text-muted"
                    }`}
                  >
                    {item.number}
                  </span>

                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-ink">{item.target_label}</span>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide ${
                            item.action_required
                              ? "bg-sage text-forest"
                              : isCompleted
                                ? "bg-sage text-forest"
                                : "border border-line bg-canvas text-muted"
                          }`}
                        >
                          {statusLabel}
                        </span>
                        {item.content_version && (
                          <span className="rounded border border-line bg-canvas px-1.5 py-0.5 font-mono text-[10px] text-ink">
                            {item.content_version}
                          </span>
                        )}
                      </div>

                      <button
                        type="button"
                        onClick={() => onSelectMessages(item.source_message_ids)}
                        className="inline-flex shrink-0 items-center gap-1 rounded-md border border-line bg-sage px-2 py-0.5 font-mono text-[11px] text-forest transition-opacity hover:opacity-80"
                      >
                        {item.source_message_ids.join(", ")}
                        <ArrowUpRight className="h-3 w-3" />
                      </button>
                    </div>

                    <p
                      className={`mt-1 text-sm leading-snug ${
                        isWithdrawn ? "text-muted" : "text-ink"
                      }`}
                    >
                      {item.instruction}
                    </p>

                    {(item.speaker || item.timestamp || item.confidence !== null || item.supersedes_message_ids.length > 0) && (
                      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-muted">
                        {item.speaker && (
                          <span>
                            {item.speaker} <span className="font-mono">({item.speaker_role})</span>
                          </span>
                        )}
                        {item.timestamp && <span className="font-mono">{item.timestamp}</span>}
                        {item.confidence !== null && (
                          <span className="font-mono">
                            conf {Math.round(item.confidence * 100)}%
                          </span>
                        )}
                        {item.supersedes_message_ids.length > 0 && (
                          <span className="font-mono">
                            supersedes {item.supersedes_message_ids.join(", ")}
                          </span>
                        )}
                      </div>
                    )}

                    {item.original_text && (
                      <blockquote className="mt-1.5 border-l border-line pl-2.5 text-xs italic text-muted">
                        &ldquo;{item.original_text}&rdquo;
                      </blockquote>
                    )}
                  </div>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
