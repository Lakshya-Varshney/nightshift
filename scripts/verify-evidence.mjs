// Frontend script: run the BROWSER verification code (web/src/lib/chain/*.ts, Node strips the types) on the evidence bundles and
// print the result per run and per event. Read-only. Compare with the authoritative check:
//   python -m nightshift verify-trace web/public/evidence/<file>.jsonl      (needs Python 3.12 and the repo's dependencies)
//   node scripts/verify-evidence.mjs [--events] [--dir traces/examples]
import { readFileSync, readdirSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const args = process.argv.slice(2);
const dir = resolve(root, args.includes("--dir") ? args[args.indexOf("--dir") + 1] : "web/public/evidence");
const { verifyText } = await import(pathToFileURL(join(root, "web", "src", "lib", "chain", "verify.ts")).href);

let events = 0;
let allOk = true;
for (const f of readdirSync(dir).filter((n) => /^run-[0-9A-Za-z-]+\.jsonl$/.test(n)).sort()) {
  const text = readFileSync(join(dir, f), "utf8");
  const v = await verifyText(text, f.replace(/\.jsonl$/, ""));
  events += v.count;
  allOk &&= v.verified;
  console.log(`${v.verified ? "OK    " : "BROKEN"} ${v.runId}: ${v.count} events, head ${v.head?.slice(0, 16)}${v.fault ? `  FAULT at index ${v.fault.index} seq ${v.fault.seq}: ${v.fault.reason}` : ""}`);
  if (args.includes("--events")) {
    for (const c of v.checks) console.log(`   ${String(c.index).padStart(3)} own=${c.ownHash} canonical=${c.canonicalForm} link=${c.link} seq=${c.seqOk} run=${c.runOk}${c.reason ? "  " + c.reason : ""}`);
  }
}
console.log(`${allOk ? "ALL RUNS VERIFY" : "AT LEAST ONE RUN DOES NOT VERIFY"}: ${events} events checked in the browser code path`);
process.exit(allOk ? 0 : 1);
