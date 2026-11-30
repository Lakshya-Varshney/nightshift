// NightShift design tokens, TypeScript mirror of design/tokens.css. Keep the two identical (hex values, scale, durations).
// Components should prefer the CSS variables (var(--ok)); import this file only where JS needs a value (motion, charts, canvas).
// Contrast ratios for these colours are computed in the comment table at the top of tokens.css (node design/contrast.mjs).

export const color = {
  bg0: "#0A0C0F",
  bg1: "#11141A",
  bg2: "#181C24",
  line: "#252B36",
  lineStrong: "#667084",
  text0: "#ECE8E1",
  text1: "#A7ADB8",
  text2: "#8B93A3",
  ok: "#6CC3A6",
  hold: "#E3B04B",
  deny: "#E4624A",
  agent: "#8EA6FF",
  okBg: "#12241F",
  holdBg: "#2A2210",
  denyBg: "#2E1612",
  agentBg: "#1A2038",
  focus: "#8EA6FF",
  operatorBand: "#E3B04B",
  bgSelected: "#1F2531",
  neutralBg: "#161A21",
} as const;

export type StateName = "ok" | "hold" | "deny" | "agent";

export const font = {
  sans: "var(--font-sans)",
  mono: "var(--font-mono)",
  serif: "var(--font-serif)",
} as const;

export const fontSize = { xs: 12, sm: 13, md: 15, lg: 20, xl: 32, hero: 48 } as const;
export const weight = { regular: 400, medium: 500, semibold: 600 } as const;
export const lineHeight = { tight: 1.2, body: 1.5, dense: 1.35 } as const;

export const space = { 0: 0, 1: 4, 2: 8, 3: 12, 4: 16, 5: 24, 6: 32, 7: 48, 8: 64 } as const;
export const radius = { 0: 0, 1: 2, 2: 4, 3: 6, dot: 999 } as const;
export const layout = { railW: 132, bandH: 40, operatorBandH: 28, rowH: 28, rowHComfort: 36 } as const;

export const z = { base: 0, sticky: 10, drawer: 20, overlay: 30, banner: 40, toast: 50 } as const;

// Motion: three durations, two easings, one spring. See design/motion.md.
export const duration = { fast: 120, base: 240, slow: 600 } as const; // ms
export const easing = {
  standard: [0.2, 0, 0, 1],
  emphasized: [0.05, 0.7, 0.1, 1],
} as const;
export const spring = { type: "spring", stiffness: 420, damping: 34, mass: 1 } as const;

/** Highlight shown on a newly arrived trace event row (see motion.md "new trace event"). */
export const highlightMs = 1200; // --dur-highlight

/** Reduced-motion: callers must collapse every duration to 0 and drop the spring. */
export const reducedMotion = { duration: { fast: 0, base: 0, slow: 0 }, spring: null } as const;
