// Frontend script: screenshot the Dashboard in snapshot (incident and empty) and live states.
//   node scripts/screenshot-dashboard.mjs --snapshot http://localhost:3300 [--live http://localhost:3301 --token-file f] [--size 1440x900]
// Output: docs/frontend/screenshots/dash-snapshot-1440.png, dash-empty-1440.png, dash-live-1440.png (and the same at 768).
// The token is read from the file and typed into the page by this script; it is never printed.
import { createRequire } from "node:module";
import { readFileSync, mkdirSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const { chromium } = createRequire(join(root, "web", "package.json"))("@playwright/test");
const args = process.argv.slice(2);
const opt = (n, d) => (args.includes(`--${n}`) ? args[args.indexOf(`--${n}`) + 1] : d);
const snap = opt("snapshot", "http://localhost:3300");
const live = opt("live");
const [w, h] = opt("size", "1440x900").split("x").map(Number);
const out = join(root, "docs", "frontend", "screenshots");
mkdirSync(out, { recursive: true });

const browser = await chromium.launch();
const errors = [];
async function page_() {
  const p = await browser.newPage({ viewport: { width: w, height: h } });
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  return p;
}

for (const [label, query] of [["snapshot", "incident"], ["empty", "empty"]]) {
  const p = await page_();
  await p.goto(`${snap}/?snapshot=${query}`);
  await p.getByTestId("dashboard").waitFor();
  await p.waitForTimeout(1200);
  await p.screenshot({ path: join(out, `dash-${label}-${w}.png`) });
  console.log(`saved dash-${label}-${w}.png`);
  if (label === "snapshot") {
    // the same screen with the tables open, to show the accessible alternative
    await p.getByTestId("chart-gate-tier-table-toggle").click();
    await p.getByTestId("chart-tools-table-toggle").click();
    await p.waitForTimeout(300);
    await p.screenshot({ path: join(out, `dash-tables-${w}.png`) });
    console.log(`saved dash-tables-${w}.png`);
  }
  await p.close();
}

if (live) {
  const token = readFileSync(opt("token-file"), "utf8").trim();
  const p = await page_();
  await p.goto(`${live}/`);
  await p.getByTestId("token-input").fill(token);
  await p.getByTestId("token-submit").click();
  await p.getByTestId("dashboard").waitFor({ timeout: 30000 });
  await p.waitForTimeout(2500);
  await p.screenshot({ path: join(out, `dash-live-${w}.png`) });
  console.log(`saved dash-live-${w}.png`);
  await p.close();
}
console.log(errors.length ? `console errors: ${errors.join(" | ")}` : "no console errors");
await browser.close();
