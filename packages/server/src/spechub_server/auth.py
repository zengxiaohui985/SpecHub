"""Authentication & RBAC helpers:
- Web login: username + salted scrypt password -> HttpOnly `spechub_session` cookie (`user_sessions` table).
- Bridge / MCP CLI: `Authorization: Bearer sh_...` (`users.key_hash`), decoupled from Web sessions.
- Standard RBAC: User -> Role (`roles.permissions` + `roles.data_scope`), User -> Organization (`organizations` tree).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import string
import uuid
from datetime import timedelta
from typing import Any

from fastapi import Depends, Header, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from spechub_server.config import settings
from spechub_server.db import get_db
from spechub_server.models import Organization, Role, User, UserSession, utcnow
from spechub_server.services.state_machine import DomainError

_BASE62 = string.ascii_letters + string.digits

SESSION_COOKIE_NAME = "spechub_session"
LEGACY_KEY_COOKIE_NAME = "spechub_key"
SESSION_TTL_DAYS = 7

# Standard RBAC permission catalog (4 workflow confirmation steps are default for all participants, NOT split!)
ALL_PERMISSIONS: tuple[dict[str, str], ...] = (
    {
        "code": "workflow:participate",
        "label": "参与研发流程",
        "group": "需求工作权限",
        "description": "发起需求并对本人负责的需求执行全部流程确认与代码提交授权",
    },
    {
        "code": "workflow:manage_others",
        "label": "管理他人需求",
        "group": "需求工作权限",
        "description": "在数据可见范围内代为确认、作废、解除暂停、批准规范豁免与解锁需求原文",
    },
    {
        "code": "admin:orgs",
        "label": "组织架构管理",
        "group": "系统管理权限",
        "description": "维护多级树形组织架构与负责人",
    },
    {
        "code": "admin:roles",
        "label": "角色权限管理",
        "group": "系统管理权限",
        "description": "维护角色定义、功能权限与数据可见范围",
    },
    {
        "code": "admin:users",
        "label": "成员管理",
        "group": "系统管理权限",
        "description": "新建/编辑成员、分配组织与角色、重置密码与 CLI Key、停用启用",
    },
    {
        "code": "admin:projects",
        "label": "平台配置",
        "group": "系统管理权限",
        "description": "维护项目编码、默认技术栈规范与信任 Git 仓库清单",
    },
)

VALID_PERMISSION_CODES: frozenset[str] = frozenset(p["code"] for p in ALL_PERMISSIONS)
VALID_DATA_SCOPES: frozenset[str] = frozenset({"all", "org_and_children", "self"})

# 4 Built-in roles: 系统管理员 / 总监 / 组长 / 组员
BUILTIN_ROLES: tuple[dict[str, Any], ...] = (
    {
        "role_code": "admin",
        "name": "系统管理员",
        "description": "拥有平台全部研发协作与系统管理权限。",
        "data_scope": "all",
        "permissions": [p["code"] for p in ALL_PERMISSIONS],
    },
    {
        "role_code": "director",
        "name": "总监",
        "description": "拥有全团队研发视野，可参与研发流程并协助管理各组织需求。",
        "data_scope": "all",
        "permissions": ["workflow:participate", "workflow:manage_others"],
    },
    {
        "role_code": "team_lead",
        "name": "组长",
        "description": "负责本组织及下级研发把关，可管理本组织内他人需求。",
        "data_scope": "org_and_children",
        "permissions": ["workflow:participate", "workflow:manage_others"],
    },
    {
        "role_code": "member",
        "name": "组员",
        "description": "日常研发成员，可发起并处理本人负责的需求（含全部流程确认）。",
        "data_scope": "org_and_children",
        "permissions": ["workflow:participate"],
    },
)


def sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def hash_password(raw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(raw.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(raw: str, stored: str | None) -> bool:
    if not raw or not stored or not stored.startswith("scrypt$"):
        return False
    parts = stored.split("$")
    if len(parts) != 3:
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    actual = hashlib.scrypt(raw.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=len(expected))
    return hmac.compare_digest(actual, expected)


def generate_temp_password() -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "Sp@" + "".join(secrets.choice(alphabet) for _ in range(9))


def generate_run_token() -> str:
    """Short, high-entropy token (e.g. rt_9fK2mP7x) to minimize LLM copy errors."""
    suffix = "".join(secrets.choice(_BASE62) for _ in range(10))
    return f"rt_{suffix}"


def generate_user_key() -> tuple[str, str, str]:
    """Return (raw_key, key_hash, key_prefix) for Bridge / MCP CLI auth."""
    raw = "sh_" + secrets.token_urlsafe(24)
    return raw, sha256_hex(raw), raw[:10]


def generate_session_token() -> tuple[str, str]:
    """Return (raw_session_token, token_hash) for Web HttpOnly session cookies."""
    raw = "shs_" + secrets.token_urlsafe(32)
    return raw, sha256_hex(raw)


async def create_user_session(db: AsyncSession, user_id: uuid.UUID, *, ttl_days: int = SESSION_TTL_DAYS) -> str:
    raw, tok_hash = generate_session_token()
    now = utcnow()
    sess = UserSession(
        user_id=user_id,
        token_hash=tok_hash,
        expires_at=now + timedelta(days=ttl_days),
        created_at=now,
    )
    db.add(sess)
    await db.flush()
    return raw


async def revoke_user_sessions(db: AsyncSession, user_id: uuid.UUID) -> None:
    now = utcnow()
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )


async def revoke_session_token(db: AsyncSession, raw_token: str) -> None:
    if not raw_token:
        return
    await db.execute(
        update(UserSession)
        .where(UserSession.token_hash == sha256_hex(raw_token), UserSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


def compute_org_descendants(orgs: list[Organization], root_org_id: uuid.UUID) -> set[uuid.UUID]:
    """Return `{root_org_id}` plus all descendant organization IDs (cycle-safe)."""
    by_parent: dict[uuid.UUID | None, list[uuid.UUID]] = {}
    for o in orgs:
        by_parent.setdefault(o.parent_id, []).append(o.id)
    visited: set[uuid.UUID] = set()
    stack = [root_org_id]
    while stack:
        cur = stack.pop()
        if cur in visited:
            continue
        visited.add(cur)
        for child in by_parent.get(cur, []):
            if child not in visited:
                stack.append(child)
    return visited


def build_org_path_map(orgs: list[Organization]) -> dict[uuid.UUID, str]:
    by_id = {o.id: o for o in orgs}
    paths: dict[uuid.UUID, str] = {}
    for o in orgs:
        parts: list[str] = []
        cur: Organization | None = o
        seen: set[uuid.UUID] = set()
        while cur is not None and cur.id not in seen:
            seen.add(cur.id)
            parts.append(cur.name)
            cur = by_id.get(cur.parent_id) if cur.parent_id else None
        paths[o.id] = " / ".join(reversed(parts))
    return paths


async def attach_user_context(db: AsyncSession, user: User) -> User:
    role = (await db.execute(select(Role).where(Role.id == user.role_id))).scalar_one_or_none() if user.role_id else None
    org = (
        (await db.execute(select(Organization).where(Organization.id == user.org_id))).scalar_one_or_none()
        if user.org_id
        else None
    )
    user._role = role  # type: ignore[attr-defined]
    user._org = org  # type: ignore[attr-defined]
    return user


async def ensure_seed_data(db: AsyncSession) -> tuple[Organization, dict[str, Role]]:
    """Idempotently create default root Organization, 4 built-in Roles, and default `admin` account."""
    default_org = (await db.execute(select(Organization).where(Organization.org_code == "default"))).scalar_one_or_none()
    if default_org is None:
        default_org = Organization(org_code="default", name="默认研发中心", parent_id=None, sort_order=0, status="active")
        db.add(default_org)
        await db.flush()

    roles_by_code: dict[str, Role] = {}
    existing_roles = {r.role_code: r for r in (await db.execute(select(Role))).scalars().all()}
    for spec in BUILTIN_ROLES:
        r = existing_roles.get(spec["role_code"])
        if r is None:
            r = Role(
                role_code=spec["role_code"],
                name=spec["name"],
                description=spec["description"],
                is_system=True,
                data_scope=spec["data_scope"],
                permissions=list(spec["permissions"]),
                status="active",
            )
            db.add(r)
            await db.flush()
        roles_by_code[r.role_code] = r

    admin_user = (await db.execute(select(User).where(User.username == "admin"))).scalar_one_or_none()
    if admin_user is None:
        _, k_hash, k_prefix = generate_user_key()
        admin_user = User(
            username="admin",
            display_name="系统管理员",
            password_hash=hash_password(settings.admin_password),
            must_change_password=False,
            key_hash=k_hash,
            key_prefix=k_prefix,
            org_id=default_org.id,
            role_id=roles_by_code["admin"].id,
            status="active",
        )
        db.add(admin_user)
        await db.flush()

    await db.commit()
    return default_org, roles_by_code


async def ensure_local_dev_user(db: AsyncSession) -> User:
    default_org, roles_by_code = await ensure_seed_data(db)
    user = (await db.execute(select(User).where(User.username == "local-dev"))).scalar_one_or_none()
    if user is None:
        _, key_hash, key_prefix = generate_user_key()
        user = User(
            username="local-dev",
            display_name="本地开发者",
            password_hash=hash_password(settings.admin_password),
            must_change_password=False,
            key_hash=key_hash,
            key_prefix=key_prefix,
            org_id=default_org.id,
            role_id=roles_by_code["admin"].id,
            status="active",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    elif user.role_id is None or user.org_id is None:
        if user.org_id is None:
            user.org_id = default_org.id
        if user.role_id is None:
            user.role_id = roles_by_code["admin"].id
        await db.commit()
    return await attach_user_context(db, user)


async def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> User:
    # 1. Machine / Bridge CLI Bearer personal key (`Authorization: Bearer sh_...`)
    if authorization and authorization.lower().startswith("bearer "):
        raw_key = authorization[7:].strip()
        if not raw_key:
            raise DomainError("AUTH_KEY_INVALID", "个人访问 Key 无效。", status_code=401)
        user = (await db.execute(select(User).where(User.key_hash == sha256_hex(raw_key)))).scalar_one_or_none()
        if user is not None and user.status == "active":
            return await attach_user_context(db, user)
        raise DomainError("AUTH_KEY_INVALID", "个人访问 Key 无效或账号已停用。", status_code=401)

    # 2. Web HttpOnly Session Cookie (`spechub_session`)
    raw_sess = request.cookies.get(SESSION_COOKIE_NAME)
    if raw_sess:
        now = utcnow()
        sess = (
            await db.execute(
                select(UserSession).where(
                    UserSession.token_hash == sha256_hex(raw_sess),
                    UserSession.revoked_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if sess is not None:
            exp = sess.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=now.tzinfo)
            if exp > now:
                user = (await db.execute(select(User).where(User.id == sess.user_id))).scalar_one_or_none()
                if user is not None and user.status == "active":
                    return await attach_user_context(db, user)
        if settings.auth_mode.lower() == "off":
            return await ensure_local_dev_user(db)
        raise DomainError("AUTH_SESSION_INVALID", "登录会话已失效，请重新登录。", status_code=401)

    # 3. Backward-compatible fallback for legacy `spechub_key` cookie
    legacy_key = request.cookies.get(LEGACY_KEY_COOKIE_NAME)
    if legacy_key:
        user = (await db.execute(select(User).where(User.key_hash == sha256_hex(legacy_key)))).scalar_one_or_none()
        if user is not None and user.status == "active":
            return await attach_user_context(db, user)
        if settings.auth_mode.lower() == "off":
            return await ensure_local_dev_user(db)
        raise DomainError("AUTH_KEY_INVALID", "个人 Key 无效或已停用。", status_code=401)

    # 4. Single-developer localhost mode (`auth_mode=off`)
    if settings.auth_mode.lower() == "off":
        return await ensure_local_dev_user(db)

    raise DomainError("AUTH_REQUIRED", "请先登录后再访问。", status_code=401)
