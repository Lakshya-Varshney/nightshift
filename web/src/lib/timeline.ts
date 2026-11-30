// Pure functions that turn REAL trace events (and, when available, the real approvals) into timeline nodes.
// Nothing here invents an event, a time or a number: every field on a node is copied from, counted from, or compared
// between received fields. Phase grouping is a deterministic map from the event's own `actor` and `tool`.
import type { Approval, Snapshot, TraceEvent } from "./api/schemas";

export type Phase = "detect" | "hypothesise" | "gate" | "approval" | "act" | "report";

export const PHASE_LABEL: Record<Phase, string> = {
  detect: "Detect",
  hypothesise: "Hypothesise",
  gate: "Gate",
  approval: "Approval",
  act: "Act",
  report: "Report",
};

/** actor + tool to phase. `null` = not part of an incident's story (seed). Unknown events join the previous node. */
export function phaseOf(e: Pick<TraceEvent, "actor" | "tool">): Phase | null | "inherit" {
  if (e.actor === "seed") return null;
  if (e.tool === "evaluate") return "gate";
  if (e.tool === "propose_approval") return "approval";
  if (e.tool === "write_report" || e.tool === "close_incident") return "report";
  if (e.tool === "open_incident") return "detect";
  if (e.tool === "fast_path" || e.tool === "llm_plan" || e.tool === "conflict") return "hypothesise";
  switch (e.actor) {
    case "ingest":
    case "auditor":
    case "intake":
    case "reader":
      return "detect";
    case "diagnoser":
    case "llm":
      return "hypothesise";
    case "executor":
    case "verifier":
      return "act";
    case "agent":
      return "act"; // default_response, owner_notice and other agent steps
    default:
      return "inherit"; // an actor this map does not know joins the previous node
  }
}

export type ApprovalState = "pending" | "approved" | "denied" | "expired" | "requested";

export type TimelineNode = {
  key: string;
  phase: Phase;
  events: TraceEvent[];
  firstTs: string;
  lastTs: string;
  /** worst outcome among the node's events, from `outcome` as received */
  outcome: "ok" | "denied" | "error" | "stopped" | "skipped" | string;
  gate?: { action: string; allowed: boolean; tier: number | null; failed: string[]; checked: number; needsApproval: boolean };
  approval?: {
    action: string;
    state: ApprovalState;
    expiresAt: string | null;
    requestedAt: string | null;
    /** present only when the real approvals list has this approval (live or snapshot), never for a replay */
    real: Approval | null;
  };
};

/** The tier of a gate decision: result.tier when the result is an object; for a cut result string, only its leading "tier": N. */
export function tierOf(e: TraceEvent): number | null {
  const r = e.result;
  if (r && typeof r === "object" && "tier" in r && typeof (r as { tier: unknown }).tier === "number") return (r as { tier: number }).tier;
  if (typeof r === "string") {
    const m = /^\{"tier":\s*(\d)/.exec(r);
    if (m) return Number(m[1]);
  }
  return null;
}

function actionOf(e: TraceEvent): string {
  const a = e.args as { action?: unknown } | null | undefined;
  return a && typeof a === "object" && typeof a.action === "string" ? a.action : e.tool;
}

function expiresOf(e: TraceEvent): string | null {
  const r = e.result as { expires_at?: unknown } | null | undefined;
  return r && typeof r === "object" && typeof r.expires_at === "string" ? r.expires_at : null;
}

const SEVERITY = ["error", "stopped", "denied", "skipped", "ok"];
function worst(a: string, b: string): string {
  const ia = SEVERITY.indexOf(a);
  const ib = SEVERITY.indexOf(b);
  return (ia === -1 ? 99 : ia) <= (ib === -1 ? 99 : ib) ? a : b;
}

/** Real approvals matched to an event by exact incident_id + action (the same join the gate rows use). */
function findApproval(incident: string | null, action: string, approvals: Pick<Snapshot["approvals"], "pending" | "recent"> | null): Approval | null {
  if (!approvals || !incident) return null;
  return [...approvals.pending, ...approvals.recent].find((a) => a.incident_id === incident && a.action === action) ?? null;
}

export function buildNodes(
  events: TraceEvent[],
  approvals: Pick<Snapshot["approvals"], "pending" | "recent"> | null,
): TimelineNode[] {
  const sorted = [...events].sort((a, b) => (a.run_id === b.run_id ? a.seq - b.seq : a.ts.localeCompare(b.ts)));
  const proposed = new Set(sorted.filter((e) => e.tool === "propose_approval").map((e) => `${e.incident_id}|${actionOf(e)}`));
  const nodes: TimelineNode[] = [];
  let prevPhase: Phase = "detect";

  for (const e of sorted) {
    const p = phaseOf(e);
    if (p === null) continue;
    const phase: Phase = p === "inherit" ? prevPhase : p;
    prevPhase = phase;

    if (phase === "gate" || phase === "approval") {
      const action = actionOf(e);
      const node: TimelineNode = { key: e.id, phase, events: [e], firstTs: e.ts, lastTs: e.ts, outcome: e.outcome };
      if (phase === "gate") {
        const allowed = e.outcome === "ok";
        node.gate = {
          action,
          allowed,
          tier: tierOf(e),
          failed: allowed ? [] : e.rule_ids,
          checked: allowed ? e.rule_ids.length : 0,
          needsApproval: !allowed && (proposed.has(`${e.incident_id}|${action}`) || findApproval(e.incident_id, action, approvals) !== null),
        };
      } else {
        const real = findApproval(e.incident_id, action, approvals);
        node.approval = {
          action,
          state: real ? (real.status as ApprovalState) : "requested",
          expiresAt: real?.expires_at ?? expiresOf(e),
          requestedAt: real?.requested_at ?? null,
          real,
        };
      }
      nodes.push(node);
      continue;
    }

    const last = nodes[nodes.length - 1];
    if (last && last.phase === phase) {
      last.events.push(e);
      last.lastTs = e.ts;
      last.outcome = worst(last.outcome, e.outcome);
    } else {
      nodes.push({ key: e.id, phase, events: [e], firstTs: e.ts, lastTs: e.ts, outcome: e.outcome });
    }
  }
  return nodes;
}

/**
 * The newest incident's events. `run_id` identifies the agent PROCESS (it can span many incidents and unrelated events), so the
 * filter is by incident_id, plus the detect-phase events (ingest, audit) that immediately precede the incident's first event and
 * carry no incident_id. Events of the same run that come later and belong to no incident are not part of the story.
 */
export function eventsForIncident(events: TraceEvent[], incident: { id: string; run_id: string } | null | undefined): TraceEvent[] {
  if (!incident) return [];
  const run = events.filter((e) => e.run_id === incident.run_id).sort((a, b) => a.seq - b.seq);
  const mine = run.filter((e) => e.incident_id === incident.id);
  if (mine.length === 0) return [];
  const pre: TraceEvent[] = [];
  for (let i = run.indexOf(mine[0]) - 1; i >= 0; i--) {
    const e = run[i];
    if (e.incident_id !== null || phaseOf(e) !== "detect") break;
    pre.unshift(e);
  }
  return [...pre, ...mine];
}

/** Approval-only nodes from the real approvals list, for an incident whose trace events are no longer in the recent stream. */
export function approvalNodes(approvals: Pick<Snapshot["approvals"], "pending" | "recent"> | null, incidentId: string | null | undefined): TimelineNode[] {
  if (!approvals || !incidentId) return [];
  return [...approvals.pending, ...approvals.recent]
    .filter((a) => a.incident_id === incidentId)
    .map((a) => ({
      key: `approval:${a.id}`,
      phase: "approval" as const,
      events: [],
      firstTs: a.requested_at,
      lastTs: a.requested_at,
      outcome: "ok",
      approval: { action: a.action, state: a.status as ApprovalState, expiresAt: a.expires_at, requestedAt: a.requested_at, real: a },
    }));
}

export type Summary = { text: string } | null;

/** Header facts built only from received fields, one string each. No causes are stated that the data does not hold. */
export function summaryParts(s: Snapshot): string[] {
  const inc = s.incident;
  if (!inc) return [`No incident is open or recorded. Agent ${s.agent.state}, ${s.agent.sessions} sessions.`];
  const allowed = s.gate.filter((g) => g.allowed).length;
  const denied = s.gate.length - allowed;
  const parts: string[] = [inc.id, `${inc.open ? "open" : "closed"} (phase ${inc.phase})`];
  if (inc.batch) parts.push(`batch ${inc.batch}`);
  parts.push(`${s.gate.length} gate decisions (${allowed} allowed, ${denied} denied)`);
  const mine = [...s.approvals.pending, ...s.approvals.recent].filter((a) => a.incident_id === inc.id);
  for (const st of ["pending", "approved", "denied", "expired"]) {
    const n = mine.filter((a) => a.status === st).length;
    if (n) parts.push(`${n} approval${n > 1 ? "s" : ""} ${st}`);
  }
  const top = [...s.ledger.hypotheses].sort((a, b) => b.confidence - a.confidence)[0];
  if (top) parts.push(`leading hypothesis ${top.failure_class} ${top.confidence.toFixed(2)}`);
  return parts;
}
