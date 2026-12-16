import { Check, Copy, MessageSquareText } from "lucide-react";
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
      // Fallback for non-HTTPS clipboard environments
      const textarea = document.createElement("textarea");
      textarea.value = reply;
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand("copy");
      document.body.removeChild(textarea);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5 sm:px-5">
        <div className="flex items-center gap-2">
          <MessageSquareText className="h-4 w-4 text-indigo-600" />
          <h2 className="text-sm font-semibold text-slate-900">Client Confirmation Reply</h2>
        </div>

        <button
          type="button"
          onClick={handleCopy}
          disabled={!reply}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {copied ? (
            <>
              <Check className="h-3.5 w-3.5 text-emerald-600" />
              <span className="text-emerald-700">Copied</span>
            </>
          ) : (
            <>
              <Copy className="h-3.5 w-3.5" />
              Copy Reply
            </>
          )}
        </button>
      </div>

      <div className="p-4 sm:p-5">
        <div className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3.5 text-sm leading-relaxed text-slate-800">
          {reply}
        </div>
        <p className="mt-2 text-xs text-slate-500">
          Generated from resolved state only — never claims pending edits are finished or final approval is granted.
        </p>
      </div>
    </section>
  );
}
