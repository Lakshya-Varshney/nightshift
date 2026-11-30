"use client";
// Console-only panels: marks instead of text (bars, numerals, a gate-outcome strip), all from real snapshot fields.
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import type { Snapshot } from "@/lib/api/schemas";
import { fetchReplayIndex } from "@/lib/api/replay";
import { moneyFromLabel } from "@/lib/api/derive";
import { summaryParts } from "@/lib/timeline";
import { Glyph } from "@/components/primitives/glyphs";
import { Meter, Mono, Panel, StateChip } from "@/components/primitives";
import { cn } from "@/lib/utils";

/** Header strip built only from received fields (lib/timeline.ts summaryParts). No causes are stated that the data does not hold. */
export function SummaryLine({ s }: { s: Snapshot }) {
  const parts = summaryParts(s);
  return (
    <p className="mb-3 flex flex-wrap items-baseline gap-x-5 gap-y-1 text-[13px] text-text-1" data-testid="summary-line">
      {parts.map((p, i) => (
        <span key={i} className={i === 0 ? "font-mono text-[14px] text-text-0" : undefined}>{p}</span>
      ))}
    </p>
  );
}

function BigNumber({ label, value, caption, testId }: { label: string; value: React.ReactNode; caption?: React.ReactNode; testId: string }) {
  return (
    <div className="min-w-0 rounded-[4px] border border-line bg-bg-1 px-3 py-2" data-testid={testId}>
      <div className="text-[12px] text-text-1">{label}</div>
      <div className="mt-0.5 font-mono text-[22px] leading-none tabular-nums text-text-0">{value}</div>
      <div className="mt-1 min-h-[16px] text-[12px] text-text-2">{caption}</div>
    </div>
  );
}

export function KeyNumerals({ s }: { s: Snapshot }) {
  const c = s.cost;
  return (
    <div className="mt-3 grid grid-cols-2 gap-3 lg:grid-cols-4">
      <BigNumber testId="num-tool-calls" label="tool calls" value={s.incident ? s.incident.tool_calls : "-"} caption={s.incident ? "this incident" : "no incident"} />
      <BigNumber testId="num-model-calls" label="model calls" value={c.calls} caption={`replayed ${c.replayed_calls} / live ${c.live_calls}`} />
      <BigNumber testId="num-gate" label="gate decisions" value={s.gate.length} caption="last 12 shown by the API" />
      <BigNumber
        testId="num-cost"
        label="cost so far"
        value={moneyFromLabel(c.label, c.usd)}
        caption={c.mock ? <span className="font-mono">MOCK</span> : s.mode === "none" ? "no model calls yet" : "estimated"}
      />
    </div>
  );
}

/** Confidence as a bar with the number. Bar is scaleX of the real value; the number is the real value. */
export function HypothesisBars({ s }: { s: Snapshot }) {
  const hs = [...s.ledger.hypotheses].sort((a, b) => b.confidence - a.confidence);
  return (
    <Panel title="Hypotheses" right="confidence, evidence counts" id="ledger">
      {hs.length === 0 ? (
        <p className="text-[13px] text-text-2">no hypotheses yet</p>
      ) : (
        <ul className="space-y-3">
          {hs.map((h) => (
            <li key={h.id} data-testid="hyp-row">
              <div className="flex items-baseline justify-between gap-3">
                <span className="min-w-0 truncate text-[13px] text-text-0">
                  <Mono className="mr-2 text-text-2">{h.id}</Mono>
                  {h.failure_class}
                </span>
                <span className="flex items-baseline gap-3">
                  <StateChip word={h.status} kind={h.status === "supported" ? "ok" : h.status === "unknown" ? "hold" : h.status === "rejected" ? "neutral" : "agent"} />
                  <Mono className="text-[20px] text-text-0" >{h.confidence.toFixed(2)}</Mono>
                </span>
              </div>
              <div className="mt-1 h-1.5 w-full bg-bg-2" role="meter" aria-label={`confidence ${h.failure_class}`} aria-valuemin={0} aria-valuemax={1} aria-valuenow={h.confidence}>
                <div className="h-full origin-left bg-text-1" style={{ transform: `scaleX(${Math.max(0, Math.min(1, h.confidence))})`, width: "100%" }} />
              </div>
              <div className="mt-0.5 text-[12px] text-text-2">
                evidence for <Mono>{h.evidence_for}</Mono> / against <Mono>{h.evidence_against}</Mono>
              </div>
            </li>
          ))}
        </ul>
      )}
      {s.ledger.unknown ? <div className="mt-2"><StateChip word="unknown: escalates" kind="hold" mode="attention" /></div> : null}
      {s.ledger.conflicts.length ? <div className="mt-2"><StateChip word={`${s.ledger.conflicts.length} conflict(s)`} kind="hold" mode="attention" /></div> : null}
    </Panel>
  );
}

/** One cell per gate decision (oldest to newest) plus counts, all from the real rows. */
export function GateStrip({ s }: { s: Snapshot }) {
  const rows = [...s.gate].reverse();
  const allowed = s.gate.filter((g) => g.allowed).length;
  const denied = s.gate.length - allowed;
  const all = [...s.approvals.pending, ...s.approvals.recent];
  const expired = all.filter((a) => a.status === "expired").length;
  return (
    <Panel title="Gate outcomes" right="last 12 decisions" id="gate-strip">
      {s.gate.length === 0 ? (
        <p className="text-[13px] text-text-2">no gate decisions yet</p>
      ) : (
        <>
          <ul className="flex flex-wrap gap-1" aria-label="Gate decisions, oldest to newest">
            {rows.map((g, i) => (
              <li
                key={`${g.ts}-${i}`}
                className={cn("flex h-7 w-7 items-center justify-center rounded-[2px] border border-line-strong", g.allowed ? "text-ok" : "text-deny")}
                title={`${g.action}: ${g.allowed ? "allowed" : "denied"}, tier ${g.tier}`}
                data-testid="gate-cell"
              >
                <Glyph name={g.allowed ? "ok" : "deny"} label={`${g.action}: ${g.allowed ? "allowed" : "denied"}`} />
              </li>
            ))}
          </ul>
          <p className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-text-1" data-testid="gate-counts">
            <span><Mono className="text-[20px] text-text-0">{allowed}</Mono> allowed</span>
            <span><Mono className="text-[20px] text-text-0">{denied}</Mono> denied</span>
            <span><Mono className="text-[20px] text-text-0">{expired}</Mono> approval{expired === 1 ? "" : "s"} expired</span>
          </p>
        </>
      )}
    </Panel>
  );
}

/** Budgets above the fold: five meters and the breaker, compact. */
export function BudgetCompact({ s }: { s: Snapshot }) {
  const b = s.budgets;
  const quiet = !s.incident?.open; // nothing open: a full bar is a number to read, not an alarm
  return (
    <Panel title="Budgets" id="budgets">
      <div className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2">
        <Meter label="steps" used={b.steps.used} max={b.steps.max} quiet={quiet} />
        <Meter label="model calls" used={b.model_calls.used} max={b.model_calls.max} quiet={quiet} />
        <Meter label="tokens" used={b.tokens.used} max={b.tokens.max} quiet={quiet} />
        <Meter label="seconds" used={b.seconds.used} max={b.seconds.max} quiet={quiet} />
        <Meter label="repairs today" used={b.repairs_today.used} max={b.repairs_today.max} quiet={quiet} />
        <div className="flex items-center justify-between text-[12px]" data-testid="breaker">
          <span className="text-text-1">circuit breaker</span>
          <span className="flex items-center gap-2">
            <Mono className="text-text-0">{b.breaker.failures} / {b.breaker.limit}</Mono>
            {b.breaker.open ? <StateChip word="OPEN" kind="deny" mode="attention" /> : <StateChip word="CLOSED" kind="neutral" />}
          </span>
        </div>
      </div>
    </Panel>
  );
}

/** Counted from the real saved files by src/app/replay (traces/examples). */
export function EvidencePanel({ title = "Evidence" }: { title?: string }) {
  const q = useQuery({ queryKey: ["replay-index"], queryFn: fetchReplayIndex });
  return (
    <Panel title={title} id="evidence">
      {q.isError ? (
        <p className="text-[13px] text-text-2">saved runs unavailable</p>
      ) : !q.data ? (
        <p className="text-[13px] text-text-2" aria-busy="true">counting saved runs</p>
      ) : (
        <p className="text-[13px] text-text-1" data-testid="evidence-count">
          <Mono className="text-[20px] text-text-0">{q.data.runs.length}</Mono> recorded runs, <Mono className="text-[20px] text-text-0">{q.data.events}</Mono> events
        </p>
      )}
      <Link href="/trace" className="mt-2 inline-block text-[13px] text-agent underline-offset-2 hover:underline">
        Open the Trace chain
      </Link>
    </Panel>
  );
}
