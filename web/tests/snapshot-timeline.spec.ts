import { test, expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { readSnapshot } from "./helpers";

// Console timeline, marks and replay, snapshot mode. Every expected value is computed from the same real files the app reads
// (web/snapshots/*.json and traces/examples/*.jsonl), never typed as a literal.
type Ev = { id: string; run_id: string; incident_id: string | null; seq: number; tool: string; actor: string; outcome: string; rule_ids: string[]; args: { action?: string } | string; result: unknown; ts: string; saw: string; decided: string };
type Snap = {
  now: string;
  incident: { id: string; run_id: string; tool_calls: number; phase: string } | null;
  gate: { allowed: boolean }[];
  cost: { calls: number };
  ledger: { hypotheses: { id: string; confidence: number }[] };
  approvals: { pending: { incident_id: string; action: string; requested_at: string; expires_at: string }[]; recent: { status: string }[] };
};
const state = readSnapshot("state-incident.json") as Snap;
const events = (readSnapshot("events-incident.json") as { event: string; data: Ev }[]).filter((e) => e.event === "trace").map((e) => e.data);
const incidentEvents = events.filter((e) => e.run_id === state.incident!.run_id);
const examplesDir = path.join(process.cwd(), "..", "traces", "examples");
const exampleFiles = readdirSync(examplesDir).filter((f) => /^run-.*\.jsonl$/.test(f));
const exampleEvents = (f: string) => readFileSync(path.join(examplesDir, f), "utf8").split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l) as Ev);

async function openConsole(page: Page, snap = "incident") {
  await page.goto(`/console?snapshot=${snap}`);
  await expect(page.getByTestId("summary-line")).toBeVisible();
}

test("timeline nodes come from the real events: one gate node per evaluate event, failed rules shown, tier shown", async ({ page }) => {
  await openConsole(page);
  const evals = incidentEvents.filter((e) => e.tool === "evaluate");
  await expect(page.locator('[data-testid="timeline-node"][data-phase="gate"]')).toHaveCount(evals.length);
  const denied = evals.find((e) => e.outcome === "denied")!;
  const node = page.locator('[data-testid="timeline-node"][data-phase="gate"]').filter({ hasText: (denied.args as { action: string }).action });
  for (const r of denied.rule_ids) await expect(node).toContainText(r); // failed rule ids are visible
  await expect(node).toContainText(/T3/); // tier from the event itself
  await expect(node).toContainText("NEEDS APPROVAL");
  for (const phase of ["detect", "hypothesise", "act", "report"]) await expect(page.locator(`[data-testid="timeline-node"][data-phase="${phase}"]`).first()).toBeVisible();
});

test("the pending approval shows a countdown ring computed from the real requested_at and expires_at", async ({ page }) => {
  await openConsole(page);
  const a = state.approvals.pending[0];
  const node = page.locator('[data-testid="timeline-node"][data-phase="approval"]');
  await expect(node).toContainText("PENDING");
  await expect(node.getByTestId("countdown-ring")).toBeVisible();
  const mins = Math.floor((Date.parse(a.expires_at) - Date.parse(state.now)) / 60000);
  await expect(node).toContainText(`expires in ${mins} min`);
});

test("summary, numerals, bars and the gate strip match the real fields", async ({ page }) => {
  await openConsole(page);
  const allowed = state.gate.filter((g) => g.allowed).length;
  await expect(page.getByTestId("summary-line")).toContainText(`${state.gate.length} gate decisions (${allowed} allowed, ${state.gate.length - allowed} denied)`);
  await expect(page.getByTestId("num-tool-calls")).toContainText(String(state.incident!.tool_calls));
  await expect(page.getByTestId("num-model-calls")).toContainText(String(state.cost.calls));
  await expect(page.getByTestId("num-gate")).toContainText(String(state.gate.length));
  for (const h of state.ledger.hypotheses) await expect(page.getByTestId("hyp-row").filter({ hasText: h.id }).first()).toContainText(h.confidence.toFixed(2));
  await expect(page.getByTestId("gate-cell")).toHaveCount(state.gate.length);
  await expect(page.getByTestId("gate-counts")).toContainText(`${allowed} allowed`);
});

test("the Evidence panel counts the saved runs and events from the real files", async ({ page }) => {
  await openConsole(page);
  const total = exampleFiles.reduce((n, f) => n + exampleEvents(f).length, 0);
  await expect(page.getByTestId("evidence-count")).toContainText(`${exampleFiles.length} recorded runs`);
  await expect(page.getByTestId("evidence-count")).toContainText(`${total} events`);
});

test("the first screen has one focal point: the timeline is the largest panel above the fold at 1440x900", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openConsole(page);
  const boxes = await page.locator("section[aria-label]").evaluateAll((els) =>
    els.map((e) => ({ name: e.getAttribute("aria-label"), r: e.getBoundingClientRect() })).filter((b) => b.r.top < 900),
  );
  const tl = boxes.find((b) => b.name === "Incident timeline")!;
  expect(tl.r.top).toBeLessThan(200); // it starts at the top of the page
  expect(tl.r.width).toBeGreaterThan(1000); // and spans the content width
  for (const b of boxes) if (b.name !== "Incident timeline") expect(b.r.width * b.r.height).toBeLessThan(tl.r.width * tl.r.height * 1.6);
});

test("replay plays a saved run end to end, is always labelled, and never touches the control plane", async ({ page }) => {
  const reqs: string[] = [];
  page.on("request", (r) => reqs.push(`${r.method()} ${new URL(r.url()).pathname}`));
  await openConsole(page);
  const file = exampleFiles[0];
  const evs = exampleEvents(file);
  await page.getByLabel("Saved run").selectOption(file);
  await page.getByTestId("replay-start").click();
  await expect(page.getByTestId("replay-label")).toContainText("REPLAY OF A RECORDED RUN");
  await expect(page.getByTestId("replay-label")).toContainText(evs[0].run_id);
  await page.getByLabel("Replay speed").selectOption("4");
  const scrub = page.getByTestId("replay-scrub");
  await expect(scrub).toHaveAttribute("max", String(evs.length));
  await expect.poll(async () => Number(await scrub.inputValue()), { timeout: 30_000 }).toBe(evs.length);
  await expect(page.getByTestId("replay-label")).toBeVisible(); // still labelled at the end
  const gates = evs.filter((e) => e.tool === "evaluate").length;
  await expect(page.locator('[data-testid="timeline-node"][data-phase="gate"]')).toHaveCount(gates);
  await expect(page.locator('[data-testid="timeline-node"][data-phase="report"]')).toHaveCount(1);
  // scrub back: nodes follow the position
  await scrub.fill("0");
  await expect(page.getByTestId("timeline-empty")).toBeVisible();
  await scrub.fill(String(evs.length));
  await expect(page.locator('[data-testid="timeline-node"][data-phase="report"]')).toHaveCount(1);
  // exit returns to the live/snapshot incident
  await page.getByTestId("replay-exit").click();
  await expect(page.getByTestId("replay-label")).toHaveCount(0);
  await expect(page.locator('[data-testid="timeline-node"][data-phase="approval"]')).toContainText("PENDING");
  expect(reqs.filter((r) => r.startsWith("POST")), "no write request").toEqual([]);
  expect(reqs.filter((r) => r.includes("/ns/")), "no control-plane request in snapshot mode").toEqual([]);
});

test("the Trace chain page shows a replayed run as a hash-sealed chain with link marks", async ({ page }) => {
  await page.goto("/trace?snapshot=incident");
  await expect(page.getByTestId("replay-controls")).toBeVisible();
  await page.getByTestId("replay-start").click();
  await page.getByLabel("Replay speed").selectOption("4");
  const evs = exampleEvents(exampleFiles[0]);
  await expect.poll(async () => Number(await page.getByTestId("replay-scrub").inputValue()), { timeout: 30_000 }).toBe(evs.length);
  await expect(page.getByTestId("chain-link")).toHaveCount(evs.length - 1);
  await expect(page.getByLabel("prev_hash matches the previous hash")).toHaveCount(evs.length - 1);
  await expect(page.getByTestId("replay-chain")).toContainText("not recomputed");
});

test("nothing renders HTML from event content, even in a replay", async ({ page }) => {
  const file = exampleFiles[0];
  const evs = exampleEvents(file);
  evs[3].saw = '<img src=x onerror="window.__pwned=1"><script>window.__pwned=1</script>';
  evs[3].decided = "<b>bold</b>";
  await page.route(`**/replay/${file}`, (r) => r.fulfill({ contentType: "application/json", body: JSON.stringify(evs) }));
  await openConsole(page);
  await page.getByLabel("Saved run").selectOption(file);
  await page.getByTestId("replay-start").click();
  await page.getByTestId("replay-scrub").fill(String(evs.length));
  const hostile = page.locator('[data-testid="timeline-node"]').filter({ has: page.locator("button") });
  const n = await hostile.count();
  for (let i = 0; i < n; i++) await hostile.nth(i).locator("button").click();
  await expect(page.getByTestId("timeline-detail")).toBeVisible();
  expect(await page.locator("main script, main img, main b").count()).toBe(0);
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();
});

test("motion: new nodes use the token durations; reduced motion removes the travel and keeps a static marker", async ({ page }) => {
  await openConsole(page);
  await page.getByTestId("replay-start").click();
  const freshNode = page.locator('[data-testid="timeline-node"][data-fresh="1"]').first();
  await expect(freshNode).toBeVisible();
  const anim = await freshNode.evaluate((el) => {
    const hl = el.querySelector(".ns-highlight");
    return {
      enter: getComputedStyle(el).animationName,
      enterDur: getComputedStyle(el).animationDuration,
      hlDur: hl ? getComputedStyle(hl).animationDuration : null,
      iter: getComputedStyle(el).animationIterationCount,
    };
  });
  expect(anim.iter).toBe("1"); // nothing loops
  expect(anim.hlDur).toBe("1.2s"); // --dur-highlight
  if (anim.enter !== "none") expect(anim.enterDur).toBe("0.24s"); // --dur-base
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });
  test("state changes are instant and the newest node keeps a static 2px marker", async ({ page }) => {
    await openConsole(page);
    await page.getByTestId("replay-start").click();
    const marker = page.getByTestId("fresh-marker").first();
    await expect(marker).toBeVisible();
    const s = await marker.evaluate((el) => ({ name: getComputedStyle(el).animationName, h: getComputedStyle(el).height, op: getComputedStyle(el).opacity }));
    expect(s.name).toBe("none");
    expect(s.h).toBe("2px");
    expect(s.op).toBe("1");
    const enter = await page.locator('[data-testid="timeline-node"]').first().evaluate((el) => getComputedStyle(el).animationName);
    expect(enter).toBe("none");
  });
});

test("axe is clean on the Console with a replay running and a node open", async ({ page }) => {
  await openConsole(page);
  await page.getByTestId("replay-start").click();
  await page.getByTestId("replay-scrub").fill("12");
  await page.locator('[data-testid="timeline-node"] button').first().click();
  const r = await new AxeBuilder({ page }).analyze();
  const bad = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(bad.map((v) => `${v.id}: ${v.nodes[0]?.target?.join(" ")}`)).toEqual([]);
});

test("at 768px the Console does not scroll sideways", async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 1024 });
  await openConsole(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("empty snapshot: no timeline events and an honest summary", async ({ page }) => {
  await openConsole(page, "empty");
  await expect(page.getByTestId("timeline-empty")).toBeVisible();
  await expect(page.getByTestId("num-tool-calls")).toContainText("-");
});

test("events of the same agent run that belong to no incident do not leak into the incident timeline", async ({ page }) => {
  // In a long-lived agent process, run_id spans many incidents; later unrelated events must not become timeline nodes.
  const base = await (await page.request.get("/snapshots/events-incident.json")).json();
  const last = base.filter((e: { event: string }) => e.event === "trace").map((e: { data: Ev }) => e.data).at(-1) as Ev;
  const extra = Array.from({ length: 6 }, (_, i) => ({
    event: "trace",
    data: { ...last, id: `${last.run_id}:${900 + i}`, seq: 900 + i, incident_id: null, actor: "ingest", tool: "record_receipt", outcome: "ok", ts: "2026-11-30T03:00:00+00:00" },
  }));
  await openConsole(page);
  await expect(page.getByTestId("timeline-node").first()).toBeVisible();
  const before = await page.getByTestId("timeline-node").evaluateAll((els) => els.map((e) => e.textContent ?? ""));
  await page.route("**/snapshots/events-incident.json", (r) => r.fulfill({ contentType: "application/json", body: JSON.stringify([...base, ...extra]) }));
  await openConsole(page);
  await expect(page.getByTestId("timeline-node").first()).toBeVisible();
  const after = await page.getByTestId("timeline-node").evaluateAll((els) => els.map((e) => e.textContent ?? ""));
  expect(after).toEqual(before); // identical nodes: the 6 unrelated events added nothing
  expect(before.length).toBeGreaterThan(5);
});

test("when the incident's events are not in the recent stream, the real approval is still shown and the gap is stated", async ({ page }) => {
  await page.route("**/snapshots/events-incident.json", (r) => r.fulfill({ contentType: "application/json", body: "[]" }));
  await openConsole(page);
  const node = page.locator('[data-testid="timeline-node"][data-phase="approval"]');
  await expect(node).toHaveCount(state.approvals.pending.length);
  await expect(node).toContainText("PENDING");
  await expect(page.getByTestId("timeline-outside-stream")).toContainText("not in the recent events");
});

test("the missing-source note appears once for the gate ledger, not on every row", async ({ page }) => {
  await page.route("**/snapshots/events-incident.json", (r) => r.fulfill({ contentType: "application/json", body: "[]" }));
  await openConsole(page);
  await expect(page.getByTestId("gate-no-source")).toHaveCount(1);
  await expect(page.getByText("no source in API")).toHaveCount(1);
});

test("while a replay runs, the band says REPLAY and the live data below is marked as not part of it", async ({ page }) => {
  await openConsole(page);
  await expect(page.getByTestId("band-replay")).toHaveCount(0);
  await page.getByTestId("replay-start").click();
  await expect(page.getByTestId("band-replay")).toContainText("REPLAY");
  await expect(page.getByTestId("replay-scope-note")).toContainText("not part of the replay");
  await page.getByTestId("replay-exit").click();
  await expect(page.getByTestId("band-replay")).toHaveCount(0);
  await expect(page.getByTestId("replay-scope-note")).toHaveCount(0);
});
