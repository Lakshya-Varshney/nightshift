// Frontend script: screenshot the PENDING-approval state through the live code path, against the FIXTURE stack
// (scripts/start-fixture-demo.ps1). These images are NOT from a live stream: the data is a captured response replayed by a fixture
// control plane. Each image carries a visible banner saying so (added to the page only for the screenshot) and "FIXTURE" in its name.
//   node scripts/screenshot-pending-fixture.mjs [--base http://localhost:3302] [--size 1440x900]
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const { chromium } = createRequire(join(root, "web", "package.json"))("@playwright/test");
const args = process.argv.slice(2);
const opt = (n, d) => (args.includes(`--${n}`) ? args[args.indexOf(`--${n}`) + 1] : d);
const base = opt("base", "http://localhost:3302");
const [w, h] = opt("size", "1440x900").split("x").map(Number);
const out = join(root, "docs", "frontend", "screenshots");
mkdirSync(out, { recursive: true });

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: w, height: h } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
await page.goto(`${base}/`);
await page.getByTestId("token-input").fill("fixture-token");
await page.getByTestId("token-submit").click();
await page.locator('[data-testid="timeline-node"][data-phase="approval"]').waitFor();
await page.getByTestId("countdown-ring").waitFor();
await page.waitForTimeout(1500);
await page.evaluate(() => {
  const b = document.createElement("div");
  b.setAttribute("data-testid", "fixture-banner");
  b.textContent = "FIXTURE: a captured response replayed through the live code path. NOT a live stream; not the running stack's state.";
  b.style.cssText = "position:fixed;left:0;right:0;bottom:0;z-index:99999;padding:6px 12px;background:#E3B04B;color:#0A0C0F;font:600 13px sans-serif;text-align:center";
  document.body.append(b);
});
const file = `FIXTURE-pending-live-code-path-${w}.png`;
await page.screenshot({ path: join(out, file) });
console.log(`saved ${file}`);
console.log(errors.length ? `console errors: ${errors.join(" | ")}` : "no console errors");
await browser.close();
