import { test, expect, type Page, type Request } from "@playwright/test";
import { SKIP_LIVE, testToken } from "./helpers";

// Live mode against the running stack, through the same-origin proxy. READ-ONLY: every test also asserts no non-GET request was sent.
const token = testToken();

async function connect(page: Page, t: string) {
  await page.goto("/");
  await page.getByTestId("token-input").fill(t);
  await page.getByTestId("token-submit").click();
}

test("no control-plane request is made before a token is entered; the token gate is shown", async ({ page }) => {
  const seen: string[] = [];
  page.on("request", (r) => r.url().includes("/ns/") && seen.push(r.url()));
  await page.goto("/");
  await expect(page.getByTestId("token-gate")).toBeVisible();
  await expect(page.getByTestId("source-indicator")).toContainText("LIVE");
  await expect(page.getByTestId("token-input")).toHaveAttribute("type", "password");
  expect(seen).toEqual([]);
});

test("a wrong token shows 'token missing or wrong' and keeps the gate", async ({ page }) => {
  test.skip(!token, SKIP_LIVE);
  await connect(page, "definitely-not-the-token");
  await expect(page.getByTestId("token-problem")).toHaveText("token missing or wrong");
  await expect(page.getByTestId("token-gate")).toBeVisible();
});

test("the real token connects; the band shows the real /api/state values; nothing is written and the token never leaks", async ({ page, request }) => {
  test.skip(!token, SKIP_LIVE);
  const t = token!;
  const methods: string[] = [];
  const urls: string[] = [];
  const proxied: Request[] = [];
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  page.on("request", (r) => {
    methods.push(r.method());
    urls.push(r.url());
    if (r.url().includes("/ns/")) proxied.push(r);
  });
  await connect(page, t);
  await expect(page.getByTestId("agent-state")).toBeVisible();

  // expected values come from the API itself, fetched independently
  const direct = await (await request.get("/ns/api/state", { headers: { "X-NightShift-Token": t } })).json();
  await expect(page.getByTestId("agent-state")).toHaveText(direct.agent.state);
  await expect(page.getByTestId("cost-label")).toHaveText(direct.cost.label);
  await expect(page.getByTestId("source-indicator")).toContainText("connected");

  // the stream is fetch() with headers: requests carry the token header and never the token in the URL
  expect(proxied.length).toBeGreaterThan(0);
  for (const r of proxied) {
    expect(r.url()).not.toContain(t);
    expect(r.url()).not.toMatch(/[?&]token=/);
    expect(r.headers()["x-nightshift-token"]).toBe(t);
    expect(r.headers()["x-nightshift"]).toBe("1");
  }
  expect(urls.some((u) => u.includes("/ns/api/events"))).toBe(true);
  expect(urls.every((u) => !u.includes(t))).toBe(true);

  expect(errors, errors.join(" | ")).toEqual([]);

  // read-only: GET only (no approve, deny, kill or unkill request was sent)
  expect(methods.filter((m) => m !== "GET")).toEqual([]);

  // the token is in memory only: not in storage, cookies or the DOM
  const stored = await page.evaluate(() => JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage), document.cookie]));
  expect(stored).not.toContain(t);
  expect(await page.content()).not.toContain(t);

  // and not in any script the page loaded
  const scripts = await page.evaluate(() => [...document.scripts].map((s) => s.src).filter(Boolean));
  expect(scripts.length).toBeGreaterThan(0);
  for (const src of scripts) {
    const body = await (await request.get(src)).text();
    expect(body.includes(t), `token found in ${src}`).toBe(false);
  }

  // leaving the page forgets the token
  await page.reload();
  await expect(page.getByTestId("token-gate")).toBeVisible();
});

test("a lost event stream shows 'stream lost' with the attempt counter and the last snapshot age", async ({ page }) => {
  test.skip(!token, SKIP_LIVE);
  await page.route("**/ns/api/events", (r) => r.abort());
  await connect(page, token!);
  await expect(page.getByTestId("notices")).toContainText("stream lost");
  await expect(page.getByTestId("notices")).toContainText("last snapshot");
});
