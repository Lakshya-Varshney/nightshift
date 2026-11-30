"use client";
// Token-gate state (design/identity.md section 5). The token is typed or pasted into an IN-MEMORY field for this page
// session. It is not stored anywhere, not in the URL, not in a NEXT_PUBLIC_* variable, not in the bundle.
import { useState } from "react";
import { useData, useToken } from "@/lib/store";
import { Panel } from "@/components/primitives";

export function TokenGate() {
  const conn = useData((s) => s.connection);
  const setToken = useToken((s) => s.setToken);
  const [value, setValue] = useState("");

  const problem =
    conn.kind === "live" && conn.status === "unauthorized"
      ? "token missing or wrong"
      : conn.kind === "live" && conn.status === "forbidden"
        ? "host or origin refused"
        : conn.kind === "error"
          ? conn.reason
          : null;

  return (
    <div className="mx-auto max-w-xl p-6" data-testid="token-gate">
      <Panel title="Control-plane token needed">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (value.trim()) setToken(value.trim());
            setValue("");
          }}
          className="space-y-3"
        >
          <p className="text-[13px] text-text-1">
            Live mode reads the control plane through this app&apos;s proxy. Paste the token the control service printed once at start
            (<span className="font-mono text-[12px]">docker compose logs control</span>). It is kept in memory for this page only and is gone on reload.
          </p>
          {problem ? (
            <p role="alert" className="text-[13px] font-medium text-deny" data-testid="token-problem">
              {problem}
            </p>
          ) : null}
          <label className="block text-[13px] text-text-1">
            Token
            <input
              type="password"
              name="ns-token-field"
              autoComplete="off"
              spellCheck={false}
              data-testid="token-input"
              className="mt-1 block w-full rounded-[4px] border border-line-strong bg-bg-0 px-2 py-1.5 font-mono text-[13px] text-text-0"
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
          </label>
          <button
            type="submit"
            data-testid="token-submit"
            className="rounded-[4px] border border-line-strong px-3 py-1.5 text-[13px] font-medium text-text-0 hover:bg-bg-2"
          >
            Connect read-only
          </button>
        </form>
      </Panel>
    </div>
  );
}
