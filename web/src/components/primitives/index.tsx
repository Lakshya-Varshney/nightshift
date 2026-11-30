"use client";
// Primitives from design/components.md section 1. Every string is rendered as an escaped React text node.
import Link from "next/link";
import { useState, type ReactNode } from "react";
import { Glyph, type GlyphName } from "./glyphs";
import { isTruncated, meterLevel, utcFull, utcTime, hash8 } from "@/lib/api/derive";
import { cn } from "@/lib/utils";

export type Kind = "ok" | "hold" | "deny" | "agent" | "neutral";

const glyphFor: Record<Kind, GlyphName> = { ok: "ok", hold: "hold", deny: "deny", agent: "agent", neutral: "neutral" };
const glyphColor: Record<Kind, string> = {
  ok: "text-ok",
  hold: "text-hold",
  deny: "text-deny",
  agent: "text-agent",
  neutral: "text-text-2",
};
const attentionFill: Record<Kind, string> = {
  ok: "bg-ok-bg border-ok text-ok",
  hold: "bg-hold-bg border-hold text-hold",
  deny: "bg-deny-bg border-deny text-deny",
  agent: "bg-agent-bg border-agent text-agent",
  neutral: "bg-neutral-bg border-line-strong text-text-1",
};

/** glyph + word, always. `outcome` mode has no fill; `attention` is a tinted fill and is only for states a person must act on. */
export function StateChip({ word, kind, mode = "outcome" }: { word: string; kind: Kind; mode?: "outcome" | "attention" }) {
  if (mode === "attention") {
    return (
      <span className={cn("inline-flex items-center gap-1 rounded-[2px] border px-1.5 py-px text-[12px] font-medium", attentionFill[kind])}>
        <Glyph name={glyphFor[kind]} />
        {word}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-text-0">
      <span className={glyphColor[kind]}>
        <Glyph name={glyphFor[kind]} />
      </span>
      {word}
    </span>
  );
}

export function outcomeKind(outcome: string): Kind {
  switch (outcome) {
    case "ok":
      return "ok";
    case "denied":
    case "error":
      return "deny";
    case "stopped":
      return "hold";
    default:
      return "neutral"; // skipped and anything unknown render as received, neutral
  }
}

export function Panel({
  title,
  right,
  children,
  className,
  id,
}: {
  title: string;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
  id?: string;
}) {
  return (
    <section id={id} aria-label={title} className={cn("rounded-[4px] border border-line bg-bg-1", className)}>
      <header className="flex min-h-[32px] items-center justify-between gap-3 border-b border-line px-3">
        <h2 className="text-[13px] font-medium text-text-1">{title}</h2>
        {right ? <div className="text-[12px] text-text-2">{right}</div> : null}
      </header>
      <div className="p-3">{children}</div>
    </section>
  );
}

/** Untrusted backend text (saw, decided, reason, args, result, note). Escaped, never parsed, never linked. */
export function InertText({ value, clamp, mono = false }: { value: unknown; clamp?: number; mono?: boolean }) {
  const text = typeof value === "string" ? value : value === undefined ? "" : JSON.stringify(value, null, 1);
  const cut = isTruncated(value);
  return (
    <span className="block min-w-0">
      <span
        className={cn("block whitespace-pre-wrap break-words text-text-1", mono && "font-mono text-[12px]")}
        style={clamp ? { display: "-webkit-box", WebkitLineClamp: clamp, WebkitBoxOrient: "vertical", overflow: "hidden" } : undefined}
        tabIndex={clamp ? 0 : undefined}
      >
        {text}
      </span>
      {cut ? <TruncationTag /> : null}
    </span>
  );
}

export function TruncationTag() {
  return (
    <span className="mt-0.5 inline-block rounded-[2px] border border-line-strong px-1 text-[12px] text-text-2">
      possibly truncated (700 character cap)
    </span>
  );
}

export function Mono({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cn("font-mono text-[12px] tabular-nums", className)}>{children}</span>;
}

/** Hash or plan hash: first 8 characters, the full value on copy. */
export function HashText({ value }: { value: string }) {
  return (
    <button
      type="button"
      className="inline-flex items-center gap-1 rounded-[2px] font-mono text-[12px] text-text-1 hover:bg-bg-2"
      title="Copy full value"
      aria-label={`${hash8(value)}, copy full hash`}
      onClick={() => void navigator.clipboard?.writeText(value)}
    >
      {hash8(value)}
      <Glyph name="copy" />
    </button>
  );
}

/** A source is shown only when the data has one. `evt <id>`; hash only when the data has a hash. */
export function SourceChip({ eventId, hash, href }: { eventId?: string | null; hash?: string | null; href?: string }) {
  if (!eventId && !hash) return <span className="text-[12px] text-text-2">no source in API</span>;
  return (
    <span className="inline-flex items-center gap-1 font-mono text-[12px] text-text-2">
      {eventId && href ? (
        <Link href={href} className="rounded-[2px] hover:bg-bg-2 hover:underline" data-testid="source-link">
          evt {eventId}
        </Link>
      ) : eventId ? (
        <button
          type="button"
          className="rounded-[2px] hover:bg-bg-2"
          title="Copy event id"
          aria-label={`evt ${eventId}, copy`}
          onClick={() => void navigator.clipboard?.writeText(eventId)}
        >
          evt {eventId}
        </button>
      ) : null}
      {hash ? <span>· {hash8(hash)}</span> : null}
    </span>
  );
}

export function RuleChip({ id, failed = false }: { id: string; failed?: boolean }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-[2px] border px-1 font-mono text-[12px]",
        failed ? "border-deny text-text-0" : "border-line-strong text-text-1",
      )}
      title={failed ? "rule failed" : "rule checked"}
    >
      {failed ? (
        <span className="text-deny">
          <Glyph name="deny" />
        </span>
      ) : null}
      {id}
    </span>
  );
}

export function Metric({ label, value, unit, caption }: { label: string; value: ReactNode; unit?: string; caption?: ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-[12px] text-text-1">{label}</div>
      <div className="font-mono text-[20px] leading-tight tabular-nums text-text-0">
        {value}
        {unit ? <span className="ml-1 text-[12px] text-text-2">{unit}</span> : null}
      </div>
      {caption ? <div className="text-[12px] text-text-2">{caption}</div> : null}
    </div>
  );
}

/** used / max in mono with a thin bar. Threshold word at 80% and 100%; never a gauge. Bar fill is scaleX, not width. */
export function Meter({ label, used, max, quiet = false }: { label: string; used: number; max?: number; quiet?: boolean }) {
  if (max === undefined) {
    return (
      <div className="flex items-baseline justify-between text-[12px]">
        <span className="text-text-1">{label}</span>
        <Mono>{used} (limit not in API)</Mono>
      </div>
    );
  }
  const level = meterLevel(used, max);
  const over = used > max;
  const ratio = max > 0 ? Math.min(1, used / max) : 0;
  // `quiet`: nothing is open for a person to act on, so a full bar keeps its word but not the alarm colour (identity rule 1)
  const fill = quiet ? "bg-text-1" : level === "limit" ? "bg-deny" : level === "warn" ? "bg-hold" : "bg-text-1";
  return (
    <div>
      <div className="flex items-baseline justify-between text-[12px]">
        <span className="text-text-1">{label}</span>
        <span>
          {over && quiet ? (
            <Mono className="text-text-0">over limit ({used} / {max})</Mono>
          ) : (
            <>
              <Mono className="text-text-0">
                {used} / {max}
              </Mono>
              {level !== "normal" ? <span className="ml-2 text-text-0">{over ? "over limit" : level === "limit" ? "at limit" : "80%+"}</span> : null}
            </>
          )}
        </span>
      </div>
      <div className="mt-1 h-1 w-full bg-bg-2" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={max} aria-valuenow={used}>
        <div className={cn("h-full origin-left", fill)} style={{ transform: `scaleX(${ratio})`, width: "100%" }} />
      </div>
      {over && quiet ? <div className="mt-0.5 text-[12px] text-text-2" data-testid="meter-api-note">value reported by the API</div> : null}
    </div>
  );
}

export function TimeStamp({ iso }: { iso: string }) {
  const [open, setOpen] = useState(false);
  return (
    <button
      type="button"
      className="font-mono text-[12px] tabular-nums text-text-2"
      onClick={() => setOpen((o) => !o)}
      aria-label={`Time ${utcFull(iso)}`}
      title={utcFull(iso)}
    >
      {open ? utcFull(iso) : utcTime(iso)}
    </button>
  );
}

export function KeyHint({ children }: { children: ReactNode }) {
  return <kbd className="whitespace-nowrap rounded-[2px] border border-line-strong px-1 font-mono text-[12px] text-text-2">{children}</kbd>;
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("bg-bg-2", className)} aria-hidden />;
}

/** Honest gap. `not in API` is the standard wording. */
export function Missing({ children = "not in API" }: { children?: ReactNode }) {
  return <span className="text-[12px] text-text-2">{children}</span>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="text-[13px] text-text-2">{children}</p>;
}
