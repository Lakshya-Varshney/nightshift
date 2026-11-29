// Snapshot mode: saved copies of REAL responses captured by scripts/capture-snapshots.mjs (web/snapshots/, served by
// src/app/snapshots/[file]/route.ts). Nothing here is hand-written data.
import { z } from "zod";
import { parseSnapshot, parseTrace, type Snapshot, type TraceEvent } from "./schemas";
import type { SnapshotLabel } from "../config";

const ManifestSchema = z.looseObject({ label: z.string(), captured_at: z.string(), source: z.string().optional() });

export type LoadedSnapshot = {
  snapshot: Snapshot;
  events: TraceEvent[];
  capturedAt: string | null;
  issues: string[];
};

async function getJson(name: string): Promise<unknown> {
  const res = await fetch(`/snapshots/${name}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`);
  return res.json();
}

export async function loadSnapshot(label: SnapshotLabel): Promise<LoadedSnapshot> {
  const issues: string[] = [];
  const state = parseSnapshot(await getJson(`state-${label}.json`));
  if (!state.ok) throw new Error(`state-${label}.json does not match the schema: ${state.issues.join("; ")}`);

  const events: TraceEvent[] = [];
  try {
    const raw = await getJson(`events-${label}.json`);
    if (Array.isArray(raw)) {
      for (const item of raw as { event?: string; data?: unknown }[]) {
        if (item?.event !== "trace") continue;
        const p = parseTrace(item.data);
        if (p.ok) events.push(p.value);
        else issues.push(`trace event skipped: ${p.issues[0]}`);
      }
    }
  } catch (e) {
    issues.push(e instanceof Error ? e.message : "events file unreadable");
  }

  let capturedAt: string | null = null;
  try {
    const m = ManifestSchema.safeParse(await getJson(`manifest-${label}.json`));
    if (m.success) capturedAt = m.data.captured_at;
  } catch {
    capturedAt = null;
  }
  return { snapshot: state.value, events, capturedAt, issues };
}
