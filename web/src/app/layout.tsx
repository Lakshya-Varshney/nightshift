import type { Metadata, Viewport } from "next";
// Self-hosted fonts (Fontsource): bundled by the build, no network at build or run time.
import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "@fontsource/instrument-serif/400-italic.css";
import "./globals.css";
import { color } from "../../../design/tokens"; // design/tokens.ts: the same palette as design/tokens.css
import { Providers } from "@/components/shell/providers";
import { Shell } from "@/components/shell/shell";

// Icons come from the App Router file conventions in this folder: favicon.ico, icon.svg, icon1.png (32x32), apple-icon.png (180x180).
// They are generated from one definition by scripts/generate-icons.mjs.
export const metadata: Metadata = {
  title: { default: "NightShift", template: "%s · NightShift" },
  description: "On-call console for a data pipeline: incidents, gate decisions, approvals and the trace. Read-only by default.",
};

export const viewport: Viewport = {
  themeColor: color.bg0, // --bg-0
  colorScheme: "dark",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full">
        <Providers>
          <Shell>{children}</Shell>
        </Providers>
      </body>
    </html>
  );
}
