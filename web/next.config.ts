import path from "node:path";
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Tests run a live-mode and a snapshot-mode server side by side; each needs its own build directory.
  distDir: process.env.NS_DIST_DIR || ".next",

  // MUST STAY false. With compression on, Next buffers the proxied Server-Sent Events stream and every event arrives
  // in one batch at the end (measured in docs/frontend/02-spike-result.md: 1.2 to 6.2 s of lag per snapshot).
  // tests/sse-streaming.spec.ts fails if events arrive batched.
  compress: false,


  turbopack: {
    // design/tokens.css lives one level above web/ and is imported by src/app/globals.css.
    root: path.resolve(process.cwd(), ".."),
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },

  // NS_CONTROL_URL is for tests only: it points the proxy at the fixture control plane (tests/fixtures/fake-control.mjs).
  // Unset, it is the real control plane on :8088.
  // Same-origin proxy to the existing control plane (unchanged). The browser calls /ns/api/*; Next forwards to :8088.
  // The rewrite replaces Host with the destination host and forwards Origin, which the control plane accepts for
  // localhost on any port (docs/frontend/02-spike-result.md).
  async rewrites() {
    return [{ source: "/ns/:path*", destination: `${process.env.NS_CONTROL_URL || "http://127.0.0.1:8088"}/:path*` }];
  },
};

export default nextConfig;
