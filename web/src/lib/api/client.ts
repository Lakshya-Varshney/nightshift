// Typed client over the control-plane endpoints, via the same-origin proxy.
// Reads are GET. The ONLY write path is postAction() below, which can reach exactly four endpoints (kill, unkill, approve, deny);
// nothing else in the app can send a non-GET request, and every caller is behind Operator mode (store canWrite()).
// The token is passed in a header only. It is never put in a URL, storage, a cookie, an env var or the bundle.
import { PROXY } from "../config";
import { parseSnapshot, type ParseResult, type Snapshot } from "./schemas";

export function authHeaders(token: string): Record<string, string> {
  return { "X-NightShift-Token": token, "X-NightShift": "1" };
}

export type TokenCheck =
  | { ok: true; snapshot: Snapshot }
  | { ok: false; kind: "unauthorized" | "forbidden" | "schema" | "network" | "http"; detail: string };

/** GET /api/state once. Used to validate a pasted token before the stream starts. */
export async function checkToken(token: string, signal?: AbortSignal): Promise<TokenCheck> {
  let res: Response;
  try {
    res = await fetch(`${PROXY}/api/state`, { headers: authHeaders(token), signal, cache: "no-store" });
  } catch (e) {
    return { ok: false, kind: "network", detail: e instanceof Error ? e.message : "request failed" };
  }
  if (res.status === 401) return { ok: false, kind: "unauthorized", detail: "token missing or wrong" };
  if (res.status === 403) return { ok: false, kind: "forbidden", detail: "host or origin refused" };
  if (!res.ok) return { ok: false, kind: "http", detail: `HTTP ${res.status}` };
  const parsed: ParseResult<Snapshot> = parseSnapshot(await res.json());
  if (!parsed.ok) return { ok: false, kind: "schema", detail: parsed.issues.join("; ") };
  return { ok: true, snapshot: parsed.value };
}

// ---------------------------------------------------------------------------------------------------------------------
// Write path (Operator mode only). Request shapes are the ones the control plane's tests exercise (tests/test_dashboard.py):
//   POST /api/kill                         { by, reason }                       -> { ok, layers, phases, acknowledged, terminated, sessions_left }
//   POST /api/unkill                       { by, reason }                       -> { ok, signal_id, agent_restarted, next }   (422 without a reason)
//   POST /api/approvals/{id}/approve|deny  { by, note }                         -> { ok, status, decided_by, ran?, result?, post_check_ok?, batch_stays_held? }   (409 on a refusal)
// ---------------------------------------------------------------------------------------------------------------------

export type ActionResult = { ok: boolean; status: number; data: Record<string, unknown>; detail: string };

export type WriteAction =
  | { kind: "kill"; by: string; reason: string }
  | { kind: "unkill"; by: string; reason: string }
  | { kind: "approve" | "deny"; id: string; by: string; note: string };

const APPROVAL_ID = /^[A-Za-z0-9_.-]{1,80}$/;

function target(a: WriteAction): { path: string; body: Record<string, string> } | null {
  if (a.kind === "kill" || a.kind === "unkill") return { path: `/api/${a.kind}`, body: { by: a.by, reason: a.reason } };
  if (!APPROVAL_ID.test(a.id)) return null; // an id from the API that is not a plain token is never put in a path
  return { path: `/api/approvals/${a.id}/${a.kind}`, body: { by: a.by, note: a.note } };
}

/** One state-changing request. The caller has already checked canWrite(); this only refuses what it cannot send safely. */
export async function postAction(token: string, action: WriteAction, signal?: AbortSignal): Promise<ActionResult> {
  const t = target(action);
  if (!t) return { ok: false, status: 0, data: {}, detail: "refused here: the approval id is not a plain identifier" };
  let res: Response;
  try {
    res = await fetch(`${PROXY}${t.path}`, {
      method: "POST",
      headers: { ...authHeaders(token), "Content-Type": "application/json" },
      body: JSON.stringify(t.body),
      signal,
      cache: "no-store",
    });
  } catch (e) {
    return { ok: false, status: 0, data: {}, detail: e instanceof Error ? e.message : "request failed" };
  }
  let data: Record<string, unknown> = {};
  try {
    const parsed: unknown = await res.json();
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) data = parsed as Record<string, unknown>;
  } catch {
    /* a non-JSON body is reported by status only */
  }
  const detail = String(data.detail ?? data.error ?? (res.ok ? "" : `HTTP ${res.status}`));
  return { ok: res.ok && data.ok !== false, status: res.status, data, detail };
}

/** One plain sentence for the operator, built only from fields the control plane returned. Rendered as text, never as HTML. */
export function describeResult(action: WriteAction, r: ActionResult): string {
  if (!r.ok) return `${action.kind} was refused or failed (HTTP ${r.status || "no response"}): ${r.detail || "no detail"}`;
  const d = r.data;
  if (action.kind === "kill") {
    const layers = Array.isArray(d.layers) ? d.layers.join(", ") : "?";
    return `kill done: layers ${layers}; agent acknowledged ${d.acknowledged === true ? "yes" : "no"}; sessions left ${String(d.sessions_left ?? "?")}`;
  }
  if (action.kind === "unkill") return `unkill recorded (signal ${String(d.signal_id ?? "?")}). Next: ${String(d.next ?? "start the agent again")}`;
  if (action.kind === "deny") return `denied by ${String(d.decided_by ?? action.by)}; the action never runs`;
  return `approved by ${String(d.decided_by ?? action.by)}; ran ${String(d.ran ?? "?")}; post-check ${d.post_check_ok === true ? "passed" : "FAILED"}; the batch stays held`;
}
