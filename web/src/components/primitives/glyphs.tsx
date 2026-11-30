// One inline-SVG glyph set (design/identity.md 6b): 12px, currentColor, 1.5px stroke, no font glyphs, no emoji.
import type { SVGProps } from "react";

export type GlyphName =
  | "ok"
  | "deny"
  | "hold"
  | "agent"
  | "neutral"
  | "link-match"
  | "link-break"
  | "chevron"
  | "copy"
  | "kill";

const paths: Record<GlyphName, React.ReactNode> = {
  ok: <path d="M2.5 6.5 5 9l4.5-5.5" />,
  deny: <path d="M3 3l6 6M9 3 3 9" />,
  hold: <path d="M4 2.5v7M8 2.5v7" />,
  agent: <path d="M6 2 10 6 6 10 2 6Z" />,
  neutral: <path d="M3 6h6" />,
  "link-match": <path d="M2 6h2.5M7.5 6H10M4.5 4.5v3M7.5 4.5v3" />,
  "link-break": <path d="M2 6h2M8 6h2M5 3.5 7 8.5" />,
  chevron: <path d="m4 2.5 3.5 3.5L4 9.5" />,
  copy: <path d="M4 4h5.5v5.5H4zM2.5 7.5v-5h5" />,
  kill: <path d="M6 1.5v4.5M3.2 3.6a4 4 0 1 0 5.6 0" />,
};

export function Glyph({ name, label, ...rest }: { name: GlyphName; label?: string } & SVGProps<SVGSVGElement>) {
  return (
    <svg
      width={12}
      height={12}
      viewBox="0 0 12 12"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={label ? undefined : true}
      aria-label={label}
      role={label ? "img" : undefined}
      {...rest}
    >
      {paths[name]}
    </svg>
  );
}
