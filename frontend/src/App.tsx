import { AlertCircle, Clock, ShieldAlert } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiRequestError, analyzeTranscript, fetchHealth } from "./api";
import { ApprovalStatusCard } from "./components/ApprovalStatusCard";
import { ClientReplyCard } from "./components/ClientReplyCard";
import { EditorChangesCard } from "./components/EditorChangesCard";
import { FlagsReportCard } from "./components/FlagsReportCard";
import { Header } from "./components/Header";
import { SummaryBar } from "./components/SummaryBar";
import { TechnicalTransparencyPanel } from "./components/TechnicalTransparencyPanel";
import { TranscriptInput } from "./components/TranscriptInput";
import { SAMPLE_TRANSCRIPT } from "./constants";
import type { AnalyzeResponse, HealthResponse } from "./types";

export default function App() {
  const [transcript, setTranscript] = useState<string>(SAMPLE_TRANSCRIPT);
  const [analyzedTranscript, setAnalyzedTranscript] = useState<string | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [result, setResult] = useState<AnalyzeResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [highlightedIds, setHighlightedIds] = useState<string[]>([]);
  const [error, setError] = useState<{
    message: string;
    details?: string | null;
    attemptedProviders?: string[];
  } | null>(null);
  const inFlightRef = useRef(false);

  const runAnalysis = useCallback(async (inputTranscript: string) => {
    if (inFlightRef.current) {
      return;
    }
    inFlightRef.current = true;
    setIsLoading(true);
    setError(null);
    setHighlightedIds([]);
    try {
      const response = await analyzeTranscript(inputTranscript, "auto");
      setResult(response);
      setAnalyzedTranscript(inputTranscript);
    } catch (err) {
      if (err instanceof ApiRequestError) {
        setError({
          message: err.message,
          details: err.details,
          attemptedProviders: err.attemptedProviders,
        });
      } else {
        setError({
          message:
            err instanceof Error
              ? err.message
              : "Failed to analyze transcript. Verify the backend server is running.",
        });
      }
    } finally {
      inFlightRef.current = false;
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

    return () => {
      active = false;
    };
  }, []);

  const isStale = Boolean(result && analyzedTranscript !== null && transcript !== analyzedTranscript);

  // Derive visible counters directly from actual rendered records for guaranteed consistency.
  const actionableCount = result ? result.editor_changes.filter((c) => c.action_required).length : 0;
  const reviewFlagCount = result ? result.flags.length : 0;
  const contradictionCount = result
    ? result.resolved_targets.filter((t) => t.status === "contradiction").length
    : 0;

  const handleLoadSample = () => {
    setTranscript(SAMPLE_TRANSCRIPT);
    setError(null);
  };

  const handleClear = () => {
    setTranscript("");
    setError(null);
    setHighlightedIds([]);
  };

  const handleAnalyze = () => {
    void runAnalysis(transcript);
  };

  return (
    <div className="min-h-screen bg-canvas text-ink">
      <Header
        health={health}
        activeMode={result?.mode ?? null}
        modelName={result?.model_name ?? null}
        fallbackOccurred={Boolean(result?.provider_metadata?.fallback_occurred)}
        healthError={healthError}
      />

      <main className="mx-auto max-w-7xl space-y-5 px-4 py-5 sm:px-6 lg:px-8">
        {result?.is_demo && (
          <div className="flex items-start gap-2.5 rounded-xl border border-line bg-champagne px-4 py-2.5 text-xs text-ink">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-ink" />
            <div>
              <span className="font-semibold">Demo Mode active:</span>{" "}
              <span className="text-muted">
                No live LLM API key is configured. Extraction is running via the deterministic demo
                extractor (<code className="font-mono text-ink">{result.model_name}</code>).
              </span>
            </div>
          </div>
        )}

        {isStale && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-champagne px-4 py-2.5 text-xs text-ink">
            <div className="flex items-center gap-2">
              <Clock className="h-4 w-4 shrink-0 text-ink" />
              <span>
                <span className="font-semibold">Analysis out of date:</span>{" "}
                <span className="text-muted">
                  transcript changed after the last run. Re-analyze to update editor changes and approval status.
                </span>
              </span>
            </div>
            <button
              type="button"
              onClick={handleAnalyze}
              disabled={isLoading || !transcript.trim()}
              className="shrink-0 rounded-lg bg-forest px-3 py-1.5 font-medium text-surface hover:opacity-90 disabled:opacity-45"
            >
              Re-analyze
            </button>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="flex items-start gap-3 rounded-xl border border-line bg-champagne px-4 py-3 text-sm text-ink"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-ink" />
            <div className="min-w-0 flex-1">
              <div className="font-semibold">{error.message}</div>
              {error.attemptedProviders && error.attemptedProviders.length > 0 && (
                <p className="mt-0.5 font-mono text-[11px] text-muted">
                  Attempted providers: {error.attemptedProviders.join(" → ")}
                </p>
              )}
              {error.details && (
                <p className="mt-1 break-words font-mono text-xs text-muted">{error.details}</p>
              )}
            </div>
          </div>
        )}

        {result && (
          <SummaryBar
            summary={result.summary}
            actionableCount={actionableCount}
            reviewFlagCount={reviewFlagCount}
            contradictionCount={contradictionCount}
            needsHumanReview={result.needs_human_review}
            detectedVersions={result.detected_versions}
            approval={result.approval_status}
          />
        )}

        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <div className="space-y-5 lg:col-span-5">
            <TranscriptInput
              transcript={transcript}
              parsedMessages={result?.parsed_messages ?? []}
              highlightedIds={highlightedIds}
              onClearHighlight={() => setHighlightedIds([])}
              onChange={setTranscript}
              onLoadSample={handleLoadSample}
              onClear={handleClear}
              onAnalyze={handleAnalyze}
              isLoading={isLoading}
              isSampleLoaded={transcript.trim() === SAMPLE_TRANSCRIPT.trim()}
              isStale={isStale}
            />

            {result && (
              <ApprovalStatusCard
                approval={result.approval_status}
                actionableCount={actionableCount}
                onSelectMessages={setHighlightedIds}
              />
            )}
          </div>

          <div className="space-y-5 lg:col-span-7">
            {result ? (
              <>
                <EditorChangesCard
                  changes={result.editor_changes}
                  onSelectMessages={setHighlightedIds}
                />
                <ClientReplyCard reply={result.client_reply} />
                <FlagsReportCard
                  flags={result.flags}
                  humanReviewReasons={result.human_review_reasons}
                  onSelectMessages={setHighlightedIds}
                />
                <TechnicalTransparencyPanel
                  metadata={result.provider_metadata}
                  promptVersion={result.prompt_version}
                />
              </>
            ) : (
              <div className="rounded-xl border border-dashed border-line bg-surface p-10 text-center text-sm text-muted">
                {isLoading
                  ? "Analyzing transcript with backend pipeline…"
                  : "Click Analyze feedback to inspect consolidated editor changes, approval status, client reply, and review flags."}
              </div>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
