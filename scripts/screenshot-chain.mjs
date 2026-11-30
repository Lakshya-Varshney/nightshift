// Frontend script: screenshot the Trace Chain in its states (verified, mid-sweep, tamper edit-only, tamper recompute, tamper re-seal).
//   node scripts/screenshot-chain.mjs --snapshot http://localhost:3300 [--size 1440x900]
// Output: docs/frontend/screenshots/chain-<state>-<width>.png
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const { chromium } = createRequire(join(root, "web", "package.json"))("@playwright/test");
const args = process.argv.slice(2);
const opt = (n, d) => (args.includes(`--${n}`) ? args[args.indexOf(`--${n}`) + 1] : d);
const base = opt("snapshot", "http://localhost:3300");
const [w, h] = opt("size", "1440x900").split("x").map(Number);
const out = join(root, "docs", "frontend", "screenshots");
mkdirSync(out, { recursive: true });

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: w, height: h } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));

const shot = async (name) => {
  await page.screenshot({ path: join(out, `chain-${name}-${w}.png`) });
  console.log(`saved chain-${name}-${w}.png`);
};
const settle = async () => {
  await page.getByRole("button", { name: "Verify chain" }).waitFor({ state: "visible" });
  await page.waitForFunction(() => !document.querySelector("[data-testid=verify]")?.hasAttribute("disabled"));
};

await page.goto(`${base}/trace?snapshot=incident`);
await page.getByTestId("runs-table").waitFor();
await page.waitForTimeout(800);
await shot("summary"); // top of the page: the all-runs verification table

await page.locator("#chain-panel").scrollIntoViewIfNeeded();
await page.evaluate(() => document.getElementById("chain-panel")?.scrollIntoView({ block: "start" }));
await page.waitForTimeout(300);
await shot("verified");

// open one node to show the stored and recomputed hash
await page.getByTestId("chain-node").nth(2).locator("button[aria-expanded]").click();
await page.waitForTimeout(200);
await shot("node-open");
await page.getByTestId("chain-node").nth(2).locator("button[aria-expanded]").click();

// mid-sweep (best effort: the sweep takes 600 ms)
await page.getByTestId("verify").click();
await page.waitForTimeout(220);
await shot("sweep-mid");
await settle();

for (const [mode, k] of [["edit", 3], ["rehash", 3], ["reseal", 3]]) {
  await page.getByTestId("tamper-index").selectOption(String(k));
  await page.getByTestId(`tamper-mode-${mode}`).check();
  await page.getByTestId("tamper-go").click();
  await settle();
  await page.evaluate(() => document.getElementById("chain-panel")?.scrollIntoView({ block: "start" }));
  await page.waitForTimeout(250);
  await shot(`tamper-${mode}`);
  await page.getByTestId("tamper-reset").click();
  await settle();
}
console.log(errors.length ? `console errors: ${errors.join(" | ")}` : "no console errors");
await browser.close();
