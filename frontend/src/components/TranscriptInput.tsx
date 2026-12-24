import { Eye, FileText, Loader2, Play, RotateCcw, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import type { ParsedMessage } from "../types";

interface TranscriptInputProps {
  transcript: string;
  parsedMessages: ParsedMessage[];
  highlightedIds: string[];
  onClearHighlight: () => void;
  onChange: (value: string) => void;
  onLoadSample: () => void;
  onClear: () => void;
  onAnalyze: () => void;
  isLoading: boolean;
  isSampleLoaded: boolean;
  isStale: boolean;
}

export function TranscriptInput({
  transcript,
  parsedMessages,
  highlightedIds,
  onClearHighlight,
  onChange,
  onLoadSample,
  onClear,
  onAnalyze,
  isLoading,
  isSampleLoaded,
  isStale,
}: TranscriptInputProps) {
  const [view, setView] = useState<"edit" | "timeline">("edit");

  useEffect(() => {
    if (highlightedIds.length > 0 && parsedMessages.length > 0) {
      setView("timeline");
      const firstId = highlightedIds[0];
      requestAnimationFrame(() => {
        const el = document.getElementById(`transcript-${firstId}`);
        el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
    }
  }, [highlightedIds, parsedMessages.length]);

  const canAnalyze = transcript.trim().length > 0 && !isLoading;

  return (
    <section className="flex flex-col rounded-xl border border-line bg-surface p-5">
      <div>
        <h2 className="text-sm font-semibold text-ink">Conversation Workspace</h2>
        <p className="mt-0.5 text-xs text-muted">
          Paste WhatsApp lines with <span className="font-mono">[Timestamp] Speaker: message</span>
        </p>
      </div>

      <div className="mt-3.5 inline-flex w-fit items-center gap-1 rounded-lg border border-line bg-canvas p-0.5 text-xs">
        <button
          type="button"
          onClick={() => setView("edit")}
          className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors ${
            view === "edit"
              ? "border border-forest/20 bg-sage text-forest"
              : "border border-transparent text-muted hover:text-ink"
          }`}
        >
          <FileText className="h-3.5 w-3.5" />
          Raw
        </button>
        <button
          type="button"
          onClick={() => setView("timeline")}
          disabled={parsedMessages.length === 0}
          className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition-colors disabled:opacity-45 ${
            view === "timeline"
              ? "border border-forest/20 bg-sage text-forest"
              : "border border-transparent text-muted hover:text-ink"
          }`}
        >
          <Eye className="h-3.5 w-3.5" />
          Timeline ({parsedMessages.length})
        </button>
      </div>

      <div className="mt-3">
        {view === "edit" ? (
          <textarea
            value={transcript}
            onChange={(e) => onChange(e.target.value)}
            rows={9}
            spellCheck={false}
            placeholder="[Mon 10:02] Client: logo thoda bada karo"
            aria-label="WhatsApp conversation transcript"
            className="w-full resize-y rounded-lg border border-line bg-canvas p-3.5 font-mono text-xs leading-relaxed text-ink placeholder:text-muted/70 focus:border-forest focus:outline-none"
          />
        ) : (
          <div className="max-h-[260px] space-y-2 overflow-y-auto pr-1">
            {highlightedIds.length > 0 && (
              <div className="mb-1 flex items-center justify-between rounded-lg border border-line bg-sage px-3 py-1.5 text-xs text-forest">
                <span>
                  Source: <span className="font-mono font-medium">{highlightedIds.join(", ")}</span>
                </span>
                <button
                  type="button"
                  onClick={onClearHighlight}
                  className="font-medium underline underline-offset-2"
                >
                  Clear
                </button>
              </div>
            )}
            {parsedMessages.map((msg) => {
              const isHighlighted = highlightedIds.includes(msg.message_id);
              return (
                <div
                  key={msg.message_id}
                  id={`transcript-${msg.message_id}`}
                  className={`rounded-lg border p-3 ${
                    isHighlighted ? "border-forest bg-sage" : "border-line bg-canvas"
                  }`}
                >
                  <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono text-muted">{msg.message_id}</span>
                      <span className="font-medium text-ink">{msg.speaker}</span>
                      <span
                        className={`rounded border border-line px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${
                          msg.has_approval_authority
                            ? "bg-sage text-forest"
                            : "bg-surface text-muted"
                        }`}
                      >
                        {msg.speaker_role}
                      </span>
                      {msg.content_version && (
                        <span className="rounded border border-line bg-surface px-1.5 py-0.5 font-mono text-[10px] text-ink">
                          {msg.content_version}
                        </span>
                      )}
                    </div>
                    <span className="font-mono text-muted">{msg.timestamp}</span>
                  </div>
                  <p className="whitespace-pre-wrap text-xs leading-relaxed text-ink">{msg.text}</p>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onLoadSample}
            disabled={isSampleLoaded || isLoading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-2 text-xs font-medium text-ink hover:bg-canvas disabled:opacity-45"
          >
            <RotateCcw className="h-3.5 w-3.5 text-muted" />
            Load sample
          </button>
          <button
            type="button"
            onClick={onClear}
            disabled={!transcript || isLoading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-2 text-xs font-medium text-muted hover:bg-canvas hover:text-ink disabled:opacity-45"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Clear
          </button>
        </div>

        <button
          type="button"
          onClick={onAnalyze}
          disabled={!canAnalyze}
          className="inline-flex items-center gap-1.5 rounded-lg bg-forest px-4 py-2 text-xs font-medium text-surface transition-opacity hover:opacity-90 disabled:opacity-45"
        >
          {isLoading ? (
            <>
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              Analyzing&hellip;
            </>
          ) : (
            <>
              <Play className="h-3.5 w-3.5" />
              {isStale ? "Re-analyze feedback" : "Analyze feedback"}
            </>
          )}
        </button>
      </div>
    </section>
  );
}
