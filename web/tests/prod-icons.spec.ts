import { test, expect } from "@playwright/test";
import { ROUTES } from "../src/lib/routes";

// Runs against a PRODUCTION build that is already serving (project "prod": npm run build, then next start, e.g. via
// scripts/start-frontend-demo.ps1 on :3300). Checks that every icon path in the page head returns 200 with real image bytes of
// the right size, that /favicon.ico works, and the metadata: title template, description and theme-color (from tokens).
const PNG_MAGIC = [0x89, 0x50, 0x4e, 0x47];
const png = (b: Buffer) => ({ ok: PNG_MAGIC.every((v, i) => b[i] === v), w: b.readUInt32BE(16), h: b.readUInt32BE(20) });

test("every icon link in <head> returns 200 with real image bytes", async ({ page, request }) => {
  await page.goto("/");
  const links = await page.locator('head link[rel~="icon"], head link[rel="apple-touch-icon"]').evaluateAll((els) =>
    els.map((e) => ({ rel: e.getAttribute("rel"), href: e.getAttribute("href"), type: e.getAttribute("type"), sizes: e.getAttribute("sizes") })),
  );
  expect(links.length, JSON.stringify(links)).toBeGreaterThanOrEqual(4);
  const kinds = links.map((l) => l.href!.split("?")[0]);
  for (const want of ["/favicon.ico", "/icon.svg", "/icon1.png", "/apple-icon.png"]) expect(kinds, `missing ${want}`).toContain(want);

  for (const l of links) {
    const res = await request.get(l.href!);
    expect(res.status(), l.href!).toBe(200);
    expect(res.headers()["content-type"], l.href!).toMatch(/^image\//);
    const body = await res.body();
    expect(body.length, l.href!).toBeGreaterThan(100);
    const path = l.href!.split("?")[0];
    if (path === "/icon1.png") expect(png(body)).toEqual({ ok: true, w: 32, h: 32 });
    if (path === "/apple-icon.png") expect(png(body)).toEqual({ ok: true, w: 180, h: 180 });
    if (path === "/icon.svg") expect(body.toString("utf8")).toContain("<svg");
  }
  test.info().annotations.push({ type: "icon links", description: links.map((l) => `${l.href} ${l.type ?? ""} ${l.sizes ?? ""}`).join("\n") });
});

test("/favicon.ico is a real ICO holding 16, 32 and 48 px images", async ({ request }) => {
  const res = await request.get("/favicon.ico");
  expect(res.status()).toBe(200);
  const b = await res.body();
  expect([b.readUInt16LE(0), b.readUInt16LE(2)]).toEqual([0, 1]); // ICO header
  const n = b.readUInt16LE(4);
  const sizes = Array.from({ length: n }, (_, i) => b[6 + i * 16]);
  expect(sizes).toEqual([16, 32, 48]);
  for (let i = 0; i < n; i++) {
    const len = b.readUInt32LE(6 + i * 16 + 8);
    const off = b.readUInt32LE(6 + i * 16 + 12);
    expect(PNG_MAGIC.every((v, j) => b[off + j] === v), `image ${i} is a PNG`).toBe(true);
    expect(off + len).toBeLessThanOrEqual(b.length);
  }
});

test("metadata: title template per route, description, theme-color from the tokens", async ({ page }) => {
  for (const r of ROUTES) {
    await page.goto(r.href);
    const expected = r.href === "/" ? "Dashboard · NightShift" : `${r.label} · NightShift`;
    await expect(page, r.href).toHaveTitle(expected);
  }
  await page.goto("/trace");
  await expect(page).toHaveTitle("Trace chain · NightShift");
  const theme = await page.locator('meta[name="theme-color"]').getAttribute("content");
  expect(theme?.toUpperCase()).toBe("#0A0C0F"); // design/tokens.css --bg-0
  const desc = await page.locator('meta[name="description"]').getAttribute("content");
  expect(desc!.length).toBeGreaterThan(20);
  expect(desc!.length).toBeLessThan(200);
});

test("the default Next.js icons are gone", async ({ request }) => {
  for (const p of ["/file.svg", "/globe.svg", "/next.svg", "/vercel.svg", "/window.svg"]) expect((await request.get(p)).status(), p).toBe(404);
});
