"""The control plane's web app.

Scaffold: a health endpoint that proves the control plane's own credentials work. The dashboard,
kill button and approvals arrive in later phases.
"""

from __future__ import annotations

import psycopg
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from nightshift import __version__
from nightshift.config import Settings

PORT = 8088

app = FastAPI(title="NightShift control plane", version=__version__)


@app.get("/")
async def index() -> dict[str, str]:
    return {"service": "nightshift-control", "version": __version__, "status": "scaffold"}


@app.get("/healthz")
async def healthz() -> JSONResponse:
    settings = Settings.from_env()
    try:
        connection = await psycopg.AsyncConnection.connect(
            settings.db.conninfo(), connect_timeout=5, autocommit=True
        )
        async with connection:
            cursor = await connection.execute("SELECT current_user")
            row = await cursor.fetchone()
    except psycopg.OperationalError as error:
        return JSONResponse({"ok": False, "error": str(error).strip()}, status_code=503)
    return JSONResponse({"ok": True, "role": str(row[0]) if row else ""})


def main() -> int:
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info")  # noqa: S104
    return 0
