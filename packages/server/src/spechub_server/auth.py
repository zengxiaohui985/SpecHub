"""Authentication helpers: personal Keys (sh_...) and short run_tokens (rt_...)."""

from __future__ import annotations

import hashlib
import secrets
import string
from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from spechub_server.config import settings
from spechub_server.db import get_db
from spechub_server.models import User
from spechub_server.services.state_machine import DomainError

_BASE62 = string.ascii_letters + string.digits


def sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_run_token() -> str:
    """Short, high-entropy token (e.g. rt_9fK2mP7x) to minimize LLM copy errors."""
    suffix = "".join(secrets.choice(_BASE62) for _ in range(10))
    return f"rt_{suffix}"


def generate_user_key() -> tuple[str, str, str]:
    """Return (raw_key, key_hash, key_prefix)."""
    raw = "sh_" + secrets.token_urlsafe(24)
    return raw, sha256_hex(raw), raw[:10]


async def ensure_local_dev_user(db: AsyncSession) -> User:
    stmt = select(User).where(User.username == "local-dev")
    user = (await db.execute(stmt)).scalar_one_or_none()
    if user is None:
        _, key_hash, key_prefix = generate_user_key()
        user = User(
            username="local-dev",
            display_name="本地开发者",
            key_hash=key_hash,
            key_prefix=key_prefix,
            allowed_gates=["confirm_design_scope", "confirm_design", "confirm_code", "git_authorize"],
            is_admin=True,
            status="active",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    return user


async def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> User:
    raw_key: str | None = None
    from_cookie = False
    if authorization and authorization.lower().startswith("bearer "):
        raw_key = authorization[7:].strip()
    elif "spechub_key" in request.cookies:
        raw_key = request.cookies.get("spechub_key")
        from_cookie = True

    if raw_key:
        k_hash = sha256_hex(raw_key)
        user = (await db.execute(select(User).where(User.key_hash == k_hash))).scalar_one_or_none()
        if user is not None and user.status == "active":
            return user
        if from_cookie and settings.auth_mode.lower() == "off":
            return await ensure_local_dev_user(db)
        raise DomainError("AUTH_KEY_INVALID", "个人 Key 无效或已停用。", status_code=401)

    if settings.auth_mode.lower() == "off":
        return await ensure_local_dev_user(db)

    raise DomainError("AUTH_KEY_INVALID", "缺少有效的 Authorization Bearer Key。", status_code=401)
