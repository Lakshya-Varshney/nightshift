// The only values the UI computes. Each is arithmetic or a join on received fields (design/data-to-visual-map.md section 4).
import type { Approval, GateRow } from "./schemas";

/** A cut value is a STRING ending in "..." (JSON text cut at 700 chars plus "..."). Complete values arrive as objects. */
export function isTruncated(v: unknown): v is string {
  return typeof v === "string" && v.endsWith("...");
}

export type GateWord =
  | { word: "ALLOWED" }
  | { word: "NEEDS APPROVAL"; approvalId: string }
  | { word: "DENIED" }
  | { word: "APPROVAL"; status: string; approvalId: string };

/**
 * `allowed` true -> ALLOWED. `allowed` false -> a match on incident_id + action with an approval decides the word
 * (the gate's own `outcome` is only "ok" | "denied" and cannot say whether an approval was requested).
 */
export function gateWord(row: GateRow, approvals: { pending: Approval[]; recent: Approval[] }): GateWord {
  if (row.allowed) return { word: "ALLOWED" };
  const all = [...approvals.pending, ...approvals.recent];
  const m = all.find((a) => a.incident_id === row.incident_id && a.action === row.action);
  if (!m) return { word: "DENIED" };
  if (m.status === "pending") return { word: "NEEDS APPROVAL", approvalId: m.id };
  return { word: "APPROVAL", status: m.status, approvalId: m.id };
}

/** Exact join between a gate row and the `evaluate` trace event it came from: ts + incident_id + action must all be equal. */
export function evaluateEventFor(
  row: GateRow,
  events: { ts: string; incident_id: string | null; tool: string; args: unknown; id: string }[],
): string | null {
  const hit = events.find((e) => {
    if (e.tool !== "evaluate" || e.ts !== row.ts || e.incident_id !== row.incident_id) return false;
    const a = e.args as { action?: unknown } | null;
    return typeof a === "object" && a !== null && a.action === row.action;
  });
  return hit ? hit.id : null;
}

export type Level = "normal" | "warn" | "limit";

/** Meter thresholds from design/identity.md 2.4: 80% and 100%. */
export function meterLevel(used: number, max: number): Level {
  if (max <= 0) return "normal";
  const r = used / max;
  if (r >= 1) return "limit";
  if (r >= 0.8) return "warn";
  return "normal";
}

/** Seconds between two ISO timestamps (clock-skew free: both come from the server). */
export function secondsBetween(fromIso: string, toIso: string): number {
  return (Date.parse(toIso) - Date.parse(fromIso)) / 1000;
}

export function remaining(expiresAt: string, nowIso: string): { expired: boolean; text: string } {
  const s = secondsBetween(nowIso, expiresAt);
  if (!(s > 0)) return { expired: true, text: "expired: denied" };
  if (s >= 3600) return { expired: false, text: `expires in ${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min` };
  if (s >= 60) return { expired: false, text: `expires in ${Math.floor(s / 60)} min` };
  return { expired: false, text: `expires in ${Math.floor(s)} s` };
}

export function ageText(seconds: number | null | undefined): string {
  if (seconds == null) return "no events yet";
  if (seconds < 90) return `${Math.round(seconds)} s ago`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`;
  return `${(seconds / 3600).toFixed(1)} h ago`;
}

export function utcTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().slice(11, 19);
}

export function utcFull(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return `${d.toISOString().slice(0, 10)} ${d.toISOString().slice(11, 19)} UTC`;
}

/**
 * Money exactly as the API wrote it. `cost.label` carries the API's own figure and precision ("$0.0000 so far" before any model
 * call, "$0, mock mode ..." after); the leading figure is reused wherever money is shown so every place agrees.
 * Falls back to the raw number only if the label has no leading figure.
 */
export function moneyFromLabel(label: string, usd: number): string {
  const m = /^\$\d+(?:\.\d+)?/.exec(label.trim());
  return m ? m[0] : "$" + String(usd);
}

export function hash8(h: string): string {
  return h.slice(0, 8);
}
