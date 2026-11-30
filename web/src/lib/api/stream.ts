// Live stream over fetch() + ReadableStream with reconnect. Sends the token and X-NightShift as headers (never in the URL).
import { PROXY } from "../config";
import { authHeaders } from "./client";
import { SseParser } from "./sse";

export type StreamStatus = "idle" | "connecting" | "connected" | "reconnecting" | "ended" | "unauthorized" | "forbidden";

export type StreamHandlers = {
  onStatus: (s: StreamStatus, info: { attempt: number; detail?: string }) => void;
  onEvent: (event: string, data: unknown) => void;
};

/** Backoff schedule in ms; the attempt counter is shown to the person (identity.md: Stale). */
const BACKOFF = [1000, 2000, 4000, 8000, 10000];

const sleep = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const t = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => (clearTimeout(t), resolve()), { once: true });
  });

/** Runs until `signal` aborts or the server answers 401/403 (which are never retried). */
export async function runStream(token: string, h: StreamHandlers, signal: AbortSignal): Promise<void> {
  let attempt = 0;
  while (!signal.aborted) {
    h.onStatus(attempt === 0 ? "connecting" : "reconnecting", { attempt });
    try {
      const res = await fetch(`${PROXY}/api/events`, { headers: authHeaders(token), signal, cache: "no-store" });
      if (res.status === 401) return h.onStatus("unauthorized", { attempt, detail: "token missing or wrong" });
      if (res.status === 403) return h.onStatus("forbidden", { attempt, detail: "host or origin refused" });
      if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);
      attempt = 0;
      h.onStatus("connected", { attempt });
      const parser = new SseParser();
      const dec = new TextDecoder();
      const reader = res.body.getReader();
      let sawEnd = false;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        for (const ev of parser.push(dec.decode(value, { stream: true }))) {
          let data: unknown = null;
          if (ev.data) {
            try {
              data = JSON.parse(ev.data);
            } catch {
              data = null;
            }
          }
          if (ev.event === "end") sawEnd = true;
          h.onEvent(ev.event, data);
        }
      }
      // Server closed the stream (SSE `end` after max_seconds, or the connection dropped): reconnect.
      h.onStatus(sawEnd ? "ended" : "reconnecting", { attempt, detail: sawEnd ? "stream ended, reconnecting" : "stream closed" });
      if (sawEnd) {
        await sleep(300, signal);
        continue;
      }
    } catch (e) {
      if (signal.aborted) return;
      h.onStatus("reconnecting", { attempt: attempt + 1, detail: e instanceof Error ? e.message : "stream error" });
    }
    attempt += 1;
    await sleep(BACKOFF[Math.min(attempt - 1, BACKOFF.length - 1)], signal);
  }
}
