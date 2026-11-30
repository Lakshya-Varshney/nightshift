"""The control plane's HTTP API: the live state and stream, the kill endpoint and the approvals (CLAUDE.md section 12).

The dashboard is the separate Next.js app in `web/` (the `web` compose service, port 3000). It reads this API through a same-origin
proxy and changes nothing unless its Operator mode is on (D-036); `python -m nightshift kill`, `unkill` and `approvals` are the same write paths from a terminal.

    GET  /                          a one-line pointer to the dashboard (no page is served from here)
    GET  /api/state                 one snapshot of everything the dashboard shows
    GET  /api/events                the live stream (server-sent events): a snapshot every second and each trace event as it
                                    is written. `?max_seconds=N` ends the stream after N seconds, for tests and curl
    POST /api/kill                  one action stops everything (all three layers; see control/killswitch.py)
    POST /api/unkill                resume: needs a reason, is traced
    POST /api/approvals/{id}/approve | deny     record WHO decided; approving also dispatches the action (control only)
    GET  /healthz

The service runs as ns_control and never has the LLM key.

Who may call it (D-029). Every /api/* route, POST /notices and POST /alerts needs a secret TOKEN: a random value made when the service starts
(or `NS_CONTROL_TOKEN`), printed once in the service log (the dashboard asks for it in a password box), and never given to the agent
container. A header check alone is not enough: a process in the agent container can reach the published port through the
Docker host and forge `Host: 127.0.0.1` and `X-NightShift: 1`, so only a secret the agent cannot read tells the person at
the keyboard from a compromised agent. The token travels in the `X-NightShift-Token` header (the dashboard sets it) or, for the
event stream, which cannot set headers, in `?token=`. On top of that every POST needs `X-NightShift: 1`, and every /api call
a Host (and Origin, if sent) that is this machine, with no `user@` trick in the Host, which stops DNS rebinding. Bind it to
localhost (compose publishes the port on 127.0.0.1 only).
"""

from __future__ import annotations

import json
import os
import secrets
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import psycopg
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from nightshift import __version__
from nightshift.config import Settings
from nightshift.control import approvals, dashboard_data, killswitch, notice_inbox

PORT = 8088
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
ACTION_HEADER = "x-nightshift"
TOKEN_HEADER = "x-nightshift-token"


def _connect(settings: Settings) -> psycopg.Connection:
    return psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True)


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def create_app(
    settings: Settings | None = None, extra_hosts: frozenset[str] = frozenset(), token: str | None = None
) -> FastAPI:
    config = settings or (Settings.from_env() if os.environ.get("NS_DB_USER") else Settings.for_host("control"))
    allowed_hosts = (
        LOCAL_HOSTS | extra_hosts | frozenset(filter(None, os.environ.get("NS_CONTROL_ALLOWED_HOSTS", "").split(",")))
    )
    app = FastAPI(title="NightShift control plane", version=__version__)
    app.state.settings = config
    secret = token or os.environ.get("NS_CONTROL_TOKEN") or secrets.token_urlsafe(24)
    app.state.token = secret

    def check_host(request: Request) -> None:
        """The Host (and Origin, if sent) must be this machine, with no `user@` in the Host (DNS rebinding, userinfo tricks)."""
        raw = request.headers.get("host") or ""
        if "@" in raw:
            raise HTTPException(403, "this host name is not allowed")
        if (urlparse("//" + raw).hostname or "") not in {h.strip("[]") for h in allowed_hosts}:
            raise HTTPException(403, "this host name is not allowed to use the control plane")
        origin = request.headers.get("origin")
        if origin and (urlparse(origin).hostname or "") not in {h.strip("[]") for h in allowed_hosts}:
            raise HTTPException(403, "this origin is not allowed to use the control plane")

    def check_token(request: Request) -> None:
        """The secret the agent container does not have. Header for fetch calls, `?token=` for the event stream."""
        given = request.headers.get(TOKEN_HEADER) or request.query_params.get("token") or ""
        if not secrets.compare_digest(given.encode(), secret.encode()):
            raise HTTPException(
                401, "a control-plane token is required: open the link printed in the control service log"
            )

    def check_read(request: Request) -> None:
        check_host(request)
        check_token(request)

    def check_origin(request: Request) -> None:
        """A state-changing call: the token, the custom header, a local Host and a local Origin."""
        check_read(request)
        if request.headers.get(ACTION_HEADER) != "1":
            raise HTTPException(403, "missing the X-NightShift header: a call from another site is refused")

    @app.get("/")
    def index() -> PlainTextResponse:
        web_port = os.environ.get("NS_WEB_PORT_PUBLIC") or "3000"
        return PlainTextResponse(
            f"NightShift control plane (API only). The dashboard is at http://127.0.0.1:{web_port}/ ; "
            "its sign-in box asks for the token printed in this service's log.\n"
        )

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        # Synchronous on purpose: on Windows uvicorn runs a loop that async psycopg cannot use, and this is one query.
        try:
            with _connect(config) as connection:
                row = connection.execute("SELECT current_user").fetchone()
        except psycopg.OperationalError as error:
            return JSONResponse({"ok": False, "error": str(error).strip()}, status_code=503)
        return JSONResponse({"ok": True, "role": str(row[0]) if row else "", "version": __version__})

    @app.get("/api/state")
    def state(request: Request) -> JSONResponse:
        check_read(request)
        with _connect(config) as connection:
            return JSONResponse(dashboard_data.snapshot(connection, config))

    @app.get("/api/events")
    def events(
        request: Request, max_seconds: float | None = None, snapshot_every: float = 1.0, poll: float = 0.4
    ) -> StreamingResponse:
        check_read(request)

        def stream() -> Iterator[str]:
            started = time.monotonic()
            seen: set[str] = set()
            with _connect(config) as connection:
                cursor = datetime.now(UTC)
                yield _sse("snapshot", dashboard_data.snapshot(connection, config))
                backlog = dashboard_data.recent_events(connection)
                seen.update(e["id"] for e in backlog)
                for item in backlog:
                    yield _sse("trace", item)
                if backlog:
                    cursor = max(datetime.fromisoformat(e["ts"]) for e in backlog)
                last_snapshot = time.monotonic()
                while max_seconds is None or time.monotonic() - started < max_seconds:
                    fresh, cursor = dashboard_data.events_since(connection, cursor, seen)
                    for item in fresh:
                        yield _sse("trace", item)
                    if time.monotonic() - last_snapshot >= snapshot_every or fresh:
                        yield _sse("snapshot", dashboard_data.snapshot(connection, config))
                        last_snapshot = time.monotonic()
                    if len(seen) > 5000:
                        seen.clear()
                    time.sleep(poll)
                yield _sse("end", {"after_seconds": round(time.monotonic() - started, 1)})

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        )

    async def body_of(request: Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    @app.post("/notices")
    async def post_notice(request: Request, ext: str = "txt") -> JSONResponse:
        """Hand the agent a notice as a file. The body is stored unread; the agent's normalizer reads it."""
        check_origin(request)
        length = request.headers.get("content-length")
        try:
            path = await notice_inbox.store_notice(
                config.notices_dir, ext, request.stream(), int(length) if length and length.isdigit() else None
            )
        except notice_inbox.NoticeRefused as refused:
            return JSONResponse({"ok": False, "error": str(refused)}, status_code=refused.status)
        return JSONResponse(
            {"ok": True, "stored_as": path.name, "note": "the agent will normalize it; nothing is acted on"},
            status_code=202,
        )

    @app.post("/alerts")
    async def post_alert(request: Request) -> JSONResponse:
        """Alert webhook: a JSON payload stored unread as `alert-*.json`; the agent treats every field as untrusted."""
        check_origin(request)
        length = request.headers.get("content-length")
        try:
            path = await notice_inbox.store_alert(
                config.notices_dir, request.stream(), int(length) if length and length.isdigit() else None
            )
        except notice_inbox.NoticeRefused as refused:
            return JSONResponse({"ok": False, "error": str(refused)}, status_code=refused.status)
        return JSONResponse(
            {"ok": True, "stored_as": path.name, "note": "the agent will normalize every field; nothing is acted on"},
            status_code=202,
        )

    @app.post("/api/kill")
    async def kill(request: Request) -> JSONResponse:
        check_origin(request)
        body = await body_of(request)
        reason = str(body.get("reason") or "kill button on the dashboard")[:200]
        by = str(body.get("by") or "dashboard")[:80]
        report = await run_in_threadpool(killswitch.kill, config, reason=reason, by=by)
        return JSONResponse(
            {"ok": report.ok, "layers": list(report.layers), "phases": report.phases, "acknowledged": report.acknowledged,
             "terminated": report.terminated, "sessions_left": report.sessions_left},
            status_code=200 if report.ok else 500,
        )  # fmt: skip

    @app.post("/api/unkill")
    async def unkill(request: Request) -> JSONResponse:
        check_origin(request)
        body = await body_of(request)
        try:
            signal = await run_in_threadpool(
                killswitch.unkill,
                config,
                reason=str(body.get("reason") or ""),
                by=str(body.get("by") or "dashboard")[:80],
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        restarted, advice = (False, "start the agent again (python -m nightshift run, or docker compose up -d agent)")
        if body.get("restart"):
            restarted, advice = await run_in_threadpool(killswitch.restart_agent)
        return JSONResponse({"ok": True, "signal_id": signal.id, "agent_restarted": restarted, "next": advice})

    def decide_sync(approval_id: str, decision: str, by: str, note: str) -> JSONResponse:
        try:
            with _connect(config) as connection:
                approvals.ingest_proposals(connection)
                row = approvals.decide(connection, approval_id, decision, by=by, note=note)
                reply: dict[str, Any] = {"ok": True, "status": row.request.status, "decided_by": row.request.decided_by}
                if decision == "approve":
                    report = approvals.run_approved(config, connection, approval_id)
                    reply.update(
                        ran=report.action, result=report.result, snapshot_rows=report.snapshot_rows,
                        post_check_ok=report.post_check_ok, post_check_event_id=report.post_check_event_id,
                        batch_stays_held=True,
                    )  # fmt: skip
                return JSONResponse(reply)
        except approvals.ApprovalRefused as error:
            return JSONResponse({"ok": False, "code": error.code, "error": str(error)}, status_code=409)

    async def decide(approval_id: str, decision: str, request: Request) -> JSONResponse:
        check_origin(request)
        body = await body_of(request)
        by, note = str(body.get("by") or "").strip(), str(body.get("note") or "")
        return await run_in_threadpool(decide_sync, approval_id, decision, by, note)

    @app.post("/api/approvals/{approval_id}/approve")
    async def approve(approval_id: str, request: Request) -> JSONResponse:
        return await decide(approval_id, "approve", request)

    @app.post("/api/approvals/{approval_id}/deny")
    async def deny(approval_id: str, request: Request) -> JSONResponse:
        return await decide(approval_id, "deny", request)

    return app


app = create_app() if os.environ.get("NS_DB_USER") else None  # the service builds it from its environment


def main() -> int:
    service = app or create_app()
    host = os.environ.get("NS_CONTROL_HOST", "127.0.0.1")
    port_shown = os.environ.get("NS_CONTROL_PORT_PUBLIC") or os.environ.get("NS_CONTROL_PORT") or str(PORT)
    web_port = os.environ.get("NS_WEB_PORT_PUBLIC") or "3000"
    print(f"control plane: API on 127.0.0.1:{port_shown}; the dashboard is http://127.0.0.1:{web_port}/", flush=True)
    print(f"control plane: paste this token into the dashboard's sign-in box: {service.state.token}", flush=True)
    print("control plane: (the token never leaves this log)", flush=True)
    uvicorn.run(service, host=host, port=PORT, log_level="info")
    return 0
