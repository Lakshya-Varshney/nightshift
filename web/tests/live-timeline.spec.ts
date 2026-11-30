import { test, expect } from "@playwright/test";
import { SKIP_LIVE, testToken } from "./helpers";

// Live mode: the timeline's approval node must follow the REAL approval status from the running API.
// The running stack holds an approval that expired unused (observed 2026-11-30); the expectation is read from the API itself.
const token = testToken();

test("the approval node shows the real status; an expired approval has no countdown ring", async ({ page, request }) => {
  test.skip(!token, SKIP_LIVE);
  const direct = await (await request.get("/ns/api/state", { headers: { "X-NightShift-Token": token! } })).json();
  const inc = direct.incident?.id as string | undefined;
  const mine = [...direct.approvals.pending, ...direct.approvals.recent].filter((a: { incident_id: string }) => a.incident_id === inc);
  test.skip(mine.length === 0, "the running stack has no approval for its newest incident right now");

  await page.goto("/console");
  await page.getByTestId("token-input").fill(token!);
  await page.getByTestId("token-submit").click();
  await expect(page.getByTestId("summary-line")).toBeVisible();
  const node = page.locator('[data-testid="timeline-node"][data-phase="approval"]');
  await expect(node).toHaveCount(mine.length);
  const a = mine[0] as { status: string };
  await expect(node.first()).toContainText(a.status.toUpperCase());
  if (a.status !== "pending") await expect(page.getByTestId("countdown-ring")).toHaveCount(0);
  else await expect(page.getByTestId("countdown-ring")).toHaveCount(1);
  // a budget at its limit on a CLOSED incident is a number to read, not an alarm (the live API reports seconds far above its max)
  if (!direct.incident.open && direct.budgets.seconds.used >= direct.budgets.seconds.max) {
    const bar = page.locator("#budgets [role=meter][aria-label=seconds]").locator("div");
    await expect(page.locator("#budgets")).toContainText("over limit");
    await expect(page.locator("#budgets")).toContainText("value reported by the API");
    expect(await bar.evaluate((e) => getComputedStyle(e).backgroundColor)).not.toBe("rgb(228, 98, 74)");
  }
  const expired = mine.filter((m: { status: string }) => m.status === "expired").length;
  await expect(page.getByTestId("gate-counts")).toContainText(`${expired} approval`);
});
