import { test, expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { ROUTES, readSnapshot } from "./helpers";

// Snapshot mode: every route renders the REAL captured data. Expected values are read from the same snapshot files,
// never typed as literals here.
type Snap = {
  agent: { state: string; sessions: number };
  incident: { id: string; phase: string } | null;
  gate: { action: string; allowed: boolean; tier: number; incident_id: string; rule_ids: string[] }[];
  approvals: { pending: { id: string; action: string; incident_id: string; plan_hash: string; evidence: unknown[] }[]; recent: unknown[] };
  cost: { label: string };
  mode: string;
};
const incident = readSnapshot("state-incident.json") as Snap;
const empty = readSnapshot("state-empty.json") as Snap;
const incidentEvents = (readSnapshot("events-incident.json") as { event: string }[]).filter((e) => e.event === "trace");

async function open(page: Page, route: string, snapshot = "incident") {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await page.goto(`${route}${route.includes("?") ? "&" : "?"}snapshot=${snapshot}`);
  await expect(page.getByTestId("agent-state")).toBeVisible();
  return errors;
}

for (const route of ROUTES) {
  test(`route ${route} renders the real snapshot, read-only, with no console errors`, async ({ page }) => {
    const errors = await open(page, route);
    await expect(page.getByTestId("source-indicator")).toContainText("SNAPSHOT");
    await expect(page.getByTestId("source-indicator")).toContainText("recorded");
    await expect(page.getByTestId("agent-state")).toHaveText(incident.agent.state);
    await expect(page.getByTestId("cost-label")).toHaveText(incident.cost.label);
    if (route !== "/" && route !== "/console") await expect(page.getByTestId("hero")).toBeVisible(); // Dashboard and Console have no serif phrase: one focal point each
    await expect(page.getByTestId("operator-toggle")).toHaveCount(0);
    await expect(page.getByTestId("operator-banner")).toHaveCount(0);
    // text-labelled rail with all five routes
    for (const label of ["Dashboard", "Console", "Trace chain", "Decisions and approvals", "Safety state", "Report"]) {
      await expect(page.getByRole("link", { name: new RegExp(label) }).first()).toBeVisible();
    }
    expect(errors, errors.join("\n")).toEqual([]);
  });

  test(`route ${route} has no serious or critical accessibility violations (axe)`, async ({ page }) => {
    await open(page, route);
    const r = await new AxeBuilder({ page }).analyze();
    const bad = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(bad.map((v) => `${v.id}: ${v.nodes.length} node(s) ${v.nodes[0]?.target?.join(" ")}`)).toEqual([]);
  });
}

test("console shows the real incident, ledger, gate and pending approval", async ({ page }) => {
  await open(page, "/console");
  await expect(page.getByTestId("summary-line")).toContainText(incident.incident!.id);
  await expect(page.getByTestId("summary-line")).toContainText(incident.incident!.phase);
  await expect(page.locator("#ledger")).toContainText("supported");
  await expect(page.getByTestId("gate-row")).toHaveCount(incident.gate.length);
  // the tier 3 denial is derived as NEEDS APPROVAL because a pending approval has the same incident_id + action
  const needs = incident.gate.filter((g) => !g.allowed && incident.approvals.pending.some((a) => a.incident_id === g.incident_id && a.action === g.action));
  expect(needs.length).toBeGreaterThan(0);
  await expect(page.getByTestId("gate-row").filter({ hasText: "NEEDS APPROVAL" })).toHaveCount(needs.length);
  const a = incident.approvals.pending[0];
  await expect(page.getByTestId("approval-summary")).toHaveCount(incident.approvals.pending.length);
  await expect(page.getByTestId("approval-summary").first()).toContainText(a.action);
  await expect(page.getByTestId("approval-card")).toHaveCount(0); // the full card lives on Decisions and approvals
});

test("decisions screen shows the full approval card with its evidence and plan hash", async ({ page }) => {
  await open(page, "/gate");
  const a = incident.approvals.pending[0];
  await expect(page.getByTestId("approval-card").first()).toContainText(a.plan_hash.slice(0, 8));
  await expect(page.getByTestId("evidence-item")).toHaveCount(a.evidence.length);
});

test("gate rows: allowed rows say 'checked', denied rows list only the failed rules", async ({ page }) => {
  await open(page, "/gate");
  const allowed = incident.gate.filter((g) => g.allowed).length;
  await expect(page.getByTestId("rules-checked")).toHaveCount(allowed);
  const denied = incident.gate.filter((g) => !g.allowed);
  await expect(page.getByTestId("rules-failed")).toHaveCount(denied.length);
  for (const d of denied) for (const r of d.rule_ids) await expect(page.getByTestId("rules-failed").first()).toContainText(r);
  await expect(page.getByTestId("rules-checked").first()).toContainText("R1-R9 checked");
});

test("trace shows every loaded event, no hashes, and says so", async ({ page }) => {
  await open(page, "/trace");
  await expect(page.getByTestId("no-hashes-caption")).toContainText("hashes not exposed by the live API");
  await expect(page.getByTestId("trace-node")).toHaveCount(incidentEvents.length);
  await page.getByTestId("trace-node").first().click();
  await expect(page.getByText(/^evt run-/).first()).toBeVisible();
});

test("a truncated value (string ending in '...') carries the truncation tag", async ({ page }) => {
  await open(page, "/trace");
  const cutIds = incidentEvents.filter((e) => {
    const d = (e as unknown as { data: { result: unknown } }).data;
    return typeof d.result === "string" && d.result.endsWith("...");
  });
  expect(cutIds.length).toBeGreaterThan(0);
  const nodes = page.getByTestId("trace-node");
  const n = await nodes.count();
  let tags = 0;
  for (let i = 0; i < n; i++) {
    await nodes.nth(i).click();
    tags += await page.getByText("possibly truncated (700 character cap)").count();
    await nodes.nth(i).click();
  }
  expect(tags).toBeGreaterThan(0);
});

test("empty snapshot shows honest empty states, not placeholders", async ({ page }) => {
  await open(page, "/console", "empty");
  expect(empty.incident).toBeNull();
  await expect(page.getByTestId("summary-line")).toContainText("No incident is open or recorded");
  await expect(page.getByTestId("timeline-empty")).toContainText("no events for this incident yet");
  await expect(page.locator("#idle-note")).toContainText("No incident, hypothesis, gate decision or approval");
  await expect(page.locator("#budgets")).toBeVisible();
  await expect(page.getByTestId("mode-chip")).toHaveText("NO MODEL");
});

test("safety shows kill state and says no kill was sent from this page", async ({ page }) => {
  await open(page, "/safety");
  await expect(page.locator("#kill")).toContainText("not killed");
  await expect(page.locator("#kill")).toContainText("no kill sent from this page");
  await expect(page.getByRole("button", { name: /kill|unkill|approve|deny/i })).toHaveCount(0);
});

test("Ctrl+K opens the palette, navigates, and g then t jumps to the trace", async ({ page }) => {
  await open(page, "/");
  await page.keyboard.press("Control+k");
  await expect(page.getByTestId("palette-input")).toBeVisible();
  await page.getByTestId("palette-input").fill("safety");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/safety/);
  await expect(page.getByTestId("palette-input")).toBeHidden(); // shortcuts are inert while the palette input has focus
  await page.locator("main").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("g");
  await page.keyboard.press("t");
  await expect(page).toHaveURL(/\/trace/);
});

test("rendered backend text is escaped (no HTML is ever interpreted)", async ({ page }) => {
  await open(page, "/trace");
  expect(await page.locator("main script, main iframe, main img").count()).toBe(0);
});

test("missing snapshot shows an error frame with the capture command", async ({ page }) => {
  await page.route("**/snapshots/state-incident.json", (r) => r.fulfill({ status: 404, body: "gone" }));
  await page.goto("/?snapshot=incident");
  await expect(page.getByTestId("notices")).toContainText("snapshot unavailable");
  await expect(page.getByTestId("notices")).toContainText("capture-snapshots.mjs");
});
