"use client";
// Operator mode (design/identity.md section 6): store + toggle + persistent banner. The write controls (kill, unkill, approve,
// deny) live in operator-actions.tsx; canWrite() is the gate each must pass. Off at load, never persisted, live mode only,
// typed by and reason required, and it turns itself off after 5 idle minutes.
import { useEffect, useState } from "react";
import { DATA_MODE, OPERATOR_IDLE_MS, OPERATOR_WARN_MS } from "@/lib/config";
import { canWrite, useOperator, useToken } from "@/lib/store";
import { Glyph } from "@/components/primitives/glyphs";
import { OperatorActionRow } from "@/components/shell/operator-actions";

/** Rendered only in live mode with a token; in snapshot mode this component returns null and no code path enables it. */
export function OperatorToggle() {
  const token = useToken((s) => s.token);
  const enabled = useOperator((s) => s.enabled);
  if (DATA_MODE !== "live" || !token) return null;
  return (
    <div className="border-t border-line p-3">
      <button
        type="button"
        data-testid="operator-toggle"
        aria-pressed={enabled}
        className="w-full rounded-[4px] border border-line-strong px-2 py-1.5 text-left text-[13px] text-text-0 hover:bg-bg-2"
        onClick={() => (enabled ? useOperator.getState().disable() : useOperator.getState().enable(token))}
      >
        Operator mode: {enabled ? "ON" : "off"}
      </button>
      <p className="mt-1 text-[12px] text-text-2">Read-only unless on. On: kill, unkill, approve and deny act on the real control plane.</p>
    </div>
  );
}

export function OperatorBanner() {
  const enabled = useOperator((s) => s.enabled);
  const by = useOperator((s) => s.by);
  const reason = useOperator((s) => s.reason);
  const lastActivity = useOperator((s) => s.lastActivityMs);
  const [left, setLeft] = useState(OPERATOR_IDLE_MS);

  useEffect(() => {
    if (!enabled) return;
    const touch = () => useOperator.getState().touch();
    window.addEventListener("pointerdown", touch);
    window.addEventListener("keydown", touch);
    const t = setInterval(() => {
      const remain = OPERATOR_IDLE_MS - (Date.now() - useOperator.getState().lastActivityMs);
      setLeft(remain);
      if (remain <= 0) useOperator.getState().disable();
    }, 1000);
    return () => {
      window.removeEventListener("pointerdown", touch);
      window.removeEventListener("keydown", touch);
      clearInterval(t);
    };
  }, [enabled, lastActivity]);

  if (DATA_MODE !== "live" || !enabled) return null;
  const ready = canWrite({ enabled, by, reason });
  return (
    <div
      role="alert"
      data-testid="operator-banner"
      className="flex flex-wrap items-center gap-x-4 gap-y-1 bg-operator px-4 py-1 text-[13px] font-medium text-bg-0"
      style={{ minHeight: "var(--operator-band-h)" }}
    >
      <span className="inline-flex items-center gap-1.5">
        <Glyph name="hold" />
        OPERATOR MODE: approve, deny, kill and unkill act on the real control plane
      </span>
      <label className="inline-flex items-center gap-1 font-normal">
        by
        <input
          aria-label="Operator name (by)"
          autoComplete="off"
          className="w-28 rounded-[2px] border border-bg-0 bg-transparent px-1 text-bg-0 placeholder:text-bg-0/70"
          value={by}
          onChange={(e) => useOperator.getState().setBy(e.target.value)}
        />
      </label>
      <label className="inline-flex items-center gap-1 font-normal">
        reason
        <input
          aria-label="Operator reason"
          autoComplete="off"
          className="w-56 rounded-[2px] border border-bg-0 bg-transparent px-1 text-bg-0 placeholder:text-bg-0/70"
          value={reason}
          onChange={(e) => useOperator.getState().setReason(e.target.value)}
        />
      </label>
      <span data-testid="operator-ready" className="font-normal">
        {ready ? "by and reason entered: actions are enabled" : "type by and reason before any action"}
      </span>
      <OperatorActionRow />
      {left <= OPERATOR_WARN_MS ? <span className="font-normal">turns off in {Math.max(0, Math.ceil(left / 1000))} s</span> : null}
      <button
        type="button"
        className="ml-auto rounded-[2px] border border-bg-0 px-2 font-normal hover:bg-bg-0 hover:text-operator"
        onClick={() => useOperator.getState().disable()}
      >
        Turn off
      </button>
    </div>
  );
}
