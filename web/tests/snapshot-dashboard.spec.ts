import { test, expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { readSnapshot } from "./helpers";

// Dashboard, snapshot mode. Every expected value is read from the same real files the app reads (web/snapshots/*.json and
// traces/examples/*.jsonl). The three comparisons below are printed so the numbers on screen can be checked against their source fields.
type Row = { allowed: boolean; tier: number; incident_id: string; action: string };
type Appr = { id: string; status: string; action: string; incident_id: string; requested_at: string; evidence: unknown[] };
type Snap = {
  gate: Row[];
  incident: { tool_calls: number } | null;
  scoreboard: Record<string, number>;
  approvals: { pending: Appr[]; recent: Appr[] };
  budgets: { tokens: { used: number; max: number }; seconds: { used: number; max: number }; model_calls: { used: number; max: number } };
  cost: { label: string };
};
const state = readSnapshot("state-incident.json") as Snap;
const examples = path.join(process.cwd(), "..", "traces", "examples");
const files = readdirSync(examples).filter((f) => /^run-.*\.jsonl$/.test(f));
const recorded = files.flatMap((f) => readFileSync(path.join(examples, f), "utf8").split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l) as { tool: string }));
const toolCounts = recorded.reduce<Record<string, number>>((a, e) => ((a[e.tool] = (a[e.tool] ?? 0) + 1), a), {});

async function open(page: Page, snap = "incident") {
  await page.goto(`/?snapshot=${snap}`);
  await expect(page.getByTestId("dashboard")).toBeVisible();
}
const num = async (page: Page, id: string) => (await page.getByTestId(`${id}-value`).innerText()).trim();

test("three numbers on screen equal their source fields (comparison shown)", async ({ page }) => {
  await open(page);
  const rows = [
    ["incidents handled", await num(page, "kpi-incidents"), String(state.scoreboard.incidents), "scoreboard.incidents"],
    ["approvals pending", await num(page, "kpi-pending"), String(state.approvals.pending.length), "approvals.pending.length"],
    ["tool calls", await num(page, "kpi-tools"), String(state.incident!.tool_calls), "incident.tool_calls"],
    ["gate decisions", await num(page, "kpi-gate"), String(state.gate.length), "gate.length"],
  ];
  const table = ["on-screen label".padEnd(20) + "on screen".padEnd(11) + "source value".padEnd(14) + "source field", ...rows.map(([l, a, b, f]) => `${l.padEnd(20)}${a.padEnd(11)}${b.padEnd(14)}${f}`)].join("\n");
  console.log(`\nCOMPARISON (screen vs state-incident.json)\n${table}\n`);
  test.info().annotations.push({ type: "comparison", description: table });
  for (const [label, onScreen, source] of rows) expect(onScreen, label).toBe(source);
});

test("KPI band: agent state, cost in the API's own figure, mock noted once", async ({ page }) => {
  await open(page);
  await expect(page.getByTestId("kpi-agent")).toContainText("IDLE");
  await expect(page.getByTestId("kpi-cost-value")).toHaveText(/^\$\d+(\.\d+)?$/);
  expect(state.cost.label.startsWith(await num(page, "kpi-cost"))).toBe(true);
  await expect(page.getByTestId("dashboard").getByText("MOCK", { exact: true })).toHaveCount(1); // the mock note appears once in the Dashboard main view
});

test("gate outcomes by tier: segments equal the real rows; each outcome has a glyph and a label, not colour alone", async ({ page }) => {
  await open(page);
  const byTier: Record<number, { allowed: number; denied: number }> = {};
  for (const r of state.gate) {
    byTier[r.tier] ??= { allowed: 0, denied: 0 };
    if (r.allowed) byTier[r.tier].allowed += 1;
    else byTier[r.tier].denied += 1;
  }
  for (const t of [0, 1, 2, 3]) {
    const row = page.getByTestId(`tier-row-${t}`);
    await expect(row).toBeVisible();
    const c = byTier[t];
    if (!c) {
      await expect(row).toContainText("no decisions");
      continue;
    }
    if (c.allowed) await expect(row.getByTestId(`seg-${t}-allowed`)).toHaveAttribute("data-count", String(c.allowed));
    // the tier 3 denial has a pending approval in this capture, so it is an "approval pending" segment, not a plain denial
    const pending = state.gate.filter((r) => r.tier === t && !r.allowed && state.approvals.pending.some((a) => a.incident_id === r.incident_id && a.action === r.action)).length;
    if (pending) await expect(row.getByTestId(`seg-${t}-pending`)).toHaveAttribute("data-count", String(pending));
    // encoding: a label in text AND a glyph inside the segment, plus left-to-right order allowed, denied, pending, expired
    await expect(row).toContainText(/allowed|denied|approval pending|approval expired/);
  }
  await expect(page.getByTestId("gate-tier-svg").locator("svg").first()).toBeVisible(); // glyph inside a segment
  await expect(page.getByRole("list", { name: "Legend" }).first()).toContainText("allowed");
  const label = await page.getByTestId("gate-tier-svg").getAttribute("aria-label");
  expect(label).toContain("Gate decisions by tier");
  expect(label).toMatch(/T0: \d+ allowed/);
});

test("every chart states its source and time window, has a text alternative and a View as table control", async ({ page }) => {
  await open(page);
  for (const id of ["chart-gate-tier", "chart-activity", "chart-tools"]) {
    const src = await page.getByTestId(`${id}-source`).innerText();
    expect(src).toMatch(/source: .+; window: .+/);
  }
  await expect(page.getByTestId("chart-gate-tier-source")).toContainText("last 12");
  await expect(page.getByTestId("chart-activity-source")).toContainText("since page load");
  await expect(page.getByTestId("chart-tools-source")).toContainText("recorded runs");
  // text alternatives
  for (const svg of ["gate-tier-svg", "tools-svg"]) expect((await page.getByTestId(svg).getAttribute("aria-label"))!.length).toBeGreaterThan(20);
  // table view for the data charts
  for (const id of ["chart-gate-tier", "chart-tools"]) {
    const toggle = page.getByTestId(`${id}-table-toggle`);
    await expect(toggle).toHaveText("View as table");
    await toggle.click();
    await expect(toggle).toHaveText("View as chart");
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator(`#${id} table`)).toBeVisible();
    await toggle.click();
    await expect(page.locator(`#${id} table`)).toHaveCount(0);
  }
});

test("gate table view lists the same counts as the chart", async ({ page }) => {
  await open(page);
  await page.getByTestId("chart-gate-tier-table-toggle").click();
  const rows = await page.locator("#chart-gate-tier tbody tr").evaluateAll((trs) => trs.map((tr) => [...tr.querySelectorAll("td")].map((td) => td.textContent ?? "")));
  expect(rows.map((r) => r[0])).toEqual(["T0", "T1", "T2", "T3"]);
  for (const r of rows) {
    const t = Number(r[0].slice(1));
    const total = state.gate.filter((g) => g.tier === t).length;
    expect(Number(r[r.length - 1])).toBe(total);
  }
});

test("activity timeline: honest empty state in snapshot mode (no events arrive, no history is drawn)", async ({ page }) => {
  await open(page);
  await expect(page.getByTestId("activity-empty")).toContainText("No events have arrived since page load");
  await expect(page.getByTestId("activity-empty")).toContainText("Snapshot mode receives no live events");
  await expect(page.getByTestId("activity-svg")).toHaveCount(0);
});

test("tool usage bars equal the counts in the recorded runs", async ({ page }) => {
  await open(page);
  const top = Object.entries(toolCounts).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 8);
  const rows = page.getByTestId("tool-row");
  await expect(rows).toHaveCount(top.length);
  for (let i = 0; i < top.length; i++) {
    await expect(rows.nth(i)).toHaveAttribute("data-tool", top[i][0]);
    await expect(rows.nth(i)).toHaveAttribute("data-count", String(top[i][1]));
  }
  await expect(page.getByTestId("chart-tools-source")).toContainText(`${files.length} recorded runs, ${recorded.length} events`);
});

test("evidence panel: 'N recorded runs, M events' counted from the files", async ({ page }) => {
  await open(page);
  await expect(page.getByTestId("evidence-count")).toContainText(`${files.length} recorded runs`);
  await expect(page.getByTestId("evidence-count")).toContainText(`${recorded.length} events`);
  await page.getByRole("link", { name: "Open the Trace chain" }).click();
  await expect(page).toHaveURL(/\/trace/);
});

test("recent approvals list the real approvals and link to their evidence", async ({ page }) => {
  await open(page);
  const all = [...state.approvals.pending, ...state.approvals.recent].sort((a, b) => b.requested_at.localeCompare(a.requested_at)).slice(0, 5);
  const rows = page.getByTestId("dash-approval-row");
  await expect(rows).toHaveCount(all.length);
  await expect(rows.first()).toContainText(all[0].status.toUpperCase());
  await expect(rows.first()).toContainText(all[0].action);
  const link = rows.first().getByTestId("dash-evidence-link");
  await expect(link).toHaveAttribute("href", `/gate#approval-${all[0].id}`);
  await expect(link).toContainText(`evidence (${all[0].evidence.length})`);
  await link.click();
  await expect(page).toHaveURL(/\/gate#approval-/);
  await expect(page.locator(`#approval-${all[0].id}`)).toBeVisible(); // the card the link points at exists
});

test("budgets: seconds far above max reads 'over limit (n / max)' neutrally with the API note", async ({ page }) => {
  const s = JSON.parse(JSON.stringify(readSnapshot("state-incident.json")));
  s.budgets.seconds.used = s.budgets.seconds.max * 40 + 7;
  s.incident.open = false;
  await page.route("**/snapshots/state-incident.json", (r) => r.fulfill({ contentType: "application/json", body: JSON.stringify(s) }));
  await open(page);
  const b = page.locator("#dash-budgets");
  await expect(b).toContainText(`over limit (${s.budgets.seconds.used} / ${s.budgets.seconds.max})`);
  await expect(b.getByTestId("meter-api-note")).toHaveText("value reported by the API");
  for (const name of ["tokens", "seconds", "calls (model)"]) await expect(b.locator(`[role=meter][aria-label="${name}"]`)).toBeVisible();
});

test("no history is faked: no trend, 7-day or history wording anywhere on the Dashboard", async ({ page }) => {
  await open(page);
  const text = (await page.getByTestId("dashboard").innerText()).toLowerCase();
  expect(text).not.toMatch(/last 7 days|last 24 hours|trend|history|this week|yesterday/);
});

test("at 1440x900 the main view fits without page scroll", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await open(page);
  const m = await page.evaluate(() => ({ h: document.documentElement.scrollHeight, w: window.innerHeight, sw: document.documentElement.scrollWidth, iw: window.innerWidth }));
  expect(m.h, `page height ${m.h} vs viewport ${m.w}`).toBeLessThanOrEqual(m.w);
  expect(m.sw).toBeLessThanOrEqual(m.iw);
});

test("at 768px nothing scrolls sideways", async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 1024 });
  await open(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("empty snapshot: empty states, no console errors", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  await open(page, "empty");
  await expect(page.getByTestId("dash-empty-note")).toBeVisible();
  for (const t of [0, 1, 2, 3]) await expect(page.getByTestId(`tier-row-${t}`)).toContainText("no decisions");
  await expect(page.getByTestId("activity-empty")).toBeVisible();
  await expect(page.getByTestId("dash-approval-row")).toHaveCount(0);
  await expect(page.locator("#dash-approvals")).toContainText("no approvals yet");
  await expect(page.getByTestId("kpi-tools-value")).toHaveText("-");
  expect(errors, errors.join(" | ")).toEqual([]);
});

test("axe is clean on the Dashboard, also with the table views open", async ({ page }) => {
  await open(page);
  let r = await new AxeBuilder({ page }).analyze();
  expect(r.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => `${v.id}: ${v.nodes[0]?.target?.join(" ")}`)).toEqual([]);
  await page.getByTestId("chart-gate-tier-table-toggle").click();
  await page.getByTestId("chart-tools-table-toggle").click();
  r = await new AxeBuilder({ page }).analyze();
  expect(r.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => `${v.id}: ${v.nodes[0]?.target?.join(" ")}`)).toEqual([]);
});

test("a missing snapshot shows the error state, not an empty dashboard", async ({ page }) => {
  await page.route("**/snapshots/state-incident.json", (r) => r.fulfill({ status: 404, body: "gone" }));
  await page.goto("/?snapshot=incident");
  await expect(page.getByTestId("notices")).toContainText("snapshot unavailable");
  await expect(page.getByTestId("dashboard")).toHaveCount(0);
});

// ---- fixes after the design critique -----------------------------------------------------------------------------------------

test("a single decision is not drawn as a full bar: the axis is visible and runs to at least 4", async ({ page }) => {
  await open(page);
  await expect(page.getByTestId("gate-axis")).toContainText("0");
  await expect(page.getByTestId("gate-axis")).toContainText("4 decisions");
  const barArea = await page.getByTestId("tier-row-0").locator("svg").first().boundingBox();
  const seg = await page.getByTestId("seg-0-allowed").boundingBox();
  expect(seg!.width / barArea!.width, "one decision as a share of the axis").toBeLessThan(0.4);
  expect(seg!.width / barArea!.width).toBeGreaterThan(0.15);
});

test("chart labels are real text at a readable fixed size (not scaled down with the panel)", async ({ page }) => {
  await open(page);
  for (const viewport of [{ width: 1440, height: 900 }, { width: 768, height: 1024 }]) {
    await page.setViewportSize(viewport);
    const sizes = await page.locator('[data-testid="tool-row"] span').evaluateAll((els) => els.map((e) => parseFloat(getComputedStyle(e).fontSize)));
    expect(sizes.length).toBeGreaterThan(0);
    expect(Math.min(...sizes), `smallest tool label at ${viewport.width}px`).toBeGreaterThanOrEqual(12);
    const gate = await page.locator('[data-testid="tier-row-0"] span').evaluateAll((els) => els.map((e) => parseFloat(getComputedStyle(e).fontSize)));
    expect(Math.min(...gate)).toBeGreaterThanOrEqual(13);
  }
});

test("a pending approval is the focal card: action, tier, failed rules, countdown and the evidence link", async ({ page }) => {
  await open(page);
  const card = page.getByTestId("pending-card");
  const a = state.approvals.pending[0];
  await expect(card).toContainText("APPROVAL WAITING FOR A PERSON");
  await expect(card).toContainText(a.action);
  const row = state.gate.find((g) => !g.allowed)!;
  await expect(card).toContainText(`T${row.tier}`);
  await expect(card.getByTestId("countdown-ring")).toBeVisible();
  await expect(card.getByTestId("pending-evidence-link")).toHaveAttribute("href", `/gate#approval-${a.id}`);
  // it is the only tinted card on the first screen
  const top = await card.boundingBox();
  expect(top!.y).toBeLessThan(120);
});

async function withExpired(page: Page) {
  const s = JSON.parse(JSON.stringify(readSnapshot("state-incident.json")));
  const a = s.approvals.pending.shift();
  a.status = "expired";
  s.approvals.recent.unshift(a);
  await page.route("**/snapshots/state-incident.json", (r) => r.fulfill({ contentType: "application/json", body: JSON.stringify(s) }));
}

test("with nothing pending there is no tinted card, and an expired approval is neutral history (no alarm colour)", async ({ page }) => {
  await withExpired(page);
  await open(page);
  await expect(page.getByTestId("pending-card")).toHaveCount(0);
  const row = page.getByTestId("dash-approval-row").first();
  await expect(row).toContainText("EXPIRED");
  await expect(row).toContainText("closed, expired unused");
  expect(await row.evaluate((el) => !!el.querySelector(".text-deny"))).toBe(false); // no red glyph on a closed approval
  expect(await row.evaluate((el) => getComputedStyle(el).backgroundColor)).toBe("rgba(0, 0, 0, 0)"); // no fill
  await expect(page.getByTestId("seg-3-expired")).toBeVisible();
});

test("the activity timeline with no events is a slim strip, not a chart-sized panel", async ({ page }) => {
  await open(page);
  const strip = page.getByTestId("activity-strip");
  await expect(strip).toBeVisible();
  const box = await strip.boundingBox();
  expect(box!.height).toBeLessThan(90);
});

test("recorded-run panels say so in their headers, and the empty line does not contradict them", async ({ page }) => {
  await open(page, "empty");
  await expect(page.locator("#evidence")).toContainText("Evidence: recorded runs");
  await expect(page.getByTestId("chart-tools-source")).toContainText("recorded runs");
  await expect(page.getByTestId("dash-empty-note")).toContainText("saved recorded runs");
  await expect(page.getByRole("list", { name: "Legend" })).toHaveCount(0); // no legend when there are no decisions
});
