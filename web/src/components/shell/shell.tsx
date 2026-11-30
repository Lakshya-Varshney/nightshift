"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, type ReactNode } from "react";
import { DATA_MODE } from "@/lib/config";
import { ROUTES } from "@/lib/routes";
import { useData, useUi } from "@/lib/store";
import { useLiveSource, useSnapshotSource } from "@/lib/use-data-source";
import { useTick } from "@/lib/use-tick";
import { ageText } from "@/lib/api/derive";
import { KeyHint } from "@/components/primitives";
import { CommandPalette } from "./command-palette";
import { ReplayDriver } from "@/components/timeline";
import { OperatorBanner, OperatorToggle } from "./operator";
import { StateBand } from "./state-band";
import { TokenGate } from "./token-gate";
import { cn } from "@/lib/utils";

function isTyping(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  return !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
}

/** Ctrl+K opens the palette. `g` then a letter navigates. Single keys are inert while any input has focus (identity 6a). */
function useShortcuts() {
  const router = useRouter();
  const gAt = useRef(0);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        const u = useUi.getState();
        u.setPaletteOpen(!u.paletteOpen);
        return;
      }
      if (isTyping(e.target) || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "g") {
        gAt.current = Date.now();
        return;
      }
      if (Date.now() - gAt.current < 1200) {
        const r = ROUTES.find((x) => x.key === e.key);
        if (r) {
          gAt.current = 0;
          router.push(r.href);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [router]);
}

function Notices() {
  const conn = useData((s) => s.connection);
  const issues = useData((s) => s.schemaIssues);
  const lastAt = useData((s) => s.lastSnapshotAtMs);
  const now = useTick();
  const lines: { key: string; tone: "hold" | "deny" | "plain"; text: string }[] = [];

  if (conn.kind === "live" && (conn.status === "reconnecting" || conn.status === "ended")) {
    const age = lastAt ? ageText((now - lastAt) / 1000) : "none";
    lines.push({
      key: "lost",
      tone: "hold",
      text: `stream ${conn.status === "ended" ? "ended, reconnecting" : "lost"}${conn.attempt ? ` (reconnect attempt ${conn.attempt})` : ""}; last snapshot ${age}`,
    });
  }
  if (conn.kind === "error" && DATA_MODE === "snapshot") {
    lines.push({ key: "err", tone: "deny", text: `snapshot unavailable: ${conn.reason}. Capture one with: node scripts/capture-snapshots.mjs capture --label incident` });
  }
  if (issues?.length) {
    lines.push({ key: "schema", tone: "hold", text: `a message did not match the expected shape; last good data is kept (${issues[0]})` });
  }
  if (!lines.length) return null;
  return (
    <div className="space-y-px" data-testid="notices">
      {lines.map((l) => (
        <p key={l.key} role={l.tone === "deny" ? "alert" : "status"} className={cn("px-4 py-1 text-[13px] text-text-0", l.tone === "hold" ? "bg-hold-bg" : "bg-deny-bg")}>
          {l.text}
        </p>
      ))}
    </div>
  );
}

function Rail() {
  const path = usePathname();
  return (
    <nav aria-label="Screens" className="flex flex-col border-line bg-bg-1 max-lg:border-b lg:min-h-screen lg:border-r">
      <div className="px-3 py-3 max-lg:hidden">
        <div className="font-serif text-[20px] italic leading-none text-text-0">NightShift</div>
        <div className="mt-1 text-[12px] text-text-2">on-call console</div>
      </div>
      <ul className="flex gap-px p-1 max-lg:overflow-x-auto lg:flex-col">
        {ROUTES.map((r) => {
          const active = r.href === "/" ? path === "/" : path.startsWith(r.href);
          return (
            <li key={r.href}>
              <Link
                href={r.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center justify-between gap-2 border-l-2 px-2.5 py-1.5 text-[13px] hover:bg-bg-2",
                  active ? "border-agent text-text-0" : "border-transparent text-text-1",
                )}
              >
                <span className="whitespace-nowrap">{r.label}</span>
                <span className="max-lg:hidden">
                  <KeyHint>g {r.key}</KeyHint>
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
      <div className="mt-auto">
        <div className="px-3 pb-2 text-[12px] text-text-2 max-lg:hidden">
          <KeyHint>Ctrl K</KeyHint> palette
        </div>
        <OperatorToggle />
      </div>
    </nav>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  useSnapshotSource();
  useLiveSource();
  useShortcuts();
  const conn = useData((s) => s.connection);
  const gated =
    DATA_MODE === "live" && (conn.kind === "token-needed" || (conn.kind === "live" && (conn.status === "unauthorized" || conn.status === "forbidden")));

  return (
    <div className="lg:grid lg:grid-cols-[var(--rail-w)_1fr]">
      <Rail />
      <div className="min-w-0">
        <StateBand />
        <OperatorBanner />
        <Notices />
        <main className="p-4">{gated ? <TokenGate /> : children}</main>
      </div>
      <CommandPalette />
      <ReplayDriver />
    </div>
  );
}
