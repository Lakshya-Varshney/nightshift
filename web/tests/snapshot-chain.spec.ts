import { test, expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { readSnapshot } from "./helpers";

// Trace Chain. Expected values are computed INDEPENDENTLY of the app: with node:crypto, from the same bytes, and by a different method
// (the canonical body is the line with its "hash" member cut out; no canonicaliser involved). The authoritative check,
// `python -m nightshift verify-trace`, which must agree on every run in the evidence manifest (docs/frontend/verify-trace-result.md).
const evidenceDir = path.join(process.cwd(), "public", "evidence");
const originals = path.join(process.cwd(), "..", "traces", "examples");
const manifest = JSON.parse(readFileSync(path.join(evidenceDir, "manifest.json"), "utf8")) as { files: { file: string; events: number }[] };
const manifestRuns = manifest.files.length;
const manifestEvents = manifest.files.reduce((n, f) => n + f.events, 0);
const files = readdirSync(evidenceDir).filter((f) => /^run-.*\.jsonl$/.test(f)).sort();
const text = (f: string) => readFileSync(path.join(evidenceDir, f), "utf8");
const lineList = (f: string) => text(f).split("\n").filter((l) => l.trim());
const sha = (s: string | Buffer) => createHash("sha256").update(s).digest("hex");
const GENESIS = "0".repeat(64);

function independent(f: string): { ok: boolean; count: number; head: string; firstBad: number | null } {
  let prev = GENESIS;
  let bad: number | null = null;
  const lines = lineList(f);
  lines.forEach((line, i) => {
    const o = JSON.parse(line) as { hash: string; prev_hash: string; seq: number };
    const body = line.replace(/"hash":"[0-9a-f]{64}",/, ""); // canonical body: the line without its hash member
    const own = sha(o.prev_hash + body) === o.hash;
    const link = o.prev_hash === prev && o.seq === i;
    if (!(own && link) && bad === null) bad = i;
    prev = o.hash;
  });
  return { ok: bad === null, count: lines.length, head: prev, firstBad: bad };
}
const truth = files.map((f) => ({ f, stem: f.replace(/\.jsonl$/, ""), ...independent(f) }));
const totalEvents = truth.reduce((n, t) => n + t.count, 0);

async function openChain(page: Page) {
  await page.goto("/trace?snapshot=incident");
  await expect(page.getByTestId("trace-chain")).toBeVisible();
  await expect(page.getByTestId("runs-table")).toBeVisible();
}
const links = (page: Page, state: string) => page.locator(`[data-testid=chain-link][data-state=${state}]`);

test("the evidence copies are byte-identical to the originals, and the independent check agrees the chains are intact", async () => {
  expect(files.length).toBe(manifestRuns);
  expect(files.sort()).toEqual(manifest.files.map((f) => f.file).sort());
  for (const f of files) expect(sha(readFileSync(path.join(evidenceDir, f))), f).toBe(sha(readFileSync(path.join(originals, f))));
  expect(truth.every((t) => t.ok), JSON.stringify(truth.map((t) => [t.stem, t.ok]))).toBe(true);
  expect(totalEvents).toBe(manifestEvents);
});

test("the browser verifies ALL runs and ALL events in the manifest; each row equals the independent result", async ({ page }) => {
  await openChain(page);
  await expect(page.getByTestId("browser-check-label")).toContainText("Browser check.");
  await expect(page.getByTestId("browser-check-label")).toContainText("verify-trace");
  await expect(page.getByTestId("browser-check-label")).toContainText("authoritative");
  await expect(page.getByTestId("limits-note")).toContainText("cannot show who wrote it");
  const goodRuns = truth.filter((t) => t.ok).length;
  await expect(page.getByTestId("summary-result")).toContainText(`${goodRuns} of ${truth.length} runs verified`);
  await expect(page.getByTestId("summary-result")).toContainText(`${totalEvents} events checked`);
  for (const t of truth) {
    const row = page.locator(`[data-testid=run-row][data-file="${t.f}"]`);
    await expect(row).toHaveAttribute("data-result", t.ok ? "verified" : "broken");
    await expect(row).toContainText(String(t.count));
    await expect(row).toContainText(t.head.slice(0, 12));
    await expect(row).toContainText("match manifest");
    await expect(row).toContainText("head hash equal");
    await expect(row.getByText("VERIFIED", { exact: true })).toBeVisible();
  }
});

test("the chain shows one sealed link per event with its prev_hash; all links match; first link is the genesis hash", async ({ page }) => {
  await openChain(page);
  const t = truth[0];
  await expect(page.getByTestId("chain-node")).toHaveCount(t.count);
  await expect(page.getByTestId("chain-link")).toHaveCount(t.count);
  await expect(links(page, "match")).toHaveCount(t.count);
  const first = page.getByTestId("chain-link").first();
  await expect(first).toContainText("genesis 00000000");
  const prevs = lineList(t.f).map((l) => (JSON.parse(l) as { prev_hash: string }).prev_hash.slice(0, 8));
  for (const i of [1, 2, 5]) await expect(page.getByTestId("chain-link").nth(i)).toContainText(prevs[i]);
  await expect(page.getByTestId("chain-ok-note")).toContainText(`all ${t.count} events and links match`);
  await expect(page.getByTestId("chain-ok-note")).toContainText("Browser check");
});

test("event detail shows the stored and recomputed hash side by side, and args/result as escaped text", async ({ page }) => {
  await openChain(page);
  await page.getByTestId("chain-node").nth(3).locator("button").click();
  const d = page.getByTestId("chain-detail");
  await expect(d).toBeVisible();
  const line = JSON.parse(lineList(truth[0].f)[3]) as { hash: string; prev_hash: string };
  await expect(d.getByTestId("hash-detail")).toContainText(line.hash);
  await expect(d.getByTestId("hash-detail")).toContainText("equal");
  await expect(d.getByTestId("hash-detail")).toContainText(line.prev_hash);
  await expect(d).toContainText("exactly the canonical JSON");
});

test("verification sweep: links take their result one after another in about 600 ms", async ({ page }) => {
  await openChain(page);
  const n = truth[0].count;
  const trace = await page.evaluate(
    (total) =>
      new Promise<{ counts: number[]; ms: number }>((resolve) => {
        const counts: number[] = [];
        document.querySelector<HTMLButtonElement>("[data-testid=verify]")!.click();
        const t0 = performance.now();
        const tick = () => {
          const c = document.querySelectorAll("[data-testid=chain-link][data-state=match]").length;
          counts.push(c);
          if (c >= total || performance.now() - t0 > 3000) resolve({ counts, ms: performance.now() - t0 });
          else requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
      }),
    n,
  );
  expect(trace.counts[trace.counts.length - 1]).toBe(n);
  expect(trace.counts.some((c) => c > 0 && c < n), `intermediate frames: ${trace.counts.join(",")}`).toBe(true); // a sweep, not a jump
  expect(trace.counts.every((c, i) => i === 0 || c >= trace.counts[i - 1])).toBe(true); // monotonic: never goes back
  expect(trace.ms).toBeGreaterThan(300);
  expect(trace.ms).toBeLessThan(1500);
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });
  test("the sweep is instant: no intermediate state, results at once", async ({ page }) => {
    await openChain(page);
    const n = truth[0].count;
    const counts = await page.evaluate(
      () =>
        new Promise<number[]>((resolve) => {
          const out: number[] = [];
          document.querySelector<HTMLButtonElement>("[data-testid=verify]")!.click();
          let frames = 0;
          const tick = () => {
            out.push(document.querySelectorAll("[data-testid=chain-link][data-state=match]").length);
            if (++frames < 12) requestAnimationFrame(tick);
            else resolve(out);
          };
          requestAnimationFrame(tick);
        }),
    );
    expect(counts.every((c) => c === 0 || c === n), `frames: ${counts.join(",")}`).toBe(true); // never partway
    expect(counts[counts.length - 1]).toBe(n);
    await expect(page.getByRole("button", { name: "Verify chain" })).toBeEnabled();
  });
});

for (const [mode, label] of [["edit", "edit only"], ["rehash", "recompute"], ["reseal", "re-seal"]] as const) {
  test(`tamper demonstration, ${label}: behaves exactly as the chain rules say, on a copy only`, async ({ page }) => {
    await openChain(page);
    const t = truth[0];
    const k = 5;
    await page.getByTestId("tamper-index").selectOption(String(k));
    await page.getByTestId(`tamper-mode-${mode}`).check();
    await page.getByTestId("tamper-go").click();

    // always: the persistent label and an untouched file
    await expect(page.getByTestId("tamper-label")).toContainText("DEMONSTRATION ON A COPY");
    await expect(page.getByTestId("tamper-label")).toContainText(`event ${k}`);
    await expect(page.getByTestId("tamper-label")).toContainText("not changed");
    await expect(page.getByTestId("chain-status")).toBeVisible();
    // wait for the sweep to finish
    await expect(page.getByRole("button", { name: "Verify chain" })).toBeEnabled();

    const status = page.getByTestId("chain-status");
    if (mode === "edit") {
      await expect(page.getByTestId("chain-fault")).toContainText(`chain broken at seq ${k}`);
      await expect(page.getByTestId("chain-fault")).toContainText("hash does not match its contents");
      await expect(status).toContainText(`BROKEN at seq ${k}`);
      await expect(links(page, "match")).toHaveCount(k); // links 0..k-1 hold
      await expect(links(page, "mismatch")).toHaveCount(1);
      await expect(page.locator("[data-testid=chain-node][data-unverified='1']")).toHaveCount(t.count - k - 1);
      await expect(links(page, "unverified")).toHaveCount(t.count - k - 1);
      const broken = page.getByTestId("chain-node").nth(k);
      await expect(broken).toContainText("hash mismatch");
      await expect(page.getByTestId("chain-fault")).toContainText(`${t.count - k - 1} later events are unverified after break`);
    }
    if (mode === "rehash") {
      await expect(page.getByTestId("chain-fault")).toContainText(`chain broken at seq ${k + 1}`);
      await expect(page.getByTestId("chain-fault")).toContainText("prev_hash does not match");
      await expect(status).toContainText(`BROKEN at seq ${k + 1}`);
      await expect(links(page, "match")).toHaveCount(k + 1); // the edited event matches itself again
      await expect(links(page, "mismatch")).toHaveCount(1);
    }
    if (mode === "reseal") {
      await expect(page.getByTestId("chain-fault")).toHaveCount(0);
      await expect(links(page, "match")).toHaveCount(t.count); // every link holds: it verifies internally
      await expect(status).toContainText("CONSISTENT, HEAD HASH DIFFERS FROM MANIFEST");
      await expect(page.getByTestId("chain-anchor")).toContainText("not the chain that was committed");
    }
    // never a green VERIFIED for a tampered copy
    await expect(status.getByText("VERIFIED", { exact: true })).toHaveCount(0);

    // the copy did not touch the all-runs table, the served file, or the original
    await expect(page.locator(`[data-testid=run-row][data-file="${t.f}"]`)).toHaveAttribute("data-result", "verified");
    const served = Buffer.from(await (await page.request.get(`/evidence/${t.f}`)).body());
    expect(sha(served)).toBe(sha(readFileSync(path.join(originals, t.f))));

    // reset restores the verified chain and removes the label
    await page.getByTestId("tamper-reset").click();
    await expect(page.getByTestId("tamper-label")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Verify chain" })).toBeEnabled();
    await expect(status.getByText("VERIFIED", { exact: true })).toBeVisible();
    await expect(links(page, "match")).toHaveCount(t.count);
  });
}

test("a modified bundle is reported as broken, not verified; hostile text in it stays inert", async ({ page }) => {
  const f = files[0];
  const lines = lineList(f);
  const o = JSON.parse(lines[3]) as { saw: string };
  o.saw = '<img src=x onerror="window.__pwned=1"><script>window.__pwned=1</script>';
  lines[3] = lines[3].replace(/"saw":"(?:[^"\\]|\\.)*"/, `"saw":${JSON.stringify(o.saw)}`); // hash left as it was
  await page.route(`**/evidence/${f}`, (r) => r.fulfill({ contentType: "text/plain", body: lines.join("\n") + "\n" }));
  await openChain(page);
  const row = page.locator(`[data-testid=run-row][data-file="${f}"]`);
  await expect(row).toHaveAttribute("data-result", "broken");
  await expect(row).toContainText("BROKEN at seq 3");
  await expect(row).toContainText("DIFFER from manifest"); // the served bytes are not the manifest's
  await expect(page.getByTestId("summary-result")).toContainText(`${truth.length - 1} of ${truth.length} runs verified`);
  // open the broken event: the text is shown as text
  await page.getByTestId("chain-node").nth(3).locator("button").click();
  await expect(page.getByTestId("chain-detail")).toContainText("<img src=x");
  await expect(page.getByTestId("node-reason")).toContainText("hash does not match");
  expect(await page.locator("main img, main script, main b").count()).toBe(0);
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();
});

test("recorded runs replay on the chain page: labelled, and the chain follows the player", async ({ page }) => {
  await openChain(page);
  await page.getByTestId("replay-start").click();
  await expect(page.getByTestId("replay-label")).toContainText("REPLAY OF A RECORDED RUN");
  await page.getByTestId("replay-playpause").click(); // pause
  await page.getByTestId("replay-scrub").fill("7");
  await expect(page.getByTestId("chain-node")).toHaveCount(7);
  await expect(page.getByTestId("replay-label")).toBeVisible();
  await page.getByTestId("replay-scrub").fill(String(truth[0].count));
  await expect(page.getByTestId("chain-node")).toHaveCount(truth[0].count);
  await page.getByTestId("replay-exit").click();
  await expect(page.getByTestId("replay-label")).toHaveCount(0);
});

test("back-links: gate row <-> trace event <-> approval, by real ids and the exact gate-row join", async ({ page }) => {
  const s = readSnapshot("state-incident.json") as { approvals: { pending: { id: string; evidence: { id: string }[] }[] } };
  const a = s.approvals.pending[0];
  const evalId = a.evidence[0].id; // the evaluate event the approval cites

  await page.goto("/gate?snapshot=incident");
  const gateEvt = page.locator(`[data-testid=gate-row] [data-testid=source-link]`).filter({ hasText: evalId });
  await expect(gateEvt).toBeVisible();
  await gateEvt.click();
  await expect(page).toHaveURL(new RegExp(`/trace\\?event=`));
  const node = page.locator(`[id="trace-evt-${evalId}"]`);
  await expect(node.locator("button[aria-expanded=true]")).toBeVisible(); // the deep link opened it
  await expect(node.getByTestId("to-gate-row")).toHaveAttribute("href", `/gate#gate-${evalId}`);
  await expect(node.getByTestId("to-approval")).toHaveAttribute("href", `/gate#approval-${a.id}`);

  await node.getByTestId("to-gate-row").click();
  await expect(page).toHaveURL(/\/gate#gate-/);
  await expect(page.locator(`[id="gate-${evalId}"]`)).toBeVisible(); // the target exists
  await page.goto("/gate?snapshot=incident");
  await expect(page.locator(`[id="approval-${a.id}"]`)).toBeVisible();
});

test("the chain works with no snapshot and no stack: it is static evidence", async ({ page }) => {
  await page.route("**/snapshots/state-incident.json", (r) => r.fulfill({ status: 404, body: "gone" }));
  await page.goto("/trace?snapshot=incident");
  await expect(page.getByTestId("runs-table")).toBeVisible();
  await expect(page.getByTestId("summary-result")).toContainText(`${totalEvents} events checked`);
});

test("read-only: no write request is sent while verifying and tampering", async ({ page }) => {
  const methods: string[] = [];
  page.on("request", (r) => methods.push(r.method()));
  await openChain(page);
  await page.getByTestId("tamper-go").click();
  await page.getByTestId("tamper-reset").click();
  expect(methods.filter((m) => m !== "GET")).toEqual([]);
});

test("axe is clean on the Trace Chain, with an event open and a tampered copy shown", async ({ page }) => {
  await openChain(page);
  await page.getByTestId("chain-node").nth(2).locator("button").click();
  let r = await new AxeBuilder({ page }).analyze();
  expect(r.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => `${v.id}: ${v.nodes[0]?.target?.join(" ")}`)).toEqual([]);
  await page.getByTestId("tamper-go").click();
  await expect(page.getByRole("button", { name: "Verify chain" })).toBeEnabled();
  r = await new AxeBuilder({ page }).analyze();
  expect(r.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => `${v.id}: ${v.nodes[0]?.target?.join(" ")}`)).toEqual([]);
});

test("at 768px nothing scrolls sideways", async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 1024 });
  await openChain(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

// ---- visual rules after the design critique ------------------------------------------------------------------------------------

const rule = (page: Page) => page.locator("[data-testid=chain-link] > span[aria-hidden]:first-child");

test("verified links all render identically: one colour, one weight, evenly spaced (no uneven anti-aliasing)", async ({ page }) => {
  await openChain(page);
  const m = await rule(page).evaluateAll((els) => els.map((e) => ({ bg: getComputedStyle(e).backgroundColor, h: e.getBoundingClientRect().height, y: e.getBoundingClientRect().y })));
  expect(m.length).toBe(truth[0].count);
  expect(new Set(m.map((x) => x.bg)).size).toBe(1);
  expect(m[0].bg).toBe("rgb(108, 195, 166)"); // --ok
  expect(new Set(m.map((x) => x.h))).toEqual(new Set([1]));
  const steps = m.slice(1).map((x, i) => Math.round((x.y - m[i].y) * 100) / 100);
  expect(new Set(steps).size, `row spacing: ${[...new Set(steps)].join(", ")}`).toBe(1); // a fixed integer row height keeps every rule on the same pixel phase
  expect(Number.isInteger(steps[0])).toBe(true);
});

async function tamper(page: Page, mode: "edit" | "rehash" | "reseal", k: number) {
  await openChain(page);
  await page.getByTestId("tamper-index").selectOption(String(k));
  await page.getByTestId(`tamper-mode-${mode}`).check();
  await page.getByTestId("tamper-go").click();
  await expect(page.getByRole("button", { name: "Verify chain" })).toBeEnabled();
}

test("re-seal: the rail is NOT painted as verified; the head is marked and both head hashes are shown", async ({ page }) => {
  await tamper(page, "reseal", 4);
  const bgs = await rule(page).evaluateAll((els) => els.map((e) => getComputedStyle(e).backgroundColor));
  expect(bgs.every((c) => c !== "rgb(108, 195, 166)"), "no verdigris rule on a chain whose head differs").toBe(true);
  expect(new Set(bgs)).toEqual(new Set(["rgb(102, 112, 132)"])); // --line-strong
  await expect(page.getByTestId("chain-node").last()).toContainText("head differs");
  const head = page.getByTestId("head-block");
  await expect(head).toContainText(truth[0].head.slice(0, 12)); // the committed head
  await expect(head).toContainText("differs");
  await expect(page.getByTestId("chain-status").getByText("VERIFIED", { exact: true })).toHaveCount(0);
});

test("edit: the broken link is a heavier red rule that says where; later nodes lose their green outcome", async ({ page }) => {
  await tamper(page, "edit", 5);
  const broken = page.locator("[data-testid=chain-link][data-state=mismatch]");
  await expect(broken).toHaveCount(1);
  await expect(broken).toContainText("chain broken at seq 5");
  const h = await broken.locator("> span[aria-hidden]").first().evaluate((e) => ({ h: e.getBoundingClientRect().height, bg: getComputedStyle(e).backgroundColor }));
  expect(h.h).toBe(2);
  expect(h.bg).toBe("rgb(228, 98, 74)"); // --deny
  await expect(page.getByTestId("chain-node").nth(5).locator("button[aria-expanded]")).toHaveClass(/border-deny/);
  const later = page.locator("[data-testid=chain-node][data-unverified='1']");
  expect(await later.count()).toBe(truth[0].count - 6);
  expect(await later.locator(".text-ok").count(), "no green glyph on an event that was not verified").toBe(0);
  // the phrase is said once per unverified node, not twice
  await expect(page.getByTestId("node-unverified")).toHaveCount(truth[0].count - 6);
  // line numbers are explained, not left to look like an off-by-one bug
  await expect(page.getByTestId("chain-fault")).toContainText("file line 6 (seq 5)");
});

test("the demonstration label stays in view while scrolling (sticky) and is larger than the body text", async ({ page }) => {
  await tamper(page, "edit", 3);
  const label = page.getByTestId("tamper-label");
  expect(await label.evaluate((e) => getComputedStyle(e).position)).toBe("sticky");
  const size = await label.locator("div").first().evaluate((e) => parseFloat(getComputedStyle(e).fontSize));
  expect(size).toBeGreaterThanOrEqual(16);
  // scroll 700px down from the top of the chain panel (sticky holds only inside its own panel; the page can grow below it)
  await page.evaluate(() => {
    const panel = document.getElementById('chain-panel')!.getBoundingClientRect();
    window.scrollTo(0, window.scrollY + panel.top + 700);
  });
  await expect(label).toBeInViewport();
});

test("the verdict word is large enough to be the first thing read on the run panel", async ({ page }) => {
  await openChain(page);
  const size = await page.getByTestId("chain-status").getByText("VERIFIED", { exact: true }).evaluate((e) => parseFloat(getComputedStyle(e).fontSize));
  expect(size).toBeGreaterThanOrEqual(18);
});
