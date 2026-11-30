// Frontend script: screenshot every route of a running frontend at 1440x900 (and optionally 768x1024).
//   node scripts/screenshot-routes.mjs --base http://localhost:3301 --prefix live [--token-file path] [--size 1440x900] [--operator]
// In live mode the token is read from --token-file / NS_TEST_TOKEN and typed into the page's in-memory field by this script;
// it is never printed. Output: docs/frontend/screenshots/<prefix>-<route>-<width>.png
import { createRequire } from "node:module";
import { readFileSync, mkdirSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(join(root, "web", "package.json"));
const { chromium } = require("@playwright/test");

const args = process.argv.slice(2);
const opt = (n, d) => (args.includes(`--${n}`) ? args[args.indexOf(`--${n}`) + 1] : d);
const base = opt("base", "http://localhost:3301");
const prefix = opt("prefix", "shot");
const [w, h] = opt("size", "1440x900").split("x").map(Number);
const tokenFile = opt("token-file");
const token = (tokenFile ? readFileSync(tokenFile, "utf8") : (process.env.NS_TEST_TOKEN ?? "")).trim();
const outDir = join(root, "docs", "frontend", "screenshots");
mkdirSync(outDir, { recursive: true });

const routes = [["console", "/"], ["trace", "/trace"], ["gate", "/gate"], ["safety", "/safety"], ["report", "/report"]];
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: w, height: h } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));

await page.goto(base + "/");
const live = await page.getByTestId("token-input").count();
if (live) {
  await page.screenshot({ path: join(outDir, `${prefix}-token-gate-${w}.png`) });
  if (!token) {
    console.log("live mode needs a token (--token-file or NS_TEST_TOKEN)");
    process.exit(2);
  }
  await page.getByTestId("token-input").fill(token);
  await page.getByTestId("token-submit").click();
}
await page.getByTestId("agent-state").waitFor({ timeout: 30000 });
if (args.includes("--operator")) await page.getByTestId("operator-toggle").click();

for (const [name, path] of routes) {
  // client-side navigation keeps the in-memory token (a full reload would forget it, by design)
  await page.evaluate((p) => window.next?.router?.push?.(p), path);
  if (new URL(page.url()).pathname !== path) await page.locator(`nav a[href="${path}"]`).first().click();
  await page.waitForURL((u) => u.pathname === path);
  await page.waitForTimeout(1500);
  await page.screenshot({ path: join(outDir, `${prefix}-${name}-${w}.png`) });
  console.log(`saved ${prefix}-${name}-${w}.png`);
}
console.log(errors.length ? `console errors: ${errors.join(" | ")}` : "no console errors");
await browser.close();
