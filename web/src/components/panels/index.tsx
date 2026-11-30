"use client";
// Route panels bound to real data (design/components.md section 2). Read-only. Every string is an escaped text node.
import Link from "next/link";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useSearchParam } from "@/lib/use-search-param";
import { useData } from "@/lib/store";
import { evaluateEventFor, gateWord, remaining, utcFull } from "@/lib/api/derive";
import type { Approval, GateRow, Snapshot, TraceEvent } from "@/lib/api/schemas";
import { ApprovalActions } from "@/components/shell/operator-actions";
import { Empty, HashText, InertText, Meter, Metric, Missing, Mono, Panel, RuleChip, Skeleton, SourceChip, StateChip, TimeStamp, outcomeKind } from "@/components/primitives";
import { Glyph } from "@/components/primitives/glyphs";

/** Hero phrase: one Instrument Serif italic line per page. Static copy, tagged as reference text, never data. */
export function Hero({ children }: { children: ReactNode }) {
  return (
    <p className="mb-3 font-serif text-[24px] italic leading-tight text-text-0" data-testid="hero">
      {children}
    </p>
  );
}

/** Renders children once a snapshot exists; otherwise a skeleton or an error frame. */
export function WithSnapshot({ children }: { children: (s: Snapshot) => ReactNode }) {
  const snap = useData((s) => s.snapshot);
  const conn = useData((s) => s.connection);
  if (snap) return <>{children(snap)}</>;
  if (conn.kind === "error") {
    return (
      <Panel title="No data">
        <p role="alert" className="text-[13px] text-deny">
          {conn.reason}
        </p>
      </Panel>
    );
  }
  return (
    <div className="space-y-3" aria-busy="true" data-testid="loading">
      <Skeleton className="h-24 w-full" />
      <Skeleton className="h-40 w-full" />
    </div>
  );
}

export function IncidentCard({ s }: { s: Snapshot }) {
  const inc = s.incident;
  return (
    <Panel title="Incident" right="newest incident only" id="incident">
      {!inc ? (
        <Empty>no incident open</Empty>
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <Mono className="text-[13px] text-text-0" >{inc.id}</Mono>
            <StateChip word={inc.open ? "OPEN" : "CLOSED"} kind={inc.open ? "agent" : "neutral"} />
            <span className="text-[13px] text-text-1">
              phase <Mono className="text-text-0">{inc.phase}</Mono>
            </span>
            <span className="text-[13px] text-text-1">
              tool calls <Mono className="text-text-0">{inc.tool_calls}</Mono>
            </span>
            <TimeStamp iso={inc.opened_at} />
          </div>
          <div className="text-[12px] text-text-2">
            batch <Mono className="text-text-1">{inc.batch ?? "not in API"}</Mono> · run <Mono className="text-text-1">{inc.run_id}</Mono>
          </div>
          {inc.last_step ? (
            <dl className="grid grid-cols-[72px_1fr] gap-x-3 gap-y-1 text-[13px]">
              <dt className="text-text-2">tool</dt>
              <dd><Mono className="text-text-0">{inc.last_step.tool}</Mono></dd>
              <dt className="text-text-2">saw</dt>
              <dd><InertText value={inc.last_step.saw} /></dd>
              <dt className="text-text-2">decided</dt>
              <dd><InertText value={inc.last_step.decided} /></dd>
              <dt className="text-text-2">outcome</dt>
              <dd><StateChip word={inc.last_step.outcome} kind={outcomeKind(inc.last_step.outcome)} /></dd>
            </dl>
          ) : null}
        </div>
      )}
    </Panel>
  );
}

const hypKind = (st: string) => (st === "supported" ? "ok" : st === "rejected" ? "neutral" : st === "unknown" ? "hold" : "agent");

export function HypothesisLedger({ s }: { s: Snapshot }) {
  const l = s.ledger;
  return (
    <Panel title="Hypothesis ledger" right="evidence counts only" id="ledger">
      {l.hypotheses.length === 0 ? (
        <Empty>no hypotheses yet</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {l.hypotheses.map((h) => (
            <li key={h.id} className="grid grid-cols-[28px_1fr_auto] items-center gap-x-3 py-1.5 text-[13px]" style={{ minHeight: "var(--row-h)" }}>
              <Mono className="text-text-1">{h.id}</Mono>
              <span className="min-w-0 truncate text-text-0">{h.failure_class}</span>
              <span className="flex items-center gap-3">
                <StateChip word={h.status} kind={hypKind(h.status)} />
                <Mono className="text-text-0">{h.confidence.toFixed(2)}</Mono>
                <span className="text-text-2">
                  for <Mono>{h.evidence_for}</Mono> / against <Mono>{h.evidence_against}</Mono>
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
      {l.unknown ? (
        <div className="mt-2"><StateChip word="unknown: escalates" kind="hold" mode="attention" /></div>
      ) : null}
      {l.conflicts.length ? (
        <div className="mt-2 space-y-1">
          {l.conflicts.map((c, i) => (
            <div key={i}><StateChip word="conflict" kind="hold" mode="attention" /> <InertText value={c} mono /></div>
          ))}
        </div>
      ) : null}
      {l.demoted?.length ? (
        <div className="mt-2 text-[12px] text-text-2">
          demoted: <InertText value={l.demoted} mono />
        </div>
      ) : null}
    </Panel>
  );
}

function RuleCell({ row }: { row: GateRow }) {
  const [open, setOpen] = useState(false);
  if (!row.allowed) {
    return (
      <span className="flex flex-wrap gap-1" data-testid="rules-failed">
        {row.rule_ids.map((r) => <RuleChip key={r} id={r} failed />)}
      </span>
    );
  }
  // Allowed: rule_ids is every rule that was checked and passed (evaluation order), not rules that "applied".
  return (
    <span className="flex flex-wrap items-center gap-1">
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-[2px] border border-line-strong px-1 text-[12px] text-text-1 hover:bg-bg-2" data-testid="rules-checked">
        <Glyph name="chevron" style={{ transform: open ? "rotate(90deg)" : undefined }} />
        R1-R9 checked ({row.rule_ids.length})
      </button>
      {open ? row.rule_ids.map((r) => <RuleChip key={r} id={r} />) : null}
    </span>
  );
}

export function GateRowView({ row, approvals, events }: { row: GateRow; approvals: Snapshot["approvals"]; events: TraceEvent[] }) {
  const w = gateWord(row, approvals);
  const evt = useMemo(() => evaluateEventFor(row, events), [row, events]);
  const pending = w.word === "NEEDS APPROVAL";
  return (
    <li className={`items-start gap-x-3 gap-y-1 py-1.5 text-[13px] lg:grid lg:grid-cols-[72px_150px_170px_40px_1fr] max-lg:flex max-lg:flex-wrap max-lg:items-center ${pending ? "-mx-3 bg-hold-bg px-3" : ""}`} id={evt ? `gate-${evt}` : undefined} data-testid="gate-row">
      <span className="max-lg:order-1"><TimeStamp iso={row.ts} /></span>
      <Mono className="text-text-0 max-lg:order-2">{row.action}</Mono>
      <Mono className="text-text-1 lg:order-none max-lg:order-3">T{row.tier}</Mono>
      <span className="flex flex-col gap-0.5 whitespace-nowrap max-lg:order-4 lg:row-start-1 lg:col-start-3">
        {w.word === "ALLOWED" ? <StateChip word="ALLOWED" kind="ok" /> : null}
        {w.word === "DENIED" ? <StateChip word="DENIED" kind="deny" /> : null}
        {w.word === "NEEDS APPROVAL" ? <StateChip word="NEEDS APPROVAL" kind="hold" mode="attention" /> : null}
        {w.word === "APPROVAL" ? <StateChip word={`APPROVAL ${w.status}`.toUpperCase()} kind="neutral" /> : null}
        <span className="text-[12px] text-text-2">outcome {row.outcome}</span>
      </span>
      <span className="min-w-0 space-y-1 max-lg:order-5 max-lg:basis-full lg:row-start-1 lg:col-start-5">
        <RuleCell row={row} />
        {row.reason ? <InertText value={row.reason} clamp={2} /> : null}
        {evt ? <span className="block break-all"><SourceChip eventId={evt} href={`/trace?event=${encodeURIComponent(evt)}`} /></span> : null}
      </span>
    </li>
  );
}

export function GateLedger({ s, events }: { s: Snapshot; events: TraceEvent[] }) {
  const missing = s.gate.filter((row) => evaluateEventFor(row, events) === null).length;
  return (
    <Panel title="Gate ledger" right="last 12 decisions, newest first" id="gate">
      {s.gate.length === 0 ? (
        <Empty>no gate decisions yet</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {s.gate.map((row, i) => <GateRowView key={`${row.ts}-${i}`} row={row} approvals={s.approvals} events={events} />)}
        </ul>
      )}
      {missing > 0 ? <p className="mt-2 text-[12px] text-text-2" data-testid="gate-no-source">no source in API for {missing} of {s.gate.length} rows (their trace events are not loaded)</p> : null}
    </Panel>
  );
}

export function CostPanel({ s }: { s: Snapshot }) {
  const c = s.cost;
  return (
    <Panel title="Cost so far" right={c.mock ? "MOCK" : s.mode === "none" ? "no model calls yet" : "estimated"} id="cost">
      <div className="grid grid-cols-3 gap-3">
        <Metric label="calls" value={c.calls} />
        <Metric label="tokens in" value={c.tokens_in} />
        <Metric label="tokens out" value={c.tokens_out} />
      </div>
      <p className="mt-2 text-[13px] text-text-0" data-testid="cost-label-panel">{c.label}</p>
      <p className="text-[12px] text-text-2">
        replayed <Mono>{c.replayed_calls}</Mono> · live <Mono>{c.live_calls}</Mono>
      </p>
      {c.per_incident.length ? (
        <table className="mt-2 w-full text-left text-[12px]">
          <thead className="text-text-2"><tr><th className="font-normal">incident</th><th className="font-normal">calls</th><th className="font-normal">in</th><th className="font-normal">out</th><th className="font-normal">usd</th></tr></thead>
          <tbody>
            {c.per_incident.map((p) => (
              <tr key={p.incident_id} className="font-mono tabular-nums text-text-1"><td className="pr-2">{p.incident_id}</td><td>{p.calls}</td><td>{p.tokens_in}</td><td>{p.tokens_out}</td><td>{p.usd}</td></tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </Panel>
  );
}

export function BudgetPanel({ s }: { s: Snapshot }) {
  const b = s.budgets;
  const quiet = !s.incident?.open; // nothing open: a number above its max is read, not an alarm
  return (
    <Panel title="Budgets" id="budgets">
      <div className="space-y-3">
        <Meter label="steps" used={b.steps.used} max={b.steps.max} />
        <Meter label="model calls" used={b.model_calls.used} max={b.model_calls.max} />
        <Meter label="tokens" used={b.tokens.used} max={b.tokens.max} />
        <Meter label="seconds" used={b.seconds.used} max={b.seconds.max} quiet={quiet} />
        <Meter label="repairs today" used={b.repairs_today.used} max={b.repairs_today.max} />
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

export function ApprovalCard({ a, now }: { a: Approval; now: string }) {
  const rem = remaining(a.expires_at, now);
  const pending = a.status === "pending";
  return (
    <article id={`approval-${a.id}`} className={`rounded-[4px] border p-3 ${pending ? "border-hold bg-hold-bg" : "border-line bg-bg-1"}`} data-testid="approval-card" aria-label={`Approval ${a.id}`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {pending ? <StateChip word="PENDING" kind="hold" mode="attention" /> : <StateChip word={a.status.toUpperCase()} kind="neutral" />}
        <Mono className="text-[13px] text-text-0">{a.action}</Mono>
        <span className="text-[12px] text-text-1">{rem.text}</span>
      </div>
      <dl className="mt-2 grid grid-cols-[110px_1fr] gap-x-3 gap-y-1 text-[13px]">
        <dt className="text-text-2">why</dt><dd><InertText value={a.why_it_needs_approval} /></dd>
        <dt className="text-text-2">args</dt><dd><InertText value={a.args} mono /></dd>
        <dt className="text-text-2">plan hash</dt><dd><HashText value={a.plan_hash} /> <span className="text-[12px] text-text-2">({a.plan_source})</span></dd>
        <dt className="text-text-2">incident</dt><dd><Mono className="text-text-1">{a.incident_id}</Mono></dd>
        <dt className="text-text-2">requested</dt><dd className="text-text-1">{utcFull(a.requested_at)}</dd>
        <dt className="text-text-2">decided by</dt><dd className="text-text-1">{a.decided_by ?? "not decided"}</dd>
        <dt className="text-text-2">post-check</dt><dd><SourceChip eventId={a.post_check_event_id} href={a.post_check_event_id ? `/trace?event=${encodeURIComponent(a.post_check_event_id)}` : undefined} /></dd>
        {a.note ? (<><dt className="text-text-2">note</dt><dd><InertText value={a.note} /></dd></>) : null}
      </dl>
      <div className="mt-2">
        <h3 className="text-[12px] font-medium text-text-1">Plan steps</h3>
        <ol className="list-decimal pl-5 text-[13px]">
          {a.plan_steps.map((p) => (
            <li key={p.step_id}>
              <Mono className="text-text-0">{p.step_id} {p.action}</Mono>{" "}
              <span className="text-text-2">cites {p.cites.join(", ") || "nothing"}</span>
              <InertText value={p.args} mono />
            </li>
          ))}
        </ol>
      </div>
      <div className="mt-2">
        <h3 className="text-[12px] font-medium text-text-1">Evidence ({a.evidence.length})</h3>
        <ul className="space-y-1.5">
          {a.evidence.map((e) => (
            <li key={e.id} className="text-[13px]" data-testid="evidence-item">
              <div className="flex flex-wrap items-center gap-2">
                <SourceChip eventId={e.id} href={`/trace?event=${encodeURIComponent(e.id)}`} />
                <span className="text-text-1">{e.actor}</span>
                <Mono className="text-text-1">{e.tool}</Mono>
                <StateChip word={e.outcome} kind={outcomeKind(e.outcome)} />
              </div>
              <InertText value={e.saw} />
              <InertText value={e.decided} />
              <InertText value={e.result} mono clamp={3} />
            </li>
          ))}
        </ul>
      </div>
      {pending ? <ApprovalActions id={a.id} /> : null}
      <p className="mt-2 text-[12px] text-text-2">read-only unless Operator mode is on (live mode only); approve and deny then act on the real control plane</p>
    </article>
  );
}

/** Console summary: one line per approval, with a link to the full card on the Decisions screen. */
function ApprovalSummary({ a, now }: { a: Approval; now: string }) {
  const rem = remaining(a.expires_at, now);
  const pending = a.status === "pending";
  return (
    <li className={`flex flex-wrap items-center gap-x-3 gap-y-1 rounded-[4px] border px-3 py-2 ${pending ? "border-hold bg-hold-bg" : "border-line"}`} data-testid="approval-summary">
      {pending ? <StateChip word="PENDING" kind="hold" mode="attention" /> : <StateChip word={a.status.toUpperCase()} kind="neutral" />}
      <Mono className="text-text-0">{a.action}</Mono>
      <span className="text-[12px] text-text-1">{rem.text}</span>
      <span className="text-[12px] text-text-2">{a.evidence.length} evidence items</span>
      <Link href="/gate" className="ml-auto text-[12px] text-agent underline-offset-2 hover:underline">full card on Decisions and approvals</Link>
    </li>
  );
}

export function ApprovalsPanel({ s, compact = false }: { s: Snapshot; compact?: boolean }) {
  const { pending, recent } = s.approvals;
  if (compact) {
    return (
      <Panel title="Approvals" right={`${pending.length} pending`} id="approvals">
        {pending.length === 0 && recent.length === 0 ? (
          <Empty>no pending approvals</Empty>
        ) : (
          <ul className="space-y-2">
            {[...pending, ...recent].map((a) => <ApprovalSummary key={a.id} a={a} now={s.now} />)}
          </ul>
        )}
      </Panel>
    );
  }
  return (
    <Panel title="Approvals" right={`${pending.length} pending`} id="approvals">
      {pending.length === 0 && recent.length === 0 ? (
        <Empty>no pending approvals</Empty>
      ) : (
        <div className="space-y-3">
          {pending.map((a) => <ApprovalCard key={a.id} a={a} now={s.now} />)}
          {recent.length ? <h3 className="text-[12px] font-medium text-text-1">Recent</h3> : null}
          {recent.map((a) => <ApprovalCard key={a.id} a={a} now={s.now} />)}
        </div>
      )}
    </Panel>
  );
}

export function ScoreboardPanel({ s }: { s: Snapshot }) {
  const entries = Object.entries(s.scoreboard);
  return (
    <Panel title="Scoreboard" id="scoreboard">
      {entries.length === 0 ? (
        <Empty>no incidents scored yet</Empty>
      ) : (
        <ul className="space-y-1">
          {entries.map(([k, v]) => (
            <li key={k} className="flex justify-between text-[13px]"><span className="text-text-1">{k}</span><Mono className="text-text-0">{v}</Mono></li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

export function SafetyPanel({ s }: { s: Snapshot }) {
  const k = s.kill;
  return (
    <Panel title="Kill switch and agent" id="kill">
      <dl className="grid grid-cols-[130px_1fr] gap-x-3 gap-y-1 text-[13px]">
        <dt className="text-text-2">kill</dt>
        <dd>{k.killed ? <StateChip word="KILLED" kind="deny" mode="attention" /> : <StateChip word="not killed" kind="ok" />}</dd>
        <dt className="text-text-2">flag</dt><dd><Mono className="text-text-0">{k.flag}</Mono></dd>
        <dt className="text-text-2">by</dt><dd>{k.by ? <InertText value={k.by} /> : <Missing>none</Missing>}</dd>
        <dt className="text-text-2">reason</dt><dd>{k.reason ? <InertText value={k.reason} /> : <Missing>none</Missing>}</dd>
        <dt className="text-text-2">agent state</dt><dd><Mono className="text-text-0">{s.agent.state}</Mono></dd>
        <dt className="text-text-2">agent sessions</dt><dd><Mono className="text-text-0">{s.agent.sessions}</Mono></dd>
        <dt className="text-text-2">agent run</dt><dd>{s.agent.run_id ? <Mono className="text-text-1">{s.agent.run_id}</Mono> : <Missing>none</Missing>}</dd>
      </dl>
      <p className="mt-3 text-[12px] text-text-2">no kill sent from this page</p>
      <div className="mt-2 text-[12px] text-text-2">
        <span className="font-medium text-text-1">Layers</span> <span>(reference text)</span>
        <ol className="list-decimal pl-5">
          <li>soft: a flag; the agent finishes the current step, then stops</li>
          <li>hard: the gate checks the flag before every tool call; in-flight work is cancelled</li>
          <li>revoke: the agent&apos;s database login is removed and its sessions terminated</li>
        </ol>
      </div>
    </Panel>
  );
}

export function TraceList({ events, runFilter }: { events: TraceEvent[]; runFilter: string | null }) {
  const wantEvent = useSearchParam("event");
  const snap = useData((s) => s.snapshot);
  // undefined = not chosen yet: a deep link (?event=) decides which node is open
  const [chosen, setChosen] = useState<string | null | undefined>(undefined);
  const open = chosen === undefined ? wantEvent : chosen;
  const setOpen = setChosen;
  // event id -> gate row (exact ts + incident_id + action join) and event id -> approval (evidence ids and propose_approval result ids)
  const gateByEvent = useMemo(() => {
    const m = new Map<string, true>();
    for (const row of snap?.gate ?? []) {
      const id = evaluateEventFor(row, events);
      if (id) m.set(id, true);
    }
    return m;
  }, [snap, events]);
  const approvalByEvent = useMemo(() => {
    const m = new Map<string, string>();
    for (const a of [...(snap?.approvals.pending ?? []), ...(snap?.approvals.recent ?? [])]) {
      for (const ev of a.evidence) m.set(ev.id, a.id);
      for (const e of events) {
        const r = e.result as { id?: unknown } | null;
        if (e.tool === "propose_approval" && r && typeof r === "object" && r.id === a.id) m.set(e.id, a.id);
      }
    }
    return m;
  }, [snap, events]);
  useEffect(() => {
    if (wantEvent) document.getElementById(`trace-evt-${wantEvent}`)?.scrollIntoView({ block: "center" });
  }, [wantEvent, events.length]);
  const shown = runFilter ? events.filter((e) => e.run_id === runFilter) : events;
  if (shown.length === 0) return <Empty>no events loaded</Empty>;
  return (
    <ol className="relative" data-testid="trace-list">
      {shown.map((e, i) => {
        const header = i === 0 || shown[i - 1].run_id !== e.run_id;
        const isOpen = open === e.id;
        return (
          <li key={e.id} id={`trace-evt-${e.id}`}>
            {header ? <div className="mt-3 border-b border-line pb-1 font-mono text-[12px] text-text-2">run {e.run_id}</div> : null}
            <button type="button" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : e.id)} className={`grid w-full grid-cols-[28px_72px_88px_240px_1fr] items-center gap-x-3 border-l-2 px-2 py-1 text-left text-[13px] hover:bg-bg-2 ${isOpen ? "border-agent bg-bg-selected" : "border-transparent"}`} style={{ minHeight: "var(--row-h)" }} data-testid="trace-node">
              <Mono className="text-text-2">{e.seq}</Mono>
              <span className="font-mono text-[12px] text-text-2">{e.ts.slice(11, 19)}</span>
              <span className="text-text-1">{e.actor}</span>
              <Mono className="truncate text-text-0">{e.tool}</Mono>
              <span className="flex flex-wrap items-center gap-2 pr-2">
                <StateChip word={e.outcome} kind={outcomeKind(e.outcome)} />
                {e.rule_ids.length ? <span className="ml-auto text-[12px] text-text-2">{e.outcome === "denied" ? "failed" : "checked"} {e.rule_ids.join(" ")}</span> : null}
              </span>
            </button>
            {/* The link between events. The live API exposes no hashes, so it is a plain rule (identity 2.1). */}
            <div className="ml-[12px] h-3 w-px bg-line-strong" aria-hidden />
            {isOpen ? (
              <div className="ml-4 space-y-1 border-l border-line pl-3 pb-2 text-[13px]">
                <div className="flex flex-wrap items-center gap-x-4 text-[12px]">
                  <SourceChip eventId={e.id} />
                  {gateByEvent.has(e.id) ? <Link href={`/gate#gate-${e.id}`} className="text-agent underline-offset-2 hover:underline" data-testid="to-gate-row">gate row</Link> : null}
                  {approvalByEvent.has(e.id) ? <Link href={`/gate#approval-${approvalByEvent.get(e.id)}`} className="text-agent underline-offset-2 hover:underline" data-testid="to-approval">approval</Link> : null}
                </div>
                <div><span className="text-text-2">saw </span><InertText value={e.saw} /></div>
                <div><span className="text-text-2">decided </span><InertText value={e.decided} /></div>
                <div><span className="text-text-2">args </span><InertText value={e.args} mono /></div>
                <div><span className="text-text-2">result </span><InertText value={e.result} mono /></div>
                <div className="text-[12px] text-text-2">latency <Mono>{e.latency_ms}</Mono> ms · tokens <Mono>{JSON.stringify(e.tokens)}</Mono></div>
              </div>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}
