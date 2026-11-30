// Browser re-implementation of the FILE-LEVEL checks of `python -m nightshift verify-trace <file>`
// (src/nightshift/control/trace.py: read_file_events + check_chain + verify_file; read from the backend, NOT changed).
// Per event:  hash == sha256(prev_hash + canonical_json(event without hash));  the line is exactly the canonical JSON of the event.
// Per run:    seq runs 0..n-1 with no gap, run_id equals the file stem, the first prev_hash is 64 zeros, each prev_hash is the previous hash.
// Same order of faults as the backend: every line is read first (a bad hash or non-canonical line stops it), then the chain rules.
//
// WHAT THIS DOES NOT DO (labelled in the UI): it does not run the backend's schema validation (identifier patterns, timezone-aware
// datetimes beyond the canonical timestamp form), and it cannot prove authenticity: someone who rewrites an event AND re-seals every
// later hash produces a chain that verifies. Only an anchor held elsewhere (the head hash in git or another copy) exposes that.
import { GENESIS_HASH, canonicalJson, sha256Hex } from "./canonical.ts";

/** The 17 keys of a trace line: the 16 body fields plus `hash`. A line with other keys is not what the backend writes. */
export const EVENT_KEYS = [
  "actor", "args", "decided", "hash", "id", "incident_id", "latency_ms", "outcome", "prev_hash", "result", "rule_ids", "run_id", "saw", "seq", "tokens", "tool", "ts",
] as const;

const SHA = /^[0-9a-f]{64}$/;
/** canonical_json writes every timestamp as UTC with six fractional digits and a trailing Z */
const TS = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$/;

export type EventCheck = {
  index: number;
  lineNumber: number;
  /** the line parsed as an object with the expected keys */
  valid: boolean;
  seq: number | null;
  id: string | null;
  storedHash: string | null;
  computedHash: string | null;
  prevHash: string | null;
  ownHash: "match" | "mismatch" | "invalid";
  canonicalForm: boolean;
  /** prev_hash against the previous event's STORED hash (genesis for the first) */
  link: "genesis" | "match" | "mismatch" | "invalid";
  seqOk: boolean;
  runOk: boolean;
  reason: string | null;
};

export type Fault = { stage: "file" | "chain" | "empty"; index: number | null; seq: number | null; reason: string };

export type RunVerdict = {
  runId: string;
  count: number;
  checks: EventCheck[];
  fault: Fault | null;
  head: string | null;
  /** true only when every event matches and every chain rule holds */
  verified: boolean;
};

/** Split file text into lines the way the backend does: a final newline is not an extra empty line. */
export function linesOf(text: string): string[] {
  const parts = text.split("\n");
  return text.endsWith("\n") ? parts.slice(0, -1) : parts;
}

type Parsed = Record<string, unknown>;

function parseEvent(line: string): { event: Parsed | null; why: string | null } {
  let v: unknown;
  try {
    v = JSON.parse(line);
  } catch {
    return { event: null, why: "is not valid JSON" };
  }
  if (v === null || typeof v !== "object" || Array.isArray(v)) return { event: null, why: "is not a JSON object" };
  const o = v as Parsed;
  const keys = Object.keys(o).sort();
  const missing = EVENT_KEYS.filter((k) => !(k in o));
  const extra = keys.filter((k) => !(EVENT_KEYS as readonly string[]).includes(k));
  if (missing.length || extra.length) return { event: null, why: `is not a valid event (${missing.length ? `missing ${missing.join(", ")}` : ""}${missing.length && extra.length ? "; " : ""}${extra.length ? `unexpected ${extra.join(", ")}` : ""})` };
  if (typeof o.hash !== "string" || !SHA.test(o.hash) || typeof o.prev_hash !== "string" || !SHA.test(o.prev_hash)) return { event: null, why: "is not a valid event (hash or prev_hash is not 64 hex characters)" };
  if (typeof o.seq !== "number" || !Number.isInteger(o.seq) || o.seq < 0) return { event: null, why: "is not a valid event (seq)" };
  return { event: o, why: null };
}

/** Check every line of one run, then apply the chain rules. `runStem` is the file name without .jsonl. */
export async function verifyLines(lines: string[], runStem: string): Promise<RunVerdict> {
  const checks: EventCheck[] = [];
  let previousStored: string | null = null;

  for (let index = 0; index < lines.length; index++) {
    const line = lines[index];
    const lineNumber = index + 1;
    const { event, why } = parseEvent(line);
    const base: EventCheck = {
      index, lineNumber, valid: false, seq: null, id: null, storedHash: null, computedHash: null, prevHash: null,
      ownHash: "invalid", canonicalForm: false, link: "invalid", seqOk: false, runOk: false, reason: why ? `line ${lineNumber} ${why}` : null,
    };
    if (!event) {
      checks.push(base);
      previousStored = null;
      continue;
    }
    const stored = event.hash as string;
    const prev = event.prev_hash as string;
    let canonical = false;
    let computed: string | null = null;
    let reason: string | null = null;
    try {
      // the backend's rule: the line must be exactly the canonical JSON of the event
      canonical = canonicalJson(event) === line && typeof event.ts === "string" && TS.test(event.ts);
      const { hash: _omit, ...body } = event; // eslint-disable-line @typescript-eslint/no-unused-vars
      computed = await sha256Hex(prev + canonicalJson(body));
    } catch (e) {
      reason = `line ${lineNumber} cannot be canonicalised: ${e instanceof Error ? e.message : "error"}`;
    }
    const ownHash = computed === null ? "invalid" : computed === stored ? "match" : "mismatch";
    if (!reason && ownHash === "mismatch") reason = `line ${lineNumber} hash does not match its contents`;
    if (!reason && !canonical) reason = `line ${lineNumber} is not in canonical form`;
    const expectedPrev: string = index === 0 ? GENESIS_HASH : (previousStored ?? "");
    checks.push({
      ...base,
      valid: true,
      seq: event.seq as number,
      id: typeof event.id === "string" ? event.id : null,
      storedHash: stored,
      computedHash: computed,
      prevHash: prev,
      ownHash,
      canonicalForm: canonical,
      link: index === 0 ? (prev === GENESIS_HASH ? "genesis" : "mismatch") : prev === expectedPrev ? "match" : "mismatch",
      seqOk: event.seq === index,
      runOk: event.run_id === runStem,
      reason,
    });
    previousStored = stored;
  }

  // Stage 1 (read_file_events): the first line that is not a valid, correctly hashed, canonical event
  let fault: Fault | null = null;
  for (const c of checks) {
    if (c.reason) {
      fault = { stage: "file", index: c.index, seq: c.seq ?? c.index, reason: c.reason };
      break;
    }
  }
  // Stage 2 (check_chain): run id, seq 0..n-1, genesis, links
  if (!fault) {
    for (const c of checks) {
      if (!c.runOk) { fault = { stage: "chain", index: c.index, seq: c.seq, reason: `event belongs to a different run than ${runStem}` }; break; }
      if (!c.seqOk) { fault = { stage: "chain", index: c.index, seq: c.seq, reason: `expected seq ${c.index}: an event is missing, duplicated or out of order` }; break; }
      if (c.link === "mismatch") { fault = { stage: "chain", index: c.index, seq: c.seq, reason: c.index === 0 ? "the first prev_hash is not the genesis hash (64 zeros)" : "prev_hash does not match the hash of the previous event" }; break; }
    }
  }
  if (!fault && checks.length === 0) fault = { stage: "empty", index: null, seq: null, reason: "the file holds no events" };

  const last = checks[checks.length - 1];
  return { runId: runStem, count: checks.length, checks, fault, head: last?.storedHash ?? null, verified: fault === null && checks.length > 0 };
}

export async function verifyText(text: string, runStem: string): Promise<RunVerdict> {
  return verifyLines(linesOf(text), runStem);
}
