import { test, expect, type Page } from "@playwright/test";

// FIXTURE TESTS for the write controls (kill, unkill, approve, deny) against the fixture control plane (tests/fixtures/fake-control.mjs).
// The fixture mirrors the real service's guards and response shapes; it is NOT the real control plane. Nothing here can stop a real agent.
const TOKEN = "fixture-token";
const FIXTURE = `http://127.0.0.1:${process.env.FIXTURE_PORT ?? 8099}`;

test.beforeEach(async ({ request }) => {
  await request.get(`${FIXTURE}/__reset`);
});

async function posts(page: Page) {
  const res = await page.request.get(`${FIXTURE}/__posts`);
  return (await res.json()) as { path: string; body: Record<string, string>; origin: string | null }[];
}

async function signIn(page: Page, route = "/console") {
  await page.goto(route);
  await page.getByTestId("token-input").fill(TOKEN);
  await page.getByTestId("token-submit").click();
  await expect(page.getByTestId("source-indicator")).toContainText("connected");
}

async function operatorOn(page: Page, by = "test-operator", reason = "fixture test") {
  await page.getByTestId("operator-toggle").click();
  await page.getByLabel("Operator name (by)").fill(by);
  await page.getByLabel("Operator reason").fill(reason);
  await expect(page.getByTestId("operator-ready")).toContainText("actions are enabled");
}

test("with Operator mode off there is no write control and no write request", async ({ page }) => {
  const writes: string[] = [];
  page.on("request", (r) => r.method() !== "GET" && writes.push(`${r.method()} ${r.url()}`));
  await signIn(page, "/gate");
  for (const id of ["op-kill", "op-unkill", "op-approve", "op-deny"]) await expect(page.getByTestId(id)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^(approve|deny|kill|unkill)/i })).toHaveCount(0);
  expect(writes).toEqual([]);
});

test("Operator mode on but nothing typed: every write control is disabled and nothing is sent", async ({ page }) => {
  await signIn(page, "/gate");
  await page.getByTestId("operator-toggle").click();
  await expect(page.getByTestId("op-kill")).toBeDisabled();
  await expect(page.getByTestId("op-approve")).toBeDisabled();
  await expect(page.getByTestId("op-deny")).toBeDisabled();
  await page.getByLabel("Operator name (by)").fill("someone");
  await expect(page.getByTestId("op-kill")).toBeDisabled(); // still no reason
  expect(await posts(page)).toEqual([]);
});

test("kill needs a second click, sends one POST with by and reason, and the page turns KILLED", async ({ page }) => {
  await signIn(page);
  await operatorOn(page, "lakshya", "pressing kill in a drill");
  const kill = page.getByTestId("op-kill");
  await kill.click();
  await expect(kill).toHaveAttribute("data-armed", "true");
  expect(await posts(page)).toEqual([]); // the first click only arms it
  await kill.click();
  await expect(page.getByTestId("op-result")).toContainText("kill done: layers soft, hard, revoke; agent acknowledged yes; sessions left 0");
  const sent = await posts(page);
  expect(sent).toHaveLength(1);
  expect(sent[0].path).toBe("/api/kill");
  expect(sent[0].body).toEqual({ by: "lakshya", reason: "pressing kill in a drill" });
  await expect(page.getByTestId("source-indicator")).toContainText("LIVE");
  await expect(page.getByText("KILLED").first()).toBeVisible();
  await expect(page.getByTestId("op-kill")).toBeDisabled(); // already killed
  await expect(page.getByTestId("op-unkill")).toBeEnabled();
});

test("an armed button disarms on cancel and sends nothing", async ({ page }) => {
  await signIn(page);
  await operatorOn(page);
  await page.getByTestId("op-kill").click();
  await page.getByRole("button", { name: "cancel" }).click();
  await expect(page.getByTestId("op-kill")).toHaveAttribute("data-armed", "false");
  expect(await posts(page)).toEqual([]);
});

test("unkill sends the typed reason and shows the next step the server returned", async ({ page }) => {
  await signIn(page);
  await operatorOn(page, "lakshya", "drill over, safe to run again");
  await page.getByTestId("op-kill").click();
  await page.getByTestId("op-kill").click();
  await expect(page.getByTestId("op-unkill")).toBeEnabled();
  await page.getByTestId("op-unkill").click();
  await page.getByTestId("op-unkill").click();
  await expect(page.getByTestId("op-result")).toContainText("unkill recorded");
  await expect(page.getByTestId("op-result")).toContainText("start the agent again");
  const sent = await posts(page);
  expect(sent.map((p) => p.path)).toEqual(["/api/kill", "/api/unkill"]);
  expect(sent[1].body).toEqual({ by: "lakshya", reason: "drill over, safe to run again" });
  await expect(page.getByTestId("op-unkill")).toBeDisabled();
});

test("approve (two clicks) posts by and the reason as the note, and the approval leaves the pending list", async ({ page }) => {
  await signIn(page, "/gate");
  await operatorOn(page, "lakshya", "reviewed the evidence");
  const card = page.getByTestId("approval-card").first();
  await expect(card).toContainText("PENDING");
  await card.getByTestId("op-approve").click();
  expect(await posts(page)).toEqual([]);
  await card.getByTestId("op-approve").click();
  await expect(page.getByTestId("op-result")).toContainText("approved by lakshya");
  await expect(page.getByTestId("op-result")).toContainText("the batch stays held");
  const sent = await posts(page);
  expect(sent).toHaveLength(1);
  expect(sent[0].path).toMatch(/^\/api\/approvals\/apr_[A-Za-z0-9_]+\/approve$/);
  expect(sent[0].body).toEqual({ by: "lakshya", note: "reviewed the evidence" });
  await expect(page.getByTestId("op-approve")).toHaveCount(0); // no longer pending
});

test("deny posts to the deny endpoint", async ({ page }) => {
  await signIn(page, "/gate");
  await operatorOn(page, "lakshya", "not the right fix");
  const card = page.getByTestId("approval-card").first();
  await card.getByTestId("op-deny").click();
  await card.getByTestId("op-deny").click();
  await expect(page.getByTestId("op-result")).toContainText("denied by lakshya");
  const sent = await posts(page);
  expect(sent[0].path).toMatch(/\/deny$/);
  expect(sent[0].body.note).toBe("not the right fix");
});

test("a refusal from the server is shown as FAILED text and the approval stays pending", async ({ page }) => {
  await signIn(page, "/gate");
  await operatorOn(page, "lakshya", "x");
  await page.request.get(`${FIXTURE}/__fail`); // the next write is answered 409 "this approval has expired"
  const card = page.getByTestId("approval-card").first();
  await card.getByTestId("op-approve").click();
  await card.getByTestId("op-approve").click();
  await expect(page.getByTestId("op-result")).toContainText("FAILED: approve was refused or failed (HTTP 409): this approval has expired");
  await expect(page.getByTestId("op-result")).not.toContainText("approved by");
  await expect(card).toContainText("PENDING");
});

test("the fixture enforces the real service's guards: no custom header is 403, no token is 401", async ({ page }) => {
  const noHeader = await page.request.post(`${FIXTURE}/api/kill`, { headers: { "X-NightShift-Token": TOKEN }, data: {} });
  expect(noHeader.status()).toBe(403);
  const noToken = await page.request.post(`${FIXTURE}/api/kill`, { headers: { "X-NightShift": "1" }, data: {} });
  expect(noToken.status()).toBe(401);
  expect(await posts(page)).toEqual([]); // both were refused before anything was recorded or changed
});

test("the token is never in any request URL and never stored in the browser", async ({ page }) => {
  const urls: string[] = [];
  page.on("request", (r) => urls.push(r.url()));
  await signIn(page);
  await operatorOn(page);
  await page.getByTestId("op-kill").click();
  await page.getByTestId("op-kill").click();
  await expect(page.getByTestId("op-result")).toContainText("kill done");
  expect(urls.filter((u) => u.includes(TOKEN))).toEqual([]);
  const stored = await page.evaluate(() => JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage), document.cookie]));
  expect(stored).not.toContain(TOKEN);
});
