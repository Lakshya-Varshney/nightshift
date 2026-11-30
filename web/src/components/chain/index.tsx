"use client";
// The Trace Chain (design/identity.md 2.1): events as linked nodes; each link is a hairline carrying the 8-character prev_hash, and the
// link is the ONLY thing that changes colour on verification. The check runs in the browser (src/lib/chain/*, a re-implementation of the
// backend's file-level verify-trace) on READ-ONLY evidence bundles. A green VERIFIED appears only when every event of the run matches
// and its head hash equals the committed manifest. This is a browser check; `python -m nightshift verify-trace` is the authoritative one.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { loadEvidence, parseLines, type EvidenceRun } from "@/lib/chain/evidence.ts";
import { verifyLines, type EventCheck, type RunVerdict } from "@/lib/chain/verify.ts";
import { TAMPER_MODES, tamperLines, type TamperMode } from "@/lib/chain/tamper.ts";
import type { TraceEvent } from "@/lib/api/schemas";
import { useReplay } from "@/lib/store";
import { useReducedMotion } from "@/lib/use-reduced-motion";
import { useSearchParam } from "@/lib/use-search-param";
import { Glyph } from "@/components/primitives/glyphs";
import { Empty, InertText, Mono, Panel, Skeleton, SourceChip, StateChip, outcomeKind } from "@/components/primitives";
import { ReplayControls, ReplayLabel } from "@/components/timeline";
import { cn } from "@/lib/utils";

/** The whole sweep takes --dur-slow (600 ms), however long the chain is (design/motion.md 5.4). */
const SWEEP_MS = 600;

export function useEvidence() {
  return useQuery({ queryKey: ["evidence"], queryFn: loadEvidence });
}

// ---- verdicts ----------------------------------------------------------------------------------------------------------------

type Anchor = "match" | "differs";
function anchorOf(verdict: RunVerdict, committedHead: string): Anchor {
  return verdict.head === committedHead ? "match" : "differs";
}

/** The one word for a run. VERIFIED needs every event to match AND the head hash to equal the committed manifest. */
function Verdict({ verdict, anchor }: { verdict: RunVerdict; anchor: Anchor }) {
  if (!verdict.verified) {
    return <StateChip word={`BROKEN at seq ${verdict.fault?.seq ?? "?"}`} kind="deny" mode="attention" />;
  }
  if (anchor === "differs") return <StateChip word="CONSISTENT, HEAD HASH DIFFERS FROM MANIFEST" kind="deny" mode="attention" />;
  return <StateChip word="VERIFIED" kind="ok" />;
}

const verdictWord = (v: RunVerdict, a: Anchor) => (!v.verified ? "broken" : a === "differs" ? "head-differs" : "verified");

// ---- all runs ----------------------------------------------------------------------------------------------------------------

export function VerificationSummary({ runs, checkedMs, onRecheck, rechecking }: { runs: EvidenceRun[]; checkedMs: number | null; onRecheck: () => void; rechecking: boolean }) {
  const events = runs.reduce((n, r) => n + r.verdict.count, 0);
  const good = runs.filter((r) => r.verdict.verified && anchorOf(r.verdict, r.entry.head_hash) === "match").length;
  return (
    <Panel
      title="Verification: all recorded runs"
      id="chain-summary"
      right={
        <button type="button" data-testid="recheck" onClick={onRecheck} disabled={rechecking} className="rounded-[2px] border border-line-strong px-1.5 py-0.5 text-[12px] text-text-0 hover:bg-bg-2">
          {rechecking ? "Checking..." : "Re-run all checks"}
        </button>
      }
    >
      <p className="text-[13px] text-text-0" data-testid="browser-check-label">
        Browser check. <span className="font-mono text-[12px]">python -m nightshift verify-trace</span> is the authoritative check.
      </p>
      <p className="mt-1 text-[12px] text-text-2" data-testid="limits-note">
        It shows that each file is internally consistent. It cannot show who wrote it: anyone who rewrites an event and re-seals every later hash makes a chain that
        still verifies. Only a head hash held somewhere else (git history, another copy) exposes that, which is what the manifest column compares.
      </p>
      <p className="mt-2 text-[14px] text-text-0" data-testid="summary-result">
        <Mono className="text-[20px]">{good}</Mono> of <Mono className="text-[20px]">{runs.length}</Mono> runs verified, <Mono className="text-[20px]">{events}</Mono> events checked
        {checkedMs !== null ? <span className="text-[12px] text-text-2"> in {Math.max(1, Math.round(checkedMs))} ms in this browser</span> : null}
      </p>
      <div className="mt-2 overflow-x-auto" tabIndex={0} role="region" aria-label="Verification results by run, scrollable">
        <table className="w-full text-left text-[13px]" data-testid="runs-table">
          <caption className="sr-only">Hash-chain verification of the recorded runs</caption>
          <thead className="text-[12px] text-text-2">
            <tr>
              {["run", "scenario", "events", "bundle bytes", "head hash", "against manifest", "result"].map((h) => (
                <th key={h} scope="col" className="py-1 pr-4 font-normal">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => {
              const anchor = anchorOf(r.verdict, r.entry.head_hash);
              return (
                <tr key={r.entry.file} className="border-t border-line align-top" data-testid="run-row" data-file={r.entry.file} data-result={verdictWord(r.verdict, anchor)}>
                  <td className="py-1.5 pr-4"><Mono className="text-text-0">{r.entry.run_id}</Mono></td>
                  <td className="py-1.5 pr-4 text-text-1">{r.entry.scenario ?? "not in manifest"}</td>
                  <td className="py-1.5 pr-4"><Mono>{r.verdict.count}</Mono></td>
                  <td className="py-1.5 pr-4">
                    <span className="inline-flex items-center gap-1 text-text-1">
                      <span className={r.bundleMatches ? "text-ok" : "text-deny"}><Glyph name={r.bundleMatches ? "ok" : "deny"} /></span>
                      {r.bundleMatches ? "match manifest" : "DIFFER from manifest"}
                    </span>
                  </td>
                  <td className="py-1.5 pr-4"><Mono className="text-text-1">{r.verdict.head?.slice(0, 12) ?? "none"}</Mono></td>
                  <td className="py-1.5 pr-4 text-text-1">{anchor === "match" ? "head hash equal" : "head hash differs"}</td>
                  <td className="py-1.5 pr-4">
                    <Verdict verdict={r.verdict} anchor={anchor} />
                    {r.verdict.fault ? <div className="mt-0.5 max-w-[34ch] text-[12px] text-text-1" data-testid="run-fault">{r.verdict.fault.reason}</div> : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

// ---- the chain -----------------------------------------------------------------------------------------------------------------

type LinkState = "pending" | "match" | "mismatch" | "unverified";

function linkStateFor(i: number, verdict: RunVerdict, revealed: number): LinkState {
  if (i >= revealed) return verdict.fault && revealed > verdict.fault.index! && i > verdict.fault.index! ? "unverified" : "pending";
  if (!verdict.fault) return "match";
  const f = verdict.fault.index ?? 0;
  return i < f ? "match" : i === f ? "mismatch" : "unverified";
}

/** "file line 4 (seq 3) hash does not match its contents": the backend counts lines from 1 and events from 0, so say both. */
function humanReason(reason: string, seq: number | null): string {
  return reason.replace(/^line (\d+) /, (_m, n) => `file line ${n} (seq ${seq ?? Number(n) - 1}) `);
}

function ChainLink({ prev, state, genesis, seq, neutral }: { prev: string | null; state: LinkState; genesis: boolean; seq: number | null; neutral: boolean }) {
  const broken = state === "mismatch";
  // neutral: every link holds but the head hash differs from the committed one, so the rail must not look verified
  const tone = broken ? "bg-deny" : state === "match" && !neutral ? "bg-ok" : "bg-line-strong";
  const label = state === "match" ? "prev_hash matches" : broken ? "prev_hash or hash does not match: chain broken here" : state === "unverified" ? "unverified after break" : "not yet checked";
  const rule = cn(broken ? "h-[2px]" : "h-px", tone);
  return (
    <div className="ml-[28px] flex h-5 max-w-[420px] items-center gap-2 pr-2 font-mono text-[12px] text-text-1" data-testid="chain-link" data-state={state} role="img" aria-label={`${genesis ? "genesis link" : "link"}: ${label}`}>
      <span className={cn(rule, "w-6 shrink-0")} aria-hidden />
      <span className={state === "unverified" ? "text-text-2" : "text-text-1"}>{genesis ? "genesis " : ""}{prev ? prev.slice(0, 8) : "????????"}</span>
      {state === "match" ? <span className={neutral ? "text-text-2" : "text-ok"}><Glyph name="link-match" /></span> : null}
      {broken ? (
        <span className="inline-flex items-center gap-1.5 font-sans text-[13px] font-medium text-text-0">
          <span className="text-deny"><Glyph name="link-break" style={{ transform: "scale(1.5)" }} /></span>
          chain broken at seq {seq}
        </span>
      ) : null}
      <span className={cn(rule, "flex-1")} aria-hidden />
    </div>
  );
}

function NodeDetail({ e, c }: { e: TraceEvent; c: EventCheck }) {
  return (
    <div className="ml-[28px] space-y-1 border-l border-line py-2 pl-3 text-[13px]" data-testid="chain-detail">
      <div className="text-[12px]"><SourceChip eventId={e.id} hash={c.storedHash} /></div>
      <div><span className="text-text-2">saw </span><InertText value={e.saw} /></div>
      <div><span className="text-text-2">decided </span><InertText value={e.decided} /></div>
      <div><span className="text-text-2">args </span><InertText value={e.args} mono /></div>
      <div><span className="text-text-2">result </span><InertText value={e.result} mono /></div>
      <dl className="grid grid-cols-[130px_1fr] gap-x-3 gap-y-0.5 text-[12px]" data-testid="hash-detail">
        <dt className="text-text-2">stored hash</dt><dd className="break-all font-mono text-text-1">{c.storedHash}</dd>
        <dt className="text-text-2">recomputed hash</dt>
        <dd className="break-all font-mono text-text-1">
          {c.computedHash ?? "not computed"}{" "}
          <span className={c.ownHash === "match" ? "text-ok" : "text-deny"}>{c.ownHash === "match" ? "equal" : "NOT equal"}</span>
        </dd>
        <dt className="text-text-2">prev_hash</dt><dd className="break-all font-mono text-text-1">{c.prevHash}</dd>
        <dt className="text-text-2">canonical form</dt><dd className="text-text-1">{c.canonicalForm ? "the line is exactly the canonical JSON of the event" : "the line is NOT the canonical JSON of the event"}</dd>
      </dl>
      {c.reason ? <p className="text-[13px] font-medium text-text-0" data-testid="node-reason"><span className="text-deny"><Glyph name="deny" /></span> {humanReason(c.reason, c.seq)}</p> : null}
    </div>
  );
}

function ChainView({ events, verdict, revealed, limit, openId, onOpen, freshIds, anchorDiffers, committedHead }: { events: (TraceEvent | null)[]; verdict: RunVerdict; revealed: number; limit: number; openId: string | null; onOpen: (id: string | null) => void; freshIds: Set<string>; anchorDiffers: boolean; committedHead: string }) {
  const faultAt = verdict.fault?.index ?? null;
  return (
    <div className="max-w-[900px]">
    <ol data-testid="chain" className="mt-2">
      {verdict.checks.slice(0, limit).map((c, i) => {
        const e = events[i];
        const state = linkStateFor(i, verdict, revealed);
        const after = faultAt !== null && i > faultAt && revealed > faultAt;
        const open = e !== null && openId === e.id;
        return (
          <li key={c.index} id={e ? `evt-${e.id}` : undefined} className={cn(freshIds.has(e?.id ?? "") && "ns-enter")} data-testid="chain-node" data-seq={c.seq ?? ""} data-unverified={after ? "1" : "0"}>
            <ChainLink prev={c.prevHash} state={state} genesis={i === 0} seq={c.seq} neutral={anchorDiffers} />
            {e ? (
              <>
                <button
                  type="button"
                  aria-expanded={open}
                  onClick={() => onOpen(open ? null : e.id)}
                  className={cn("grid h-7 w-full grid-cols-[28px_70px_84px_minmax(0,1fr)_auto] items-center gap-x-3 border-l-2 px-2 text-left text-[13px] hover:bg-bg-2", open ? "border-agent bg-bg-selected" : i === faultAt ? "border-deny" : "border-transparent", after ? "text-text-2" : "text-text-0")}
                >
                  <Mono className="text-text-2">{c.seq}</Mono>
                  <span className="font-mono text-[12px] text-text-2">{e.ts.slice(11, 19)}</span>
                  <span className={after ? "text-text-2" : "text-text-1"}>{e.actor}</span>
                  <Mono className={cn("truncate", after ? "text-text-2" : "text-text-0")}>{e.tool}</Mono>
                  <span className="flex items-center gap-3">
                    {after ? (
                      <span className="inline-flex items-center gap-1.5 text-[12px] text-text-2"><Glyph name="neutral" />{e.outcome}</span>
                    ) : (
                      <StateChip word={e.outcome} kind={outcomeKind(e.outcome)} />
                    )}
                    {c.ownHash === "mismatch" || !c.canonicalForm ? <span className="inline-flex items-center gap-1 text-[12px] text-text-0"><span className="text-deny"><Glyph name="deny" /></span>hash mismatch</span> : null}
                    {after ? <span className="text-[12px] text-text-2" data-testid="node-unverified">unverified after break</span> : null}
                    {anchorDiffers && i === verdict.count - 1 ? <span className="inline-flex items-center gap-1 text-[12px] text-text-0"><span className="text-deny"><Glyph name="deny" /></span>head differs</span> : null}
                    <Mono className="text-text-1">{c.storedHash?.slice(0, 8)}</Mono>
                  </span>
                </button>
                {open ? <NodeDetail e={e} c={c} /> : null}
              </>
            ) : (
              <p className="ml-[28px] py-1 text-[13px] text-text-0">line {c.lineNumber}: {c.reason ?? "not a loadable event"}</p>
            )}
          </li>
        );
      })}
    </ol>
    {verdict.head ? (
      <dl className="ml-[28px] mt-1 grid max-w-[640px] grid-cols-[170px_1fr] gap-x-3 gap-y-0.5 border-t border-line pt-1.5 text-[12px]" data-testid="head-block">
        <dt className="text-text-2">head hash, this chain</dt>
        <dd className="font-mono text-text-1">{verdict.head}</dd>
        <dt className="text-text-2">head hash, committed</dt>
        <dd className="font-mono text-text-1">
          {committedHead}{" "}
          <span className={anchorDiffers ? "text-deny" : "text-ok"}>{anchorDiffers ? "differs" : "equal"}</span>
        </dd>
      </dl>
    ) : null}
    </div>
  );
}

// ---- panel: selection, sweep, tamper -------------------------------------------------------------------------------------------

type View = { lines: string[]; events: (TraceEvent | null)[]; verdict: RunVerdict };
type Tampered = View & { index: number; mode: TamperMode };

export function ChainPanel({ runs }: { runs: EvidenceRun[] }) {
  const reduced = useReducedMotion();
  const wantEvent = useSearchParam("event");
  const replayActive = useReplay((s) => s.active);
  const replayFile = useReplay((s) => s.file);
  const replayPos = useReplay((s) => s.pos);
  const replayFresh = useReplay((s) => s.revealedAt);

  const initialFile = useMemo(() => runs.find((r) => wantEvent && r.events.some((e) => e?.id === wantEvent))?.entry.file ?? runs[0]?.entry.file ?? "", [runs, wantEvent]);
  const [picked, setPicked] = useState<string | null>(null);
  const file = replayActive && replayFile ? replayFile : (picked ?? initialFile);
  const run = runs.find((r) => r.entry.file === file) ?? runs[0];

  const [tampered, setTampered] = useState<Tampered | null>(null);
  const [mode, setMode] = useState<TamperMode>("edit");
  const [tIndex, setTIndex] = useState<number>(-1);
  const [busy, setBusy] = useState(false);
  // undefined = the person has not chosen: a deep link (?event=) decides which node is open
  const [chosen, setChosenRaw] = useState<string | null | undefined>(undefined);
  const openId = chosen === undefined ? wantEvent : chosen;
  const setChosen = setChosenRaw;
  const [revealed, setRevealed] = useState<number>(Number.MAX_SAFE_INTEGER);
  const [sweeping, setSweeping] = useState(false);
  const raf = useRef<number | null>(null);

  const view: View = tampered && tampered.verdict.runId === run.entry.run_id ? tampered : { lines: run.lines, events: run.events, verdict: run.verdict };
  const count = view.verdict.count;
  const limit = replayActive && replayFile === run.entry.file ? Math.min(count, replayPos) : count;
  const sweepLimit = view.verdict.fault ? (view.verdict.fault.index ?? 0) + 1 : count;
  const shownRevealed = replayActive ? count : Math.min(revealed, count);
  const targetIndex = tIndex >= 0 ? tIndex : Math.floor(count / 2);
  const anchor = anchorOf(view.verdict, run.entry.head_hash);

  const cancel = useCallback(() => {
    if (raf.current !== null) cancelAnimationFrame(raf.current);
    raf.current = null;
  }, []);
  useEffect(() => cancel, [cancel]);

  /** The verification sweep: links take their result one after another, the whole sweep in SWEEP_MS; it stops at the first break. */
  const sweep = useCallback(
    (total: number) => {
      cancel();
      if (reduced || total === 0) {
        setRevealed(Number.MAX_SAFE_INTEGER);
        setSweeping(false);
        return;
      }
      setRevealed(0);
      setSweeping(true);
      const t0 = performance.now();
      const tick = (t: number) => {
        const p = Math.min(1, (t - t0) / SWEEP_MS);
        setRevealed(Math.ceil(p * total));
        if (p < 1) raf.current = requestAnimationFrame(tick);
        else {
          raf.current = null;
          setSweeping(false);
          setRevealed(Number.MAX_SAFE_INTEGER);
        }
      };
      raf.current = requestAnimationFrame(tick);
    },
    [cancel, reduced],
  );

  const onVerify = () => sweep(sweepLimit);
  const onSelect = (f: string) => {
    setPicked(f);
    setTampered(null);
    setChosen(null);
    const r = runs.find((x) => x.entry.file === f);
    sweep(r ? (r.verdict.fault ? (r.verdict.fault.index ?? 0) + 1 : r.verdict.count) : 0);
  };
  async function onTamper() {
    setBusy(true);
    try {
      const lines = await tamperLines(run.lines, targetIndex, mode);
      const verdict = await verifyLines(lines, run.entry.run_id);
      setTampered({ lines, events: parseLines(lines), verdict, index: targetIndex, mode });
      setChosen(null);
      sweep(verdict.fault ? (verdict.fault.index ?? 0) + 1 : verdict.count);
    } finally {
      setBusy(false);
    }
  }
  const onReset = () => {
    setTampered(null);
    setChosen(null);
    sweep(run.verdict.fault ? (run.verdict.fault.index ?? 0) + 1 : run.verdict.count);
  };

  // bring a deep-linked event into view (DOM only; no state)
  useEffect(() => {
    if (wantEvent) document.getElementById(`evt-${wantEvent}`)?.scrollIntoView({ block: "center" });
  }, [wantEvent, file]);

  const freshIds = useMemo(() => (replayActive ? new Set(Object.keys(replayFresh)) : new Set<string>()), [replayActive, replayFresh]);
  const editedSeq = tampered ? tampered.index : null;

  return (
    <Panel
      title={`Trace chain: ${run.entry.run_id}`}
      id="chain-panel"
      right={
        <span className="flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor="chain-run">Recorded run</label>
          <select id="chain-run" data-testid="chain-run" value={run.entry.file} onChange={(e) => onSelect(e.target.value)} className="rounded-[2px] border border-line-strong bg-bg-0 px-1 py-0.5 font-mono text-text-0">
            {runs.map((r) => <option key={r.entry.file} value={r.entry.file}>{r.entry.run_id} ({r.verdict.count})</option>)}
          </select>
          <button type="button" data-testid="verify" onClick={onVerify} disabled={sweeping} className="rounded-[2px] border border-line-strong px-2 py-0.5 text-text-0 hover:bg-bg-2">
            {sweeping ? "Checking..." : "Verify chain"}
          </button>
        </span>
      }
    >
      <p className="text-[12px] text-text-2" data-testid="chain-caption">
        recorded run, {run.entry.scenario ? `scenario ${run.entry.scenario}, ` : ""}read-only evidence bundle. The link between two events shows the first 8 characters of its prev_hash.
      </p>

      {tampered ? (
        <div role="status" data-testid="tamper-label" className="sticky top-0 z-10 mt-2 border border-deny bg-deny-bg px-3 py-2 text-[13px] text-text-0">
          <div className="inline-flex items-center gap-2 text-[16px] font-semibold"><span className="text-deny"><Glyph name="deny" /></span>DEMONSTRATION ON A COPY</div>
          <div className="mt-0.5">event {editedSeq} was edited in memory ({TAMPER_MODES.find((m) => m.key === tampered.mode)?.label.toLowerCase()}). The saved file, its manifest and the original trace are not changed.</div>
        </div>
      ) : null}

      <div className="mt-2 flex flex-wrap items-center gap-3">
        <div aria-live="polite" data-testid="chain-status">
          {sweeping ? (
            <span className="text-[13px] text-text-1">checking links...</span>
          ) : (
            view.verdict.verified && anchor === "match" ? (
              <span className="inline-flex items-center gap-2 text-[18px] font-semibold text-text-0"><span className="text-ok"><Glyph name="ok" /></span><span>VERIFIED</span></span>
            ) : (
              <Verdict verdict={view.verdict} anchor={anchor} />
            )
          )}
        </div>
        {!sweeping && view.verdict.fault ? (
          <span className="text-[13px] text-text-0" data-testid="chain-fault">
            chain broken at seq {view.verdict.fault.seq}: {humanReason(view.verdict.fault.reason, view.verdict.fault.seq)}
            {view.verdict.fault.index !== null && count - view.verdict.fault.index - 1 > 0 ? `; ${count - view.verdict.fault.index - 1} later events are unverified after break` : ""}
          </span>
        ) : null}
        {!sweeping && view.verdict.verified && anchor === "differs" ? (
          <span className="text-[13px] text-text-0" data-testid="chain-anchor">
            every event matches and every link holds, but the head hash {view.verdict.head?.slice(0, 12)} is not the committed {run.entry.head_hash.slice(0, 12)}: this is not the chain that was committed
          </span>
        ) : null}
        {!sweeping && view.verdict.verified && anchor === "match" ? (
          <span className="text-[12px] text-text-2" data-testid="chain-ok-note">all {count} events and links match; head hash {view.verdict.head?.slice(0, 12)} equals the committed manifest. Browser check.</span>
        ) : null}
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2">
        <ReplayControls />
      </div>
      <div className="mt-2 empty:hidden"><ReplayLabel /></div>

      <ChainView events={view.events} verdict={view.verdict} revealed={shownRevealed} limit={limit} openId={openId ?? null} onOpen={setChosen} freshIds={freshIds} anchorDiffers={view.verdict.verified && anchor === "differs"} committedHead={run.entry.head_hash} />

      <section aria-label="Tamper demonstration" className="mt-4 rounded-[4px] border border-line bg-bg-0 p-3" data-testid="tamper-panel">
        <h3 className="text-[13px] font-medium text-text-0">Tamper demonstration</h3>
        <p className="mt-0.5 text-[12px] text-text-2">Edits one event in a COPY held in memory, then runs the same check. The saved file is never changed.</p>
        <div className="mt-2 flex flex-wrap items-end gap-x-4 gap-y-2 text-[13px]">
          <label className="flex flex-col gap-0.5 text-text-1">
            event to edit
            <select data-testid="tamper-index" value={targetIndex} onChange={(e) => setTIndex(Number(e.target.value))} className="rounded-[2px] border border-line-strong bg-bg-1 px-1 py-0.5 font-mono text-text-0">
              {run.verdict.checks.map((c) => <option key={c.index} value={c.index}>seq {c.seq} {run.events[c.index]?.tool ?? ""}</option>)}
            </select>
          </label>
          <fieldset className="flex flex-col gap-0.5">
            <legend className="text-text-1">what the person tampering also does</legend>
            {TAMPER_MODES.map((m) => (
              <label key={m.key} className="flex items-center gap-2 text-text-0">
                <input type="radio" name="tamper-mode" value={m.key} checked={mode === m.key} onChange={() => setMode(m.key)} data-testid={`tamper-mode-${m.key}`} />
                {m.label}
              </label>
            ))}
          </fieldset>
          <div className="flex gap-2">
            <button type="button" data-testid="tamper-go" onClick={() => void onTamper()} disabled={busy} className="rounded-[4px] border border-deny px-3 py-1.5 font-medium text-text-0 hover:bg-deny-bg">
              Try tampering
            </button>
            <button type="button" data-testid="tamper-reset" onClick={onReset} disabled={!tampered} className="rounded-[4px] border border-line-strong px-3 py-1.5 text-text-0 hover:bg-bg-2 disabled:text-text-2">
              Reset
            </button>
          </div>
        </div>
        <p className="mt-2 text-[12px] text-text-1" data-testid="tamper-explain">{TAMPER_MODES.find((m) => m.key === mode)?.explain}</p>
      </section>
    </Panel>
  );
}

// ---- the page section ---------------------------------------------------------------------------------------------------------------

export function TraceChainSection() {
  const q = useEvidence();
  const [rechecking, setRechecking] = useState(false);

  if (q.isError) {
    return (
      <Panel title="Trace chain">
        <p role="alert" className="text-[13px] text-deny" data-testid="evidence-error">{q.error instanceof Error ? q.error.message : "evidence could not be loaded"}</p>
        <p className="text-[12px] text-text-2">Run node scripts/sync-evidence.mjs to copy the example traces into web/public/evidence.</p>
      </Panel>
    );
  }
  if (!q.data) {
    return (
      <div className="space-y-3" aria-busy="true" data-testid="evidence-loading">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-48 w-full" />
      </div>
    );
  }
  if (q.data.runs.length === 0) return <Panel title="Trace chain"><Empty>no recorded runs in web/public/evidence</Empty></Panel>;
  return (
    <div className="space-y-3" data-testid="trace-chain">
      <VerificationSummary
        runs={q.data.runs}
        checkedMs={q.data.checkedMs}
        rechecking={rechecking}
        onRecheck={async () => {
          setRechecking(true);
          await q.refetch();
          setRechecking(false);
        }}
      />
      <ChainPanel runs={q.data.runs} />
    </div>
  );
}
