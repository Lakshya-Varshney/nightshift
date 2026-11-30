// Data mode is fixed at build time: NEXT_PUBLIC_DATA_MODE=live | snapshot. Default is snapshot, which needs no stack and no token.
// NEXT_PUBLIC_* values are inlined into the JS bundle, so nothing secret may ever be read from one. The token is never in env.
export type DataMode = "live" | "snapshot";

export const DATA_MODE: DataMode = process.env.NEXT_PUBLIC_DATA_MODE === "live" ? "live" : "snapshot";

/** Same-origin proxy prefix configured in next.config.ts (rewrites). */
export const PROXY = "/ns";

/** Snapshot labels captured by scripts/capture-snapshots.mjs. */
export const SNAPSHOT_LABELS = ["incident", "empty", "live"] as const;
export type SnapshotLabel = (typeof SNAPSHOT_LABELS)[number];
export const DEFAULT_SNAPSHOT: SnapshotLabel = "incident";

/** Events kept in memory for the trace view. */
export const MAX_EVENTS = 600;

/** Operator mode turns itself off after this long without input (design/identity.md section 6). */
export const OPERATOR_IDLE_MS = 5 * 60 * 1000;
export const OPERATOR_WARN_MS = 30 * 1000;
