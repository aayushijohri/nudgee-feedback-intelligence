import { AlertOctagon, FlaskConical } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { ApiRequestError, analyzeTranscript, fetchHealth } from "./api";
import { ApprovalStatusCard } from "./components/ApprovalStatusCard";
import { ClientReplyCard } from "./components/ClientReplyCard";
import { EditorChangesCard } from "./components/EditorChangesCard";
import { FlagsReportCard } from "./components/FlagsReportCard";
import { Header } from "./components/Header";
import { SummaryBar } from "./components/SummaryBar";
import { TranscriptInput } from "./components/TranscriptInput";
import { SAMPLE_TRANSCRIPT } from "./constants";
import type { AnalyzeResponse, HealthResponse } from "./types";

export default function App() {
  const [transcript, setTranscript] = useState<string>(SAMPLE_TRANSCRIPT);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [result, setResult] = useState<AnalyzeResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [error, setError] = useState<{ message: string; details?: string | null } | null>(null);

  const runAnalysis = useCallback(async (inputTranscript: string) => {
    setIsLoading(true);
    setError(null);
    try {
      const response = await analyzeTranscript(inputTranscript, "auto");
      setResult(response);
    } catch (err) {
      if (err instanceof ApiRequestError) {
        setError({ message: err.message, details: err.details });
      } else {
        setError({
          message:
            err instanceof Error
              ? err.message
              : "Failed to analyze transcript. Verify the backend server is running.",
        });
      }
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    fetchHealth()
      .then((h) => {
        if (!active) return;
        setHealth(h);
        setHealthError(null);
      })
      .catch((err) => {
        if (!active) return;
        setHealthError(err instanceof Error ? err.message : "Backend unreachable");
      });

    // Analyze the preloaded sample on initial mount so the user sees live backend results immediately
    runAnalysis(SAMPLE_TRANSCRIPT);

    return () => {
      active = false;
    };
  }, [runAnalysis]);

  const handleLoadSample = () => {
    setTranscript(SAMPLE_TRANSCRIPT);
    setError(null);
  };

  const handleClear = () => {
    setTranscript("");
    setError(null);
  };

  const handleAnalyze = () => {
    void runAnalysis(transcript);
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <Header
        health={health}
        activeMode={result?.mode ?? null}
        modelName={result?.model_name ?? null}
        healthError={healthError}
      />

      <main className="mx-auto max-w-7xl space-y-5 px-4 py-6 sm:px-6 lg:px-8">
        {result?.is_demo && (
          <div className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
            <FlaskConical className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
            <div>
              <span className="font-semibold">Demo Mode active:</span>{" "}
              <span className="text-amber-800">
                No <code className="rounded bg-amber-100 px-1 py-0.5 font-mono">GEMINI_API_KEY</code>{" "}
                is configured on the server. Event extraction is running through the deterministic
                demo extractor (<code className="font-mono">{result.model_name}</code>) and is not
                calling Gemini.
              </span>
            </div>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="flex items-start gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3.5 text-sm text-rose-900"
          >
            <AlertOctagon className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
            <div className="min-w-0 flex-1">
              <div className="font-semibold">{error.message}</div>
              {error.details && (
                <p className="mt-1 break-words font-mono text-xs text-rose-700">{error.details}</p>
              )}
            </div>
          </div>
        )}

        {result && (
          <SummaryBar summary={result.summary} needsHumanReview={result.needs_human_review} />
        )}

        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <div className="space-y-5 lg:col-span-5">
            <TranscriptInput
              transcript={transcript}
              onChange={setTranscript}
              onLoadSample={handleLoadSample}
              onClear={handleClear}
              onAnalyze={handleAnalyze}
              isLoading={isLoading}
              isSampleLoaded={transcript.trim() === SAMPLE_TRANSCRIPT.trim()}
            />

            {result && <ApprovalStatusCard approval={result.approval_status} />}
          </div>

          <div className="space-y-5 lg:col-span-7">
            {result ? (
              <>
                <EditorChangesCard changes={result.editor_changes} />
                <ClientReplyCard reply={result.client_reply} />
                <FlagsReportCard flags={result.flags} />
              </>
            ) : (
              <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
                {isLoading
                  ? "Analysing transcript with backend pipeline..."
                  : "Click Analyse Feedback to inspect consolidated editor changes, client reply, and state flags."}
              </div>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
