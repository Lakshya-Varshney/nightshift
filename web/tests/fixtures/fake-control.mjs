// FIXTURE control plane. NOT the real control plane and NOT a live stream.
// It replays RESPONSES CAPTURED from the real control plane (web/snapshots/state-incident.json and events-incident.json, taken while an
// approval was pending) so the frontend's live-mode code path can be tested and screenshotted with a pending approval, which the running
// stack no longer has (it expired). Every response carries `X-Fixture: captured-response-not-live`.
//   node tests/fixtures/fake-control.mjs        (port FIXTURE_PORT, default 8099)
// Mirrors only what the frontend uses: GET /healthz, GET /api/state, GET /api/events, and the four write endpoints (POST /api/kill, /api/unkill,
// /api/approvals/{id}/approve|deny), with the real service's guards: the token header, the X-NightShift: 1 header, a local Origin, a JSON object body.
// Response SHAPES are the ones tests/test_dashboard.py asserts on the real service. The writes only change this fixture's own in-memory state
// (kill flips agent.state to KILLED; unkill flips it back; a decision marks the approval), and every POST is recorded for GET /__posts.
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
const pristine = readFileSync(stateFile, "utf8");
let state = JSON.parse(pristine);
const posts = []; // every write received, for the tests to read back
let failNext = false; // test-only: GET /__fail makes the next write answer 409, like a refused approval
const events = JSON.parse(readFileSync(eventsFile, "utf8")).filter((e) => e.event === "trace");
const base = { "x-fixture": "captured-response-not-live" };
const clients = new Set(); // open event streams
let emitted = 0;

function json(res, code, body) {
  res.writeHead(code, { ...base, "content-type": "application/json" });
  res.end(JSON.stringify(body));
}

function handleWrite(req, res, url, approvalWrite) {
  // the real service's order: token, then Host/Origin, then the custom header, then the handler
  if (req.headers["x-nightshift-token"] !== FIXTURE_TOKEN) return json(res, 401, { detail: "missing or wrong token" });
  const origin = req.headers.origin;
  if (origin && !/^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(origin)) return json(res, 403, { detail: "this origin is not allowed" });
  if (req.headers["x-nightshift"] !== "1") return json(res, 403, { detail: "missing the X-NightShift header" });
  let raw = "";
  req.on("data", (c) => (raw += c));
  req.on("end", () => {
    let body = {};
    try {
      body = JSON.parse(raw || "{}");
    } catch {
      return json(res, 400, { detail: "a JSON object is required" });
    }
    posts.push({ path: url.pathname, body, origin: origin ?? null });
    if (failNext) {
      failNext = false;
      return json(res, 409, { ok: false, code: "expired", error: "this approval has expired" });
    }
    if (url.pathname === "/api/kill") {
      state.kill = { ...state.kill, killed: true, flag: "set", by: String(body.by ?? "dashboard"), reason: String(body.reason ?? "") };
      state.agent = { ...state.agent, state: "KILLED", sessions: 0 };
      return json(res, 200, { ok: true, layers: ["soft", "hard", "revoke"], phases: [], acknowledged: true, terminated: 0, sessions_left: 0 });
    }
    if (url.pathname === "/api/unkill") {
      if (!String(body.reason ?? "").trim()) return json(res, 422, { detail: "unkill needs a reason: a person is deciding the system may run again" });
      state.kill = { ...state.kill, killed: false, flag: "clear", by: null, reason: null };
      state.agent = { ...state.agent, state: "OFFLINE", sessions: 0 };
      return json(res, 200, { ok: true, signal_id: "fixture-signal-1", agent_restarted: false, next: "start the agent again (python -m nightshift run, or docker compose up -d agent)" });
    }
    const [, id, verb] = approvalWrite;
    if (!String(body.by ?? "").trim()) return json(res, 409, { ok: false, code: "no_name", error: "who is deciding? a name is required" });
    const found = [...state.approvals.pending, ...state.approvals.recent].find((a) => a.id === id);
    if (!found) return json(res, 409, { ok: false, code: "unknown", error: "no such approval" });
    const reply = { ok: true, status: verb === "approve" ? "approved" : "denied", decided_by: String(body.by) };
    if (verb === "approve") Object.assign(reply, { ran: found.action, result: "fixture: nothing was run", snapshot_rows: 0, post_check_ok: true, post_check_event_id: null, batch_stays_held: true });
    state.approvals.pending = state.approvals.pending.filter((a) => a.id !== id);
    state.approvals.recent = [{ ...found, status: reply.status, decided_by: reply.decided_by }, ...state.approvals.recent];
    return json(res, 200, reply);
  });
}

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

  if (url.pathname === "/__posts") {
    res.writeHead(200, { ...base, "content-type": "application/json" });
    return res.end(JSON.stringify(posts));
  }
  if (url.pathname === "/__fail") {
    failNext = true;
    return json(res, 200, { failNext });
  }
  if (url.pathname === "/__reset") {
    failNext = false;
    state = JSON.parse(pristine);
    posts.length = 0;
    res.writeHead(200, { ...base, "content-type": "application/json" });
    return res.end(JSON.stringify({ reset: true }));
  }

  const approvalWrite = url.pathname.match(/^\/api\/approvals\/([A-Za-z0-9_.-]+)\/(approve|deny)$/);
  if (req.method === "POST" && (url.pathname === "/api/kill" || url.pathname === "/api/unkill" || approvalWrite)) {
    return handleWrite(req, res, url, approvalWrite);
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
