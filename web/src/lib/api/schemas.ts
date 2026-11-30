// Zod schemas written from REAL captured responses (docs/frontend/00-audit.md section 10, web/snapshots/*).
// Rules: every object is loose (unknown extra fields are tolerated and are only ever rendered as escaped text);
// fields observed to be absent in some responses are optional; nothing is invented for a field that is not there.
import { z } from "zod";

const str = z.string();
const num = z.number();
const bool = z.boolean();

/** args / result: an object when complete; a STRING ending in "..." when the control plane cut it at 700 characters. */
const Cut = z.unknown();

export const TraceEventSchema = z.looseObject({
  id: str, // "<run_id>:<seq>"
  run_id: str,
  incident_id: str.nullable(), // null for seed / ingest events
  seq: num,
  ts: str,
  actor: str,
  saw: str,
  decided: str,
  tool: str,
  outcome: str, // observed: ok, skipped, denied (error and stopped are documented but not yet observed)
  rule_ids: z.array(str),
  tokens: z.record(str, num), // {} or {input, output, cost_micro_usd}
  latency_ms: num,
  args: Cut,
  result: Cut,
});
export type TraceEvent = z.infer<typeof TraceEventSchema>;

export const GateRowSchema = z.looseObject({
  ts: str,
  incident_id: str.nullable(),
  action: str,
  allowed: bool,
  tier: num,
  outcome: str, // observed: "ok" | "denied"
  rule_ids: z.array(str), // allowed: every rule checked (all passed); denied: only the rules that failed
  reason: str,
});
export type GateRow = z.infer<typeof GateRowSchema>;

export const EvidenceSchema = z.looseObject({
  id: str,
  actor: str,
  tool: str,
  saw: str,
  decided: str,
  outcome: str,
  result: Cut,
});

export const PlanStepSchema = z.looseObject({
  step_id: str,
  action: str,
  args: z.record(str, z.unknown()),
  cites: z.array(str),
});

export const ApprovalSchema = z.looseObject({
  id: str,
  status: str, // observed: "pending"
  action: str,
  args: z.record(str, z.unknown()),
  step_id: str,
  plan_hash: str,
  incident_id: str,
  batch_id: str.nullable().optional(),
  plan_source: str,
  plan_steps: z.array(PlanStepSchema),
  requested_at: str,
  expires_at: str,
  decided_by: str.nullable(),
  decided_at: str.nullable(),
  post_check_event_id: str.nullable(),
  note: str,
  why_it_needs_approval: str,
  evidence: z.array(EvidenceSchema),
});
export type Approval = z.infer<typeof ApprovalSchema>;

const BudgetSchema = z.looseObject({ used: num, max: num });

export const SnapshotSchema = z.looseObject({
  now: str,
  mode: str, // observed: "none" (before any model call), "mock"
  agent: z.looseObject({
    state: str, // KILLED / OFFLINE / WORKING / IDLE
    sessions: num,
    last_event_age_s: num.nullable().optional(),
    run_id: str.nullable().optional(),
  }),
  kill: z.looseObject({
    killed: bool,
    flag: str,
    by: str.nullable(),
    reason: str.nullable(),
  }),
  incident: z
    .looseObject({
      id: str,
      run_id: str,
      batch: str.nullable().optional(),
      open: bool,
      opened_at: str,
      phase: str,
      last_step: z
        .looseObject({ tool: str, saw: str, decided: str, outcome: str })
        .nullable()
        .optional(),
      tool_calls: num,
    })
    .nullable(),
  ledger: z.looseObject({
    hypotheses: z.array(
      z.looseObject({
        id: str,
        failure_class: str,
        status: str,
        confidence: num,
        evidence_for: num,
        evidence_against: num,
      }),
    ),
    conflicts: z.array(z.unknown()), // element shape not yet observed
    unknown: bool,
    demoted: z.array(z.unknown()).optional(), // absent before the first incident; element shape not yet observed
  }),
  gate: z.array(GateRowSchema), // newest first, last 12
  cost: z.looseObject({
    calls: num,
    tokens_in: num,
    tokens_out: num,
    usd: num,
    mock: bool,
    replayed_calls: num,
    live_calls: num,
    label: str,
    per_incident: z.array(
      z.looseObject({ incident_id: str, calls: num, tokens_in: num, tokens_out: num, usd: num }),
    ),
    lifetime: z.looseObject({
      calls: num,
      usd: num,
      tokens_in: num,
      tokens_out: num,
      mock: bool,
    }),
  }),
  budgets: z.looseObject({
    steps: BudgetSchema,
    model_calls: BudgetSchema,
    tokens: BudgetSchema,
    seconds: BudgetSchema,
    repairs_today: BudgetSchema,
    breaker: z.looseObject({ failures: num, limit: num, open: bool }),
  }),
  approvals: z.looseObject({
    pending: z.array(ApprovalSchema),
    recent: z.array(ApprovalSchema),
  }),
  scoreboard: z.record(str, num),
});
export type Snapshot = z.infer<typeof SnapshotSchema>;

/** One recorded or live SSE event. `end` carries no data we use. */
export type StreamEvent =
  | { event: "snapshot"; data: Snapshot }
  | { event: "trace"; data: TraceEvent }
  | { event: "end"; data: null };

export type ParseResult<T> = { ok: true; value: T } | { ok: false; issues: string[] };

function issuesOf(error: z.ZodError): string[] {
  return error.issues.slice(0, 6).map((i) => `${i.path.join(".") || "(root)"}: ${i.message}`);
}

export function parseSnapshot(raw: unknown): ParseResult<Snapshot> {
  const r = SnapshotSchema.safeParse(raw);
  return r.success ? { ok: true, value: r.data } : { ok: false, issues: issuesOf(r.error) };
}

export function parseTrace(raw: unknown): ParseResult<TraceEvent> {
  const r = TraceEventSchema.safeParse(raw);
  return r.success ? { ok: true, value: r.data } : { ok: false, issues: issuesOf(r.error) };
}
