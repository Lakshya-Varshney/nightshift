"use client";
import { useData, useReplay } from "@/lib/store";
import { useSearchParam } from "@/lib/use-search-param";
import { DATA_MODE } from "@/lib/config";
import { ApprovalsPanel, GateLedger, Hero, SafetyPanel, ScoreboardPanel, TraceList, WithSnapshot, BudgetPanel } from "@/components/panels";
import { BudgetCompact, EvidencePanel, GateStrip, HypothesisBars, KeyNumerals, SummaryLine } from "@/components/panels/console";
import { ConsoleTimeline, ReplayChain, ReplayControls, ReplayLabel, ReplayTimeline } from "@/components/timeline";
import { Empty, Panel } from "@/components/primitives";

export function ConsolePage() {
  const events = useData((s) => s.events);
  const replaying = useReplay((s) => s.active);
  return (
    <WithSnapshot>
      {(s) => {
        const idle = !s.incident && s.gate.length === 0 && s.ledger.hypotheses.length === 0 && s.approvals.pending.length + s.approvals.recent.length === 0;
        return (
        <>
          <SummaryLine s={s} />
          {/* the one focal point: the incident timeline */}
          <Panel title="Incident timeline" right={<ReplayControls />} id="timeline">
            <div className="mb-2 empty:hidden"><ReplayLabel /></div>
            <ConsoleTimeline />
          </Panel>
          {replaying ? (
            <p className="mt-3 text-[12px] text-text-1" data-testid="replay-scope-note">
              Everything below is the current {DATA_MODE === "live" ? "live" : "snapshot"} data and is not part of the replay.
            </p>
          ) : null}
          <div data-testid="console-lower">
            <KeyNumerals s={s} />
            {idle ? (
              <div className="mt-3 grid gap-3 lg:grid-cols-2">
                <Panel title="Nothing to show" id="idle-note">
                  <Empty>No incident, hypothesis, gate decision or approval has been recorded yet.</Empty>
                </Panel>
                <div className="min-w-0 space-y-3">
                  <BudgetCompact s={s} />
                  <EvidencePanel />
                </div>
              </div>
            ) : (
              <>
                <div className="mt-3 grid gap-3 lg:grid-cols-2">
                  <div className="min-w-0 space-y-3">
                    <HypothesisBars s={s} />
                    <GateStrip s={s} />
                  </div>
                  <div className="min-w-0 space-y-3">
                    <BudgetCompact s={s} />
                    <ApprovalsPanel s={s} compact />
                    <EvidencePanel />
                  </div>
                </div>
                <div className="mt-3"><GateLedger s={s} events={events} /></div>
              </>
            )}
          </div>
        </>
        );
      }}
    </WithSnapshot>
  );
}

export function TracePage() {
  const events = useData((s) => s.events);
  const run = useSearchParam("run");
  return (
    <WithSnapshot>
      {() => (
        <>
          <Hero>Every step, in order, one after the other.</Hero>
          <Panel title="Saved runs" right={<ReplayControls />} id="saved-runs">
            <div className="mb-2 empty:hidden"><ReplayLabel /></div>
            <ReplayTimeline />
            <div className="mt-3"><ReplayChain /></div>
          </Panel>
          <div className="mt-3" />
          <Panel title="Trace events" right={`${events.length} events loaded (recent only)`}>
            <p className="mb-2 text-[12px] text-text-2" data-testid="no-hashes-caption">
              hashes not exposed by the live API
            </p>
            {run ? <p className="mb-2 text-[12px] text-text-1">filtered to run <span className="font-mono">{run}</span></p> : null}
            <TraceList events={events} runFilter={run} />
          </Panel>
        </>
      )}
    </WithSnapshot>
  );
}

export function GatePage() {
  const events = useData((s) => s.events);
  return (
    <WithSnapshot>
      {(s) => (
        <>
          <Hero>No message can grant approval.</Hero>
          <div className="space-y-3">
            <GateLedger s={s} events={events} />
            <ApprovalsPanel s={s} />
          </div>
        </>
      )}
    </WithSnapshot>
  );
}

export function SafetyPage() {
  return (
    <WithSnapshot>
      {(s) => (
        <>
          <Hero>One action stops everything.</Hero>
          <div className="grid gap-3 xl:grid-cols-2">
            <SafetyPanel s={s} />
            <BudgetPanel s={s} />
          </div>
        </>
      )}
    </WithSnapshot>
  );
}

export function ReportPage() {
  return (
    <WithSnapshot>
      {(s) => (
        <>
          <Hero>What happened overnight, and what needs a person.</Hero>
          <div className="grid gap-3 xl:grid-cols-2">
            <ScoreboardPanel s={s} />
            <p className="self-start text-[13px] text-text-2" id="saved-reports-note">
              Saved reports (morning report, scenario results, Trap Pack results) are files, not API data, and are not loaded in this build.
              {DATA_MODE === "live" ? "" : " Snapshot mode shows only the captured scoreboard."}
            </p>
          </div>
        </>
      )}
    </WithSnapshot>
  );
}

export { DashboardPage } from "@/components/dashboard";
