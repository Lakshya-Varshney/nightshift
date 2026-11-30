// FIXTURE control plane. NOT the real control plane and NOT a live stream.
// It replays RESPONSES CAPTURED from the real control plane (web/snapshots/state-incident.json and events-incident.json, taken while an
// approval was pending) so the frontend's live-mode code path can be tested and screenshotted with a pending approval, which the running
// stack no longer has (it expired). Every response carries `X-Fixture: captured-response-not-live`.
//   node tests/fixtures/fake-control.mjs        (port FIXTURE_PORT, default 8099)
// Mirrors only what the frontend uses: GET /healthz, GET /api/state, GET /api/events, with the token check (header X-NightShift-Token).
// Test-only extra: GET /__emit?n=3 pushes N NEW trace events to every open stream (clones of a captured event with new ids), so
// "activity since page load" can be tested. It does not exist on the real control plane.
import { createServer } from "node:http";
import { readFileSync, existsSync } from "node:fs";
import { join } from "node:path";

const FIXTURE_TOKEN = "fixture-token"; // not a secret: it only unlocks this fixture
const port = Number(process.env.FIXTURE_PORT ?? 8099);
const dir = join(process.cwd(), "snapshots");
const stateFile = join(dir, "state-incident.json");
const eventsFile = join(dir, "events-incident.json");

if (!existsSync(stateFile) || !existsSync(eventsFile)) {
  console.error("fixture needs the captured snapshot files in web/snapshots (node scripts/capture-snapshots.mjs)");
  process.exit(1);
}
const state = JSON.parse(readFileSync(stateFile, "utf8"));
const events = JSON.parse(readFileSync(eventsFile, "utf8")).filter((e) => e.event === "trace");
const base = { "x-fixture": "captured-response-not-live" };
const clients = new Set(); // open event streams
let emitted = 0;

const server = createServer((req, res) => {
  const url = new URL(req.url ?? "/", "http://fixture");

  if (url.pathname === "/healthz") {
    res.writeHead(200, { ...base, "content-type": "application/json" });
    return res.end(JSON.stringify({ ok: true, role: "fixture", version: "fixture" }));
  }

  if (url.pathname === "/__emit") {
    const n = Number(url.searchParams.get("n") ?? "1");
    const last = events[events.length - 1].data;
    for (let i = 0; i < n; i++) {
      emitted += 1;
      const e = { ...last, id: `fixture-emit:${emitted}`, run_id: "fixture-emit", seq: emitted, incident_id: null, ts: new Date().toISOString() };
      for (const c of clients) c.write(`event: trace\ndata: ${JSON.stringify(e)}\n\n`);
    }
    res.writeHead(200, { ...base, "content-type": "application/json" });
    return res.end(JSON.stringify({ emitted: n, to: clients.size }));
  }

  if (!["/api/state", "/api/events"].includes(url.pathname)) {
    res.writeHead(404, base);
    return res.end("not a fixture route");
  }
  if (req.headers["x-nightshift-token"] !== FIXTURE_TOKEN) {
    res.writeHead(401, { ...base, "content-type": "application/json" });
    return res.end(JSON.stringify({ detail: "missing or wrong token" }));
  }
  if (url.pathname === "/api/state") {
    res.writeHead(200, { ...base, "content-type": "application/json" });
    return res.end(JSON.stringify(state));
  }

  res.writeHead(200, { ...base, "content-type": "text/event-stream; charset=utf-8", "cache-control": "no-cache" });
  // same order as the real control plane: a snapshot, then the backlog traces, then a snapshot again
  const snap = () => res.write(`event: snapshot\ndata: ${JSON.stringify(state)}\n\n`);
  snap();
  for (const e of events) res.write(`event: trace\ndata: ${JSON.stringify(e.data)}\n\n`);
  snap();
  clients.add(res);
  // the same captured snapshot again: its own `now` does not advance, so the ring stays where it was captured
  const t = setInterval(snap, 1200);
  req.on("close", () => {
    clearInterval(t);
    clients.delete(res);
  });
});
server.listen(port, "127.0.0.1", () => console.log(`fixture control plane on http://127.0.0.1:${port}`));
