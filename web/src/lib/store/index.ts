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
  connection: Connection;
  setSnapshot: (s: Snapshot) => void;
  addEvent: (e: TraceEvent) => void;
  setEvents: (e: TraceEvent[]) => void;
  setSchemaIssues: (i: string[] | null) => void;
  setConnection: (c: Connection) => void;
  reset: () => void;
};

export const useData = create<DataState>((set) => ({
  snapshot: null,
  events: [],
  schemaIssues: null,
  lastSnapshotAtMs: null,
  connection: DATA_MODE === "live" ? { kind: "token-needed" } : { kind: "snapshot", label: "", capturedAt: null },
  setSnapshot: (snapshot) => set({ snapshot, lastSnapshotAtMs: Date.now(), schemaIssues: null }),
  addEvent: (e) =>
    set((s) => {
      if (s.events.some((x) => x.id === e.id)) return s;
      const next = [...s.events, e];
      return { events: next.length > MAX_EVENTS ? next.slice(next.length - MAX_EVENTS) : next };
    }),
  setEvents: (events) => set({ events }),
  setSchemaIssues: (schemaIssues) => set({ schemaIssues }),
  setConnection: (connection) => set({ connection }),
  reset: () => set({ snapshot: null, events: [], schemaIssues: null, lastSnapshotAtMs: null }),
}));

/** The control-plane token, in memory only. Never read from env, URL, storage or cookies. */
type TokenState = { token: string | null; setToken: (t: string) => void; clearToken: () => void };
export const useToken = create<TokenState>((set) => ({
  token: null,
  setToken: (token) => set({ token }),
  clearToken: () => set({ token: null }),
}));

/**
 * Operator mode. Off at every load, never persisted, live mode only. This phase has the store and the banner only:
 * there are NO write controls yet (their response shapes have not been observed). `canWrite` is what a future write
 * button must check before it can be enabled.
 */
type OperatorState = {
  enabled: boolean;
  by: string;
  reason: string;
  lastActivityMs: number;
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
  enable: (token) => {
    if (DATA_MODE !== "live" || !token) return false; // live mode with a token only
    set({ enabled: true, lastActivityMs: Date.now() });
    return true;
  },
  disable: () => set({ enabled: false, by: "", reason: "" }),
  setBy: (by) => set({ by, lastActivityMs: Date.now() }),
  setReason: (reason) => set({ reason, lastActivityMs: Date.now() }),
  touch: () => set({ lastActivityMs: Date.now() }),
}));

/** True only when Operator mode is on in live mode and both typed fields are non-empty. */
export function canWrite(s: Pick<OperatorState, "enabled" | "by" | "reason">): boolean {
  return DATA_MODE === "live" && s.enabled && s.by.trim().length > 0 && s.reason.trim().length > 0;
}

type UiState = { paletteOpen: boolean; setPaletteOpen: (o: boolean) => void };
export const useUi = create<UiState>((set) => ({ paletteOpen: false, setPaletteOpen: (paletteOpen) => set({ paletteOpen }) }));
