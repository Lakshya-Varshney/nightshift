"use client";
// Agent State Band (design/identity.md 2.3): bound to real /api/state fields. Shown on every route.
import { useData, useReplay } from "@/lib/store";
import { DATA_MODE } from "@/lib/config";
import { ageText, utcFull } from "@/lib/api/derive";
import { Glyph } from "@/components/primitives/glyphs";
import { Mono, Skeleton } from "@/components/primitives";
import { cn } from "@/lib/utils";

function modeWord(mode: string): string {
  if (mode === "mock") return "MOCK";
  if (mode === "live") return "LIVE";
  if (mode === "none") return "NO MODEL";
  return mode; // rendered as received
}

const connWord: Record<string, string> = {
  "token-needed": "token needed",
  checking: "checking token",
  error: "error",
  connected: "connected",
  connecting: "connecting",
  reconnecting: "stream lost",
  ended: "stream ended",
  unauthorized: "token refused",
  forbidden: "host or origin refused",
  idle: "idle",
};

const dot: Record<string, string> = { IDLE: "text-ok", WORKING: "text-agent", OFFLINE: "text-text-2", KILLED: "text-deny" };

export function StateBand() {
  const snap = useData((s) => s.snapshot);
  const conn = useData((s) => s.connection);
  const replaying = useReplay((s) => s.active);

  const source =
    DATA_MODE === "live"
      ? { word: "LIVE", detail: connWord[conn.kind === "live" ? conn.status : conn.kind] ?? conn.kind }
      : { word: "SNAPSHOT", detail: conn.kind === "snapshot" && conn.capturedAt ? `recorded ${utcFull(conn.capturedAt)}` : "recorded" };

  const killed = snap?.kill.killed === true || snap?.agent.state === "KILLED";

  return (
    <div
      role="region"
      aria-label="Agent state"
      data-testid="state-band"
      className={cn(
        "flex min-h-[40px] flex-wrap items-center gap-x-5 gap-y-1 border-b px-4 py-1 text-[13px]",
        killed ? "border-deny bg-deny-bg" : "border-line bg-bg-1",
      )}
    >
      <span data-testid="source-indicator" className="inline-flex items-center gap-2 text-text-1">
        <span className="rounded-[2px] border border-line-strong px-1.5 font-mono text-[12px] text-text-0">{source.word}</span>
        <span className="text-[12px] text-text-2">{source.detail}</span>
      </span>

      {replaying ? (
        <span data-testid="band-replay" className="inline-flex items-center gap-1.5 rounded-[2px] border border-agent bg-agent-bg px-1.5 font-mono text-[12px] text-text-0">
          <span className="text-agent"><Glyph name="agent" /></span>
          REPLAY
        </span>
      ) : null}
      {snap ? (
        <>
          <span data-testid="agent-state" className="inline-flex items-center gap-1.5 font-medium text-text-0">
            <span className={dot[snap.agent.state] ?? "text-text-2"}>
              <Glyph name={killed ? "deny" : snap.agent.state === "WORKING" ? "agent" : snap.agent.state === "IDLE" ? "ok" : "neutral"} />
            </span>
            {snap.agent.state}
          </span>
          <span className="text-text-1">
            sessions <Mono className="text-text-0">{snap.agent.sessions}</Mono>
          </span>
          <span className="text-text-1">last event {ageText(snap.agent.last_event_age_s)}</span>
          <span data-testid="mode-chip" className="rounded-[2px] border border-line-strong px-1.5 font-mono text-[12px] text-text-0">
            {modeWord(snap.mode)}
          </span>
          <span data-testid="cost-label" className="text-text-1">
            {snap.cost.label}
          </span>
          {killed ? (
            <span className="inline-flex items-center gap-1 font-medium text-text-0">
              <span className="text-deny">
                <Glyph name="kill" />
              </span>
              KILLED
              {snap.kill.by ? <span className="font-normal text-text-1"> by {snap.kill.by}</span> : null}
            </span>
          ) : null}
        </>
      ) : conn.kind === "token-needed" || conn.kind === "error" ? null : (
        <Skeleton className="h-4 w-72" />
      )}
    </div>
  );
}
