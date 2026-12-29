"""Async SQLAlchemy 2.0 database engine and session management."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from spechub_server.config import settings
from spechub_server.models import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine(db_url: str | None = None) -> AsyncEngine:
    global _engine, _session_factory
    url = db_url or settings.database_url
    if _engine is None or (db_url is not None and str(_engine.url) != db_url):
        _engine = create_async_engine(url, echo=False, future=True)
        _session_factory = async_sessionmaker(_engine, expire_on_commit=False, class_=AsyncSession)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        get_engine()
    assert _session_factory is not None
    return _session_factory


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def init_db(engine: AsyncEngine | None = None) -> None:
    eng = engine or get_engine()
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # create_all does not extend existing installations. Old tracks remain unpinned.
        columns = await conn.run_sync(lambda c: {row["name"] for row in inspect(c).get_columns("tracks")})
        if "git_bases" not in columns:
            ddl = ("ALTER TABLE tracks ADD COLUMN IF NOT EXISTS git_bases JSONB"
                   if conn.dialect.name == "postgresql" else "ALTER TABLE tracks ADD COLUMN git_bases JSON")
            await conn.execute(text(ddl))
    # Seed default root org, 4 built-in roles (系统管理员/总监/组长/组员), and default `admin` account
    from spechub_server.auth import ensure_seed_data

    factory = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)
    async with factory() as session:
        await ensure_seed_data(session)


async def dispose_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        eng = _engine
        _engine = None
        _session_factory = None
        await eng.dispose()
