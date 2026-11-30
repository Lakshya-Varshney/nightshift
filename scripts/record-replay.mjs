// Frontend script: record a Playwright video of the replay playing end to end (snapshot mode, saved example run).
//   node scripts/record-replay.mjs --snapshot http://localhost:3300 [--page console|trace]
// Output: docs/frontend/videos/replay-<page>-1440.webm
import { createRequire } from "node:module";
import { mkdirSync, renameSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const { chromium } = createRequire(join(root, "web", "package.json"))("@playwright/test");
const args = process.argv.slice(2);
const opt = (n, d) => (args.includes(`--${n}`) ? args[args.indexOf(`--${n}`) + 1] : d);
const base = opt("snapshot", "http://localhost:3300");
const which = opt("page", "console");
const dir = join(root, "docs", "frontend", "videos");
mkdirSync(dir, { recursive: true });

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, recordVideo: { dir, size: { width: 1440, height: 900 } } });
const page = await ctx.newPage();
const idx = await (await fetch(`${base}/replay`)).json();
let pick = idx.runs[0];
for (const r of idx.runs) {
  const evs = await (await fetch(`${base}/replay/${r.file}`)).json();
  if (evs.some((e) => e.tool === "propose_approval")) { pick = r; break; }
}
await page.goto(`${base}${which === "trace" ? "/trace" : "/"}?snapshot=incident`);
await page.getByTestId("replay-controls").waitFor();
await page.waitForTimeout(1500);
await page.locator("#replay-run").selectOption(pick.file);
await page.getByTestId("replay-start").click();
const scrub = page.getByTestId("replay-scrub");
await scrub.waitFor();
for (let i = 0; i < 80; i++) {
  if (Number(await scrub.inputValue()) >= pick.events) break;
  await page.waitForTimeout(500);
}
await page.waitForTimeout(2500);
const video = page.video();
await ctx.close();
renameSync(await video.path(), join(dir, `replay-${which}-1440.webm`));
console.log(`saved docs/frontend/videos/replay-${which}-1440.webm (run ${pick.run_id}, ${pick.events} events)`);
await browser.close();
