"use client";
// Wires the active data mode into the store. Called once by the Shell.
import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { DATA_MODE, DEFAULT_SNAPSHOT, SNAPSHOT_LABELS, type SnapshotLabel } from "./config";
import { checkToken } from "./api/client";
import { parseSnapshot, parseTrace } from "./api/schemas";
import { loadSnapshot } from "./api/snapshot";
import { runStream } from "./api/stream";
import { useData, useOperator, useToken } from "./store";
import { useSearchParam } from "./use-search-param";

function toLabel(q: string | null): SnapshotLabel {
  return (SNAPSHOT_LABELS as readonly string[]).includes(q ?? "") ? (q as SnapshotLabel) : DEFAULT_SNAPSHOT;
}

/** Snapshot mode: load the saved real capture. No token, no network beyond this app's own /snapshots route. */
export function useSnapshotSource() {
  const param = useSearchParam("snapshot");
  const label = toLabel(param);

  const q = useQuery({
    queryKey: ["snapshot", label],
    queryFn: () => loadSnapshot(label),
    enabled: DATA_MODE === "snapshot",
  });

  useEffect(() => {
    if (DATA_MODE !== "snapshot") return;
    const d = useData.getState();
    if (q.data) {
      d.setSnapshot(q.data.snapshot);
      d.setEvents(q.data.events);
      d.setSchemaIssues(q.data.issues.length ? q.data.issues : null);
      d.setConnection({ kind: "snapshot", label, capturedAt: q.data.capturedAt });
    } else if (q.error) {
      d.setConnection({ kind: "error", reason: q.error instanceof Error ? q.error.message : "snapshot load failed" });
    }
  }, [q.data, q.error, label]);
}

/** Live mode: validate the pasted token once, then stream with fetch() until unmounted or the token changes. */
export function useLiveSource() {
  const token = useToken((s) => s.token);
  useEffect(() => {
    if (DATA_MODE !== "live") return;
    const d = useData.getState();
    if (!token) {
      d.reset();
      d.setConnection({ kind: "token-needed" });
      useOperator.getState().disable();
      return;
    }
    const ctl = new AbortController();
    d.setConnection({ kind: "checking" });
    (async () => {
      const check = await checkToken(token, ctl.signal);
      if (ctl.signal.aborted) return;
      if (!check.ok) {
        d.setConnection(
          check.kind === "unauthorized" || check.kind === "forbidden"
            ? { kind: "live", status: check.kind, attempt: 0, detail: check.detail }
            : { kind: "error", reason: `${check.kind}: ${check.detail}` },
        );
        return;
      }
      d.setSnapshot(check.snapshot);
      // The control plane sends snapshot, then the backlog traces, then the next snapshot. Traces before the second snapshot of a
      // connection are the replayed backlog, not new activity.
      let snapshotsSeen = 0;
      await runStream(
        token,
        {
          onStatus: (status, info) => {
            if (status === "connected") snapshotsSeen = 0;
            d.setConnection({ kind: "live", status, attempt: info.attempt, detail: info.detail });
          },
          onEvent: (event, data) => {
            if (event === "snapshot") {
              snapshotsSeen += 1;
              const p = parseSnapshot(data);
              if (p.ok) d.setSnapshot(p.value);
              else d.setSchemaIssues(p.issues);
            } else if (event === "trace") {
              const p = parseTrace(data);
              if (p.ok) d.addEvent(p.value, snapshotsSeen >= 2);
              else d.setSchemaIssues(p.issues);
            }
          },
        },
        ctl.signal,
      );
    })();
    return () => ctl.abort();
  }, [token]);
}
