import { defineConfig } from "@playwright/test";

// Two Next dev servers side by side, one per data mode (NEXT_PUBLIC_DATA_MODE is inlined at build time, so each needs its own
// build directory). Live-mode tests need the real stack running and a token in NS_TEST_TOKEN or NS_TEST_TOKEN_FILE; without
// one they are SKIPPED with a message, never silently passed. The token is read from the environment only; it is not stored.
const SNAP = 3200;
const LIVE = 3201;

export default defineConfig({
  testDir: "./tests",
  timeout: 60_000,
  expect: { timeout: 20_000 }, // the first request to a dev server compiles the route
  workers: 1,
  reporter: [["list"]],
  use: { trace: "off", screenshot: "off" },
  projects: [
    { name: "snapshot", testMatch: /snapshot-.*\.spec\.ts/, use: { baseURL: `http://localhost:${SNAP}` } },
    { name: "live", testMatch: /live-.*\.spec\.ts/, use: { baseURL: `http://localhost:${LIVE}` } },
  ],
  webServer: [
    {
      command: `node node_modules/next/dist/bin/next dev -p ${SNAP}`,
      url: `http://localhost:${SNAP}/safety`,
      reuseExistingServer: true,
      timeout: 120_000,
      env: { NEXT_PUBLIC_DATA_MODE: "snapshot", NS_DIST_DIR: ".next-snapshot", NEXT_TELEMETRY_DISABLED: "1" },
    },
    {
      command: `node node_modules/next/dist/bin/next dev -p ${LIVE}`,
      url: `http://localhost:${LIVE}/safety`,
      reuseExistingServer: true,
      timeout: 120_000,
      env: { NEXT_PUBLIC_DATA_MODE: "live", NS_DIST_DIR: ".next-live", NEXT_TELEMETRY_DISABLED: "1" },
    },
  ],
});
