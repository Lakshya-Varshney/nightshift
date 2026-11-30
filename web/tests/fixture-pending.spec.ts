import { test, expect } from "@playwright/test";
import { readSnapshot } from "./helpers";

// FIXTURE TESTS: the frontend's LIVE code path (token gate, fetch streaming, the stream's snapshots) against a fixture control plane
// (tests/fixtures/fake-control.mjs) that replays responses CAPTURED from the real one while an approval was pending.
// This is NOT a live stream and does not show the running stack's state; the first test also proves which server answered.
type Snap = {
  now: string;
  incident: { id: string };
  approvals: { pending: { action: string; requested_at: string; expires_at: string; incident_id: string }[] };
};
const state = readSnapshot("state-incident.json") as Snap;
const TOKEN = "fixture-token";

test("FIXTURE (captured response, not a live stream): the live code path shows a pending approval with its countdown ring", async ({ page, request }) => {
  // prove the data comes from the fixture, not the real control plane
  const probe = await request.get("/ns/api/state", { headers: { "X-NightShift-Token": TOKEN } });
  expect(probe.status()).toBe(200);
  expect(probe.headers()["x-fixture"]).toBe("captured-response-not-live");

  await page.goto("/console");
  await expect(page.getByTestId("token-gate")).toBeVisible();
  await page.getByTestId("token-input").fill(TOKEN);
  await page.getByTestId("token-submit").click();

  await expect(page.getByTestId("source-indicator")).toContainText("LIVE"); // the code path under test
  await expect(page.getByTestId("source-indicator")).toContainText("connected");
  const a = state.approvals.pending[0];
  const node = page.locator('[data-testid="timeline-node"][data-phase="approval"]');
  await expect(node).toContainText("PENDING");
  await expect(node.getByTestId("countdown-ring")).toBeVisible();
  const mins = Math.floor((Date.parse(a.expires_at) - Date.parse(state.now)) / 60000);
  await expect(node).toContainText(`expires in ${mins} min`); // from the captured requested/expires and the server's own `now`
  await expect(page.locator('[data-testid="timeline-node"][data-phase="gate"]').filter({ hasText: "NEEDS APPROVAL" })).toHaveCount(1);
  await expect(page.getByTestId("summary-line")).toContainText("1 approval pending");
  await expect(page.locator("#approvals")).toContainText("PENDING");
});

test("FIXTURE: a wrong token is refused like the real control plane and the gate says so", async ({ page }) => {
  await page.goto("/console");
  await page.getByTestId("token-input").fill("not-the-fixture-token");
  await page.getByTestId("token-submit").click();
  await expect(page.getByTestId("token-problem")).toHaveText("token missing or wrong");
});

test("FIXTURE: no write request is sent and the token never appears in a URL", async ({ page }) => {
  const methods: string[] = [];
  const urls: string[] = [];
  page.on("request", (r) => {
    methods.push(r.method());
    urls.push(r.url());
  });
  await page.goto("/console");
  await page.getByTestId("token-input").fill(TOKEN);
  await page.getByTestId("token-submit").click();
  await expect(page.getByTestId("agent-state")).toBeVisible();
  expect(methods.filter((m) => m !== "GET")).toEqual([]);
  expect(urls.filter((u) => u.includes(TOKEN))).toEqual([]);
});
