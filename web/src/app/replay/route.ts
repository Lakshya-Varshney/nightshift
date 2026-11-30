import { readdir, readFile } from "node:fs/promises";
import path from "node:path";

// Index of the saved example traces (traces/examples/*.jsonl, committed at the repo root). READ-ONLY: files are only read.
// Counts come from the real files. Nothing here is typed in by hand.
const DIR = path.join(process.cwd(), "..", "traces", "examples");

export async function GET() {
  let names: string[] = [];
  try {
    names = (await readdir(DIR)).filter((n) => /^run-[0-9A-Za-z-]+\.jsonl$/.test(n)).sort();
  } catch {
    return Response.json({ runs: [], events: 0 }, { headers: { "cache-control": "no-store" } });
  }
  const runs = [];
  let total = 0;
  for (const file of names) {
    const lines = (await readFile(path.join(DIR, file), "utf8")).split("\n").filter((l) => l.trim());
    const evs = lines.map((l) => {
      try {
        return JSON.parse(l) as { run_id?: string; ts?: string; incident_id?: string | null };
      } catch {
        return {};
      }
    });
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
  return Response.json({ runs, events: total }, { headers: { "cache-control": "no-store" } });
}
