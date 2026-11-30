import { readFile } from "node:fs/promises";
import path from "node:path";

// Serves the saved snapshot files (web/snapshots/, captured and scanned by scripts/capture-snapshots.mjs).
// Allowlisted names only; no path can leave that folder.
const ALLOWED = /^(?:state|events|manifest)-(?:incident|empty|live)\.json$/;

export async function GET(_req: Request, ctx: { params: Promise<{ file: string }> }) {
  const { file } = await ctx.params;
  if (!ALLOWED.test(file)) return new Response("not found", { status: 404 });
  try {
    const body = await readFile(path.join(process.cwd(), "snapshots", file), "utf8");
    return new Response(body, {
      headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
    });
  } catch {
    return new Response("snapshot not captured: run node scripts/capture-snapshots.mjs", { status: 404 });
  }
}
