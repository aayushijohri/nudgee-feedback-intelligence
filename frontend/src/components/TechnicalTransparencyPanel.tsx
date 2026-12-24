import { ChevronDown, ChevronUp, Settings2 } from "lucide-react";
import { useState } from "react";
import type { ProviderMetadata } from "../types";

interface TechnicalTransparencyPanelProps {
  metadata: ProviderMetadata | null;
  promptVersion: string;
}

export function TechnicalTransparencyPanel({
  metadata,
  promptVersion,
}: TechnicalTransparencyPanelProps) {
  const [open, setOpen] = useState(false);

  if (!metadata) return null;

  return (
    <section className="rounded-xl border border-line bg-surface">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-3 px-5 py-3.5 text-left text-xs transition-colors hover:bg-canvas/60"
      >
        <div className="flex flex-wrap items-center gap-2 text-muted">
          <Settings2 className="h-4 w-4 text-ink" />
          <span className="text-sm font-semibold text-ink">Technical Transparency</span>
          <span className="font-mono text-[11px]">
            {metadata.provider_used} &middot; {metadata.latency_ms}ms
            {metadata.fallback_occurred ? " · fallback" : ""}
          </span>
        </div>
        {open ? (
          <ChevronUp className="h-4 w-4 text-muted" />
        ) : (
          <ChevronDown className="h-4 w-4 text-muted" />
        )}
      </button>

      {open && (
        <div className="grid grid-cols-2 gap-3.5 border-t border-line px-5 py-4 text-xs sm:grid-cols-4">
          <div>
            <div className="text-[10px] uppercase tracking-wide text-muted">Provider</div>
            <div className="mt-0.5 font-mono font-medium text-ink">{metadata.provider_used}</div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-wide text-muted">Model</div>
            <div className="mt-0.5 break-all font-mono text-ink">{metadata.model_used}</div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-wide text-muted">Latency</div>
            <div className="mt-0.5 font-mono tabular-nums text-ink">{metadata.latency_ms} ms</div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-wide text-muted">Retries</div>
            <div className="mt-0.5 font-mono tabular-nums text-ink">{metadata.retry_count}</div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-wide text-muted">Validation</div>
            <div className="mt-0.5 font-mono text-ink">{metadata.validation_outcome}</div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-wide text-muted">Prompt</div>
            <div className="mt-0.5 font-mono text-ink">{promptVersion}</div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-wide text-muted">Attempted</div>
            <div className="mt-0.5 font-mono text-ink">
              {metadata.attempted_providers.join(" → ") || metadata.provider_used}
            </div>
          </div>
          <div>
            <div className="text-[10px] uppercase tracking-wide text-muted">Tokens</div>
            <div className="mt-0.5 font-mono tabular-nums text-ink">
              {metadata.token_usage?.total_tokens ?? "—"}
            </div>
          </div>

          {metadata.fallback_occurred && metadata.fallback_reason && (
            <div className="col-span-full rounded-lg border border-line bg-champagne px-3.5 py-2 text-[11px] text-ink">
              <span className="font-semibold">Fallback reason:</span>{" "}
              <span className="font-mono text-muted">{metadata.fallback_reason}</span>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
