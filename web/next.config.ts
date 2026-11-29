import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  compress: false, // spike: gzip buffers SSE
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  // Spike: same-origin proxy to the existing control plane. Browser calls /ns/api/*; Next forwards to :8088.
  async rewrites() {
    return [{ source: "/ns/:path*", destination: "http://127.0.0.1:8088/:path*" }];
  },
};

export default nextConfig;
