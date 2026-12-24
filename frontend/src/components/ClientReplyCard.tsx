import { Check, Copy, MessageSquare } from "lucide-react";
import { useState } from "react";

interface ClientReplyCardProps {
  reply: string;
}

export function ClientReplyCard({ reply }: ClientReplyCardProps) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(reply);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  return (
    <section className="rounded-xl border border-line bg-surface p-5">
      <div className="flex items-center justify-between gap-2 pb-3">
        <div className="flex items-center gap-2">
          <MessageSquare className="h-4 w-4 text-forest" />
          <h2 className="text-sm font-semibold text-ink">Client Confirmation Reply</h2>
        </div>

        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink hover:bg-canvas"
        >
          {copied ? (
            <>
              <Check className="h-3.5 w-3.5 text-forest" />
              Copied
            </>
          ) : (
            <>
              <Copy className="h-3.5 w-3.5 text-muted" />
              Copy reply
            </>
          )}
        </button>
      </div>

      <p className="rounded-lg border border-line bg-sage px-4 py-3 text-sm leading-relaxed text-ink">
        {reply}
      </p>
    </section>
  );
}
