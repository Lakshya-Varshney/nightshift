"use client";
// IncidentTimeline: the Console's focal element. A horizontal track of the newest incident's steps, built from REAL trace events
// (lib/timeline.ts). Gate nodes carry tier and failed rule ids; the approval node shows the real approval state and, only when the
// API provides requested_at and expires_at, a countdown ring. New nodes animate in once (<= 240 ms) and the newest is highlighted
// for 1.2 s; with reduced motion they appear at once and the newest keeps a static marker.
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useData, useReplay, type ReplaySpeed } from "@/lib/store";
import { PHASE_LABEL, approvalNodes, buildNodes, eventsForIncident, type TimelineNode } from "@/lib/timeline";
import { fetchReplayIndex, fetchReplayRun, hashOf, linkMatches, prevHashOf } from "@/lib/api/replay";
import { remaining, secondsBetween, utcTime } from "@/lib/api/derive";
import type { Approval, Snapshot, TraceEvent } from "@/lib/api/schemas";
import { Glyph, type GlyphName } from "@/components/primitives/glyphs";
import { InertText, Mono, RuleChip, SourceChip, StateChip, outcomeKind, type Kind } from "@/components/primitives";
import { useTick } from "@/lib/use-tick";
import { cn } from "@/lib/utils";

const glyphForKind: Record<Kind, GlyphName> = { ok: "ok", hold: "hold", deny: "deny", agent: "agent", neutral: "neutral" };
const kindColor: Record<Kind, string> = { ok: "text-ok", hold: "text-hold", deny: "text-deny", agent: "text-agent", neutral: "text-text-2" };

/** Real expiry as a ring: the fraction of the approval window left, from requested_at, expires_at and the server's own `now`. */
export function CountdownRing({ approval, now }: { approval: Approval; now: string }) {
  const total = secondsBetween(approval.requested_at, approval.expires_at);
  const left = secondsBetween(now, approval.expires_at);
  if (!(total > 0)) return null;
  const frac = Math.max(0, Math.min(1, left / total));
  const R = 11;
  const C = 2 * Math.PI * R;
  return (
    <svg width="30" height="30" viewBox="0 0 30 30" role="img" aria-label={remaining(approval.expires_at, now).text} data-testid="countdown-ring">
      <circle cx="15" cy="15" r={R} fill="none" stroke="var(--line-strong)" strokeWidth="3" />
      <circle
        cx="15"
        cy="15"
        r={R}
        fill="none"
        stroke="var(--hold)"
        strokeWidth="3"
        strokeDasharray={`${frac * C} ${C}`}
        transform="rotate(-90 15 15)"
      />
    </svg>
  );
}

function nodeKind(n: TimelineNode): Kind {
  if (n.approval) {
    switch (n.approval.state) {
      case "approved":
        return "ok";
      case "denied":
      case "expired":
        return "deny";
      case "pending":
      case "requested":
        return "hold";
    }
  }
  if (n.gate) return n.gate.allowed ? "ok" : "deny";
  // a skipped step (for example a fast path that did not match) is not a failure
  return n.outcome === "denied" || n.outcome === "error" ? "deny" : n.outcome === "stopped" ? "hold" : "ok";
}

function Marker({ kind, children }: { kind: Kind; children?: React.ReactNode }) {
  return (
    <span className={cn("flex h-7 w-7 items-center justify-center rounded-full border border-line-strong bg-bg-0", kindColor[kind])}>
      {children ?? <Glyph name={glyphForKind[kind]} />}
    </span>
  );
}

function NodeCard({
  n,
  selected,
  fresh,
  animate,
  now,
  onSelect,
}: {
  n: TimelineNode;
  selected: boolean;
  fresh: boolean;
  animate: boolean;
  now: string | null;
  onSelect: () => void;
}) {
  const kind = nodeKind(n);
  const ap = n.approval;
  const pending = ap?.state === "pending" || ap?.state === "requested";
  const needs = n.gate?.needsApproval;
  return (
    <li className={cn("relative w-[128px] shrink-0", fresh && animate && "ns-enter")} data-testid="timeline-node" data-phase={n.phase} data-fresh={fresh ? "1" : "0"}>
      <button
        type="button"
        onClick={onSelect}
        aria-pressed={selected}
        className={cn(
          "relative block w-full overflow-hidden rounded-[4px] border px-2 pb-2 pt-3 text-left hover:bg-bg-2",
          selected ? "border-agent bg-bg-selected" : pending && ap ? "border-hold bg-hold-bg" : "border-line bg-bg-1",
        )}
      >
        {fresh ? <span className="ns-highlight absolute inset-x-0 top-0 h-full bg-agent-bg" data-testid="fresh-marker" /> : null}
        <span className="relative flex items-center gap-2">
          {ap?.state === "pending" && ap.real && now ? <CountdownRing approval={ap.real} now={now} /> : <Marker kind={kind} />}
          <span className="text-[14px] font-medium text-text-0">{PHASE_LABEL[n.phase]}</span>
          {n.gate ? <Mono className="text-text-1">{n.gate.tier === null ? "tier ?" : `T${n.gate.tier}`}</Mono> : null}
        </span>
        <span className="relative mt-1.5 block text-[13px] leading-snug text-text-1">
          {n.gate ? (
            <>
              <Mono className="block break-all text-text-0">{n.gate.action}</Mono>
              <span className="mt-0.5 flex flex-wrap items-center gap-1">
                <span className="inline-flex items-center gap-1 text-text-0">
                  <span className={kindColor[kind]}><Glyph name={glyphForKind[kind]} /></span>
                  {n.gate.allowed ? "ALLOWED" : needs ? "NEEDS APPROVAL" : "DENIED"}
                </span>
              </span>
              <span className="mt-1 flex flex-wrap gap-1">
                {n.gate.failed.map((r) => <RuleChip key={r} id={r} failed />)}
                {n.gate.allowed ? <span className="text-text-2">{n.gate.checked} rules passed</span> : null}
              </span>
            </>
          ) : ap ? (
            <>
              <Mono className="block break-all text-text-0">{ap.action}</Mono>
              <span className="mt-0.5 block text-text-0">
                {ap.state === "requested" ? "REQUESTED" : ap.state.toUpperCase()}
              </span>
              {ap.state === "pending" && ap.real && now ? (
                <span className="block text-text-1">{remaining(ap.real.expires_at, now).text}</span>
              ) : ap.state === "expired" ? (
                <span className="block text-text-1">expired: denied</span>
              ) : ap.expiresAt ? (
                <span className="block text-text-2">expires {utcTime(ap.expiresAt)} UTC</span>
              ) : null}
            </>
          ) : (
            <>
              <span className="block">
                <Mono className="text-text-0">{n.events.length}</Mono> {n.events.length === 1 ? "event" : "events"}
              </span>
              <span className="block text-text-2">{utcTime(n.firstTs)}{n.firstTs !== n.lastTs ? `-${utcTime(n.lastTs)}` : ""}</span>
              {n.outcome === "denied" || n.outcome === "error" || n.outcome === "stopped" ? <span className="block text-text-0">{n.outcome}</span> : null}
            </>
          )}
        </span>
      </button>
    </li>
  );
}

function NodeDetail({ n }: { n: TimelineNode }) {
  return (
    <div className="mt-3 rounded-[4px] border border-line bg-bg-1 p-3" data-testid="timeline-detail">
      <div className="mb-2 flex items-baseline justify-between">
        <h3 className="text-[13px] font-medium text-text-0">{PHASE_LABEL[n.phase]}: {n.events.length} {n.events.length === 1 ? "event" : "events"}</h3>
        <span className="text-[12px] text-text-2">{utcTime(n.firstTs)} UTC</span>
      </div>
      <ul className="divide-y divide-line">
        {n.events.map((e) => (
          <li key={e.id} className="grid grid-cols-[28px_130px_1fr] gap-x-3 py-1 text-[13px]">
            <Mono className="text-text-2">{e.seq}</Mono>
            <span className="min-w-0">
              <Mono className="block truncate text-text-0">{e.tool}</Mono>
              <StateChip word={e.outcome} kind={outcomeKind(e.outcome)} />
            </span>
            <span className="min-w-0 space-y-0.5">
              <InertText value={e.saw} clamp={2} />
              <InertText value={e.decided} clamp={2} />
              <SourceChip eventId={e.id} hash={hashOf(e)} />
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Timeline for any list of real events. `freshAt` marks events that arrived after load (they animate in). */
export function IncidentTimeline({
  events,
  approvals,
  now,
  freshAt,
  nowMs,
  replay = false,
  incidentId = null,
}: {
  events: TraceEvent[];
  approvals: Snapshot["approvals"] | null;
  now: string | null;
  freshAt: Record<string, number>;
  nowMs: number;
  replay?: boolean;
  /** live/snapshot only: when the incident's events are not loaded, its real approvals are still shown */
  incidentId?: string | null;
}) {
  const fromEvents = useMemo(() => buildNodes(events, approvals), [events, approvals]);
  const fallback = useMemo(() => (fromEvents.length === 0 && !replay ? approvalNodes(approvals, incidentId) : []), [fromEvents, approvals, incidentId, replay]);
  const nodes = fromEvents.length ? fromEvents : fallback;
  const [picked, setPicked] = useState<string | null>(null);
  const selected = nodes.find((n) => n.key === picked) ?? null;

  const isFresh = (n: TimelineNode) => n.events.some((e) => freshAt[e.id] !== undefined && nowMs > 0 && nowMs - freshAt[e.id] < 3000);
  // only the newest node of a replay or stream keeps the highlight
  const newest = [...nodes].reverse().find((n) => isFresh(n))?.key ?? null;

  if (nodes.length === 0) return <p className="py-6 text-[13px] text-text-2" data-testid="timeline-empty">no events for this incident yet</p>;
  const outsideStream = fromEvents.length === 0;
  return (
    <div data-testid="incident-timeline" data-replay={replay ? "1" : "0"}>
      <div className="overflow-x-auto pb-2" tabIndex={0} role="region" aria-label="Incident timeline, scrollable">
        <div className="relative min-w-max">
          <div className="absolute inset-x-0 top-[26px] h-px bg-line-strong" aria-hidden />
          <ol className="relative flex gap-1.5">
            {nodes.map((n) => (
              <NodeCard
                key={n.key}
                n={n}
                selected={picked === n.key}
                fresh={n.key === newest}
                animate={isFresh(n)}
                now={now}
                onSelect={() => setPicked(picked === n.key ? null : n.key)}
              />
            ))}
          </ol>
        </div>
      </div>
      <p className="text-[12px] text-text-2" data-testid="timeline-steps">
        {nodes.length} steps<span className="lg:hidden"> · scroll sideways for the rest</span>
      </p>
      {outsideStream ? (
        <p className="mt-2 text-[12px] text-text-2" data-testid="timeline-outside-stream">
          This incident&apos;s other steps are not in the recent events the API replays (the last 60); only its approval is shown, from the approvals list.
        </p>
      ) : null}
      {selected ? <NodeDetail n={selected} /> : null}
    </div>
  );
}

/** Advances a replay by one event per tick while playing. Mounted once (Shell). The tick is the state reason for the motion. */
export function ReplayDriver() {
  const playing = useReplay((s) => s.playing);
  const speed = useReplay((s) => s.speed);
  useEffect(() => {
    if (!playing) return;
    const t = setInterval(() => useReplay.getState().step(), 700 / speed);
    return () => clearInterval(t);
  }, [playing, speed]);
  return null;
}

/** Persistent label while a replay is active, so it can never be mistaken for live or snapshot data. */
export function ReplayLabel() {
  const active = useReplay((s) => s.active);
  const runId = useReplay((s) => s.runId);
  if (!active) return null;
  return (
    <div role="status" data-testid="replay-label" className="flex flex-wrap items-center gap-x-3 border border-agent bg-agent-bg px-3 py-1 text-[13px] text-text-0">
      <span className="inline-flex items-center gap-1.5 font-medium">
        <span className="text-agent"><Glyph name="agent" /></span>
        REPLAY OF A RECORDED RUN
      </span>
      <span className="text-text-1">saved example <Mono className="text-text-0">{runId}</Mono>; steps are paced, not real time; not live data</span>
    </div>
  );
}

export function ReplayControls() {
  const idx = useQuery({ queryKey: ["replay-index"], queryFn: fetchReplayIndex });
  const active = useReplay((s) => s.active);
  const file = useReplay((s) => s.file);
  const pos = useReplay((s) => s.pos);
  const total = useReplay((s) => s.events.length);
  const playing = useReplay((s) => s.playing);
  const speed = useReplay((s) => s.speed);
  const [choice, setChoice] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const runs = idx.data?.runs ?? [];
  const selected = choice || runs[0]?.file || "";

  async function start() {
    if (!selected) return;
    setLoading(true);
    setErr(null);
    try {
      useReplay.getState().start(selected, await fetchReplayRun(selected));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "could not load the saved run");
    } finally {
      setLoading(false);
    }
  }

  if (idx.isError) return <span className="text-[12px] text-text-2" data-testid="replay-unavailable">saved runs unavailable</span>;
  if (!runs.length) return <span className="text-[12px] text-text-2">no saved runs</span>;

  return (
    <div className="flex flex-wrap items-center gap-2 text-[12px]" data-testid="replay-controls">
      {!active ? (
        <>
          <label className="sr-only" htmlFor="replay-run">Saved run</label>
          <select
            id="replay-run"
            value={selected}
            onChange={(e) => setChoice(e.target.value)}
            className="rounded-[2px] border border-line-strong bg-bg-0 px-1 py-0.5 font-mono text-text-0"
          >
            {runs.map((r) => <option key={r.file} value={r.file}>{r.run_id} ({r.events} events)</option>)}
          </select>
          <button type="button" data-testid="replay-start" onClick={() => void start()} disabled={loading} className="rounded-[2px] border border-line-strong px-2 py-0.5 text-text-0 hover:bg-bg-2">
            {loading ? "Loading..." : "Replay recorded run"}
          </button>
          {err ? <span role="alert" className="text-deny">{err}</span> : null}
        </>
      ) : (
        <>
          <button type="button" data-testid="replay-playpause" onClick={() => (playing ? useReplay.getState().pause() : useReplay.getState().play())} className="rounded-[2px] border border-line-strong px-2 py-0.5 text-text-0 hover:bg-bg-2">
            {playing ? "Pause" : pos >= total ? "Replay again" : "Play"}
          </button>
          <span className="text-text-2" data-testid="replay-pacing" title="one event per tick; the tick is 700 ms divided by the speed">
            recorded run, 1 event per tick (not real time)
          </span>
          <label className="inline-flex items-center gap-1 text-text-1">
            speed
            <select
              aria-label="Replay speed"
              value={speed}
              onChange={(e) => useReplay.getState().setSpeed(Number(e.target.value) as ReplaySpeed)}
              className="rounded-[2px] border border-line-strong bg-bg-0 px-1 py-0.5 font-mono text-text-0"
            >
              <option value={1}>1x</option>
              <option value={2}>2x</option>
              <option value={4}>4x</option>
            </select>
          </label>
          <label className="inline-flex items-center gap-1 text-text-1">
            step
            <input
              type="range"
              aria-label="Replay position"
              data-testid="replay-scrub"
              min={0}
              max={total}
              value={pos}
              onChange={(e) => useReplay.getState().seek(Number(e.target.value))}
              className="w-40"
            />
            <Mono className="text-text-0">{pos} / {total}</Mono>
          </label>
          <button type="button" data-testid="replay-exit" onClick={() => useReplay.getState().exit()} className="rounded-[2px] border border-line-strong px-2 py-0.5 text-text-0 hover:bg-bg-2">
            Exit replay
          </button>
          <span className="sr-only">{file}</span>
        </>
      )}
    </div>
  );
}

/** The timeline panel body for the Console: replay events when a replay is active, otherwise the newest incident's real events. */
export function ConsoleTimeline() {
  const snap = useData((s) => s.snapshot);
  const events = useData((s) => s.events);
  const freshAt = useData((s) => s.freshAt);
  const rActive = useReplay((s) => s.active);
  const rEvents = useReplay((s) => s.events);
  const rPos = useReplay((s) => s.pos);
  const rFresh = useReplay((s) => s.revealedAt);
  const nowMs = useTick();

  const replayShown = useMemo(() => rEvents.slice(0, rPos), [rEvents, rPos]);
  const incident = snap?.incident ?? null;
  const live = useMemo(() => eventsForIncident(events, incident), [events, incident]);

  if (rActive) {
    return <IncidentTimeline events={replayShown} approvals={null} now={null} freshAt={rFresh} nowMs={nowMs} replay />;
  }
  return <IncidentTimeline events={live} approvals={snap?.approvals ?? null} now={snap?.now ?? null} freshAt={freshAt} nowMs={nowMs} incidentId={incident?.id ?? null} />;
}

/** Timeline of the replayed run only (Trace chain page). */
export function ReplayTimeline() {
  const active = useReplay((s) => s.active);
  const events = useReplay((s) => s.events);
  const pos = useReplay((s) => s.pos);
  const fresh = useReplay((s) => s.revealedAt);
  const nowMs = useTick();
  const shown = useMemo(() => events.slice(0, pos), [events, pos]);
  if (!active) return null;
  return <IncidentTimeline events={shown} approvals={null} now={null} freshAt={fresh} nowMs={nowMs} replay />;
}

/** Hash-sealed list of a replayed run for the Trace chain page. Stored-value link check only, labelled as such. */
export function ReplayChain() {
  const active = useReplay((s) => s.active);
  const events = useReplay((s) => s.events);
  const pos = useReplay((s) => s.pos);
  if (!active) return <p className="text-[13px] text-text-2">Start a replay to see a saved run as a chain.</p>;
  const shown = events.slice(0, pos);
  return (
    <div data-testid="replay-chain">
      <p className="mb-2 text-[12px] text-text-2">
        link marks compare each event&apos;s stored prev_hash with the previous event&apos;s stored hash; the hash is not recomputed in the browser
        (authoritative check: python -m nightshift verify-trace)
      </p>
      <ol>
        {shown.map((e, i) => {
          const m = linkMatches(shown[i - 1], e);
          const ph = prevHashOf(e);
          return (
            <li key={e.id}>
              {i > 0 ? (
                <div className="ml-[12px] flex items-center gap-2 py-0.5 font-mono text-[12px] text-text-2" data-testid="chain-link">
                  <span className="h-3 w-px bg-line-strong" aria-hidden />
                  {ph ? <span>{ph.slice(0, 8)}</span> : null}
                  {m === true ? <span className="text-ok"><Glyph name="link-match" label="prev_hash matches the previous hash" /></span> : null}
                  {m === false ? <span className="text-deny"><Glyph name="link-break" label="prev_hash does not match the previous hash" /></span> : null}
                </div>
              ) : null}
              <div className="grid grid-cols-[28px_72px_90px_1fr_auto] items-center gap-x-3 px-1 py-0.5 text-[13px]">
                <Mono className="text-text-2">{e.seq}</Mono>
                <Mono className="text-text-2">{e.ts.slice(11, 19)}</Mono>
                <span className="text-text-1">{e.actor}</span>
                <Mono className="truncate text-text-0">{e.tool}</Mono>
                <span className="flex items-center gap-3">
                  <StateChip word={e.outcome} kind={outcomeKind(e.outcome)} />
                  <SourceChip eventId={e.id} hash={hashOf(e)} />
                </span>
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

export type { Approval };
