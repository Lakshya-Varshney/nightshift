// WCAG 2.x contrast calculator for design/tokens.css. Node built-ins only.
// Run: node design/contrast.mjs        (prints the table; exit 1 if any REQUIRED pair fails)
// The palette below must equal design/tokens.css; the script reads tokens.css and uses it, so there is one source.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(here, "tokens.css"), "utf8");
const tok = {};
for (const m of css.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) tok[m[1]] = m[2];

const lin = (c) => {
  c /= 255;
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
};
const lum = (hex) => {
  const n = parseInt(hex.slice(1), 16);
  return 0.2126 * lin((n >> 16) & 255) + 0.7152 * lin((n >> 8) & 255) + 0.0722 * lin(n & 255);
};
const ratio = (a, b) => {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};

// [foreground, background, minimum, role]. 4.5 = body text (AA). 3.0 = non-text UI (AA 1.4.11) or large text.
const pairs = [];
const panels = ["bg-0", "bg-1", "bg-2"];
for (const fg of ["text-0", "text-1", "text-2"]) for (const bg of panels) pairs.push([fg, bg, 4.5, "text"]);
for (const fg of ["ok", "hold", "deny", "agent"]) for (const bg of panels) pairs.push([fg, bg, 4.5, "state text"]);
for (const s of ["ok", "hold", "deny", "agent"]) pairs.push([s, `${s}-bg`, 4.5, "chip text on tint"]);
for (const s of ["ok", "hold", "deny", "agent"]) pairs.push([`${s}-bg`, "bg-1", 1.0, "info only: tint vs panel"]);
for (const fg of ["text-0", "text-1", "text-2"]) pairs.push([fg, "bg-selected", 4.5, "text on selected row"]);
for (const bg of panels) pairs.push(["line-strong", bg, 3.0, "control border (non-text)"]);
for (const bg of panels) pairs.push(["focus", bg, 3.0, "focus ring (non-text)"]);
pairs.push(["bg-0", "operator-band", 4.5, "operator banner text (solid amber)"]);
pairs.push(["bg-0", "ok", 4.5, "text on solid ok button"]);
pairs.push(["bg-0", "hold", 4.5, "text on solid hold button"]);
pairs.push(["bg-0", "deny", 4.5, "text on solid deny button"]);

let failed = 0;
const pad = (s, n) => String(s).padEnd(n);
console.log(pad("foreground", 22) + pad("background", 15) + pad("ratio", 9) + pad("min", 6) + pad("result", 8) + "role");
for (const [fg, bg, min, role] of pairs) {
  if (!tok[fg] || !tok[bg]) {
    console.log(`MISSING TOKEN: ${fg} or ${bg}`);
    failed++;
    continue;
  }
  const r = ratio(tok[fg], tok[bg]);
  const info = min <= 1.0;
  const ok = r >= min;
  if (!ok) failed++;
  console.log(
    pad(`${fg} ${tok[fg]}`, 22) + pad(`${bg}`, 15) + pad(r.toFixed(2) + ":1", 9) + pad(info ? "-" : min, 6) + pad(info ? "info" : ok ? "PASS" : "FAIL", 8) + role,
  );
}
console.log(failed ? `\n${failed} required pair(s) FAILED` : "\nAll required pairs pass.");
process.exit(failed ? 1 : 0);
