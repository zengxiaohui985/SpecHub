"""Ephemeral per-test PostgreSQL database isolation (Finding E).

Safety guarantees:
- NEVER executes `drop_all()` or `DROP DATABASE` on any pre-existing database
  (including `spechub` and `spechub_test`).
- Creates a brand-new database named `spechub_tmp_<tag>_<hex8>` per run/fixture,
  initializes schema via `create_all`, and drops ONLY databases created by this
  process and recorded in `_OWNED_TEMP_DBS`.
- Respects `SPECHUB_TEST_ADMIN_URL` or derives the admin connection from
  `SPECHUB_TEST_DATABASE_URL` (supporting both TCP and Unix-socket URLs).
"""

from __future__ import annotations

import asyncio
import getpass
import os
import re
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import uvicorn
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from spechub_server.config import settings
from spechub_server.db import dispose_engine
from spechub_server.models import Base

_SAFE_TMP_DB_RE = re.compile(r"^spechub_tmp_[a-z0-9_]+_[0-9a-f]{8}$")
_OWNED_TEMP_DBS: set[str] = set()


def _resolve_admin_url() -> str:
    explicit_admin = (os.getenv("SPECHUB_TEST_ADMIN_URL") or "").strip()
    if explicit_admin:
        return explicit_admin
    base_url = (os.getenv("SPECHUB_TEST_DATABASE_URL") or "").strip()
    if base_url:
        parsed = make_url(base_url)
        return parsed.set(database="postgres").render_as_string(hide_password=False)
    return f"postgresql+asyncpg://{getpass.getuser()}@127.0.0.1:5432/postgres"


async def _create_ephemeral_db(tag: str) -> tuple[str, str]:
    clean_tag = re.sub(r"[^a-z0-9]+", "_", (tag or "suite").lower()).strip("_")[:20] or "suite"
    db_name = f"spechub_tmp_{clean_tag}_{uuid.uuid4().hex[:8]}"
    assert _SAFE_TMP_DB_RE.match(db_name), f"Unsafe temporary database name generated: {db_name}"

    admin_url = _resolve_admin_url()
    admin_eng = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_eng.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    finally:
        await admin_eng.dispose()

    _OWNED_TEMP_DBS.add(db_name)
    ephemeral_url = make_url(admin_url).set(database=db_name).render_as_string(hide_password=False)

    # Initialize schema on the freshly created empty DB (no drop_all!)
    eng = create_async_engine(ephemeral_url)
    try:
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    finally:
        await eng.dispose()

    return db_name, ephemeral_url


async def _drop_ephemeral_db(db_name: str) -> None:
    if db_name not in _OWNED_TEMP_DBS or not _SAFE_TMP_DB_RE.match(db_name):
        raise RuntimeError(f"Refusing to drop database not owned by this test run: {db_name!r}")

    admin_url = _resolve_admin_url()
    admin_eng = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_eng.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                ),
                {"db_name": db_name},
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
    finally:
        await admin_eng.dispose()
    _OWNED_TEMP_DBS.discard(db_name)


@contextmanager
def isolated_pg_server(
    tag: str,
    *,
    port: int,
    test_analysis_default_policy: str = "off",
    auth_mode: str = "off",
    log_level: str = "error",
) -> Iterator[tuple[str, str]]:
    """Spin up FastAPI `create_app()` backed by a brand-new ephemeral PostgreSQL DB.

    Yields `(base_url, ephemeral_db_url)` and safely disposes engine + drops ONLY
    the database created by this invocation on exit.
    """
    db_name, db_url = asyncio.run(_create_ephemeral_db(tag))
    prev_db = settings.database_url
    prev_auth = settings.auth_mode
    prev_ta = settings.test_analysis_default_policy
    srv: uvicorn.Server | None = None
    th: threading.Thread | None = None
    try:
        asyncio.run(dispose_engine())
        settings.database_url = db_url
        settings.auth_mode = auth_mode
        settings.test_analysis_default_policy = test_analysis_default_policy

        from spechub_server.main import create_app

        app: Any = create_app()
        cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level=log_level)
        srv = uvicorn.Server(cfg)
        th = threading.Thread(target=srv.run, daemon=True)
        th.start()

        base = f"http://127.0.0.1:{port}"
        ready = False
        for _ in range(60):
            try:
                if httpx.get(f"{base}/api/v1/health", timeout=1.0).status_code == 200:
                    ready = True
                    break
            except Exception:
                time.sleep(0.1)
        if not ready:
            raise RuntimeError(f"Isolated test server failed to start on {base}")

        yield base, db_url
    finally:
        if srv is not None:
            srv.should_exit = True
        if th is not None:
            th.join(timeout=5.0)
        asyncio.run(dispose_engine())
        settings.database_url = prev_db
        settings.auth_mode = prev_auth
        settings.test_analysis_default_policy = prev_ta
        asyncio.run(_drop_ephemeral_db(db_name))
