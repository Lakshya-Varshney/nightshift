// Saved example runs (traces/examples/*.jsonl) served read-only by src/app/replay. Parsed with the same loose trace schema:
// the saved files also carry `hash` and `prev_hash`, which the live API does not expose.
import { z } from "zod";
import { TraceEventSchema, type TraceEvent } from "./schemas";

const RunSchema = z.looseObject({
  file: z.string(),
  run_id: z.string(),
  events: z.number(),
  first_ts: z.string().nullable(),
  last_ts: z.string().nullable(),
  incident_id: z.string().nullable(),
});
const IndexSchema = z.looseObject({ runs: z.array(RunSchema), events: z.number(), tools: z.record(z.string(), z.number()).optional() });
export type ReplayRun = z.infer<typeof RunSchema>;
export type ReplayIndex = z.infer<typeof IndexSchema>;

export async function fetchReplayIndex(): Promise<ReplayIndex> {
  const res = await fetch("/replay", { cache: "no-store" });
  if (!res.ok) throw new Error(`replay index: HTTP ${res.status}`);
  const p = IndexSchema.safeParse(await res.json());
  if (!p.success) throw new Error("replay index does not match the expected shape");
  return p.data;
}

export async function fetchReplayRun(file: string): Promise<TraceEvent[]> {
  const res = await fetch(`/replay/${encodeURIComponent(file)}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`${file}: HTTP ${res.status}`);
  const raw = (await res.json()) as unknown[];
  const out: TraceEvent[] = [];
  for (const r of raw) {
    const p = TraceEventSchema.safeParse(r);
    if (p.success) out.push(p.data);
  }
  return out.sort((a, b) => a.seq - b.seq);
}

/** Stored-value link check only: this event's prev_hash equals the previous event's stored hash. Not a recompute. */
export function linkMatches(prev: TraceEvent | undefined, e: TraceEvent): boolean | null {
  const ph = (e as Record<string, unknown>).prev_hash;
  const h = prev ? (prev as Record<string, unknown>).hash : undefined;
  if (typeof ph !== "string" || (prev && typeof h !== "string")) return null;
  return prev ? ph === h : null;
}

export function hashOf(e: TraceEvent): string | null {
  const h = (e as Record<string, unknown>).hash;
  return typeof h === "string" ? h : null;
}
export function prevHashOf(e: TraceEvent): string | null {
  const h = (e as Record<string, unknown>).prev_hash;
  return typeof h === "string" ? h : null;
}
