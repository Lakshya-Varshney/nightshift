// Frontend script: record a Playwright video of the verification sweep and the tamper flows (all three modes), snapshot mode.
//   node scripts/record-chain.mjs --snapshot http://localhost:3300
// Output: docs/frontend/videos/trace-chain-verify-tamper-1440.webm
// What it shows, in order (about 40 s): the all-runs table already verified; the chain for one run; Verify chain (the sweep, links
// taking their result one after another); one event opened (stored vs recomputed hash); then tamper on a COPY: "edit only" (chain breaks
// at the edited event, later events dimmed "unverified after break"), reset; "edit and recompute that event's hash" (the NEXT link breaks),
// reset; "edit and re-seal every later hash" (verifies internally, head hash differs from the manifest), reset.
import { createRequire } from "node:module";
import { mkdirSync, renameSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const { chromium } = createRequire(join(root, "web", "package.json"))("@playwright/test");
const args = process.argv.slice(2);
const base = args.includes("--snapshot") ? args[args.indexOf("--snapshot") + 1] : "http://localhost:3300";
const dir = join(root, "docs", "frontend", "videos");
mkdirSync(dir, { recursive: true });

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, recordVideo: { dir, size: { width: 1440, height: 900 } } });
const page = await ctx.newPage();
const settle = async () => page.waitForFunction(() => !document.querySelector("[data-testid=verify]")?.hasAttribute("disabled"));
const toChain = async () => page.evaluate(() => document.getElementById("chain-panel")?.scrollIntoView({ block: "start", behavior: "instant" }));

await page.goto(`${base}/trace?snapshot=incident`);
await page.getByTestId("runs-table").waitFor();
await page.waitForTimeout(3500); // the all-runs table: 4 of 4 runs verified
await toChain();
await page.waitForTimeout(1500);
await page.getByTestId("verify").click(); // the sweep
await page.waitForTimeout(2200);
await page.getByTestId("chain-node").nth(2).locator("button[aria-expanded]").click(); // stored vs recomputed hash
await page.waitForTimeout(3000);
await page.getByTestId("chain-node").nth(2).locator("button[aria-expanded]").click();

for (const [mode, hold] of [["edit", 4500], ["rehash", 4500], ["reseal", 5500]]) {
  await page.getByTestId("tamper-index").selectOption("3");
  await page.getByTestId(`tamper-mode-${mode}`).check();
  await page.waitForTimeout(900);
  await page.getByTestId("tamper-go").click();
  await settle();
  await toChain();
  await page.waitForTimeout(hold);
  await page.getByTestId("tamper-reset").click();
  await settle();
  await page.waitForTimeout(1500);
}
const video = page.video();
await ctx.close();
renameSync(await video.path(), join(dir, "trace-chain-verify-tamper-1440.webm"));
console.log("saved docs/frontend/videos/trace-chain-verify-tamper-1440.webm");
await browser.close();
