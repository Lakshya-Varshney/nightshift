"use client";
// The write controls (kill, unkill, approve, deny). They exist only while Operator mode is on in live mode, and each one is
// enabled only when canWrite() is true (a typed "by" and a typed reason). Kill, approve and unkill take a second click to
// confirm. Every request goes through postAction() in lib/api/client.ts and its result is shown as plain text.
import { useEffect, useRef, useState } from "react";
import { describeResult, postAction, type WriteAction } from "@/lib/api/client";
import { DATA_MODE } from "@/lib/config";
import { canWrite, useData, useOperator, useToken } from "@/lib/store";

const CONFIRM_WINDOW_MS = 8000;

/** Sends one action and records its result. Returns null when Operator mode is off or the fields are not typed. */
export function useRunAction(): ((make: (by: string, reason: string) => WriteAction) => Promise<void>) | null {
  const token = useToken((s) => s.token);
  const enabled = useOperator((s) => s.enabled);
  const by = useOperator((s) => s.by);
  const reason = useOperator((s) => s.reason);
  const busy = useOperator((s) => s.busy);
  if (DATA_MODE !== "live" || !token || busy || !canWrite({ enabled, by, reason })) return null;
  return async (make) => {
    const action = make(by.trim(), reason.trim());
    useOperator.getState().setBusy(true);
    const r = await postAction(token, action);
    useOperator.getState().setResult(r.ok, describeResult(action, r));
  };
}

/** A button that must be clicked twice within a few seconds. The first click only arms it. */
function ConfirmButton(props: {
  label: string;
  confirmLabel: string;
  testId: string;
  tone: "danger" | "neutral";
  onConfirm: () => void;
  disabled: boolean;
}) {
  const [armedRaw, setArmed] = useState(false);
  const armed = armedRaw && !props.disabled; // a disabled button is never armed, so a stale arm cannot fire later
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const base = "rounded-[2px] border px-2 py-0.5 text-[13px] font-medium disabled:cursor-not-allowed disabled:opacity-50";
  const tone =
    props.tone === "danger"
      ? armed ? "border-bg-0 bg-deny text-bg-0" : "border-bg-0 bg-bg-0 text-deny hover:bg-deny hover:text-bg-0"
      : armed ? "border-bg-0 bg-bg-0 text-text-0" : "border-bg-0 bg-bg-0 text-operator hover:text-text-0";
  return (
    <span className="inline-flex items-center gap-1">
      <button
        type="button"
        data-testid={props.testId}
        data-armed={armed ? "true" : "false"}
        disabled={props.disabled}
        className={`${base} ${tone}`}
        onClick={() => {
          if (!armed) {
            setArmed(true);
            timer.current = setTimeout(() => setArmed(false), CONFIRM_WINDOW_MS);
            return;
          }
          if (timer.current) clearTimeout(timer.current);
          setArmed(false);
          props.onConfirm();
        }}
      >
        {armed ? props.confirmLabel : props.label}
      </button>
      {armed ? (
        <button
          type="button"
          className="rounded-[2px] border border-bg-0 px-1.5 py-0.5 text-[12px] font-normal hover:bg-bg-0 hover:text-operator"
          onClick={() => { if (timer.current) clearTimeout(timer.current); setArmed(false); }}
        >
          cancel
        </button>
      ) : null}
    </span>
  );
}

/** Inside the Operator banner: kill and unkill, plus the last result. */
export function OperatorActionRow() {
  const run = useRunAction();
  const killed = useData((s) => s.snapshot?.kill.killed ?? false);
  const busy = useOperator((s) => s.busy);
  const last = useOperator((s) => s.lastResult);
  return (
    <>
      <ConfirmButton
        label="Kill"
        confirmLabel="Confirm kill: stop everything"
        testId="op-kill"
        tone="danger"
        disabled={!run || killed}
        onConfirm={() => run?.((by, reason) => ({ kind: "kill", by, reason }))}
      />
      <ConfirmButton
        label="Unkill"
        confirmLabel="Confirm unkill"
        testId="op-unkill"
        tone="neutral"
        disabled={!run || !killed}
        onConfirm={() => run?.((by, reason) => ({ kind: "unkill", by, reason }))}
      />
      <span role="status" aria-live="polite" data-testid="op-result" className="font-normal">
        {busy ? "sending..." : last ? `${last.ok ? "" : "FAILED: "}${last.text}` : ""}
      </span>
    </>
  );
}

/** Under a pending approval card: approve (confirmed) and deny. Renders nothing unless Operator mode is on. */
export function ApprovalActions({ id }: { id: string }) {
  const enabled = useOperator((s) => s.enabled);
  const run = useRunAction();
  if (DATA_MODE !== "live" || !enabled) return null;
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-2" data-testid="approval-actions">
      <ConfirmButton
        label="Approve and run"
        confirmLabel="Confirm: approve and run this action"
        testId="op-approve"
        tone="neutral"
        disabled={!run}
        onConfirm={() => run?.((by, reason) => ({ kind: "approve", id, by, note: reason }))}
      />
      <ConfirmButton
        label="Deny"
        confirmLabel="Confirm deny"
        testId="op-deny"
        tone="neutral"
        disabled={!run}
        onConfirm={() => run?.((by, reason) => ({ kind: "deny", id, by, note: reason }))}
      />
      <span className="text-[12px] text-text-2">
        {run ? "acts as the person named in the Operator bar, with the reason typed there" : "type by and reason in the Operator bar first"}
      </span>
    </div>
  );
}
