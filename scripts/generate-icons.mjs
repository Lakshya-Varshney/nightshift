// Frontend script: generate the NightShift icon set from ONE geometry definition and colours read from design/tokens.css.
//   node scripts/generate-icons.mjs
// Writes (all under web/src/app/, the Next.js App Router icon file conventions):
//   icon.svg        primary icon (rounded tile)
//   icon1.png       32x32 PNG (numbered suffix = a second icon link)
//   apple-icon.png  180x180 PNG, opaque square tile (iOS applies its own mask)
//   favicon.ico     16, 32 and 48 px PNG images embedded in an ICO container
// No dependencies beyond what is already installed: Playwright (chromium) renders the PNGs, Node builds the ICO container.
// The mark, "chain of custody": two linked nodes, one filled (the agent colour) and one open ring, joined by a short link.
// Few bold shapes, no text, no gradients. Prints the contrast of the mark against the tile (must be >= 3:1) and exits 1 if not.
import { createRequire } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const appDir = join(root, "web", "src", "app");
const { chromium } = createRequire(join(root, "web", "package.json"))("@playwright/test");

// ---- colours: tokens only -------------------------------------------------------------------------------------------------
const css = readFileSync(join(root, "design", "tokens.css"), "utf8");
const tok = {};
for (const m of css.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) tok[m[1]] = m[2];
const TILE = tok["bg-1"]; // graphite tile
const BONE = tok["text-0"]; // light strokes
const ACCENT = tok["agent"]; // the one accent: the filled node
const EDGE = tok["line-strong"]; // 1px inner edge on the rounded tile, so it stays visible on a dark tab
for (const [n, v] of Object.entries({ "bg-1": TILE, "text-0": BONE, agent: ACCENT, "line-strong": EDGE })) if (!v) throw new Error(`token --${n} not found in design/tokens.css`);

// ---- geometry (viewBox 0 0 32 32) -------------------------------------------------------------------------------------------
const G = {
  filled: { cx: 8, cy: 16, r: 4.5 },
  ring: { cx: 23, cy: 16, r: 4.2, stroke: 2.5 }, // outer radius 5.45, hole radius 2.95
  link: { x1: 11, x2: 19, y: 16, stroke: 3.4 }, // drawn first; it ends under the ring's stroke
  tileRx: 7,
};

function svg(size, { rounded }) {
  const rx = rounded ? G.tileRx : 0;
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 32 32">` +
    `<rect width="32" height="32" rx="${rx}" fill="${TILE}"/>` +
    (rounded ? `<rect x="0.5" y="0.5" width="31" height="31" rx="${rx - 0.5}" fill="none" stroke="${EDGE}" stroke-width="1"/>` : "") +
    `<line x1="${G.link.x1}" y1="${G.link.y}" x2="${G.link.x2}" y2="${G.link.y}" stroke="${BONE}" stroke-width="${G.link.stroke}"/>` +
    `<circle cx="${G.filled.cx}" cy="${G.filled.cy}" r="${G.filled.r}" fill="${ACCENT}"/>` +
    `<circle cx="${G.ring.cx}" cy="${G.ring.cy}" r="${G.ring.r}" fill="none" stroke="${BONE}" stroke-width="${G.ring.stroke}"/>` +
    `</svg>`
  );
}

// ---- contrast (WCAG 2.x), same method as design/contrast.mjs ----------------------------------------------------------------
const lin = (c) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const lum = (h) => {
  const n = parseInt(h.slice(1), 16);
  return 0.2126 * lin((n >> 16) & 255) + 0.7152 * lin((n >> 8) & 255) + 0.0722 * lin(n & 255);
};
const ratio = (a, b) => {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};
const rows = [
  ["bone strokes (link, ring) on the tile", BONE, TILE, 3],
  ["agent-colour filled node on the tile", ACCENT, TILE, 3],
  ["tile edge (line-strong) on the tile", EDGE, TILE, 3],
  ["tile on a light tab (#F1F3F4, assumed)", TILE, "#F1F3F4", 1],
  ["tile on a dark tab (#202124, assumed)", TILE, "#202124", 1],
];
let failed = false;
console.log("contrast of the mark (WCAG 2.x; min 3:1 for the mark itself, informational for tab backgrounds)");
for (const [name, a, b, min] of rows) {
  const r = ratio(a, b);
  const ok = r >= min;
  if (min >= 3 && !ok) failed = true;
  console.log(`  ${name.padEnd(42)} ${a} on ${b}  ${r.toFixed(2)}:1  ${min >= 3 ? (ok ? "PASS" : "FAIL") : "info"}`);
}
if (failed) {
  console.log("mark contrast below 3:1: not writing icons");
  process.exit(1);
}

// ---- write the SVG, render the PNGs -----------------------------------------------------------------------------------------
writeFileSync(join(appDir, "icon.svg"), svg(32, { rounded: true }).replace(' width="32" height="32"', "") + "\n");

const browser = await chromium.launch();
async function png(size, rounded) {
  const page = await browser.newPage({ viewport: { width: size, height: size }, deviceScaleFactor: 1 });
  await page.setContent(`<html><body style="margin:0;background:transparent">${svg(size, { rounded })}</body></html>`);
  const buf = await page.screenshot({ type: "png", omitBackground: true, clip: { x: 0, y: 0, width: size, height: size } });
  await page.close();
  return buf;
}
const p16 = await png(16, true);
const p32 = await png(32, true);
const p48 = await png(48, true);
const apple = await png(180, false);
await browser.close();

writeFileSync(join(appDir, "icon1.png"), p32);
writeFileSync(join(appDir, "apple-icon.png"), apple);

// ICO container with PNG-compressed images (supported by every current browser): 6-byte header, 16-byte entries, then the PNG data
const images = [
  [16, p16],
  [32, p32],
  [48, p48],
];
const head = Buffer.alloc(6);
head.writeUInt16LE(0, 0); // reserved
head.writeUInt16LE(1, 2); // type: icon
head.writeUInt16LE(images.length, 4);
const entries = Buffer.alloc(16 * images.length);
let offset = 6 + entries.length;
images.forEach(([size, data], i) => {
  const o = i * 16;
  entries.writeUInt8(size, o); // width
  entries.writeUInt8(size, o + 1); // height
  entries.writeUInt8(0, o + 2); // palette
  entries.writeUInt8(0, o + 3); // reserved
  entries.writeUInt16LE(1, o + 4); // colour planes
  entries.writeUInt16LE(32, o + 6); // bits per pixel
  entries.writeUInt32LE(data.length, o + 8);
  entries.writeUInt32LE(offset, o + 12);
  offset += data.length;
});
writeFileSync(join(appDir, "favicon.ico"), Buffer.concat([head, entries, ...images.map(([, d]) => d)]));

console.log("wrote web/src/app/icon.svg, icon1.png (32x32), apple-icon.png (180x180), favicon.ico (16, 32, 48)");
