import { Loader2, Play, RotateCcw, Trash2 } from "lucide-react";

interface TranscriptInputProps {
  transcript: string;
  onChange: (value: string) => void;
  onLoadSample: () => void;
  onClear: () => void;
  onAnalyze: () => void;
  isLoading: boolean;
  isSampleLoaded: boolean;
}

export function TranscriptInput({
  transcript,
  onChange,
  onLoadSample,
  onClear,
  onAnalyze,
  isLoading,
  isSampleLoaded,
}: TranscriptInputProps) {
  const lineCount = transcript
    .split(/\r?\n/)
    .filter((line) => line.trim().length > 0).length;

  return (
    <section className="flex flex-col rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3.5 sm:px-5">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">WhatsApp Feedback Transcript</h2>
          <p className="text-xs text-slate-500">
            Supports English &amp; Hinglish lines in{" "}
            <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[11px] text-slate-700">
              [Day HH:MM] Speaker: message
            </code>{" "}
            format
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onLoadSample}
            disabled={isLoading || isSampleLoaded}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Load Sample
          </button>
          <button
            type="button"
            onClick={onClear}
            disabled={isLoading || transcript.trim().length === 0}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            title="Clear transcript"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Clear
          </button>
        </div>
      </div>

      <div className="p-4 sm:p-5">
        <label htmlFor="transcript-editor" className="sr-only">
          WhatsApp transcript
        </label>
        <textarea
          id="transcript-editor"
          rows={11}
          value={transcript}
          onChange={(e) => onChange(e.target.value)}
          disabled={isLoading}
          placeholder="[Mon 10:02] Client: logo thoda bada karo"
          className="w-full resize-y rounded-lg border border-slate-300 bg-slate-50/60 px-3.5 py-3 font-mono text-xs leading-6 text-slate-800 placeholder:text-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:opacity-60"
        />

        <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
          <span className="text-xs text-slate-500">
            {lineCount} non-empty {lineCount === 1 ? "line" : "lines"}
          </span>

          <button
            type="button"
            onClick={onAnalyze}
            disabled={isLoading || transcript.trim().length === 0}
            className="inline-flex items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-sm transition hover:bg-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2 disabled:cursor-not-allowed disabled:bg-indigo-400"
          >
            {isLoading ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Analysing Feedback...
              </>
            ) : (
              <>
                <Play className="h-4 w-4" />
                Analyse Feedback
              </>
            )}
          </button>
        </div>
      </div>
    </section>
  );
}
