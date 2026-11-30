// Loads the READ-ONLY evidence bundles (web/public/evidence: byte-for-byte copies of traces/examples) and verifies each run in the browser.
// Nothing here writes: no POST, no storage. The files are fetched as bytes, hashed as served, compared with the manifest, then parsed.
import { z } from "zod";
import { parseTrace, type TraceEvent } from "../api/schemas";
import { linesOf, verifyLines, type RunVerdict } from "./verify.ts";

const ManifestFile = z.looseObject({
  file: z.string(),
  run_id: z.string(),
  events: z.number(),
  bytes: z.number(),
  sha256: z.string(),
  head_hash: z.string(),
  scenario: z.string().optional(),
  shows: z.string().optional(),
});
const Manifest = z.looseObject({ note: z.string().optional(), source: z.string().optional(), files: z.array(ManifestFile) });
export type ManifestFileEntry = z.infer<typeof ManifestFile>;

export type EvidenceRun = {
  entry: ManifestFileEntry;
  text: string;
  lines: string[];
  /** parsed events by line index (null where a line is not a loadable event) */
  events: (TraceEvent | null)[];
  verdict: RunVerdict;
  /** sha256 of the bytes exactly as served, and whether it equals the manifest's */
  bundleSha256: string;
  bundleMatches: boolean;
};

export type Evidence = { runs: EvidenceRun[]; source: string; note: string; /** ms spent hashing and verifying all runs in this browser (fetching excluded) */ checkedMs: number };

async function sha256Bytes(buf: ArrayBuffer): Promise<string> {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) throw new Error("crypto.subtle is unavailable: open this page over https or on localhost");
  const d = await subtle.digest("SHA-256", buf);
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export function parseLines(lines: string[]): (TraceEvent | null)[] {
  return lines.map((l) => {
    try {
      const p = parseTrace(JSON.parse(l));
      return p.ok ? p.value : null;
    } catch {
      return null;
    }
  });
}

export async function loadEvidence(): Promise<Evidence> {
  const res = await fetch("/evidence/manifest.json", { cache: "no-store" });
  if (!res.ok) throw new Error(`evidence manifest: HTTP ${res.status}`);
  const parsed = Manifest.safeParse(await res.json());
  if (!parsed.success) throw new Error("evidence manifest does not match the expected shape");
  const runs: EvidenceRun[] = [];
  let checkedMs = 0;
  for (const entry of parsed.data.files) {
    const r = await fetch(`/evidence/${encodeURIComponent(entry.file)}`, { cache: "no-store" });
    if (!r.ok) throw new Error(`${entry.file}: HTTP ${r.status}`);
    const buf = await r.arrayBuffer();
    const text = new TextDecoder("utf-8").decode(buf);
    const lines = linesOf(text);
    const t = performance.now();
    const bundleSha256 = await sha256Bytes(buf);
    const verdict = await verifyLines(lines, entry.run_id);
    checkedMs += performance.now() - t;
    runs.push({
      entry,
      text,
      lines,
      events: parseLines(lines),
      verdict,
      bundleSha256,
      bundleMatches: bundleSha256 === entry.sha256,
    });
  }
  return { runs, source: parsed.data.source ?? "traces/examples", note: parsed.data.note ?? "", checkedMs };
}
