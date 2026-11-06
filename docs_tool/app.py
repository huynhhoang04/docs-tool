from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import anchors, chat, gdocs, google_auth, ops, routes, routes_chat, routes_terminal, terminal

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

ERROR_TYPES = (
    google_auth.AuthError,
    gdocs.GoogleAPIError,
    ops.OpsError,
    ops.RevisionConflict,
    anchors.AnchorError,
    terminal.TerminalError,
)


def create_app() -> FastAPI:
    async def reaper() -> None:
        while True:
            await asyncio.sleep(60)
            try:
                await chat.manager.sweep()
                terminal.reap_detached()
            except Exception:
                pass

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(reaper())
        try:
            yield
        finally:
            task.cancel()
            await chat.manager.shutdown()
            terminal.stop_all()

    app = FastAPI(title="key-router Google Docs bridge", docs_url=None, redoc_url=None, lifespan=lifespan)
    required_token = os.environ.get("KEY_ROUTER_TOOL_TOKEN", "")

    @app.middleware("http")
    async def tool_token(request: Request, call_next):
        if required_token and request.url.path.startswith("/api/"):
            supplied = request.headers.get("x-tool-token") or request.query_params.get("token", "")
            if supplied != required_token:
                return JSONResponse(status_code=401, content={"detail": "Invalid tool token"})
        return await call_next(request)

    async def error_handler(request: Request, exc: Exception) -> JSONResponse:
        status = getattr(exc, "status", 400)
        content = {"detail": str(exc)}
        candidates = getattr(exc, "candidates", None)
        if candidates:
            content["candidates"] = candidates
        return JSONResponse(status_code=status, content=content)

    for error_type in ERROR_TYPES:
        app.add_exception_handler(error_type, error_handler)

    app.include_router(routes.router)
    app.include_router(routes_terminal.router)
    app.include_router(routes_chat.router)

    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="ui")
    else:
        @app.get("/")
        def root():
            return {
                "message": "Docs tool UI is not built. Run npm install && npm run build in tools/docs-tool/webui."
            }

    return app
