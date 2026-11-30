// Frontend script: screenshot docs/frontend/icon-preview.html (static page, not an app route).
//   node scripts/screenshot-icon-preview.mjs
// Output: docs/frontend/screenshots/icon-preview-4-sizes.png (1x, all four sizes on dark and light tab backgrounds)
//         docs/frontend/screenshots/icon-preview-16px-zoom.png (the 16 px tab icons magnified 8x with pixel rendering, to judge legibility)
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const { chromium } = createRequire(join(root, "web", "package.json"))("@playwright/test");
const out = join(root, "docs", "frontend", "screenshots");
mkdirSync(out, { recursive: true });
const url = pathToFileURL(join(root, "docs", "frontend", "icon-preview.html")).href;

const browser = await chromium.launch();
let page = await browser.newPage({ viewport: { width: 1100, height: 430 }, deviceScaleFactor: 1 });
await page.goto(url);
await page.waitForLoadState("load");
const broken = await page.evaluate(() => [...document.images].filter((i) => !i.complete || i.naturalWidth === 0).map((i) => i.getAttribute("src")));
if (broken.length) {
  console.error("images failed to load:", broken);
  process.exit(1);
}
await page.screenshot({ path: join(out, "icon-preview-4-sizes.png"), fullPage: true });
console.log("saved icon-preview-4-sizes.png");
await page.close();

// magnified view of the REAL 16 px rendering: capture the 16 px tab icons at device scale 1, then enlarge those pixels with
// nearest-neighbour scaling, so what is magnified is exactly what a browser tab shows (not a vector scaled up)
page = await browser.newPage({ viewport: { width: 1100, height: 430 }, deviceScaleFactor: 1 });
await page.goto(url);
await page.waitForLoadState("load");
const shots = {};
for (const id of ["tab-dark", "tab-light"]) shots[id] = (await page.locator("#" + id).screenshot()).toString("base64");
await page.close();
page = await browser.newPage({ viewport: { width: 330, height: 172 }, deviceScaleFactor: 1 });
await page.setContent(
  '<body style="margin:0;display:flex;font:12px sans-serif">' +
    '<div style="background:#202124;color:#e8eaed;padding:12px;text-align:center"><img src="data:image/png;base64,' + shots["tab-dark"] + '" style="width:128px;height:128px;image-rendering:pixelated;display:block"><div style="margin-top:4px">16 px on dark tab</div></div>' +
    '<div style="background:#f1f3f4;color:#202124;padding:12px;text-align:center"><img src="data:image/png;base64,' + shots["tab-light"] + '" style="width:128px;height:128px;image-rendering:pixelated;display:block"><div style="margin-top:4px">16 px on light tab</div></div>' +
    "</body>",
);
await page.waitForTimeout(200);
await page.screenshot({ path: join(out, "icon-preview-16px-zoom.png") });
console.log("saved icon-preview-16px-zoom.png");
await browser.close();
