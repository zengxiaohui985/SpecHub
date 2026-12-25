"""SpecHub Server FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from spechub_server.api.routes import router as v1_router
from spechub_server.config import settings
from spechub_server.db import init_db
from spechub_server.services.state_machine import DomainError
from spechub_server.web_ui import web_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    await init_db()
    yield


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

    app.include_router(v1_router)
    app.include_router(web_router)
    return app


app = create_app()


def run_cli() -> None:
    uvicorn.run("spechub_server.main:app", host=settings.host, port=settings.port, reload=False)
