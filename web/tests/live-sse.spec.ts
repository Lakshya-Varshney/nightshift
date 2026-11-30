import { test, expect } from "@playwright/test";
import { SKIP_LIVE, testToken } from "./helpers";

// FAILS if the proxy batches the event stream. This guards `compress: false` in next.config.ts: with compression on, Next
// holds every event until the stream ends (measured: 1.2 to 6.2 s of lag per snapshot, docs/frontend/02-spike-result.md).
// The control plane sends a snapshot about every 1.2 s with snapshot_every=1; we measure how late each one arrives.
const token = testToken();

test("proxied SSE arrives as it is produced, not in one batch", async ({ baseURL }) => {
  test.skip(!token, SKIP_LIVE);
  const res = await fetch(`${baseURL}/ns/api/events?max_seconds=6&snapshot_every=1`, { headers: { "X-NightShift-Token": token!, "X-NightShift": "1" } });
  expect(res.status).toBe(200);
  expect(res.headers.get("content-type")).toContain("text/event-stream");

  const lags: number[] = [];
  const arrivals: number[] = [];
  const dec = new TextDecoder();
  let buf = "";
  for await (const chunk of res.body as unknown as AsyncIterable<Uint8Array>) {
    buf += dec.decode(chunk, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i);
      buf = buf.slice(i + 2);
      if (!/^event: snapshot/m.test(block)) continue;
      const data = /^data: (.*)$/m.exec(block)?.[1];
      if (!data) continue;
      const now = Date.parse(JSON.parse(data).now);
      lags.push(Date.now() - now);
      arrivals.push(Date.now());
    }
  }
  expect(lags.length, "expected several snapshots in 6 s").toBeGreaterThanOrEqual(3);
  // streamed: every snapshot is seen within a second of being produced (batched delivery measured 1.2 to 6.2 s)
  expect(Math.max(...lags), `snapshot lags in ms: ${lags.join(", ")}`).toBeLessThan(1000);
  // and they arrived spread over time, not together
  expect(arrivals[arrivals.length - 1] - arrivals[0], "snapshots arrived together").toBeGreaterThan(2000);
});
