import type { Metadata } from "next";
// Self-hosted fonts (Fontsource): bundled by the build, no network at build or run time.
import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "@fontsource/instrument-serif/400-italic.css";
import "./globals.css";
import { Providers } from "@/components/shell/providers";
import { Shell } from "@/components/shell/shell";

export const metadata: Metadata = {
  title: "NightShift console",
  description: "Read-only view of the NightShift control plane: trace, gate decisions, approvals, budgets.",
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
