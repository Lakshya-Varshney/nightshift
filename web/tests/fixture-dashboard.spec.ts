import { test, expect } from "@playwright/test";

// FIXTURE TESTS (captured responses replayed by tests/fixtures/fake-control.mjs; NOT a live stream): the Dashboard's live code path.
// The activity timeline counts only events that ARRIVE after page load; the backlog the stream replays on connect is not counted.
const TOKEN = "fixture-token";
const FIXTURE_API = "http://127.0.0.1:8099";

async function connect(page: import("@playwright/test").Page) {
  await page.goto("/");
  await page.getByTestId("token-input").fill(TOKEN);
  await page.getByTestId("token-submit").click();
  await expect(page.getByTestId("dashboard")).toBeVisible();
  await expect(page.getByTestId("source-indicator")).toContainText("connected");
}

test("FIXTURE: the backlog replayed on connect is not counted as activity since page load", async ({ page }) => {
  await connect(page);
  await page.waitForTimeout(2500); // the fixture streams 33 backlog events plus repeated snapshots
  await expect(page.getByTestId("activity-empty")).toContainText("No events have arrived since page load");
  await expect(page.getByTestId("activity-empty")).toContainText("replays when it connects are not counted");
});

test("FIXTURE: events that arrive after page load are counted, bucketed, and shown as a chart and as a table", async ({ page, request }) => {
  await connect(page);
  const r = await request.get(`${FIXTURE_API}/__emit?n=3`);
  expect((await r.json()).emitted).toBe(3);
  await expect(page.getByTestId("activity-total")).toContainText("3 events since page load");
  await expect(page.getByTestId("activity-svg")).toBeVisible();
  expect(await page.getByTestId("activity-svg").getAttribute("aria-label")).toContain("3 events arrived since page load");
  const bars = await page.locator("[data-testid=activity-svg] rect").evaluateAll((els) => els.map((e) => Number(e.getAttribute("data-count"))));
  expect(bars.reduce((a, b) => a + b, 0)).toBe(3);
  await request.get(`${FIXTURE_API}/__emit?n=2`);
  await expect(page.getByTestId("activity-total")).toContainText("5 events since page load");
  await page.getByTestId("chart-activity-table-toggle").click();
  const cells = await page.locator("#chart-activity tbody tr td:last-child").allInnerTexts();
  expect(cells.map(Number).reduce((a, b) => a + b, 0)).toBe(5);
});

test("FIXTURE: the Dashboard works in the live code path with a pending approval (captured), no write request, no token in a URL", async ({ page }) => {
  const methods: string[] = [];
  const urls: string[] = [];
  page.on("request", (r) => {
    methods.push(r.method());
    urls.push(r.url());
  });
  await connect(page);
  await expect(page.getByTestId("kpi-pending-value")).toHaveText("1");
  await expect(page.locator("#dash-approvals")).toContainText("PENDING");
  expect(methods.filter((m) => m !== "GET")).toEqual([]);
  expect(urls.filter((u) => u.includes(TOKEN))).toEqual([]);
});
