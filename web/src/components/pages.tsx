"use client";
import { useData } from "@/lib/store";
import { useSearchParam } from "@/lib/use-search-param";
import { DATA_MODE } from "@/lib/config";
import { ApprovalsPanel, BudgetPanel, CostPanel, GateLedger, HypothesisLedger, Hero, IncidentCard, SafetyPanel, ScoreboardPanel, TraceList, WithSnapshot } from "@/components/panels";
import { Panel } from "@/components/primitives";

export function ConsolePage() {
  const events = useData((s) => s.events);
  return (
    <WithSnapshot>
      {(s) => (
        <>
          <Hero>Nothing happens without a record and a rule.</Hero>
          <div className="grid gap-3 xl:grid-cols-[1fr_380px]">
            <div className="space-y-3 min-w-0">
              <IncidentCard s={s} />
              <HypothesisLedger s={s} />
              <GateLedger s={s} events={events} />
            </div>
            <div className="space-y-3 min-w-0">
              <CostPanel s={s} />
              <BudgetPanel s={s} />
              <ApprovalsPanel s={s} compact />
            </div>
          </div>
        </>
      )}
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
