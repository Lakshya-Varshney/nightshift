import { readFile } from "node:fs/promises";
import path from "node:path";

// One saved example run as a JSON array of its trace events. Allowlisted names; read-only.
const DIR = path.join(process.cwd(), "..", "traces", "examples");
const ALLOWED = /^run-[0-9A-Za-z-]+\.jsonl$/;

export async function GET(_req: Request, ctx: { params: Promise<{ file: string }> }) {
  const { file } = await ctx.params;
  if (!ALLOWED.test(file)) return new Response("not found", { status: 404 });
  try {
    const text = await readFile(path.join(DIR, file), "utf8");
    const events = text
      .split("\n")
      .filter((l) => l.trim())
      .map((l) => JSON.parse(l));
    return Response.json(events, { headers: { "cache-control": "no-store" } });
  } catch {
    return new Response("saved run not found", { status: 404 });
  }
}
