import { readdir, readFile } from "node:fs/promises";
import path from "node:path";

// Index of the evidence bundles (web/public/evidence: byte-for-byte copies of traces/examples, made by scripts/sync-evidence.mjs). READ-ONLY.
// Every count comes from the real files (per run, and tool usage across all runs). Nothing here is typed in by hand.
const DIR = path.join(process.cwd(), "public", "evidence");

export async function GET() {
  let names: string[] = [];
  try {
    names = (await readdir(DIR)).filter((n) => /^run-[0-9A-Za-z-]+\.jsonl$/.test(n)).sort();
  } catch {
    return Response.json({ runs: [], events: 0, tools: {} }, { headers: { "cache-control": "no-store" } });
  }
  const runs = [];
  const tools: Record<string, number> = {};
  let total = 0;
  for (const file of names) {
    const lines = (await readFile(path.join(DIR, file), "utf8")).split("\n").filter((l) => l.trim());
    const evs = lines.map((l) => {
      try {
        return JSON.parse(l) as { run_id?: string; ts?: string; incident_id?: string | null; tool?: string };
      } catch {
        return {};
      }
    });
    for (const e of evs) if (e.tool) tools[e.tool] = (tools[e.tool] ?? 0) + 1;
    total += lines.length;
    runs.push({
      file,
      run_id: evs[0]?.run_id ?? file.replace(/\.jsonl$/, ""),
      events: lines.length,
      first_ts: evs[0]?.ts ?? null,
      last_ts: evs[evs.length - 1]?.ts ?? null,
      incident_id: evs.find((e) => e.incident_id)?.incident_id ?? null,
    });
  }
  return Response.json({ runs, events: total, tools }, { headers: { "cache-control": "no-store" } });
}
