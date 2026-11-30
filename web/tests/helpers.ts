import { readFileSync, existsSync } from "node:fs";
import path from "node:path";

/** The control-plane token for live tests, from the environment only. Never printed, never written. */
export function testToken(): string | null {
  const f = process.env.NS_TEST_TOKEN_FILE;
  if (f && existsSync(f)) return readFileSync(f, "utf8").trim();
  return process.env.NS_TEST_TOKEN?.trim() || null;
}

export const SKIP_LIVE = "live tests need the running stack and a token: set NS_TEST_TOKEN or NS_TEST_TOKEN_FILE";

/** Read a captured snapshot file (the same real data the snapshot-mode app serves). Expectations come from here, not from literals. */
export function readSnapshot(name: string): unknown {
  return JSON.parse(readFileSync(path.join(process.cwd(), "snapshots", name), "utf8"));
}

export const ROUTES = ["/", "/console", "/trace", "/gate", "/safety", "/report"] as const;
