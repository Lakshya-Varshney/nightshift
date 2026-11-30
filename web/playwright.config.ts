import { defineConfig } from "@playwright/test";

// Two Next dev servers side by side, one per data mode (NEXT_PUBLIC_DATA_MODE is inlined at build time, so each needs its own
// build directory). Live-mode tests need the real stack running and a token in NS_TEST_TOKEN or NS_TEST_TOKEN_FILE; without
// one they are SKIPPED with a message, never silently passed. The token is read from the environment only; it is not stored.
const SNAP = 3200;
const LIVE = 3201;
const FIXTURE = 3202;
const FIXTURE_API = 8099;

export default defineConfig({
  testDir: "./tests",
  timeout: 60_000,
  expect: { timeout: 20_000 }, // the first request to a dev server compiles the route
  workers: 1,
  retries: 1, // full-suite runs on a 6 GB machine stall page loads under memory pressure; a retried pass is reported as "flaky", never hidden
  reporter: [["list"]],
  use: { trace: "off", screenshot: "off", video: "off" }, // project rule: no videos or GIFs; screenshots only
  projects: [
    { name: "snapshot", testMatch: /snapshot-.*\.spec\.ts/, use: { baseURL: `http://localhost:${SNAP}` } },
    { name: "live", testMatch: /live-.*\.spec\.ts/, use: { baseURL: `http://localhost:${LIVE}` } },
    // prod: runs against an already-running PRODUCTION build (default http://localhost:3300 from scripts/start-frontend-demo.ps1; override with NS_PROD_URL)
    { name: "prod", testMatch: /prod-.*.spec.ts/, use: { baseURL: process.env.NS_PROD_URL ?? "http://localhost:3300" } },
    // fixture: the live code path against a fixture control plane that replays CAPTURED responses (not a live stream)
    { name: "fixture", testMatch: /fixture-.*\.spec\.ts/, use: { baseURL: `http://localhost:${FIXTURE}` } },
  ],
  webServer: [
    {
      command: "node tests/fixtures/fake-control.mjs",
      url: `http://127.0.0.1:${FIXTURE_API}/healthz`,
      reuseExistingServer: true,
      timeout: 30_000,
      env: { FIXTURE_PORT: String(FIXTURE_API) },
    },
    {
      command: `node node_modules/next/dist/bin/next dev -p ${FIXTURE}`,
      url: `http://localhost:${FIXTURE}/safety`,
      reuseExistingServer: true,
      timeout: 120_000,
      env: {
        NEXT_PUBLIC_DATA_MODE: "live",
        NS_DIST_DIR: ".next-fixture",
        NS_CONTROL_URL: `http://127.0.0.1:${FIXTURE_API}`,
        NEXT_TELEMETRY_DISABLED: "1",
      },
    },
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
