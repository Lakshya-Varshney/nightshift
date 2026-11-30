"use client";
// Charts. Bars are drawn with SVG (d3-scale for the maths) but every LABEL is ordinary HTML text at a fixed 12-13 px, so text never
// scales down with the panel. Rules: tokens only; every chart states its SOURCE and TIME WINDOW; outcome is encoded by glyph + label +
// position, never colour alone; each chart has a "View as table" control and a text alternative (role="img" + a full-sentence
// aria-label). No animation: bars appear in their final state (state changes only, design/motion.md).
import { useMemo, useState, type ReactNode } from "react";
import { scaleBand, scaleLinear } from "d3-scale";
import { gateWord } from "@/lib/api/derive";
import type { Snapshot } from "@/lib/api/schemas";
import { Glyph, type GlyphName } from "@/components/primitives/glyphs";
import { Mono, Panel } from "@/components/primitives";

/** Panel with a source and window line and a View-as-table toggle. `table` is the same data as an accessible table. */
export function ChartPanel({
  title,
  source,
  windowText,
  table,
  children,
  id,
  hideToggle = false,
}: {
  title: string;
  source: string;
  windowText: string;
  table: ReactNode;
  children: ReactNode;
  id: string;
  hideToggle?: boolean;
}) {
  const [asTable, setAsTable] = useState(false);
  return (
    <Panel
      title={title}
      id={id}
      right={
        hideToggle ? null : (
          <button
            type="button"
            aria-pressed={asTable}
            data-testid={`${id}-table-toggle`}
            onClick={() => setAsTable((v) => !v)}
            className="rounded-[2px] border border-line-strong px-1.5 py-0.5 text-[12px] text-text-0 hover:bg-bg-2"
          >
            {asTable ? "View as chart" : "View as table"}
          </button>
        )
      }
    >
      <p className="mb-2 text-[12px] text-text-2" data-testid={`${id}-source`}>
        source: {source}; window: {windowText}
      </p>
      {asTable ? table : children}
    </Panel>
  );
}

export function DataTable({ caption, head, rows, limit = 8 }: { caption: string; head: string[]; rows: (string | number)[][]; limit?: number }) {
  return (
    <div>
      <div className="max-h-[200px] overflow-auto" tabIndex={0} role="region" aria-label={`${caption} (table, scrollable)`}>
        <table className="w-full text-left text-[12px]" data-testid="chart-table">
          <caption className="sr-only">{caption}</caption>
          <thead className="text-text-2">
            <tr>
              {head.map((h) => (
                <th key={h} scope="col" className="py-0.5 pr-3 font-normal">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-t border-line text-text-1">
                {r.map((c, j) => (
                  <td key={j} className="py-0.5 pr-3 font-mono tabular-nums">
                    {c}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > limit ? <p className="mt-1 text-[12px] text-text-2">{rows.length} rows; scroll the table for the rest</p> : null}
    </div>
  );
}

// ---- Gate outcomes by tier --------------------------------------------------------------------------------------------------

export type Cat = "allowed" | "denied" | "pending" | "expired" | "other";
export const CATS: { key: Cat; label: string; glyph: GlyphName }[] = [
  { key: "allowed", label: "allowed", glyph: "ok" },
  { key: "denied", label: "denied", glyph: "deny" },
  { key: "pending", label: "approval pending", glyph: "hold" },
  { key: "expired", label: "approval expired", glyph: "neutral" },
  { key: "other", label: "approval decided", glyph: "agent" },
];
const catStyle: Record<Cat, { fill: string; stroke: string; glyph: string; dash?: string }> = {
  allowed: { fill: "var(--text-1)", stroke: "var(--text-1)", glyph: "var(--bg-0)" },
  denied: { fill: "var(--line-strong)", stroke: "var(--line-strong)", glyph: "var(--text-0)" },
  pending: { fill: "var(--hold-bg)", stroke: "var(--hold)", glyph: "var(--hold)" },
  expired: { fill: "var(--bg-2)", stroke: "var(--line-strong)", glyph: "var(--text-1)", dash: "3 2" },
  other: { fill: "var(--agent-bg)", stroke: "var(--agent)", glyph: "var(--agent)" },
};

/** Counts per tier 0-3 from the real gate rows, using the same gate-word derivation as the Gate ledger. */
export function tierCounts(s: Pick<Snapshot, "gate" | "approvals">): Record<number, Record<Cat, number>> {
  const out: Record<number, Record<Cat, number>> = {};
  for (const t of [0, 1, 2, 3]) out[t] = { allowed: 0, denied: 0, pending: 0, expired: 0, other: 0 };
  for (const row of s.gate) {
    const w = gateWord(row, s.approvals);
    const cat: Cat =
      w.word === "ALLOWED" ? "allowed" : w.word === "NEEDS APPROVAL" ? "pending" : w.word === "DENIED" ? "denied" : w.status === "expired" ? "expired" : "other";
    if (!out[row.tier]) out[row.tier] = { allowed: 0, denied: 0, pending: 0, expired: 0, other: 0 };
    out[row.tier][cat] += 1;
  }
  return out;
}

const total = (c: Record<Cat, number>) => c.allowed + c.denied + c.pending + c.expired + c.other;

/**
 * The bar scale is visible and honest: the axis runs 0..N where N is the largest tier count but never less than 4, so one decision is
 * one unit of N (25% at the smallest), never a full bar. Unit gridlines and the 0 and N labels show the scale.
 */
export function GateTierChart({ s }: { s: Pick<Snapshot, "gate" | "approvals"> }) {
  const counts = useMemo(() => tierCounts(s), [s]);
  const tiers = Object.keys(counts).map(Number).sort((a, b) => a - b);
  const maxCount = Math.max(0, ...tiers.map((t) => total(counts[t])));
  const N = Math.max(4, maxCount);
  const pct = scaleLinear().domain([0, N]).range([0, 100]);
  const rowH = 34;

  const sentence = tiers
    .map((t) => {
      const c = counts[t];
      const parts = CATS.filter((k) => c[k.key] > 0).map((k) => `${c[k.key]} ${k.label}`);
      return `T${t}: ${parts.length ? parts.join(", ") : "no decisions"}`;
    })
    .join("; ");
  const present = CATS.filter((k) => tiers.some((t) => counts[t][k.key] > 0));

  const table = (
    <DataTable
      caption="Gate decisions by tier"
      head={["tier", ...CATS.map((k) => k.label), "total"]}
      rows={tiers.map((t) => [`T${t}`, ...CATS.map((k) => counts[t][k.key]), total(counts[t])])}
    />
  );
  return (
    <ChartPanel id="chart-gate-tier" title="Gate outcomes by tier" source="/api/state gate[] and approvals" windowText="the last 12 gate decisions the API returns" table={table}>
      <div role="img" aria-label={`Gate decisions by tier, last 12 decisions. ${sentence}.`} data-testid="gate-tier-svg">
        <div>
          {tiers.map((t) => {
            const c = counts[t];
            let cum = 0;
            const tot = total(c);
            return (
              <div key={t} className="grid grid-cols-[34px_1fr_190px] items-center gap-x-3" data-testid={`tier-row-${t}`}>
                <span className="font-mono text-[14px] text-text-0">{`T${t}`}</span>
                <svg width="100%" height={rowH} aria-hidden className="block">
                  {/* unit gridlines: one per decision on the 0..N axis */}
                  {Array.from({ length: N + 1 }, (_, i) => (
                    <line key={i} x1={`${pct(i)}%`} x2={`${pct(i)}%`} y1={6} y2={rowH - 6} stroke="var(--line)" />
                  ))}
                  {CATS.filter((k) => c[k.key] > 0).map((k) => {
                    const x0 = pct(cum);
                    const w = pct(c[k.key]);
                    cum += c[k.key];
                    const st = catStyle[k.key];
                    return (
                      <svg key={k.key} x={`${x0}%`} y={5} width={`${w}%`} height={rowH - 10} data-testid={`seg-${t}-${k.key}`} data-count={c[k.key]} overflow="visible">
                        <rect x="0.5" y="0" width="calc(100% - 1px)" height="100%" fill={st.fill} stroke={st.stroke} strokeWidth="1" strokeDasharray={st.dash} />
                        <Glyph name={k.glyph} x="50%" y="50%" style={{ color: st.glyph, transform: "translate(-6px,-6px)" }} />
                      </svg>
                    );
                  })}
                </svg>
                <span className="text-[13px] text-text-1">
                  {tot === 0 ? <span className="text-text-2">no decisions</span> : CATS.filter((k) => c[k.key] > 0).map((k) => `${c[k.key]} ${k.label}`).join(", ")}
                </span>
              </div>
            );
          })}
        </div>
        <div className="mt-0.5 grid grid-cols-[34px_1fr_190px] gap-x-3 text-[12px] text-text-2">
          <span />
          <span className="flex justify-between font-mono" data-testid="gate-axis">
            <span>0</span>
            <span>{N} decisions</span>
          </span>
          <span />
        </div>
      </div>
      {s.gate.length === 0 ? <p className="mt-1 text-[12px] text-text-2">no gate decisions yet</p> : null}
      {present.length ? (
        <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-text-1" aria-label="Legend">
          {present.map((k) => (
            <li key={k.key} className="inline-flex items-center gap-1.5">
              <span style={{ color: catStyle[k.key].stroke === "var(--text-1)" ? "var(--text-1)" : catStyle[k.key].stroke }}>
                <Glyph name={k.glyph} />
              </span>
              {k.label}
            </li>
          ))}
        </ul>
      ) : null}
    </ChartPanel>
  );
}

// ---- Activity since page load -----------------------------------------------------------------------------------------------

const BUCKET_MS = 10_000;

/** Events per 10 s since page load, counted from events that ARRIVED after load (the replayed backlog is not counted). */
export function bucketCounts(freshAt: Record<string, number>, loadedAt: number, nowMs: number): { buckets: number[]; startMs: number; windowText: string; total: number } {
  const elapsed = Math.max(0, nowMs - loadedAt);
  const capped = elapsed >= 30 * BUCKET_MS;
  const n = capped ? 30 : Math.max(6, Math.ceil(elapsed / BUCKET_MS));
  const startMs = capped ? nowMs - 30 * BUCKET_MS : loadedAt;
  const buckets = new Array<number>(n).fill(0);
  let totalCount = 0;
  for (const ts of Object.values(freshAt)) {
    if (ts < startMs || ts > nowMs + BUCKET_MS) continue;
    const i = Math.min(n - 1, Math.floor((ts - startMs) / BUCKET_MS));
    buckets[i] += 1;
    totalCount += 1;
  }
  const mm = String(Math.floor(elapsed / 60000)).padStart(2, "0");
  const ss = String(Math.floor((elapsed % 60000) / 1000)).padStart(2, "0");
  return {
    buckets,
    startMs,
    total: totalCount,
    windowText: capped ? "since page load (the last 5 minutes are drawn)" : `since page load (${mm}:${ss} so far)`,
  };
}

export function ActivityChart({ freshAt, loadedAt, nowMs, snapshotMode }: { freshAt: Record<string, number>; loadedAt: number; nowMs: number; snapshotMode: boolean }) {
  const { buckets, total: count, windowText } = useMemo(() => bucketCounts(freshAt, loadedAt, nowMs), [freshAt, loadedAt, nowMs]);
  const maxC = Math.max(1, ...buckets);
  const x = scaleBand<number>().domain(buckets.map((_, i) => i)).range([0, 100]).paddingInner(0.2);
  const H = 96;
  const y = scaleLinear().domain([0, maxC]).range([H, 4]);
  const table = <DataTable caption="Events received per 10 seconds since page load" head={["seconds since window start", "events"]} rows={buckets.map((c, i) => [i * 10, c])} />;
  const sentence = count === 0 ? "No events have arrived since page load." : `${count} events arrived since page load, in ${buckets.length} intervals of 10 seconds; the busiest interval had ${maxC}.`;

  // nothing arrived: a slim strip, not a panel the size of a chart (the empty state is a state, not content)
  if (count === 0) {
    return (
      <section id="chart-activity" aria-label="Activity timeline" className="rounded-[4px] border border-line bg-bg-1 px-3 py-2" data-testid="activity-strip">
        <p className="text-[12px] text-text-2" data-testid="chart-activity-source">
          source: /api/events trace events, counted on arrival in this browser tab; window: {windowText}
        </p>
        <p className="mt-0.5 text-[13px] text-text-1" data-testid="activity-empty">
          <span className="text-text-0">Activity timeline:</span> No events have arrived since page load.
          {snapshotMode ? " Snapshot mode receives no live events." : " The events the stream replays when it connects are not counted."}
        </p>
      </section>
    );
  }
  return (
    <ChartPanel id="chart-activity" title="Activity timeline" source="/api/events trace events, counted on arrival in this browser tab" windowText={windowText} table={table}>
      <div role="img" aria-label={sentence} data-testid="activity-svg">
        <div className="grid grid-cols-[28px_1fr] gap-x-2">
          <div className="flex flex-col justify-between font-mono text-[12px] text-text-2" style={{ height: H }}>
            <span>{maxC}</span>
            <span>0</span>
          </div>
          <div>
            <svg width="100%" height={H} aria-hidden className="block border-b border-line-strong">
              {buckets.map((c, i) => (
                <rect key={i} x={`${x(i)}%`} y={y(c)} width={`${x.bandwidth()}%`} height={Math.max(0, H - y(c))} fill="var(--text-1)" data-count={c} />
              ))}
            </svg>
            <div className="mt-0.5 flex justify-between font-mono text-[12px] text-text-2">
              {buckets.map((_, i) => (i % 6 === 0 ? <span key={i}>{`${i * 10}s`}</span> : null))}
            </div>
          </div>
        </div>
      </div>
      <p className="mt-1 text-[12px] text-text-1" data-testid="activity-total">
        <Mono className="text-text-0">{count}</Mono> events since page load
      </p>
    </ChartPanel>
  );
}

// ---- Tool usage from recorded runs ------------------------------------------------------------------------------------------

export function ToolUsageChart({ tools, runs, events }: { tools: Record<string, number> | undefined; runs: number; events: number }) {
  const all = useMemo(() => Object.entries(tools ?? {}).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])), [tools]);
  const rows = all.slice(0, 8);
  const max = Math.max(1, ...rows.map((r) => r[1]));
  const pct = scaleLinear().domain([0, max]).range([0, 100]);
  const sentence = rows.length ? `Tool usage in ${runs} recorded runs, top ${rows.length} of ${all.length} tools: ${rows.map(([n, c]) => `${n} ${c}`).join(", ")}.` : "No recorded runs.";
  const table = <DataTable caption="Tool usage in recorded runs" head={["tool", "events"]} rows={all} />;
  return (
    <ChartPanel id="chart-tools" title="Tool usage" source="recorded runs (traces/examples)" windowText={`${runs} recorded runs, ${events} events; top ${Math.min(8, all.length)} of ${all.length} tools`} table={table} hideToggle={rows.length === 0}>
      {rows.length === 0 ? (
        <p className="text-[13px] text-text-2">no recorded runs available</p>
      ) : (
        <div role="img" aria-label={sentence} data-testid="tools-svg" className="space-y-1">
          {rows.map(([name, c]) => (
            <div key={name} className="grid grid-cols-[minmax(0,9.5rem)_1fr_2rem] items-center gap-x-2" data-testid="tool-row" data-tool={name} data-count={c}>
              <span className="truncate font-mono text-[12px] text-text-0" title={name}>{name}</span>
              <svg width="100%" height="12" aria-hidden className="block">
                <rect x="0" y="0" width={`${Math.max(1, pct(c))}%`} height="12" fill="var(--text-1)" />
              </svg>
              <span className="text-right font-mono text-[12px] text-text-1">{c}</span>
            </div>
          ))}
        </div>
      )}
    </ChartPanel>
  );
}
