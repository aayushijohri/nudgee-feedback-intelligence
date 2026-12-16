import { Cpu, FlaskConical, Sparkles } from "lucide-react";
import type { ExecutionMode, HealthResponse } from "../types";

interface HeaderProps {
  health: HealthResponse | null;
  activeMode: ExecutionMode | null;
  modelName: string | null;
  healthError: string | null;
}

export function Header({ health, activeMode, modelName, healthError }: HeaderProps) {
  const mode: ExecutionMode = activeMode ?? health?.mode ?? "demo";
  const isDemo = mode === "demo";
  const resolvedModel = modelName ?? health?.model ?? "Connecting...";

  return (
    <header className="border-b border-slate-200 bg-white">
      <div className="mx-auto flex max-w-7xl flex-col gap-3 px-4 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6 lg:px-8">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600 text-white shadow-sm">
            <Sparkles className="h-4 w-4" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-base font-semibold tracking-tight text-slate-900 sm:text-lg">
                Nudgee Feedback Intelligence
              </h1>
              <span className="hidden rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-600 sm:inline-block">
                Reel Review Ops
              </span>
            </div>
            <p className="text-xs text-slate-500">
              LLM message interpretation with deterministic intent &amp; approval resolution
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {healthError ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-200 bg-rose-50 px-3 py-1 text-xs font-medium text-rose-700">
              <span className="h-1.5 w-1.5 rounded-full bg-rose-500" />
              Backend Offline
            </span>
          ) : isDemo ? (
            <span
              className="inline-flex items-center gap-1.5 rounded-full border border-amber-200 bg-amber-50 px-3 py-1 text-xs font-medium text-amber-800"
              title="No GEMINI_API_KEY configured — running clearly labelled Demo Mode extractor"
            >
              <FlaskConical className="h-3.5 w-3.5 text-amber-600" />
              Demo Mode (Mock Extractor)
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-800">
              <Cpu className="h-3.5 w-3.5 text-emerald-600" />
              Gemini Live
            </span>
          )}

          <span className="rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 font-mono text-xs text-slate-600">
            {resolvedModel}
          </span>
        </div>
      </div>
    </header>
  );
}
