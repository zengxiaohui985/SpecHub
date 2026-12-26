"""SpecHub Server FastAPI application entrypoint."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from spechub_server.api.routes import router as v1_router
from spechub_server.config import settings
from spechub_server.db import dispose_engine, init_db
from spechub_server.services.state_machine import DomainError
from spechub_server.web_ui import web_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    await init_db()
    try:
        yield
    finally:
        await dispose_engine()


def create_app() -> FastAPI:
    app = FastAPI(title="SpecHub Server", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(DomainError)
    async def handle_domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            },
        )

    @app.middleware("http")
    async def csrf_origin_guard(request: Request, call_next):
        has_auth_cookie = ("spechub_session" in request.cookies) or ("spechub_key" in request.cookies)
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and has_auth_cookie:
            origin = request.headers.get("origin")
            host = request.headers.get("host")
            if origin and host and urlparse(origin).netloc != host:
                return JSONResponse(
                    status_code=403,
                    content={"ok": False, "code": "CSRF_ORIGIN_MISMATCH", "message": "跨站请求已被拒绝。", "details": {}},
                )
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").lower()
            if sec_fetch_site == "cross-site":
                return JSONResponse(
                    status_code=403,
                    content={"ok": False, "code": "CSRF_ORIGIN_MISMATCH", "message": "跨站请求已被拒绝。", "details": {}},
                )
        return await call_next(request)

    app.include_router(v1_router)
    app.include_router(web_router)
    return app


app = create_app()


def run_cli() -> None:
    uvicorn.run("spechub_server.main:app", host=settings.host, port=settings.port, reload=False)
