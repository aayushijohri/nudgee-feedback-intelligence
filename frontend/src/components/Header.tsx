import { CheckCircle2, ShieldAlert, WifiOff } from "lucide-react";
import type { ExecutionMode, HealthResponse } from "../types";

interface HeaderProps {
  health: HealthResponse | null;
  activeMode: ExecutionMode | null;
  modelName: string | null;
  fallbackOccurred: boolean;
  healthError: string | null;
}

export function Header({
  health,
  activeMode,
  modelName,
  fallbackOccurred,
  healthError,
}: HeaderProps) {
  const mode = activeMode ?? health?.mode ?? null;
  const displayModel = modelName ?? health?.model ?? "";

  return (
    <header className="sticky top-0 z-20 border-b border-line bg-surface">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6 lg:px-8">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-forest text-sm font-semibold text-surface">
            N
          </div>
          <div className="leading-tight">
            <h1 className="text-sm font-semibold tracking-tight text-ink">
              Nudgee Feedback Intelligence
            </h1>
            <p className="text-xs text-muted">
              WhatsApp review threads &rarr; deterministic editor handoff
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          {fallbackOccurred && mode && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-champagne px-3 py-1 font-medium text-ink">
              <ShieldAlert className="h-3.5 w-3.5 text-ink" />
              <span>
                Fallback: <span className="capitalize">{mode}</span>
                {displayModel ? (
                  <>
                    {" "}
                    &middot; <span className="font-mono text-[11px] text-muted">{displayModel}</span>
                  </>
                ) : null}
              </span>
            </span>
          )}

          {!fallbackOccurred && mode && mode !== "demo" && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-sage px-3 py-1 font-medium text-forest">
              <CheckCircle2 className="h-3.5 w-3.5" />
              <span className="capitalize">{mode}</span>
              {displayModel && (
                <>
                  {" "}
                  &middot; <span className="font-mono text-[11px] text-muted">{displayModel}</span>
                </>
              )}
            </span>
          )}

          {mode === "demo" && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-champagne px-3 py-1 font-medium text-ink">
              Demo Mode &middot;{" "}
              <span className="font-mono text-[11px] text-muted">{displayModel}</span>
            </span>
          )}

          {healthError ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-champagne px-3 py-1 font-medium text-ink">
              <WifiOff className="h-3.5 w-3.5" />
              System offline
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-sage px-3 py-1 font-medium text-forest">
              <CheckCircle2 className="h-3.5 w-3.5" />
              {health?.fallback_enabled ? "Fallback ready" : "System online"}
            </span>
          )}
        </div>
      </div>
    </header>
  );
}
