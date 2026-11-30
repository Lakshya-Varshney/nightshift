import { test, expect } from "@playwright/test";
import { SKIP_LIVE, testToken } from "./helpers";

const token = testToken();

test("Operator mode is absent until a token is entered, then present but OFF by default", async ({ page }) => {
  test.skip(!token, SKIP_LIVE);
  await page.goto("/");
  await expect(page.getByTestId("operator-toggle")).toHaveCount(0);
  await page.getByTestId("token-input").fill(token!);
  await page.getByTestId("token-submit").click();
  await expect(page.getByTestId("agent-state")).toBeVisible();
  await expect(page.getByTestId("operator-toggle")).toBeVisible();
  await expect(page.getByTestId("operator-toggle")).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("operator-banner")).toHaveCount(0);
});

test("turning Operator mode on shows the persistent solid amber banner and needs typed by and reason", async ({ page }) => {
  test.skip(!token, SKIP_LIVE);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await page.getByTestId("token-input").fill(token!);
  await page.getByTestId("token-submit").click();
  await expect(page.getByTestId("agent-state")).toBeVisible();
  await page.getByTestId("operator-toggle").click();

  const banner = page.getByTestId("operator-banner");
  await expect(banner).toBeVisible();
  await expect(banner).toContainText("OPERATOR MODE");
  expect(await banner.evaluate((e) => getComputedStyle(e).backgroundColor)).toBe("rgb(227, 176, 75)"); // --operator-band, solid amber
  await expect(page.getByTestId("operator-ready")).toContainText("type by and reason");

  await page.getByLabel("Operator name (by)").fill("tester");
  await expect(page.getByTestId("operator-ready")).toContainText("type by and reason");
  await page.getByLabel("Operator reason").fill("checking the gate");
  await expect(page.getByTestId("operator-ready")).toContainText("by and reason entered");

  // the banner survives route changes
  await page.getByRole("navigation", { name: "Screens" }).getByRole("link", { name: /Trace chain/ }).click();
  await expect(banner).toBeVisible();

  // the write controls are present now (and enabled, since by and reason are typed) but this live test NEVER clicks one: live tests are
  // read-only against the running stack. Clicking is covered by the fixture project (fixture-operator.spec.ts).
  await expect(page.getByTestId("op-kill")).toBeVisible();
  await expect(page.getByTestId("op-unkill")).toBeVisible();
  await page.getByLabel("Operator reason").fill("");
  await expect(page.getByTestId("op-kill")).toBeDisabled(); // clearing the reason disables every write control again
});

test("Operator mode is not persisted: a reload forgets the token and the mode", async ({ page }) => {
  test.skip(!token, SKIP_LIVE);
  await page.goto("/");
  await page.getByTestId("token-input").fill(token!);
  await page.getByTestId("token-submit").click();
  await page.getByTestId("operator-toggle").click();
  await expect(page.getByTestId("operator-banner")).toBeVisible();
  await page.reload();
  await expect(page.getByTestId("operator-banner")).toHaveCount(0);
  await expect(page.getByTestId("operator-toggle")).toHaveCount(0);
  const stored = await page.evaluate(() => JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage)]));
  expect(stored).not.toMatch(/operator/i);
});
