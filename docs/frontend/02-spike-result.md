# Spike result: can the frontend reach the control plane?

Run 2026-11-29 (local clock, evening UTC), branch `frontend-v2`, Windows 11, Docker Desktop, Node 24.21.0, Next.js 16.4.6, control plane unmodified (`app.py` untouched).

**Verdict: yes.** A plain Next.js `rewrites()` proxy works. No frontend-owned Node proxy is needed. One setting is mandatory: `compress: false`, otherwise SSE is buffered.

## Step 0: the stack

| Check | Result |
| --- | --- |
| `docker compose up -d --wait` | First attempt failed while exporting the image: `failed to extract layer ... failed call to UtimesNanoAt ... no such file or directory` (a Docker Desktop containerd error, not a NightShift one). The unchanged retry succeeded. No config was changed. |
| Containers | `db`, `agent`, `control` all `Up ... (healthy)`; control published on `127.0.0.1:8088`, db on host port 5433 |
| Seed | `python -m nightshift seed` fails on the host's Python 3.14 (`ValueError: badly formed help string` from argparse; the repo asks for 3.12+). Ran it with a throwaway Python 3.12 venv (kept outside the repo) and `PYTHONPATH=src`: `seeded 336 batches, 9897 orders, 400 customers`. Backend not changed. |
| `GET /healthz` | 200 |
| `GET /api/state` without token | 401 |
| `GET /api/state` with token | 200, real JSON (`mode: "none"`, `agent.state: "IDLE"`, empty ledger/gate/approvals) |

The token is printed once in `docker compose logs control` (a `...#token=...` link). It was kept in a scratchpad file outside the repo and never printed in full or saved.

## Step 1: the three questions

Throwaway rewrite in `web/next.config.ts`:

```ts
async rewrites() { return [{ source: "/ns/:path*", destination: "http://127.0.0.1:8088/:path*" }]; }
```

### (a) Rewrite proxy and SSE

| Request | Status |
| --- | --- |
| `GET localhost:3000/ns/api/state` with token header | 200 |
| same, no token | 401 |
| `GET /ns/healthz` | 200 |
| `GET /ns/api/events?...` with token header | 200, `text/event-stream; charset=utf-8` |

**SSE buffering test** (Node script measuring `Date.now() - snapshot.now` on arrival, `max_seconds=6`, one snapshot about every 1.2 s):

| Path | Result |
| --- | --- |
| Direct to `:8088` | lag 0 to 9 ms per snapshot, events arrive one by one |
| Via Next rewrite, default config | **all events arrive together at the end; lag 6206, 4948, 3694, 2458, 1227 ms.** Buffered. |
| Via Next rewrite, `compress: false` | lag 14 to 23 ms. Streams. |
| Same, production build (`next build` then `next start`) | lag 8 to 74 ms (74 ms was the first snapshot, which arrives with the backlog), `end` event delivered. Streams. |

Likely cause: Next gzips proxied responses and gzip holds the stream. (Inferred from the fix, not separately proven.) `compress: false` must stay in `web/next.config.ts`.

### (b) Host and Origin, and `check_host`

The rewrite replaces the browser's `Host` with the destination host, so the control plane never sees the page's host. `Origin` is forwarded unchanged.

| Request | Status |
| --- | --- |
| Direct, `Host: evil.example` | 403 |
| Direct, `Origin: http://evil.example` | 403 |
| Via proxy, `Origin: http://localhost:3000` | 200 |
| Via proxy, `Origin: http://evil.example` | 403 (the control plane's check still protects it) |
| Via proxy, `Host: evil.example` | 200 (Host was rewritten by the proxy) |
| Via proxy, page host `127.0.0.1:3000` | 200 |
| Via proxy, POST `/ns/api/unkill`, `{}` body, no `X-NightShift` header | 403 `missing the X-NightShift header: a call from another site is refused` |
| Via proxy, same POST with `X-NightShift: 1`, `Origin: http://localhost:3000` | 422 `unkill needs a reason...` (reached the handler; nothing changed) |
| Via proxy, same POST, `Origin: http://evil.example` | 403 `this origin is not allowed to use the control plane` |

Conclusion: the port in `Origin` is not checked (as the audit read from code), so `localhost:3000` is accepted. POSTs work through the proxy provided the page sends `X-NightShift: 1`, the token header and a local Origin.

### (c) Token

- Required on every endpoint except `/` and `/healthz`. Header `X-NightShift-Token`.
- Browser `EventSource` cannot set headers; the server accepts `?token=` on `/api/events` only (200 with the right token, 401 with a wrong one). **Decision: do not use `EventSource`.** The SSE hook uses `fetch()` with a `ReadableStream` reader and the header (tested: works through the proxy), so the token never appears in a URL, browser history or a server log. The Next dev log contained the token 0 times (header use only).
- The page stores the token in `sessionStorage` only, as `dashboard.html` does.

### Not needed: fallback proxy

`web/proxy/` is not built, because the rewrite with `compress: false` passes every check above.

## Still unverified

- `NS_CONTROL_ALLOWED_HOSTS` (extra hosts) was not exercised.
- Reconnect behaviour after the control plane restarts was not tested.
- Streaming was measured from Node's `fetch`, not yet from a real browser tab.
