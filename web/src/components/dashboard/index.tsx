"use client";
// Dashboard (home route). ONLY real data: /api/state and /api/events (accumulated in memory since page load and labelled so),
// ledger counts and approvals from the API, and the saved example traces labelled "recorded runs". There is no incident-history
// endpoint, so there is no history, trend or "last 7 days" anywhere on this page. Each number names its source field.
// One focal point: when an approval is pending, a wide card at the top says so (it is the only thing a person must act on);
// otherwise the KPI band and the gate chart lead and nothing is tinted.
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useData, PAGE_LOADED_AT } from "@/lib/store";
import { DATA_MODE } from "@/lib/config";
import { moneyFromLabel, remaining, utcTime } from "@/lib/api/derive";
import { fetchReplayIndex } from "@/lib/api/replay";
import type { Approval, Snapshot } from "@/lib/api/schemas";
import { useTick } from "@/lib/use-tick";
import { Empty, Meter, Mono, Panel, RuleChip, StateChip, InertText, outcomeKind } from "@/components/primitives";
import { Glyph } from "@/components/primitives/glyphs";
import { ActivityChart, GateTierChart, ToolUsageChart } from "@/components/charts";
import { CountdownRing } from "@/components/timeline";
import { EvidencePanel } from "@/components/panels/console";
import { WithSnapshot } from "@/components/panels";
import { cn } from "@/lib/utils";

/** The one thing that needs a person: the first pending approval, with its tier, failed rules, expiry and evidence. */
function PendingCard({ s }: { s: Snapshot }) {
  const a = s.approvals.pending[0];
  if (!a) return null;
  const rem = remaining(a.expires_at, s.now);
  const gate = s.gate.find((g) => g.incident_id === a.incident_id && g.action === a.action && !g.allowed);
  return (
    <section aria-label="Approval waiting for a person" data-testid="pending-card" className="rounded-[4px] border border-hold bg-hold-bg p-4">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
        <StateChip word="APPROVAL WAITING FOR A PERSON" kind="hold" mode="attention" />
        <Mono className="text-[20px] text-text-0">{a.action}</Mono>
        {gate ? <Mono className="text-[14px] text-text-1">T{gate.tier}</Mono> : null}
        {gate?.rule_ids.map((r) => <RuleChip key={r} id={r} failed />)}
        <span className="inline-flex items-center gap-2 text-[14px] text-text-0">
          <CountdownRing approval={a} now={s.now} />
          {rem.text}
        </span>
        <Link href={`/gate#approval-${a.id}`} className="ml-auto text-[13px] text-agent underline-offset-2 hover:underline" data-testid="pending-evidence-link">
          evidence ({a.evidence.length}) on Decisions and approvals
        </Link>
      </div>
      <p className="mt-2 text-[13px] text-text-1">
        why: <InertText value={a.why_it_needs_approval} />
      </p>
    </section>
  );
}

function Kpi({ testId, label, value, caption, source }: { testId: string; label: string; value: React.ReactNode; caption?: React.ReactNode; source: string }) {
  return (
    <div className="min-w-0 rounded-[4px] border border-line bg-bg-1 px-3 py-2.5" data-testid={testId} title={`source: ${source}`}>
      <div className="text-[12px] text-text-1">{label}</div>
      <div className="mt-1 truncate font-mono text-[32px] leading-none tabular-nums text-text-0" data-testid={`${testId}-value`}>{value}</div>
      <div className="mt-1.5 min-h-[16px] truncate text-[12px] text-text-2">{caption}</div>
    </div>
  );
}

function KpiBand({ s }: { s: Snapshot }) {
  const allowed = s.gate.filter((g) => g.allowed).length;
  const denied = s.gate.length - allowed;
  const all = [...s.approvals.pending, ...s.approvals.recent];
  const expired = all.filter((a) => a.status === "expired").length;
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6" data-testid="kpi-band">
      <Kpi
        testId="kpi-agent"
        label="agent state"
        source="agent.state, agent.sessions"
        value={
          <span className="inline-flex items-center gap-2">
            <span className={s.agent.state === "KILLED" ? "text-deny" : s.agent.state === "WORKING" ? "text-agent" : s.agent.state === "IDLE" ? "text-ok" : "text-text-2"}>
              <Glyph name={s.agent.state === "KILLED" ? "deny" : s.agent.state === "WORKING" ? "agent" : s.agent.state === "IDLE" ? "ok" : "neutral"} />
            </span>
            {s.agent.state}
          </span>
        }
        caption={`${s.agent.sessions} sessions`}
      />
      <Kpi testId="kpi-incidents" label="incidents handled" source="scoreboard.incidents" value={s.scoreboard.incidents ?? 0} caption="scoreboard.incidents" />
      <Kpi testId="kpi-gate" label="gate decisions" source="gate[] (last 12), approvals.recent[expired]" value={s.gate.length} caption={`${allowed} allowed, ${denied} denied, ${expired} expired`} />
      <Kpi testId="kpi-pending" label="approvals pending" source="approvals.pending" value={s.approvals.pending.length} caption="approvals.pending" />
      <Kpi testId="kpi-tools" label="tool calls" source="incident.tool_calls" value={s.incident ? s.incident.tool_calls : "-"} caption={s.incident ? "newest incident" : "no incident"} />
      <Kpi testId="kpi-cost" label="cost so far" source="cost.label, cost.mock" value={moneyFromLabel(s.cost.label, s.cost.usd)} caption={s.cost.mock ? <span className="font-mono">MOCK</span> : s.mode === "none" ? "no model calls yet" : "estimated"} />
    </div>
  );
}

function BudgetsMini({ s }: { s: Snapshot }) {
  const b = s.budgets;
  const quiet = !s.incident?.open;
  return (
    <Panel title="Budgets" id="dash-budgets" right="/api/state budgets">
      <div className="space-y-3">
        <Meter label="tokens" used={b.tokens.used} max={b.tokens.max} quiet={quiet} />
        <Meter label="seconds" used={b.seconds.used} max={b.seconds.max} quiet={quiet} />
        <Meter label="calls (model)" used={b.model_calls.used} max={b.model_calls.max} quiet={quiet} />
        <p className="text-[12px] text-text-2">window: the newest incident, as the API reports it</p>
      </div>
    </Panel>
  );
}

function RecentApprovals({ s }: { s: Snapshot }) {
  const rows: Approval[] = [...s.approvals.pending, ...s.approvals.recent].sort((a, b) => b.requested_at.localeCompare(a.requested_at)).slice(0, 5);
  return (
    <Panel title="Recent approvals" id="dash-approvals" right="approvals.pending + recent">
      {rows.length === 0 ? (
        <Empty>no approvals yet</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {rows.map((a) => (
            <li key={a.id} className={cn("flex flex-wrap items-center gap-x-3 gap-y-0.5 py-1.5 text-[13px]", a.status === "pending" && "-mx-3 bg-hold-bg px-3")} data-testid="dash-approval-row">
              {a.status === "pending" ? (
                <StateChip word="PENDING" kind="hold" mode="attention" />
              ) : (
                // closed approvals are history: a neutral glyph and the word, no alarm colour (identity rule 1)
                <StateChip word={a.status.toUpperCase()} kind={a.status === "expired" ? "neutral" : outcomeKind(a.status)} />
              )}
              <Mono className="text-text-0">{a.action}</Mono>
              <span className="text-[12px] text-text-2">
                {a.status === "expired" ? "closed, expired unused · " : ""}
                {utcTime(a.requested_at)} UTC
              </span>
              <Link href={`/gate#approval-${a.id}`} className="ml-auto text-[12px] text-agent underline-offset-2 hover:underline" data-testid="dash-evidence-link">
                evidence ({a.evidence.length})
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

function Dashboard({ s }: { s: Snapshot }) {
  const freshAt = useData((st) => st.freshAt);
  const nowMs = useTick();
  const idx = useQuery({ queryKey: ["replay-index"], queryFn: fetchReplayIndex });
  const empty = !s.incident && s.gate.length === 0 && s.approvals.pending.length + s.approvals.recent.length === 0;
  return (
    <div className="space-y-3" data-testid="dashboard">
      <PendingCard s={s} />
      <KpiBand s={s} />
      {empty ? (
        <p className="text-[13px] text-text-2" data-testid="dash-empty-note">
          Nothing has been recorded by the system yet: no incident, gate decision or approval. Tool usage and Evidence below come from saved recorded runs.
        </p>
      ) : null}
      <div className="grid gap-3 lg:grid-cols-[1.5fr_1fr]">
        <GateTierChart s={s} />
        <BudgetsMini s={s} />
      </div>
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-[1.2fr_1.2fr_0.8fr]">
        <ToolUsageChart tools={idx.data?.tools} runs={idx.data?.runs.length ?? 0} events={idx.data?.events ?? 0} />
        <RecentApprovals s={s} />
        <EvidencePanel title="Evidence: recorded runs" />
      </div>
      <ActivityChart freshAt={freshAt} loadedAt={PAGE_LOADED_AT} nowMs={nowMs} snapshotMode={DATA_MODE === "snapshot"} />
    </div>
  );
}

export function DashboardPage() {
  return <WithSnapshot>{(s) => <Dashboard s={s} />}</WithSnapshot>;
}
