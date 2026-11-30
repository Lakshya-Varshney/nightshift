// Frontend script: the four Console states at one viewport size.
//   node scripts/screenshot-states.mjs --snapshot http://localhost:3300 [--live http://localhost:3301 --token-file f] [--size 1440x900]
// (a) idle (empty snapshot), (b) mid-replay, (c) approval pending (incident snapshot), (d) approval expired (real, live mode only).
// Output: docs/frontend/screenshots/v2-<state>-<width>.png. The token is read from the file and typed into the page by this script.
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
async function shot(page, name) {
  await page.screenshot({ path: join(out, `v2-${name}-${w}.png`) });
  console.log(`saved v2-${name}-${w}.png`);
}
async function fresh() {
  const page = await browser.newPage({ viewport: { width: w, height: h } });
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  return page;
}

let page = await fresh();
await page.goto(`${snap}/?snapshot=empty`);
await page.getByTestId("summary-line").waitFor();
await page.waitForTimeout(800);
await shot(page, "idle");

await page.goto(`${snap}/?snapshot=incident`);
await page.getByTestId("summary-line").waitFor();
await page.waitForTimeout(800);
await shot(page, "pending");

// mid-replay: a saved run that contains an approval request, scrubbed to about 60% so the newest node is highlighted
const idx = await (await fetch(`${snap}/replay`)).json();
const withApproval = [];
for (const r of idx.runs) {
  const evs = await (await fetch(`${snap}/replay/${r.file}`)).json();
  if (evs.some((e) => e.tool === "propose_approval")) withApproval.push(r);
}
const pick = withApproval[0] ?? idx.runs[0];
await page.locator("#replay-run").selectOption(pick.file);
await page.getByTestId("replay-start").click();
await page.getByTestId("replay-scrub").waitFor();
await page.getByTestId("replay-scrub").fill(String(Math.floor(pick.events * 0.62)));
await page.waitForTimeout(400);
await shot(page, "mid-replay");
await page.close();

if (live) {
  const token = readFileSync(opt("token-file"), "utf8").trim();
  page = await fresh();
  await page.goto(`${live}/`);
  await page.getByTestId("token-input").fill(token);
  await page.getByTestId("token-submit").click();
  await page.getByTestId("summary-line").waitFor({ timeout: 30000 });
  await page.waitForTimeout(1500);
  await shot(page, "expired-live");
  await page.close();
}
console.log(errors.length ? `console errors: ${errors.join(" | ")}` : "no console errors");
await browser.close();
