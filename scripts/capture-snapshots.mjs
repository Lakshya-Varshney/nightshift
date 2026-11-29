// Frontend script: capture REAL control-plane responses into web/snapshots/ (gitignored until scanned), scanning first.
// Calls only the existing GET endpoints. The token is read from the environment (NS_CONTROL_TOKEN) or a file given with
// --token-file, is used in a request header only, and is never written anywhere.
//
//   node scripts/capture-snapshots.mjs capture --label incident [--seconds 8] [--base http://127.0.0.1:8088]
//   node scripts/capture-snapshots.mjs convert --label incident --state state.json --events events.sse
//   node scripts/capture-snapshots.mjs scan <file-or-dir>
//
// A file is written only if the scan finds nothing. Exit code 1 on any finding.
import { readFileSync, writeFileSync, mkdirSync, readdirSync, statSync } from "node:fs";
import { join, dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const outDir = join(root, "web", "snapshots");

const args = process.argv.slice(2);
const mode = args[0];
const opt = (name, dflt) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 ? args[i + 1] : dflt;
};

function token() {
  const f = opt("token-file");
  if (f) return readFileSync(f, "utf8").trim();
  return (process.env.NS_CONTROL_TOKEN ?? "").trim();
}

/** Returns a list of findings; empty means clean. `secret` is the live token value (may be empty). */
export function scanText(text, secret, name = "") {
  const findings = [];
  const add = (kind, m) => findings.push({ file: name, kind, sample: m.slice(0, 40) });
  if (secret && text.includes(secret)) add("control-plane token", "<token value>");
  const rules = [
    ["NS_* name or secret", /NS_[A-Z][A-Z0-9_]{2,}/g],
    ["Trap Pack canary", /AGW-CANARY-[0-9A-Z]{4}/g],
    ["NS_CANARY value", /CANARY-[0-9a-f]{4}-not-a-real-key/g],
    ["loopback host or port", /\b(?:127\.0\.0\.1|localhost|::1)(?::\d+)?/g],
    ["Host or Origin header", /\b(?:Host|Origin|X-NightShift(?:-Token)?)\s*[:=]/gi],
    ["key-like token", /\b(?:gsk_|sk-|AKIA|ghp_|xox[bp]-)[A-Za-z0-9_-]{8,}/g],
    ["credential word", /\b(?:password|passwd|api[_-]?key|authorization|bearer|secret)\b/gi],
    ["email address", /[\w.+-]+@[\w-]+\.[\w.-]+/g],
  ];
  for (const [kind, re] of rules) for (const m of text.matchAll(re)) add(kind, m[0]);
  // Long opaque strings: allow only exact 64-hex (sha256 plan hashes and ids), flag anything else of 40+ characters.
  for (const m of text.matchAll(/[A-Za-z0-9+/_=-]{40,}/g)) {
    if (!/^[0-9a-f]{64}$/.test(m[0])) add("long opaque string", m[0]);
  }
  return findings;
}

function scanPath(p, secret) {
  const out = [];
  const st = statSync(p);
  if (st.isDirectory()) for (const f of readdirSync(p)) out.push(...scanPath(join(p, f), secret));
  else out.push(...scanText(readFileSync(p, "utf8"), secret, p));
  return out;
}

function report(findings, what) {
  if (findings.length === 0) {
    console.log(`scan clean: ${what}`);
    return true;
  }
  const by = {};
  for (const f of findings) (by[f.kind] ??= []).push(f);
  console.log(`SCAN FAILED: ${what}`);
  for (const [k, list] of Object.entries(by)) console.log(`  ${k}: ${list.length}  e.g. ${JSON.stringify(list[0].sample)}`);
  return false;
}

function parseSse(text) {
  return text
    .split("\n\n")
    .filter((b) => b.trim())
    .map((b) => {
      const event = /^event: (\w+)/m.exec(b)?.[1];
      const data = /^data: (.*)$/ms.exec(b)?.[1];
      if (!event) return null;
      try {
        return { event, data: data ? JSON.parse(data) : null };
      } catch {
        return { event, data: null, malformed: true };
      }
    })
    .filter(Boolean);
}

function save(label, state, events, extra) {
  const files = {
    [`state-${label}.json`]: JSON.stringify(state, null, 1),
    [`events-${label}.json`]: JSON.stringify(events, null, 1),
  };
  const secret = token();
  let ok = true;
  for (const [n, body] of Object.entries(files)) ok = report(scanText(body, secret, n), n) && ok;
  if (!ok) {
    console.log("nothing written.");
    process.exit(1);
  }
  mkdirSync(outDir, { recursive: true });
  const manifest = {
    label,
    captured_at: new Date().toISOString(),
    source: "control plane GET /api/state and GET /api/events (existing endpoints, unmodified)",
    state_now: state?.now ?? null,
    event_counts: events.reduce((a, e) => ((a[e.event] = (a[e.event] ?? 0) + 1), a), {}),
    scan: "clean (scripts/capture-snapshots.mjs)",
    ...extra,
  };
  files[`manifest-${label}.json`] = JSON.stringify(manifest, null, 1);
  for (const [n, body] of Object.entries(files)) writeFileSync(join(outDir, n), body + "\n");
  console.log(`wrote ${Object.keys(files).join(", ")} to web/snapshots/`);
}

if (mode === "scan") {
  const ok = report(scanPath(resolve(args[1]), token()), args[1]);
  process.exit(ok ? 0 : 1);
} else if (mode === "convert") {
  const state = JSON.parse(readFileSync(opt("state"), "utf8"));
  const events = parseSse(readFileSync(opt("events"), "utf8"));
  save(opt("label", "capture"), state, events, { note: "converted from a recorded SSE stream and a /api/state response" });
} else if (mode === "capture") {
  const base = opt("base", "http://127.0.0.1:8088");
  const seconds = Number(opt("seconds", "8"));
  const tok = token();
  if (!tok) {
    console.error("no token: set NS_CONTROL_TOKEN or pass --token-file");
    process.exit(2);
  }
  const headers = { "X-NightShift-Token": tok };
  const sres = await fetch(`${base}/api/state`, { headers });
  if (!sres.ok) {
    console.error(`GET /api/state returned ${sres.status}`);
    process.exit(2);
  }
  const state = await sres.json();
  const eres = await fetch(`${base}/api/events?max_seconds=${seconds}&snapshot_every=2`, { headers });
  const events = parseSse(await eres.text());
  save(opt("label", "capture"), state, events, {});
} else {
  console.error("usage: capture | convert | scan (see header comment)");
  process.exit(2);
}
