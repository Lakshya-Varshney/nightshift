# NightShift dashboard (`web/`)

A Next.js 16 dashboard for the NightShift control plane (read-only until Operator mode is turned on): the live incident, the hypothesis ledger, every gate decision with its
rule ids, pending approvals, budgets and cost, the trace chain re-verified in the browser, and replays of the committed example runs.
It is the only dashboard: `docker compose up` builds and starts it as the `web` service on `http://127.0.0.1:3000` (the control service on
:8088 is an API and serves no page). `python -m nightshift judge` is still the judge path and does not need it.

**It changes nothing until you turn Operator mode on.** Operator mode is off at every load, never stored, live mode only, and turns itself off
after 5 idle minutes. With it on and a typed name and reason, four controls appear: **Kill** and **Unkill** (in the amber bar) and **Approve** and
**Deny** (on a pending approval card). Kill, Unkill and Approve need a second click. The only code that sends a non-GET request is `postAction()` in
`src/lib/api/client.ts`, and it can reach exactly those four endpoints; snapshot mode renders no write control at all. The token is typed into a
password field and kept in memory only (never in a URL, storage, cookie or the bundle). Unkill reports the server's next step: the compose agent
stays stopped after a kill, so `docker compose up -d agent` starts it again.

## Run it (no stack, no token)

```bash
cd web
npm ci
npm run dev          # http://localhost:3000, snapshot mode
```

Snapshot mode (the default) shows real responses captured from a running stack, saved in `web/snapshots/` after a scan for tokens
and secrets (`node scripts/capture-snapshots.mjs scan web/snapshots`, from the repo root). It needs no Docker.

## Run it against the live stack

```bash
docker compose up -d --wait                        # from the repo root
cd web && NEXT_PUBLIC_DATA_MODE=live npm run dev   # the page asks for the token printed by `docker compose logs control`
# (not needed if you only want the compose `web` service: open http://127.0.0.1:3000)
```

`NEXT_PUBLIC_DATA_MODE` is fixed at build time. The page reaches the control plane through a same-origin proxy (`/ns/*`, in
`next.config.ts`; `NS_CONTROL_URL` overrides the default `http://127.0.0.1:8088` and exists for tests). On Windows,
`scripts/start-frontend-demo.ps1 -Mode snapshot|live` builds and starts the production build and prints its health.

`compress: false` in `next.config.ts` must stay: with compression on, Next buffers the server-sent events and they arrive in batches.

## Checks

```bash
npm run lint
npm run build
node ../scripts/check-frontend.mjs                          # bans EventSource, HTML sinks and browser storage; add --bundle and a token to scan the build for it
npx playwright test --project=snapshot --project=fixture    # no stack needed; add --workers=1 on a small machine
NS_TEST_TOKEN_FILE=<file with the token> npx playwright test --project=live   # needs the running stack
```

At the last run on `main`: 103 snapshot and fixture tests passed (10 of them for the write controls); 8 live tests passed and 1 skipped (it needs a pending approval).
The in-browser SHA-256 chain check and `python -m nightshift verify-trace` agree on all seven committed example runs.

## Where things are

| | |
| --- | --- |
| Routes | `src/app/` (Console `/`, `/console`, `/gate`, `/trace`, `/safety`, `/report`, `/replay/[file]`) |
| Data layer (typed, from the real response shapes) | `src/lib/api/` |
| Trace chain verification (same canonical form as the backend) | `src/lib/chain/` |
| Design tokens and identity | `../design/` (imported, not copied) |
| Evidence copies of the example traces, byte for byte | `public/evidence/` (refresh with `node ../scripts/sync-evidence.mjs`) |
| Architecture, decisions, what is not built | `../docs/frontend/02-architecture.md` |
