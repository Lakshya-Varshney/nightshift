import { test, expect, type Page } from "@playwright/test";
import { readSnapshot } from "./helpers";

// Small fixes: one money format, token-coloured replay slider with keyboard control, neutral over-limit budget with the API note,
// and the replay pacing label. Expectations come from the captured snapshot files, never typed as literals.
type Snap = { cost: { label: string; usd: number }; budgets: { seconds: { used: number; max: number } }; incident: { open: boolean } | null };
const incident = readSnapshot("state-incident.json") as Snap;
const empty = readSnapshot("state-empty.json") as Snap;
const figure = (label: string) => /^\$\d+(?:\.\d+)?/.exec(label)![0];

async function open(page: Page, snap = "incident", route = "/console") {
  await page.goto(`${route}?snapshot=${snap}`);
  await expect(page.getByTestId("summary-line")).toBeVisible();
}

test("money is one figure in the status band and the tile: the API's own label and precision", async ({ page }) => {
  for (const [snap, s] of [["incident", incident], ["empty", empty]] as const) {
    await open(page, snap);
    const f = figure(s.cost.label);
    await expect(page.getByTestId("num-cost")).toContainText(f);
    await expect(page.getByTestId("cost-label")).toHaveText(s.cost.label);
    expect(await page.getByTestId("cost-label").innerText()).toContain(f);
    // the tile figure is exactly the label's leading figure, not a re-rounded number
    const tile = await page.getByTestId("num-cost").innerText();
    expect(tile).toContain(f);
  }
  // the two captures have different API precisions ("$0, ..." vs "$0.0000 so far"); each is shown as the API gave it
  expect(figure(incident.cost.label)).not.toBe(figure(empty.cost.label));
});

test("replay slider uses the token colour, shows the focus ring, and works from the keyboard", async ({ page }) => {
  await open(page);
  await page.getByTestId("replay-start").click();
  const scrub = page.getByTestId("replay-scrub");
  await expect(scrub).toBeVisible();
  await page.getByTestId("replay-playpause").click(); // pause so the position is stable
  expect(await scrub.evaluate((e) => getComputedStyle(e).accentColor)).toBe("rgb(142, 166, 255)"); // --agent

  // reach it with Tab (keyboard focus), not with a click
  await page.getByTestId("replay-playpause").focus();
  for (let i = 0; i < 6; i++) {
    if (await scrub.evaluate((e) => e === document.activeElement)) break;
    await page.keyboard.press("Tab");
  }
  await expect(scrub).toBeFocused();
  const ring = await scrub.evaluate((e) => ({ style: getComputedStyle(e).outlineStyle, width: getComputedStyle(e).outlineWidth, color: getComputedStyle(e).outlineColor }));
  expect(ring).toEqual({ style: "solid", width: "2px", color: "rgb(142, 166, 255)" }); // --focus

  const total = Number(await scrub.getAttribute("max"));
  await page.keyboard.press("Home");
  await expect(scrub).toHaveValue("0");
  await page.keyboard.press("ArrowRight");
  await expect(scrub).toHaveValue("1");
  await page.keyboard.press("ArrowRight");
  await expect(scrub).toHaveValue("2");
  await page.keyboard.press("ArrowLeft");
  await expect(scrub).toHaveValue("1");
  await page.keyboard.press("End");
  await expect(scrub).toHaveValue(String(total));
  // seeking pauses: the label offers Play again
  await expect(page.getByTestId("replay-playpause")).toContainText(/Play|Replay again/);
});

test("replay says how it is paced, next to the play control", async ({ page }) => {
  await open(page);
  await expect(page.getByTestId("replay-pacing")).toHaveCount(0);
  await page.getByTestId("replay-start").click();
  const row = page.getByTestId("replay-controls");
  await expect(row.getByTestId("replay-pacing")).toHaveText("recorded run, 1 event per tick (not real time)");
  const [a, b] = await Promise.all([row.getByTestId("replay-playpause").boundingBox(), row.getByTestId("replay-pacing").boundingBox()]);
  expect(Math.abs(a!.y - b!.y)).toBeLessThan(40); // beside the play control, not elsewhere on the page
});

async function withSeconds(page: Page, used: number, open: boolean) {
  const s = JSON.parse(JSON.stringify(readSnapshot("state-incident.json")));
  s.budgets.seconds.used = used;
  s.incident.open = open;
  await page.route("**/snapshots/state-incident.json", (r) => r.fulfill({ contentType: "application/json", body: JSON.stringify(s) }));
}

test("seconds above max on a CLOSED incident reads 'over limit (n / max)', neutral, with the API note", async ({ page }) => {
  const used = incident.budgets.seconds.max * 40 + 7; // a value far above max, like the one the live API reported
  await withSeconds(page, used, false);
  await open(page);
  const budgets = page.locator("#budgets");
  await expect(budgets).toContainText(`over limit (${used} / ${incident.budgets.seconds.max})`);
  await expect(budgets.getByTestId("meter-api-note")).toHaveText("value reported by the API");
  const bar = budgets.locator("[role=meter][aria-label=seconds] > div");
  expect(await bar.evaluate((e) => getComputedStyle(e).backgroundColor)).not.toBe("rgb(228, 98, 74)"); // not --deny
  await expect(budgets).not.toContainText("at limit");
});

test("the same value while an incident is OPEN keeps the alarm style (a person may need to act)", async ({ page }) => {
  const used = incident.budgets.seconds.max * 40 + 7;
  await withSeconds(page, used, true);
  await open(page);
  const budgets = page.locator("#budgets");
  await expect(budgets).toContainText("over limit");
  await expect(budgets.getByTestId("meter-api-note")).toHaveCount(0);
  const bar = budgets.locator("[role=meter][aria-label=seconds] > div");
  expect(await bar.evaluate((e) => getComputedStyle(e).backgroundColor)).toBe("rgb(228, 98, 74)");
});

test("the Safety screen shows the same neutral over-limit reading", async ({ page }) => {
  const used = incident.budgets.seconds.max * 40 + 7;
  await withSeconds(page, used, false);
  await page.goto("/safety?snapshot=incident");
  await expect(page.locator("#budgets")).toContainText(`over limit (${used} / ${incident.budgets.seconds.max})`);
  await expect(page.getByTestId("meter-api-note")).toHaveText("value reported by the API");
});
