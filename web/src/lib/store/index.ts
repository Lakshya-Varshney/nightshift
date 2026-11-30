"use client";
// Client state. NOTHING here is persisted: no zustand `persist`, no localStorage, no sessionStorage, no cookies.
// The control-plane token and the Operator-mode flag live in memory only and are gone on reload (by design).
import { create } from "zustand";
import { DATA_MODE, MAX_EVENTS } from "../config";
import type { Snapshot, TraceEvent } from "../api/schemas";
import type { StreamStatus } from "../api/stream";

export type Connection =
  | { kind: "snapshot"; label: string; capturedAt: string | null }
  | { kind: "token-needed" }
  | { kind: "checking" }
  | { kind: "live"; status: StreamStatus; attempt: number; detail?: string }
  | { kind: "error"; reason: string };

type DataState = {
  snapshot: Snapshot | null;
  events: TraceEvent[];
  /** Schema problems from the last rejected message; the last good data stays on screen. */
  schemaIssues: string[] | null;
  /** Wall-clock ms of the last snapshot received (live) for the "last snapshot N s ago" text. */
  lastSnapshotAtMs: number | null;
  /** wall-clock ms at which each event arrived AFTER the first load (absent = loaded with the page, so it does not animate) */
  freshAt: Record<string, number>;
  connection: Connection;
  setSnapshot: (s: Snapshot) => void;
  /** `fresh` false = part of the backlog the stream replays on connect: shown, but not counted as new activity and not animated */
  addEvent: (e: TraceEvent, fresh?: boolean) => void;
  setEvents: (e: TraceEvent[]) => void;
  setSchemaIssues: (i: string[] | null) => void;
  setConnection: (c: Connection) => void;
  reset: () => void;
};

/** Wall-clock ms when this page's scripts started: the start of the "since page load" window. */
export const PAGE_LOADED_AT = typeof window === "undefined" ? 0 : Date.now();

export const useData = create<DataState>((set) => ({
  snapshot: null,
  events: [],
  schemaIssues: null,
  lastSnapshotAtMs: null,
  freshAt: {},
  connection: DATA_MODE === "live" ? { kind: "token-needed" } : { kind: "snapshot", label: "", capturedAt: null },
  setSnapshot: (snapshot) => set({ snapshot, lastSnapshotAtMs: Date.now(), schemaIssues: null }),
  addEvent: (e, fresh = true) =>
    set((s) => {
      if (s.events.some((x) => x.id === e.id)) return s;
      const next = [...s.events, e];
      return { events: next.length > MAX_EVENTS ? next.slice(next.length - MAX_EVENTS) : next, freshAt: fresh ? { ...s.freshAt, [e.id]: Date.now() } : s.freshAt };
    }),
  setEvents: (events) => set({ events, freshAt: {} }),
  setSchemaIssues: (schemaIssues) => set({ schemaIssues }),
  setConnection: (connection) => set({ connection }),
  reset: () => set({ snapshot: null, events: [], schemaIssues: null, lastSnapshotAtMs: null, freshAt: {} }),
}));

/** The control-plane token, in memory only. Never read from env, URL, storage or cookies. */
type TokenState = { token: string | null; setToken: (t: string) => void; clearToken: () => void };
export const useToken = create<TokenState>((set) => ({
  token: null,
  setToken: (token) => set({ token }),
  clearToken: () => set({ token: null }),
}));

/**
 * Operator mode. Off at every load, never persisted, live mode only. Every write button (kill, unkill, approve, deny) is
 * rendered and enabled only when `canWrite` is true, and sends through postAction() in lib/api/client.ts. `lastResult` is
 * the plain sentence for the last action (text only, never HTML); `busy` blocks a second click while one is in flight.
 */
type OperatorState = {
  enabled: boolean;
  by: string;
  reason: string;
  lastActivityMs: number;
  busy: boolean;
  lastResult: { ok: boolean; text: string; atMs: number } | null;
  setBusy: (v: boolean) => void;
  setResult: (ok: boolean, text: string) => void;
  enable: (token: string | null) => boolean;
  disable: () => void;
  setBy: (v: string) => void;
  setReason: (v: string) => void;
  touch: () => void;
};

export const useOperator = create<OperatorState>((set) => ({
  enabled: false,
  by: "",
  reason: "",
  lastActivityMs: 0,
  busy: false,
  lastResult: null,
  setBusy: (busy) => set({ busy, lastActivityMs: Date.now() }),
  setResult: (ok, text) => set({ lastResult: { ok, text, atMs: Date.now() }, busy: false, lastActivityMs: Date.now() }),
  enable: (token) => {
    if (DATA_MODE !== "live" || !token) return false; // live mode with a token only
    set({ enabled: true, lastActivityMs: Date.now() });
    return true;
  },
  disable: () => set({ enabled: false, by: "", reason: "", busy: false, lastResult: null }),
  setBy: (by) => set({ by, lastActivityMs: Date.now() }),
  setReason: (reason) => set({ reason, lastActivityMs: Date.now() }),
  touch: () => set({ lastActivityMs: Date.now() }),
}));

/** True only when Operator mode is on in live mode and both typed fields are non-empty. */
export function canWrite(s: Pick<OperatorState, "enabled" | "by" | "reason">): boolean {
  return DATA_MODE === "live" && s.enabled && s.by.trim().length > 0 && s.reason.trim().length > 0;
}

/**
 * Replay of a SAVED example run (traces/examples). Entirely separate from live data: starting a replay never touches the live
 * stream, the snapshot or any control-plane endpoint. Steps are paced by a client clock, not real time.
 */
export type ReplaySpeed = 1 | 2 | 4;
type ReplayState = {
  active: boolean;
  file: string | null;
  runId: string | null;
  events: TraceEvent[];
  pos: number; // number of events revealed
  playing: boolean;
  speed: ReplaySpeed;
  revealedAt: Record<string, number>;
  start: (file: string, events: TraceEvent[]) => void;
  play: () => void;
  pause: () => void;
  setSpeed: (s: ReplaySpeed) => void;
  seek: (n: number) => void;
  step: () => void;
  exit: () => void;
};

const REPLAY_IDLE = { active: false, file: null, runId: null, events: [], pos: 0, playing: false, revealedAt: {} } as const;

export const useReplay = create<ReplayState>((set, get) => ({
  ...REPLAY_IDLE,
  events: [],
  speed: 1,
  start: (file, events) => set({ active: true, file, runId: events[0]?.run_id ?? null, events, pos: 0, playing: true, revealedAt: {} }),
  play: () => set((s) => ({ playing: s.pos >= s.events.length ? false : true, pos: s.pos >= s.events.length ? 0 : s.pos, revealedAt: s.pos >= s.events.length ? {} : s.revealedAt })),
  pause: () => set({ playing: false }),
  setSpeed: (speed) => set({ speed }),
  seek: (n) => set((s) => ({ pos: Math.max(0, Math.min(s.events.length, n)), playing: false, revealedAt: {} })),
  step: () => {
    const s = get();
    if (s.pos >= s.events.length) return set({ playing: false });
    const e = s.events[s.pos];
    set({ pos: s.pos + 1, revealedAt: { ...s.revealedAt, [e.id]: Date.now() }, playing: s.pos + 1 < s.events.length });
  },
  exit: () => set({ ...REPLAY_IDLE, events: [] }),
}));

type UiState = { paletteOpen: boolean; setPaletteOpen: (o: boolean) => void };
export const useUi = create<UiState>((set) => ({ paletteOpen: false, setPaletteOpen: (paletteOpen) => set({ paletteOpen }) }));
