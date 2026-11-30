// Typed client over the existing control-plane endpoints, via the same-origin proxy. READ-ONLY: this phase sends no
// approve, deny, kill or unkill request, and nothing in this file can (no POST helper exists).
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
