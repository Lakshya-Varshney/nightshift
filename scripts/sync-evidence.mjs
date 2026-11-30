// Frontend script: copy the example traces into web/public/evidence/ as READ-ONLY evidence bundles, byte for byte, and write a manifest.
//   node scripts/sync-evidence.mjs
// The originals (traces/examples/*.jsonl) are only read. The copies are verified to be identical (sha256) after writing.
// manifest.json records, per file: run id (the file stem, which is what verify-trace compares run_id with), event count, byte size,
// sha256 of the bytes, and the HEAD hash (the `hash` of the last event) as committed. The head hash is the anchor the tamper demo
// compares against: a chain that is rewritten and re-sealed from some point still verifies internally, but its head hash changes.
import { readFileSync, writeFileSync, readdirSync, mkdirSync } from "node:fs";
import { createHash } from "node:crypto";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const src = join(root, "traces", "examples");
const dst = join(root, "web", "public", "evidence");
mkdirSync(dst, { recursive: true });

const sha = (b) => createHash("sha256").update(b).digest("hex");
const readme = (() => {
  try {
    return readFileSync(join(src, "README.md"), "utf8");
  } catch {
    return "";
  }
})();
const scenarios = {};
for (const m of readme.matchAll(/^\|\s*(run-[\w-]+\.jsonl)\s*\|\s*`([^`]+)`\s*\|\s*([^|]+)\|/gm)) scenarios[m[1]] = { scenario: m[2], shows: m[3].trim() };

const files = [];
for (const name of readdirSync(src).filter((f) => /^run-[0-9A-Za-z-]+\.jsonl$/.test(f)).sort()) {
  const bytes = readFileSync(join(src, name));
  writeFileSync(join(dst, name), bytes);
  const copy = readFileSync(join(dst, name));
  if (sha(copy) !== sha(bytes)) throw new Error(`copy of ${name} differs from the original`);
  const lines = bytes.toString("utf8").split("\n").filter((l) => l.trim());
  const last = JSON.parse(lines[lines.length - 1]);
  files.push({
    file: name,
    run_id: name.replace(/\.jsonl$/, ""),
    events: lines.length,
    bytes: bytes.length,
    sha256: sha(bytes),
    head_hash: last.hash,
    ...(scenarios[name] ?? {}),
  });
}
const manifest = {
  note: "Read-only evidence bundles: byte-for-byte copies of traces/examples/*.jsonl. head_hash is the hash of each run's last event as committed.",
  source: "traces/examples",
  files,
};
writeFileSync(join(dst, "manifest.json"), JSON.stringify(manifest, null, 2) + "\n");
// jsonl must never be re-encoded (CRLF would change the bytes and break canonical form)
writeFileSync(join(dst, ".gitattributes"), "*.jsonl -text\nmanifest.json -text\n");
console.log(`copied ${files.length} runs, ${files.reduce((n, f) => n + f.events, 0)} events to web/public/evidence/ (identical bytes verified)`);
for (const f of files) console.log(`  ${f.file}  ${f.events} events  ${f.bytes} bytes  sha256 ${f.sha256.slice(0, 12)}  head ${f.head_hash.slice(0, 12)}`);
