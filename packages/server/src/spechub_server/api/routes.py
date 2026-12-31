"""FastAPI `/api/v1` endpoints implementing SpecHub's full referee logic."""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import Row, desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from spechub_content.repo_identity import origin_id
from spechub_server.auth import (
    ALL_PERMISSIONS,
    LEGACY_KEY_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    SESSION_TTL_DAYS,
    VALID_DATA_SCOPES,
    VALID_PERMISSION_CODES,
    attach_user_context,
    build_org_path_map,
    compute_org_descendants,
    create_user_session,
    ensure_seed_data,
    generate_run_token,
    generate_temp_password,
    generate_user_key,
    get_current_user,
    hash_password,
    revoke_session_token,
    revoke_user_sessions,
    sha256_hex,
    verify_password,
)
from spechub_server.config import settings
from spechub_server.db import get_db
from spechub_server.models import (
    Artifact,
    Event,
    Gate,
    Organization,
    Project,
    Role,
    Run,
    SpecFinding,
    Story,
    TestAnalysisPolicy,
    ToolCall,
    Track,
    User,
    utcnow,
)
from spechub_server.schemas import (
    ArtifactUploadReq,
    ChangePasswordReq,
    ContractPublishCallbackReq,
    CreateOrgReq,
    CreateProjectReq,
    CreateRoleReq,
    CreateUserReq,
    DeliveryReceiptReq,
    DispatchReq,
    GateConfirmReq,
    GateRequestReq,
    GateScopeUpdateReq,
    GitMetaPatchReq,
    LintSyncReq,
    LoginReq,
    OrchestratorUsageReq,
    ProjectTestPolicyReq,
    RecordRunReq,
    SpecAckReq,
    TaskInitReq,
    ToolCallBatchReq,
    TrackTestActionReq,
    UpdateOrgReq,
    UpdateRoleReq,
    UpdateUserReq,
    UserEventReq,
    VerifyTokenReq,
)
from spechub_content.receipts import ReceiptError, parse_receipt
from spechub_content.case_suite import validate_template, digest, merge_round, index as index_cases
from spechub_server.services.board_progress import board_progress
from spechub_server.services.receipt_status import receipt_states
from spechub_server.services.stage_results import stage_result
from spechub_server.services.test_round import latest_schedule, round_status
from spechub_server.services import delivery_receipt
from spechub_server.services.case_queue import (
    select_round, ensure_pending, empty_queue, combine_supplement, bind_checks, plan_response,
)
from spechub_server.services.handoff import build_handoff
from spechub_content import delivery, design as design_v2, development
from spechub_server.services import specialists, requirement_analysis, design_review, review_cycle
from spechub_content import review as review_v2
from spechub_server.services import quality_issue, project_capabilities
from spechub_server.models import ProjectCapability, QualityReport
from spechub_content.quality import design_checks, validate_items
from spechub_server.services.event_log import append_event
from spechub_server.services.gate_waiter import gate_waiter
from spechub_server.services.gate_choices import checked_choice, gate_choices
from spechub_server.services.state_machine import (
    next_action,
    STAGE_TO_PHASE,
    DomainError,
    check_can_dispatch,
    check_can_request_gate,
    resolve_gate_decision,
    resolve_record_next_stage,
)
from spechub_server.services.test_policy import resolve_test_analysis_decision

router = APIRouter(prefix="/api/v1")

FORBIDDEN_CODE_EXTS = (".java", ".kt", ".py", ".ts", ".tsx", ".js", ".jsx", ".vue", ".go", ".rs")


def _uuid(val: str, field_name: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(val)
    except ValueError:
        raise DomainError("INVALID_UUID", f"字段 {field_name} 不是合法的 UUID: {val}") from None


async def _touch_story(db: AsyncSession, story_id: uuid.UUID) -> None:
    """Keep `stories.updated_at` fresh whenever any child Track / Run / Gate / Artifact mutates."""
    story = (await db.execute(select(Story).where(Story.id == story_id))).scalar_one_or_none()
    if story is not None:
        story.updated_at = utcnow()


def _check_cas(track: Track, expected_version: int) -> None:
    if track.version != expected_version:
        raise DomainError(
            "VERSION_CONFLICT",
            f"版本冲突：期望 version={expected_version}，服务端实际 version={track.version}。请先调用 task_inspect 对齐最新状态。",
            {"expected_version": expected_version, "actual_version": track.version},
            status_code=409,
        )


@router.get("/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "data": {"service": "spechub-server", "auth_mode": settings.auth_mode}}


@router.get("/auth/mode")
async def auth_mode() -> dict[str, Any]:
    return {"ok": True, "data": {"auth_mode": settings.auth_mode}}


def _serialize_me(user: User, org_path: str = "") -> dict[str, Any]:
    return {
        "user_id": str(user.id),
        "username": user.username,
        "display_name": user.display_name,
        "org_id": str(user.org_id) if user.org_id else None,
        "org_name": user.org_name,
        "org_path": org_path or user.org_name,
        "role_id": str(user.role_id) if user.role_id else None,
        "role_code": user.role_code,
        "role_name": user.role_name,
        "data_scope": user.data_scope,
        "permissions": user.permissions,
        "is_admin": user.is_admin,
        "key_prefix": user.key_prefix,
        "must_change_password": bool(user.must_change_password),
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }


def _require_perm(user: User, perm: str, msg: str = "") -> None:
    if not user.has_perm(perm):
        raise DomainError("ROLE_FORBIDDEN", msg or f"当前角色无权限执行此操作（需要 {perm}）。", status_code=403)


async def _resolve_visible_org_ids(db: AsyncSession, user: User) -> set[uuid.UUID] | None:
    """Return `None` for full-team visibility (`data_scope == 'all'`), or the set of visible org IDs."""
    if user.data_scope == "all" or user.role_code == "admin":
        return None
    if user.data_scope == "org_and_children" and user.org_id is not None:
        all_orgs = (await db.execute(select(Organization))).scalars().all()
        return compute_org_descendants(list(all_orgs), user.org_id)
    return set()


def _track_visible_to_user(track: Track, user: User, visible_org_ids: set[uuid.UUID] | None) -> bool:
    if track.owner_id == user.id:
        return True
    if visible_org_ids is None:
        return True
    return track.org_id is not None and track.org_id in visible_org_ids


def _can_mutate_track_sync(track: Track, user: User, visible_org_ids: set[uuid.UUID] | None) -> bool:
    if track.owner_id == user.id:
        return user.has_perm("workflow:participate") or user.has_perm("workflow:manage_others")
    if user.role_code == "admin":
        return True
    if not user.has_perm("workflow:manage_others"):
        return False
    if visible_org_ids is None:
        return True
    return track.org_id is not None and track.org_id in visible_org_ids


async def _ensure_can_mutate_track(db: AsyncSession, user: User, track: Track) -> None:
    """Standard RBAC check: owner with workflow:participate, or manager with workflow:manage_others in data_scope."""
    visible_orgs = await _resolve_visible_org_ids(db, user)
    if not _can_mutate_track_sync(track, user, visible_orgs):
        raise DomainError(
            "ROLE_FORBIDDEN",
            "无权操作该需求：仅需求负责人（需具备参与研发流程权限）或可见组织范围内的管理者可执行。",
            status_code=403,
        )


@router.post("/auth/login")
async def auth_login(
    req: LoginReq,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await ensure_seed_data(db)
    user: User | None = None
    if req.username is not None and req.username.strip():
        uname = req.username.strip()
        pwd = req.password or ""
        if not pwd:
            raise DomainError("AUTH_INVALID", "请输入登录密码。", status_code=401)
        cand = (await db.execute(select(User).where(User.username == uname))).scalar_one_or_none()
        if cand is None or cand.status != "active" or not verify_password(pwd, cand.password_hash):
            raise DomainError("AUTH_INVALID", "账号或密码错误，或账号已停用。", status_code=401)
        user = cand
    elif req.personal_key is not None and req.personal_key.strip():
        raw_key = req.personal_key.strip()
        cand = (await db.execute(select(User).where(User.key_hash == sha256_hex(raw_key)))).scalar_one_or_none()
        if cand is None or cand.status != "active":
            raise DomainError("AUTH_KEY_INVALID", "个人 Key 无效或账号已停用。", status_code=401)
        user = cand
    else:
        raise DomainError("AUTH_INVALID", "请输入账号和密码。", status_code=401)

    user.last_login_at = utcnow()
    sess_token = await create_user_session(db, user.id, ttl_days=SESSION_TTL_DAYS)
    await db.commit()
    await attach_user_context(db, user)
    all_orgs = list((await db.execute(select(Organization))).scalars().all())
    path_map = build_org_path_map(all_orgs)

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=sess_token,
        httponly=True,
        samesite="lax",
        max_age=SESSION_TTL_DAYS * 86400,
        path="/",
    )
    response.delete_cookie(key=LEGACY_KEY_COOKIE_NAME, path="/")
    return {"ok": True, "data": _serialize_me(user, path_map.get(user.org_id, "") if user.org_id else "")}


@router.post("/auth/logout")
async def auth_logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    raw_sess = request.cookies.get(SESSION_COOKIE_NAME)
    if raw_sess:
        await revoke_session_token(db, raw_sess)
        await db.commit()
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(key=LEGACY_KEY_COOKIE_NAME, path="/")
    return {"ok": True, "data": {"logged_out": True}}


async def _lock_story_and_track(db: AsyncSession, track_id: str) -> tuple[Story, Track]:
    """Acquire row locks in strict global order `Story -> Track` to prevent deadlocks and concurrent CAS/seq races."""
    t_uuid = _uuid(track_id, "track_id")
    story_id = (await db.execute(select(Track.story_id).where(Track.id == t_uuid))).scalar_one_or_none()
    if story_id is None:
        raise DomainError("NOT_FOUND", "Track 不存在。", status_code=404)
    story = (await db.execute(select(Story).where(Story.id == story_id).with_for_update())).scalar_one()
    track = (await db.execute(select(Track).where(Track.id == t_uuid).with_for_update())).scalar_one_or_none()
    if not track:
        raise DomainError("NOT_FOUND", "Track 不存在。", status_code=404)
    return story, track


async def _lock_story_track_and_gate(db: AsyncSession, gate_id: str) -> tuple[Story, Track, Gate]:
    """Acquire row locks in strict global order `Story -> Track -> Gate`."""
    g_uuid = _uuid(gate_id, "gate_id")
    meta = (await db.execute(select(Gate.story_id, Gate.track_id).where(Gate.id == g_uuid))).one_or_none()
    if meta is None:
        raise DomainError("NOT_FOUND", "门禁记录不存在。", status_code=404)
    story_id, track_id = meta
    story = (await db.execute(select(Story).where(Story.id == story_id).with_for_update())).scalar_one()
    track = (await db.execute(select(Track).where(Track.id == track_id).with_for_update())).scalar_one()
    gate = (await db.execute(select(Gate).where(Gate.id == g_uuid).with_for_update())).scalar_one_or_none()
    if not gate:
        raise DomainError("NOT_FOUND", "门禁记录不存在。", status_code=404)
    return story, track, gate


def _normalize_repo_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        raise DomainError("INVALID_SCOPE", "change_repos 必须是字符串数组。")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise DomainError("INVALID_SCOPE", "change_repos 中每个仓库名必须是字符串。")
        name = item.strip()
        if any(ch in name for ch in "，,、；;：:") or "基准分支" in name:
            raise DomainError("INVALID_SCOPE", "仓库名中不能包含分隔符或基准分支，请把分支说明填入补充意见。")
        if not name or "/" in name or "\\" in name or ".." in name or any(ch.isspace() for ch in name):
            raise DomainError("INVALID_SCOPE", f"非法的仓库名: {item!r}")
        if name not in seen:
            seen.add(name)
            cleaned.append(name)
    return cleaned


async def _validate_repos_against_project(db: AsyncSession, project_id: uuid.UUID | None, repos: list[str]) -> None:
    if not project_id or not repos:
        return
    proj = (await db.execute(select(Project).where(Project.id == project_id))).scalar_one_or_none()
    if not proj or not proj.repos_registry:
        return
    allowed = {
        str(entry.get("name") or "").strip()
        for entry in proj.repos_registry
        if isinstance(entry, dict) and str(entry.get("name") or "").strip()
    }
    if not allowed:
        return
    invalid = [r for r in repos if r not in allowed]
    if invalid:
        raise DomainError(
            "INVALID_SCOPE",
            f"仓库 {invalid} 未在项目 {proj.project_key} 的信任仓库清单 (repos_registry) 中登记。",
            {"invalid_repos": invalid, "allowed_repos": sorted(allowed)},
        )


_CUMULATIVE_USAGE_SOURCES = frozenset({"oc1_session", "oc2_session_v2", "codex_jsonl"})


@router.get("/me")
async def get_me(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    all_orgs = list((await db.execute(select(Organization))).scalars().all())
    path_map = build_org_path_map(all_orgs)
    return {"ok": True, "data": _serialize_me(user, path_map.get(user.org_id, "") if user.org_id else "")}


@router.post("/me/password")
async def change_my_password(
    req: ChangePasswordReq,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if len(req.new_password.strip()) < 6:
        raise DomainError("INVALID_PASSWORD", "新密码长度至少 6 位。")
    if user.password_hash and not verify_password(req.old_password, user.password_hash):
        raise DomainError("INVALID_PASSWORD", "当前密码不正确。", status_code=400)
    db_user = (await db.execute(select(User).where(User.id == user.id))).scalar_one()
    db_user.password_hash = hash_password(req.new_password.strip())
    db_user.must_change_password = False
    await revoke_user_sessions(db, db_user.id)
    new_tok = await create_user_session(db, db_user.id, ttl_days=SESSION_TTL_DAYS)
    await db.commit()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=new_tok,
        httponly=True,
        samesite="lax",
        max_age=SESSION_TTL_DAYS * 86400,
        path="/",
    )
    return {"ok": True, "data": {"password_updated": True}}


@router.post("/me/reset-key")
async def reset_my_cli_key(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    db_user = (await db.execute(select(User).where(User.id == user.id))).scalar_one()
    raw_key, k_hash, k_prefix = generate_user_key()
    db_user.key_hash = k_hash
    db_user.key_prefix = k_prefix
    await db.commit()
    return {"ok": True, "data": {"issued_key": raw_key, "key_prefix": k_prefix}}


# ==================== SYSTEM MANAGEMENT: ORGS, ROLES, USERS & PROJECTS ====================


@router.get("/orgs")
async def list_orgs_for_users(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Read-only organization tree for filter dropdowns (respects user's data_scope)."""
    all_orgs = list(
        (await db.execute(select(Organization).order_by(Organization.sort_order, Organization.created_at))).scalars().all()
    )
    all_users = {u.id: u for u in (await db.execute(select(User))).scalars().all()}
    path_map = build_org_path_map(all_orgs)
    visible_orgs = await _resolve_visible_org_ids(db, user)

    items = []
    for o in all_orgs:
        if visible_orgs is not None and o.id not in visible_orgs:
            continue
        desc_ids = compute_org_descendants(all_orgs, o.id)
        direct_cnt = sum(1 for u in all_users.values() if u.org_id == o.id)
        total_cnt = sum(1 for u in all_users.values() if u.org_id in desc_ids)
        leader = all_users.get(o.leader_user_id) if o.leader_user_id else None
        items.append(
            {
                "org_id": str(o.id),
                "org_code": o.org_code,
                "name": o.name,
                "parent_id": str(o.parent_id) if o.parent_id else None,
                "path": path_map.get(o.id, o.name),
                "leader_user_id": str(o.leader_user_id) if o.leader_user_id else None,
                "leader_name": leader.display_name if leader else "",
                "sort_order": o.sort_order,
                "status": o.status,
                "direct_member_count": direct_cnt,
                "total_member_count": total_cnt,
                "created_at": o.created_at.isoformat(),
            }
        )
    return {"ok": True, "data": items}


@router.get("/admin/orgs")
async def admin_list_orgs(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "admin:orgs", "需要组织架构管理权限。")
    all_orgs = list(
        (await db.execute(select(Organization).order_by(Organization.sort_order, Organization.created_at))).scalars().all()
    )
    all_users = {u.id: u for u in (await db.execute(select(User))).scalars().all()}
    path_map = build_org_path_map(all_orgs)
    return {
        "ok": True,
        "data": [
            {
                "org_id": str(o.id),
                "org_code": o.org_code,
                "name": o.name,
                "parent_id": str(o.parent_id) if o.parent_id else None,
                "path": path_map.get(o.id, o.name),
                "leader_user_id": str(o.leader_user_id) if o.leader_user_id else None,
                "leader_name": all_users[o.leader_user_id].display_name if (o.leader_user_id and o.leader_user_id in all_users) else "",
                "sort_order": o.sort_order,
                "status": o.status,
                "direct_member_count": sum(1 for u in all_users.values() if u.org_id == o.id),
                "total_member_count": sum(1 for u in all_users.values() if u.org_id in compute_org_descendants(all_orgs, o.id)),
                "created_at": o.created_at.isoformat(),
            }
            for o in all_orgs
        ],
    }


@router.post("/admin/orgs")
async def admin_create_org(
    req: CreateOrgReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "admin:orgs", "需要组织架构管理权限。")
    code = req.org_code.strip()
    name = req.name.strip()
    if not code or not name:
        raise DomainError("INVALID_ORG", "组织编码和组织名称不能为空。")
    parent_uuid = _uuid(req.parent_id, "parent_id") if req.parent_id else None
    if parent_uuid is not None:
        parent = (await db.execute(select(Organization).where(Organization.id == parent_uuid))).scalar_one_or_none()
        if not parent:
            raise DomainError("NOT_FOUND", "指定的上级组织不存在。", status_code=404)
    leader_uuid = _uuid(req.leader_user_id, "leader_user_id") if req.leader_user_id else None
    if leader_uuid is not None:
        leader = (await db.execute(select(User).where(User.id == leader_uuid))).scalar_one_or_none()
        if not leader:
            raise DomainError("NOT_FOUND", "指定的负责人不存在。", status_code=404)
    org = Organization(
        org_code=code,
        name=name,
        parent_id=parent_uuid,
        leader_user_id=leader_uuid,
        sort_order=req.sort_order,
        status="active",
    )
    db.add(org)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise DomainError("ORG_EXISTS", f"组织编码 {code} 已存在。", status_code=409) from None
    return {"ok": True, "data": {"org_id": str(org.id), "org_code": org.org_code, "name": org.name}}


@router.patch("/admin/orgs/{org_id}")
async def admin_update_org(
    org_id: str,
    req: UpdateOrgReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "admin:orgs", "需要组织架构管理权限。")
    o_uuid = _uuid(org_id, "org_id")
    org = (await db.execute(select(Organization).where(Organization.id == o_uuid))).scalar_one_or_none()
    if not org:
        raise DomainError("NOT_FOUND", "组织不存在。", status_code=404)
    if req.name is not None:
        if not req.name.strip():
            raise DomainError("INVALID_ORG", "组织名称不能为空。")
        org.name = req.name.strip()
    if req.clear_parent:
        org.parent_id = None
    elif req.parent_id is not None:
        new_pid = _uuid(req.parent_id, "parent_id")
        all_orgs = list((await db.execute(select(Organization))).scalars().all())
        if new_pid not in {x.id for x in all_orgs}:
            raise DomainError("NOT_FOUND", "指定的上级组织不存在。", status_code=404)
        if new_pid in compute_org_descendants(all_orgs, org.id):
            raise DomainError("ORG_CYCLE", "不能将组织自身或其下级子组织设为上级组织。")
        org.parent_id = new_pid
    if req.clear_leader:
        org.leader_user_id = None
    elif req.leader_user_id is not None:
        l_uuid = _uuid(req.leader_user_id, "leader_user_id")
        if not (await db.execute(select(User.id).where(User.id == l_uuid))).scalar_one_or_none():
            raise DomainError("NOT_FOUND", "指定的负责人不存在。", status_code=404)
        org.leader_user_id = l_uuid
    if req.sort_order is not None:
        org.sort_order = req.sort_order
    if req.status is not None:
        org.status = req.status
    await db.commit()
    return {"ok": True, "data": {"org_id": str(org.id), "name": org.name, "parent_id": str(org.parent_id) if org.parent_id else None, "status": org.status}}


@router.delete("/admin/orgs/{org_id}")
async def admin_delete_org(
    org_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "admin:orgs", "需要组织架构管理权限。")
    o_uuid = _uuid(org_id, "org_id")
    org = (await db.execute(select(Organization).where(Organization.id == o_uuid))).scalar_one_or_none()
    if not org:
        raise DomainError("NOT_FOUND", "组织不存在。", status_code=404)
    child_cnt = int((await db.execute(select(func.count(Organization.id)).where(Organization.parent_id == o_uuid))).scalar_one())
    if child_cnt > 0:
        raise DomainError("ORG_IN_USE", f"该组织下仍有 {child_cnt} 个子组织，请先移除或调整子组织。", status_code=409)
    user_cnt = int((await db.execute(select(func.count(User.id)).where(User.org_id == o_uuid))).scalar_one())
    if user_cnt > 0:
        raise DomainError("ORG_IN_USE", f"该组织下仍有 {user_cnt} 名成员，请先转移成员归属。", status_code=409)
    track_cnt = int((await db.execute(select(func.count(Track.id)).where(Track.org_id == o_uuid))).scalar_one())
    if track_cnt > 0:
        raise DomainError("ORG_IN_USE", f"该组织已关联 {track_cnt} 条历史需求记录，不支持删除，可改为停用。", status_code=409)
    await db.delete(org)
    await db.commit()
    return {"ok": True, "data": {"deleted": True, "org_id": org_id}}


@router.get("/admin/permissions")
async def admin_list_permissions(user: User = Depends(get_current_user)) -> dict[str, Any]:
    _require_perm(user, "admin:roles", "需要角色权限管理权限。")
    return {"ok": True, "data": list(ALL_PERMISSIONS)}


@router.get("/admin/roles")
async def admin_list_roles(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if not (user.has_perm("admin:roles") or user.has_perm("admin:users")):
        raise DomainError("ROLE_FORBIDDEN", "需要角色或成员管理权限。", status_code=403)
    rows = (await db.execute(select(Role).order_by(desc(Role.is_system), Role.created_at))).scalars().all()
    cnt_rows = (await db.execute(select(User.role_id, func.count(User.id)).group_by(User.role_id))).all()
    cnt_map = {rid: int(c) for rid, c in cnt_rows if rid is not None}
    return {
        "ok": True,
        "data": [
            {
                "role_id": str(r.id),
                "role_code": r.role_code,
                "name": r.name,
                "description": r.description,
                "is_system": r.is_system,
                "data_scope": r.data_scope,
                "permissions": list(r.permissions or []),
                "status": r.status,
                "member_count": cnt_map.get(r.id, 0),
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


def _validate_permissions(perms: list[str]) -> list[str]:
    cleaned = list(dict.fromkeys(str(p).strip() for p in perms if str(p).strip()))
    unknown = [p for p in cleaned if p not in VALID_PERMISSION_CODES]
    if unknown:
        raise DomainError("INVALID_PERMISSION", f"存在未知权限码: {', '.join(unknown)}")
    return cleaned


@router.post("/admin/roles")
async def admin_create_role(
    req: CreateRoleReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "admin:roles", "需要角色权限管理权限。")
    code = req.role_code.strip()
    name = req.name.strip()
    if not code or not name:
        raise DomainError("INVALID_ROLE", "角色编码和角色名称不能为空。")
    if req.data_scope not in VALID_DATA_SCOPES:
        raise DomainError("INVALID_ROLE", f"不支持的数据范围: {req.data_scope}")
    perms = _validate_permissions(req.permissions)
    role = Role(
        role_code=code,
        name=name,
        description=req.description.strip(),
        is_system=False,
        data_scope=req.data_scope,
        permissions=perms,
        status="active",
    )
    db.add(role)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise DomainError("ROLE_EXISTS", f"角色编码 {code} 已存在。", status_code=409) from None
    return {
        "ok": True,
        "data": {
            "role_id": str(role.id),
            "role_code": role.role_code,
            "name": role.name,
            "data_scope": role.data_scope,
            "permissions": role.permissions,
        },
    }


@router.patch("/admin/roles/{role_id}")
async def admin_update_role(
    role_id: str,
    req: UpdateRoleReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "admin:roles", "需要角色权限管理权限。")
    r_uuid = _uuid(role_id, "role_id")
    role = (await db.execute(select(Role).where(Role.id == r_uuid))).scalar_one_or_none()
    if not role:
        raise DomainError("NOT_FOUND", "角色不存在。", status_code=404)
    if req.name is not None:
        if not req.name.strip():
            raise DomainError("INVALID_ROLE", "角色名称不能为空。")
        role.name = req.name.strip()
    if req.description is not None:
        role.description = req.description.strip()
    if req.data_scope is not None:
        if role.role_code == "admin" and req.data_scope != "all":
            raise DomainError("INVALID_OPERATION", "系统管理员角色的数据范围必须为全部组织。")
        role.data_scope = req.data_scope
    if req.permissions is not None:
        perms = _validate_permissions(req.permissions)
        if role.role_code == "admin" and not {"admin:roles", "admin:users"}.issubset(set(perms)):
            raise DomainError("INVALID_OPERATION", "不可移除系统管理员的角色管理与成员管理权限，防止系统锁死。")
        role.permissions = perms
    if req.status is not None:
        if role.role_code == "admin" and req.status != "active":
            raise DomainError("INVALID_OPERATION", "不可停用系统管理员角色。")
        role.status = req.status
    await db.commit()
    return {
        "ok": True,
        "data": {
            "role_id": str(role.id),
            "role_code": role.role_code,
            "name": role.name,
            "data_scope": role.data_scope,
            "permissions": list(role.permissions or []),
            "status": role.status,
        },
    }


@router.delete("/admin/roles/{role_id}")
async def admin_delete_role(
    role_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "admin:roles", "需要角色权限管理权限。")
    r_uuid = _uuid(role_id, "role_id")
    role = (await db.execute(select(Role).where(Role.id == r_uuid))).scalar_one_or_none()
    if not role:
        raise DomainError("NOT_FOUND", "角色不存在。", status_code=404)
    if role.is_system:
        raise DomainError("INVALID_OPERATION", f"内置角色「{role.name}」不可删除。", status_code=400)
    used_cnt = int((await db.execute(select(func.count(User.id)).where(User.role_id == r_uuid))).scalar_one())
    if used_cnt > 0:
        raise DomainError("ROLE_IN_USE", f"仍有 {used_cnt} 名成员关联此角色，请先调整成员角色。", status_code=409)
    await db.delete(role)
    await db.commit()
    return {"ok": True, "data": {"deleted": True, "role_id": role_id}}


@router.get("/admin/users")
async def list_users(
    q: str | None = Query(default=None),
    org_id: str | None = Query(default=None),
    role_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if not (user.has_perm("admin:users") or user.has_perm("admin:orgs")):
        raise DomainError("ROLE_FORBIDDEN", "需要成员或组织管理权限。", status_code=403)
    all_orgs = list((await db.execute(select(Organization))).scalars().all())
    org_by_id = {o.id: o for o in all_orgs}
    org_paths = build_org_path_map(all_orgs)
    all_roles = {r.id: r for r in (await db.execute(select(Role))).scalars().all()}
    rows = (await db.execute(select(User).order_by(User.created_at))).scalars().all()

    org_filter_set: set[uuid.UUID] | None = None
    if org_id:
        org_filter_set = compute_org_descendants(all_orgs, _uuid(org_id, "org_id"))
    role_filter_uuid = _uuid(role_id, "role_id") if role_id else None
    kw = (q or "").strip().lower()

    out = []
    for u in rows:
        if kw and kw not in u.username.lower() and kw not in u.display_name.lower():
            continue
        if org_filter_set is not None and u.org_id not in org_filter_set:
            continue
        if role_filter_uuid is not None and u.role_id != role_filter_uuid:
            continue
        if status and u.status != status:
            continue
        r = all_roles.get(u.role_id) if u.role_id else None
        o = org_by_id.get(u.org_id) if u.org_id else None
        out.append(
            {
                "user_id": str(u.id),
                "username": u.username,
                "display_name": u.display_name,
                "org_id": str(u.org_id) if u.org_id else None,
                "org_name": o.name if o else "未分配组织",
                "org_path": org_paths.get(u.org_id, "") if u.org_id else "",
                "role_id": str(u.role_id) if u.role_id else None,
                "role_code": r.role_code if r else "",
                "role_name": r.name if r else "未分配角色",
                "data_scope": r.data_scope if r else "self",
                "permissions": list(r.permissions or []) if r else [],
                "is_admin": bool(r and (r.role_code == "admin" or any(p.startswith("admin:") for p in (r.permissions or [])))),
                "key_prefix": u.key_prefix,
                "must_change_password": bool(u.must_change_password),
                "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
                "status": u.status,
                "created_at": u.created_at.isoformat(),
            }
        )
    return {"ok": True, "data": out}


async def _resolve_role_for_user(db: AsyncSession, role_id: str | None, role_code: str | None, *, default_code: str | None = None) -> Role:
    if role_id:
        r = (await db.execute(select(Role).where(Role.id == _uuid(role_id, "role_id")))).scalar_one_or_none()
        if not r:
            raise DomainError("NOT_FOUND", "指定的角色不存在。", status_code=404)
        return r
    code = (role_code or default_code or "").strip()
    if code:
        r = (await db.execute(select(Role).where(Role.role_code == code))).scalar_one_or_none()
        if not r:
            raise DomainError("NOT_FOUND", f"角色编码 {code} 不存在。", status_code=404)
        return r
    raise DomainError("INVALID_ROLE", "必须为成员指定一个角色。")


@router.post("/admin/users")
async def create_user(
    req: CreateUserReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "admin:users", "需要成员管理权限。")
    default_org, _ = await ensure_seed_data(db)
    uname = req.username.strip()
    dname = req.display_name.strip()
    if not uname or not dname:
        raise DomainError("INVALID_USER", "登录账号和显示姓名不能为空。")
    if req.org_id:
        org = (await db.execute(select(Organization).where(Organization.id == _uuid(req.org_id, "org_id")))).scalar_one_or_none()
        if not org:
            raise DomainError("NOT_FOUND", "指定的组织不存在。", status_code=404)
    else:
        org = default_org
    role = await _resolve_role_for_user(db, req.role_id, req.role_code, default_code="member")

    raw_pwd = (req.password or "").strip() or generate_temp_password()
    if len(raw_pwd) < 6:
        raise DomainError("INVALID_PASSWORD", "初始密码长度至少 6 位。")
    raw_key, k_hash, k_prefix = generate_user_key()
    new_u = User(
        username=uname,
        display_name=dname,
        password_hash=hash_password(raw_pwd),
        must_change_password=bool(req.must_change_password),
        key_hash=k_hash,
        key_prefix=k_prefix,
        org_id=org.id,
        role_id=role.id,
        status="active",
    )
    db.add(new_u)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise DomainError("USER_EXISTS", f"用户名 {uname} 已存在。", status_code=409) from None
    return {
        "ok": True,
        "data": {
            "user_id": str(new_u.id),
            "username": new_u.username,
            "display_name": new_u.display_name,
            "org_id": str(org.id),
            "org_name": org.name,
            "role_id": str(role.id),
            "role_code": role.role_code,
            "role_name": role.name,
            "initial_password": raw_pwd,  # Shown only once!
            "issued_key": raw_key,  # Shown only once!
            "key_prefix": k_prefix,
        },
    }


@router.patch("/admin/users/{user_id}")
async def update_user(
    user_id: str,
    req: UpdateUserReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "admin:users", "需要成员管理权限。")
    target = (await db.execute(select(User).where(User.id == _uuid(user_id)))).scalar_one_or_none()
    if not target:
        raise DomainError("NOT_FOUND", "用户不存在。", status_code=404)
    issued_key: str | None = None
    temp_password: str | None = None
    if req.display_name is not None:
        if not req.display_name.strip():
            raise DomainError("INVALID_USER", "显示姓名不能为空。")
        target.display_name = req.display_name.strip()
    if req.org_id is not None:
        o_uuid = _uuid(req.org_id, "org_id")
        if not (await db.execute(select(Organization.id).where(Organization.id == o_uuid))).scalar_one_or_none():
            raise DomainError("NOT_FOUND", "指定的组织不存在。", status_code=404)
        target.org_id = o_uuid
    if req.role_id is not None or req.role_code is not None:
        new_role = await _resolve_role_for_user(db, req.role_id, req.role_code)
        if target.id == user.id and "admin:users" not in (new_role.permissions or []):
            raise DomainError("INVALID_OPERATION", "不可将自己调整为无成员管理权限的角色。", status_code=400)
        target.role_id = new_role.id
    if req.status is not None:
        if target.id == user.id and req.status != "active":
            raise DomainError("INVALID_OPERATION", "不可停用当前登录账号。", status_code=400)
        target.status = req.status
        if req.status != "active":
            await revoke_user_sessions(db, target.id)
    if req.reset_password or (req.new_password is not None and req.new_password.strip()):
        temp_password = (req.new_password or "").strip() or generate_temp_password()
        if len(temp_password) < 6:
            raise DomainError("INVALID_PASSWORD", "新密码长度至少 6 位。")
        target.password_hash = hash_password(temp_password)
        target.must_change_password = True if req.must_change_password is None else bool(req.must_change_password)
        await revoke_user_sessions(db, target.id)
    elif req.must_change_password is not None:
        target.must_change_password = bool(req.must_change_password)
    if req.reset_key:
        issued_key, target.key_hash, target.key_prefix = generate_user_key()
    await db.commit()
    await attach_user_context(db, target)
    return {
        "ok": True,
        "data": {
            "user_id": str(target.id),
            "display_name": target.display_name,
            "org_id": str(target.org_id) if target.org_id else None,
            "org_name": target.org_name,
            "role_id": str(target.role_id) if target.role_id else None,
            "role_code": target.role_code,
            "role_name": target.role_name,
            "status": target.status,
            "key_prefix": target.key_prefix,
            "issued_key": issued_key,
            "temp_password": temp_password,
        },
    }


@router.get("/projects")
async def list_projects(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict[str, Any]:
    rows = (await db.execute(select(Project).order_by(Project.project_key))).scalars().all()
    return {
        "ok": True,
        "data": [
            {
                "project_id": str(p.id),
                "project_key": p.project_key,
                "name": p.name,
                "repos_registry": p.repos_registry,
                "default_profiles": p.default_profiles,
            }
            for p in rows
        ],
    }


@router.post("/projects")
async def upsert_project(
    req: CreateProjectReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "admin:projects", "需要平台配置权限才可修改项目与信任仓库登记。")
    proj = (await db.execute(select(Project).where(Project.project_key == req.project_key))).scalar_one_or_none()
    if proj is None:
        proj = Project(
            project_key=req.project_key,
            name=req.name,
            repos_registry=req.repos_registry,
            default_profiles=req.default_profiles,
        )
        db.add(proj)
    else:
        proj.name = req.name
        proj.repos_registry = req.repos_registry
        proj.default_profiles = req.default_profiles
    await db.commit()
    return {"ok": True, "data": {"project_id": str(proj.id), "project_key": proj.project_key}}


# ==================== STORY & TRACK LIFECYCLE ====================


async def _generate_story_key(db: AsyncSession, external_source: str, external_ref: str | None) -> str:
    if external_source == "zentao" and external_ref and external_ref.isdigit():
        candidate = f"SH-{external_ref}"
        exists = (await db.execute(select(Story.id).where(Story.story_key == candidate))).scalar_one_or_none()
        if not exists:
            return candidate
    count = (await db.execute(select(func.count(Story.id)))).scalar_one()
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"SH-{today}-{int(count) + 1:02d}"


@router.post("/tasks/init")
async def task_init(
    req: TaskInitReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _require_perm(user, "workflow:participate", "当前角色无权发起研发需求。")
    proj: Project | None = None
    if req.project_key:
        proj = (await db.execute(select(Project).where(Project.project_key == req.project_key))).scalar_one_or_none()

    track_key = req.track_key or req.track_type
    default_profile = "vue-frontend" if req.track_type == "frontend" else "java-backend"
    if proj and req.track_type in proj.default_profiles:
        default_profile = proj.default_profiles[req.track_type]
    stack_profile = req.stack_profile or default_profile

    if req.story_key:
        # Join existing Story with a new Track
        story = (await db.execute(select(Story).where(Story.story_key == req.story_key))).scalar_one_or_none()
        if not story:
            raise DomainError("NOT_FOUND", f"未找到需求 {req.story_key}。", status_code=404)
        if story.status == "cancelled":
            raise DomainError("STORY_CANCELLED", f"需求 {req.story_key} 已作废取消。")
        if req.figma_url and not story.figma_url:
            story.figma_url = req.figma_url
        # Crucial fix (Vulnerability 1): skip REQUIREMENT_RUNNING when Story requirement is already confirmed
        init_stage = "SCOPE_CONFIRMING" if story.req_status == "confirmed" else "REQUIREMENT_RUNNING"
    else:
        s_key = await _generate_story_key(db, req.external_source, req.external_ref)
        story = Story(
            story_key=s_key,
            project_id=proj.id if proj else None,
            external_source=req.external_source,
            external_ref=req.external_ref,
            title=req.title or (f"需求-{req.external_ref}" if req.external_ref else s_key),
            req_status="draft",
            figma_url=req.figma_url,
            created_by=user.id,
        )
        db.add(story)
        await db.flush()
        init_stage = "REQUIREMENT_RUNNING"
        await append_event(
            db,
            story_id=story.id,
            track_id=None,
            event_type="story_created",
            actor=user.username,
            payload={"story_key": story.story_key, "external_source": story.external_source, "external_ref": story.external_ref},
        )

    existing_track = (
        await db.execute(select(Track).where(Track.story_id == story.id, Track.track_key == track_key))
    ).scalar_one_or_none()
    if existing_track:
        raise DomainError(
            "TRACK_ALREADY_EXISTS",
            f"需求 {story.story_key} 下已存在名为 {track_key} 的交付流，请使用 task_inspect 查看或指定不同的 track_key。",
            {"track_id": str(existing_track.id)},
            status_code=409,
        )

    track = Track(
        story_id=story.id,
        track_key=track_key,
        track_type=req.track_type,
        stack_profile=stack_profile,
        flow_profile=req.flow_profile,
        owner_id=user.id,
        org_id=user.org_id,
        current_stage=init_stage,
        status="active",
        version=1,
        synced_contract_version=story.api_contract_version if req.track_type == "frontend" else 0,
        workspace_hint=req.workspace_hint,
    )
    db.add(track)
    await db.flush()
    if req.test_analysis_policy and req.test_analysis_policy != "inherit":
        if req.test_analysis_policy == "skip" and not (req.test_analysis_reason or "").strip():
            raise DomainError("SKIP_REASON_REQUIRED", "显式跳过测试分析必须填写原因 (test_analysis_reason)。")
        db.add(
            TestAnalysisPolicy(
                scope_type="track",
                scope_id=track.id,
                track_type=track.track_type,
                policy=req.test_analysis_policy,
                reason=(req.test_analysis_reason or "").strip() or None,
                updated_by=user.id,
            )
        )
    await append_event(
        db,
        story_id=story.id,
        track_id=track.id,
        event_type="track_initialized",
        actor=user.username,
        payload={
            "track_key": track_key,
            "initial_stage": init_stage,
            "stack_profile": stack_profile,
            "test_analysis_policy": req.test_analysis_policy,
        },
    )
    await db.commit()

    return {
        "ok": True,
        "data": {
            "story_id": str(story.id),
            "story_key": story.story_key,
            "story_title": story.title,
            "req_status": story.req_status,
            "track_id": str(track.id),
            "track_key": track.track_key,
            "track_type": track.track_type,
            "stack_profile": track.stack_profile,
            "current_stage": track.current_stage,
            "version": track.version,
        },
    }


def _canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _code_tree_fp(sha_map: Any) -> str:
    if not isinstance(sha_map, dict) or not sha_map:
        return ""
    return ",".join(
        f"{rk}:{str((rv or {}).get('base_commit') or '')}:{str((rv or {}).get('diff_sha256') or '')}"
        for rk, rv in sorted(sha_map.items())
        if isinstance(rv, dict)
    )


_TEST_CASE_STATUSES = ("MATCH", "MISMATCH", "NEEDS_CONFIRMATION", "UNVERIFIED", "NOT_APPLICABLE")
_REQUIRED_TEST_FILES = ("test-plan.json", "test-result.json", "test-cases.html", "test-report.html")


def _compute_canonical_test_conclusion(
    counts: dict[str, int],
    total_cases: int,
    *,
    has_baseline: bool = True,
    has_rule_gap: bool = False,
    has_evidence_gap: bool = False,
    pack_missing: bool = False,
) -> str:
    if not has_baseline or total_cases <= 0:
        return "UNVERIFIED"
    if counts.get("NOT_APPLICABLE", 0) == total_cases:
        return "UNVERIFIED"
    if counts.get("MISMATCH", 0) > 0:
        return "MISMATCH"
    if counts.get("NEEDS_CONFIRMATION", 0) > 0:
        return "NEEDS_CONFIRMATION"
    if counts.get("UNVERIFIED", 0) > 0 or has_rule_gap or has_evidence_gap or pack_missing:
        return "UNVERIFIED"
    return "MATCH"


async def _load_and_verify_test_artifacts(
    db: AsyncSession,
    story: Story,
    track: Track,
    execution_id: str,
    receipt: dict[str, Any] | None = None,
    run: Run | None = None,
) -> dict[str, Any]:
    """Load the 4 test-analysis artifacts for `execution_id` from DB and verify integrity strictly."""
    prefix = f"tracks/{track.track_key}/03-test/{execution_id}/"
    target_paths = [f"{prefix}{fn}" for fn in _REQUIRED_TEST_FILES]
    rows = (
        await db.execute(
            select(Artifact)
            .where(
                Artifact.story_id == story.id,
                Artifact.track_id == track.id,
                Artifact.rel_path.in_(target_paths),
            )
            .order_by(Artifact.version.desc())
        )
    ).scalars().all()

    by_name: dict[str, Artifact] = {}
    for row in rows:
        fname = row.rel_path[len(prefix) :]
        if fname not in by_name:
            by_name[fname] = row

    missing = [fn for fn in _REQUIRED_TEST_FILES if fn not in by_name]
    if missing:
        raise DomainError(
            "TEST_ARTIFACTS_MISSING",
            f"测试分析执行 {execution_id} 产物不完整，缺少: {', '.join(missing)}。请先完成生成并调用 artifact_commit 同步全部 4 个文件。",
            {"missing_files": missing, "execution_id": execution_id},
            status_code=400,
        )

    # Verify DB content hashes match recorded sha256
    for fn, art in by_name.items():
        if sha256_hex(art.content_text or "") != art.sha256:
            raise DomainError(
                "TEST_ARTIFACT_CORRUPTED",
                f"测试产物 {fn} 的内容摘要与记录不一致。",
                {"file": fn, "execution_id": execution_id},
                status_code=400,
            )

    try:
        plan_obj = json.loads(by_name["test-plan.json"].content_text)
        result_obj = json.loads(by_name["test-result.json"].content_text)
    except ValueError as exc:
        raise DomainError("TEST_ARTIFACT_INVALID_JSON", f"测试基线或结果 JSON 解析失败: {exc}", status_code=400) from None

    if not isinstance(plan_obj, dict) or not isinstance(result_obj, dict):
        raise DomainError("TEST_ARTIFACT_INVALID_JSON", "test-plan.json 和 test-result.json 必须为 JSON 对象。", status_code=400)

    if str(result_obj.get("execution_id") or "") != execution_id:
        raise DomainError(
            "TEST_EXECUTION_MISMATCH",
            f"test-result.json 的 execution_id ({result_obj.get('execution_id')!r}) 与当前执行 ({execution_id}) 不一致。",
            status_code=400,
        )
    if str(result_obj.get("method") or "") != "STATIC_ANALYSIS" or result_obj.get("executed_count") != 0:
        raise DomainError(
            "FORGED_EXECUTION_COUNT",
            "test-result.json 必须为 STATIC_ANALYSIS 且 executed_count 恒为 0。",
            status_code=400,
        )

    cases = result_obj.get("cases")
    if not isinstance(cases, list):
        raise DomainError("TEST_RESULT_INVALID", "test-result.json 缺少合法 cases 数组。", status_code=400)

    counts = {k: 0 for k in _TEST_CASE_STATUSES}
    for c in cases:
        if not isinstance(c, dict):
            raise DomainError("TEST_RESULT_INVALID", "test-result.json 包含非对象用例项。", status_code=400)
        st = str(c.get("status") or "").strip()
        if st not in counts:
            raise DomainError("TEST_RESULT_INVALID", f"test-result.json 包含非法用例状态: {st!r}", status_code=400)
        counts[st] += 1

    rules = result_obj.get("rules") or []
    has_rule_gap = False
    if isinstance(rules, list):
        for r in rules:
            if isinstance(r, dict) and r.get("applicable", True) and not (r.get("case_ids") or []):
                has_rule_gap = True
                break

    plan_sha = _canonical_sha256(plan_obj)
    res_baseline = result_obj.get("baseline") if isinstance(result_obj.get("baseline"), dict) else {}
    if res_baseline.get("plan_sha256") != plan_sha:
        raise DomainError(
            "TEST_BASELINE_MISMATCH",
            "test-result.json 中的 plan_sha256 与已上传的 test-plan.json 不一致。",
            status_code=400,
        )

    unreadable_files = [str(x) for x in (result_obj.get("unreadable_files") or []) if str(x).strip()]
    has_evidence_gap = bool(result_obj.get("has_evidence_gap") or unreadable_files)
    pack_missing = bool(result_obj.get("pack_missing"))

    expected_conclusion = _compute_canonical_test_conclusion(
        counts,
        len(cases),
        has_baseline=bool(plan_sha),
        has_rule_gap=has_rule_gap,
        has_evidence_gap=has_evidence_gap,
        pack_missing=pack_missing,
    )
    if str(result_obj.get("test_conclusion") or "") != expected_conclusion:
        raise DomainError(
            "TEST_RESULT_TAMPERED",
            f"test-result.json 的结论 ({result_obj.get('test_conclusion')!r}) 与服务端重算结论 ({expected_conclusion}) 不一致。",
            status_code=400,
        )
    if result_obj.get("counts") != counts or result_obj.get("total_cases") != len(cases):
        raise DomainError("TEST_RESULT_TAMPERED", "test-result.json 的统计计数与用例明细不一致。", status_code=400)

    # Cross-check receipt against verified DB artifacts when provided (during task_record)
    if isinstance(receipt, dict):
        rec_conc = str(receipt.get("test_conclusion") or "").strip()
        if rec_conc != expected_conclusion:
            raise DomainError(
                "TEST_RECEIPT_MISMATCH",
                f"回执 test_conclusion ({rec_conc!r}) 与已验证报告结论 ({expected_conclusion}) 不一致。",
                status_code=400,
            )
        if "counts" in receipt and receipt.get("counts") != counts:
            raise DomainError("TEST_RECEIPT_MISMATCH", "回执 counts 与已验证 test-result.json 不一致。", status_code=400)
        rec_base = receipt.get("baseline") if isinstance(receipt.get("baseline"), dict) else None
        if rec_base is not None and rec_base.get("plan_sha256") and rec_base.get("plan_sha256") != plan_sha:
            raise DomainError("TEST_RECEIPT_MISMATCH", "回执 baseline.plan_sha256 与已上传基线不一致。", status_code=400)
        rec_sha = receipt.get("code_tree_sha")
        res_sha = res_baseline.get("code_tree_sha")
        if isinstance(rec_sha, dict) and isinstance(res_sha, dict) and rec_sha and res_sha:
            if _code_tree_fp(rec_sha) != _code_tree_fp(res_sha):
                raise DomainError(
                    "TEST_SNAPSHOT_STALE",
                    "回执 code_tree_sha（含 base_commit 与 diff_sha256）与 test-result.json 基线不一致。",
                    status_code=409,
                )
        rec_art_shas = receipt.get("artifact_shas")
        if isinstance(rec_art_shas, dict):
            for fn, exp_sha in rec_art_shas.items():
                if fn in by_name and str(exp_sha) != by_name[fn].sha256:
                    raise DomainError(
                        "TEST_RECEIPT_MISMATCH",
                        f"回执中 {fn} 的摘要与服务端已存产物不一致。",
                        status_code=400,
                    )

    frozen = (run.input_scope or {}).get("_test") if run else None
    if frozen:
        if (res_baseline.get("req_snapshot_sha") != frozen["req_snapshot_sha"]
                or result_obj.get("story_key") != story.story_key or result_obj.get("track_key") != track.track_key
                or (receipt or {}).get("suite_version", frozen["suite_version"]) != frozen["suite_version"]
                or story.req_snapshot_sha != frozen["req_snapshot_sha"]
                or res_baseline.get("design_snapshot_sha") != track.design_snapshot_sha
                or res_baseline.get("contract_version") != story.api_contract_version
                or result_obj.get("depth") != run.input_scope["depth"]):
            raise DomainError("TEST_BASELINE_MISMATCH", "需求、设计、契约版本或分析深度已变化。", status_code=409)
        try:
            catalog = ((run.input_scope or {}).get("_handoff") or {}).get("quality_checks", {})
            validate_items(result_obj.get("cases", []), catalog)
            validate_items(result_obj.get("findings", []), catalog)
            by_id = index_cases(result_obj["cases"])
            for item in result_obj.get("findings", []):
                links = item.get("case_ids", [])
                if not isinstance(links, list) or any(key not in by_id for key in links):
                    raise ValueError("测试发现引用了不存在的用例")
                if item.get("check_id") and any(by_id[k].get("check_id") not in (None, item["check_id"]) for k in links):
                    raise ValueError("发现跨越不同的检查项，请拆分或省略 check_id")
            suite = merge_round(frozen, plan_obj, result_obj)
            if frozen.get("case_template") == 3:
                from spechub_content.testing import summary
                derived = summary(result_obj["cases"])
                derived.update(schema_version="3.0", test_strategy=frozen["test_strategy"], branch=frozen["branch"],
                               excluded_checks=plan_obj.get("excluded_checks", {}),
                               revisions=frozen.get("revisions", {}),
                               history=[r for r in frozen.get("history", []) if r["id"] in by_id])
                if any(result_obj.get(k) != v for k, v in derived.items()):
                    raise ValueError("用例索引、历史或策略与冻结数据不符")
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise DomainError("TEST_SUITE_CONFLICT", f"用例集校验失败，{exc}", status_code=409) from exc
        if (result_obj.get("progress") != suite["progress"] or result_obj.get("ledger") != suite["rows"]):
            raise DomainError("TEST_SUITE_CONFLICT", "用例版本或累计记录与服务端重算不符。", status_code=409)
        # Keep omitted failures available if a human later withdraws a disposition.
        quality_issue.restore_deferred(suite, (run.input_scope or {}).get("_deferred_cases"))
        bind_checks(suite, frozen, result_obj["cases"])
        run.input_scope = {**run.input_scope, "_suite": suite}

    return {
        "execution_id": execution_id,
        "depth": str(result_obj.get("depth") or "full"),
        "conclusion": expected_conclusion,
        "counts": counts,
        "total_cases": len(cases),
        "has_rule_gap": has_rule_gap,
        "has_evidence_gap": has_evidence_gap,
        "unreadable_files": unreadable_files,
        "rule_codes": [
            str(r.get("rule_code") or r.get("code") or "").strip()
            for r in (rules if isinstance(rules, list) else [])
            if isinstance(r, dict) and str(r.get("rule_code") or r.get("code") or "").strip()
        ],
        "method": "STATIC_ANALYSIS",
        "executed_count": 0,
        "coverage_scope": result_obj.get("coverage_scope"),
        "pack_missing": pack_missing,
        "step2_meta": result_obj.get("step2_meta") if isinstance(result_obj.get("step2_meta"), dict) else None,
        "baseline": res_baseline,
        "artifact_ids": {fn: str(art.id) for fn, art in by_name.items()},
        "artifact_shas": {fn: art.sha256 for fn, art in by_name.items()},
    }


async def _load_test_policy_context(
    db: AsyncSession, story: Story, track: Track
) -> tuple[str | None, str | None, str | None]:
    """Return (track_override, track_override_reason, project_policy)."""
    t_pol = (
        await db.execute(
            select(TestAnalysisPolicy).where(
                TestAnalysisPolicy.scope_type == "track",
                TestAnalysisPolicy.scope_id == track.id,
                TestAnalysisPolicy.track_type == track.track_type,
            )
        )
    ).scalar_one_or_none()
    track_override = t_pol.policy if t_pol else None
    track_override_reason = t_pol.reason if t_pol else None

    project_policy: str | None = None
    if story.project_id is not None:
        p_rows = (
            await db.execute(
                select(TestAnalysisPolicy).where(
                    TestAnalysisPolicy.scope_type == "project",
                    TestAnalysisPolicy.scope_id == story.project_id,
                    TestAnalysisPolicy.track_type.in_((track.track_type, "all")),
                )
            )
        ).scalars().all()
        by_tt = {r.track_type: r.policy for r in p_rows}
        project_policy = by_tt.get(track.track_type) or by_tt.get("all")
    return track_override, track_override_reason, project_policy


def _verify_test_step2_ack(
    track: Track,
    run: Run,
    verified: dict[str, Any],
) -> dict[str, Any]:
    """Ensure the test-analysis run genuinely completed Step-2 snapshot + rule selection (Finding A)."""
    detail = run.usage_detail if isinstance(run.usage_detail, dict) else {}
    step2 = detail.get("_test_step2_ack")
    if not isinstance(step2, dict) or step2.get("phase") != "step2":
        raise DomainError(
            "TEST_STEP2_RULES_REQUIRED",
            "测试分析尚未在保存 test-plan.json 后完成第二步代码取证与规则装配（spec_get_rules），"
            "首轮规则或零规则不能替代第二步！",
            status_code=400,
        )
    v_base = verified.get("baseline") or {}
    if step2.get("plan_sha256") != v_base.get("plan_sha256"):
        raise DomainError(
            "TEST_BASELINE_MISMATCH",
            "第二步规则装配所绑定的 plan_sha256 与已提交的 test-plan.json 不一致。",
            status_code=400,
        )
    if track.change_repos:
        if step2.get("snapshot_ok") is not True or not isinstance(step2.get("code_tree_sha"), dict) or not step2.get("code_tree_sha"):
            raise DomainError(
                "TEST_SNAPSHOT_REQUIRED",
                "本 Track 存在变更仓库，但第二步未取得完整代码快照锁，禁止记账为有效报告。",
                status_code=400,
            )
        if _code_tree_fp(step2.get("code_tree_sha")) != _code_tree_fp(v_base.get("code_tree_sha")):
            raise DomainError(
                "TEST_SNAPSHOT_STALE",
                "第二步取证快照与报告基线 code_tree_sha 不一致，请重新执行测试分析。",
                status_code=409,
            )
    if step2.get("rules_sha256") != v_base.get("rules_sha256"):
        raise DomainError(
            "TEST_RULES_STALE",
            "第二步规则摘要 (rules_sha256) 与报告基线不一致，请重新选规并生成报告。",
            status_code=409,
        )
    result_codes = set(verified.get("rule_codes") or [])
    missing_codes = [str(rc) for rc in (step2.get("rule_codes") or []) if str(rc) not in result_codes]
    if missing_codes:
        raise DomainError(
            "RULE_OMITTED",
            f"第二步已装配的规范未全部写入 test-result.json rules 清单: {', '.join(missing_codes)}",
            {"missing_rule_codes": missing_codes},
            status_code=400,
        )
    return step2


async def _build_test_analysis_summary(
    db: AsyncSession,
    story: Story,
    track: Track,
    current_fp: str = "",
    *,
    current_rules_sha256: str | None = None,
    rules_check_status: str | None = None,
) -> dict[str, Any]:
    track_ov, track_ov_reason, proj_pol = await _load_test_policy_context(db, story, track)
    latest_dec_ev = await latest_schedule(db, track.id)
    runs = select(Run).where(Run.track_id == track.id, Run.role == "test-analysis").order_by(
        Run.started_at.desc(), Run.id.desc()
    )
    latest_run = await db.scalar(runs.limit(1))
    # Older clients sometimes supplied need_human only at the top level. The
    # pause event identifies these rounds even if their result lacks outcome.
    paused = set(await db.scalars(select(Event.payload["run_id"].as_string()).where(
        Event.track_id == track.id, Event.event_type == "run_paused_need_human", Event.actor == "test-analysis"
    ))) if latest_run else set()
    needs_human = bool(latest_run and (
        (latest_run.output_json or {}).get("outcome") == "need_human" or str(latest_run.id) in paused
    ))
    latest_ok = None
    if latest_run:
        if latest_run.status == "succeeded" and not needs_human:
            latest_ok = latest_run
        else:
            prior = runs.where(Run.status == "succeeded",
                               func.coalesce(Run.output_json["outcome"].as_string(), "") != "need_human")
            if paused:
                prior = prior.where(Run.id.not_in([uuid.UUID(rid) for rid in paused if rid]))
            latest_ok = await db.scalar(prior.limit(1))

    dec_payload = dict(latest_dec_ev.payload or {}) if latest_dec_ev else {}
    summary: dict[str, Any] = {
        "track_override": track_ov or "inherit",
        "track_override_reason": track_ov_reason,
        "project_policy": proj_pol or settings.test_analysis_default_policy,
        "latest_decision": dec_payload or None,
        "status": "not_run",
        "depth": dec_payload.get("depth"),
        "decision_reason": dec_payload.get("reason"),
        "conclusion": None,
        "counts": None,
        "executed_count": 0,
        "method": "STATIC_ANALYSIS",
        "execution_id": None,
        "is_stale": False,
        "report_artifact_id": None,
        "cases_artifact_id": None,
        "last_error": None,
    }

    if latest_ok:
        saved = latest_ok.input_scope or {}
        if saved.get("_suite") and saved["_test"]["req_snapshot_sha"] == story.req_snapshot_sha:
            summary["progress"] = saved["_suite"]["progress"]
            meta = (latest_ok.usage_detail or {}).get("_verified_test_summary") or {}
            ids = meta.get("artifact_ids") or {}
            summary["report_artifact_id"] = ids.get("test-report.html")
            summary["cases_artifact_id"] = ids.get("test-cases.html")
            summary["progress_execution_id"] = latest_ok.execution_id
    status = round_status(
        latest_dec_ev.created_at if latest_dec_ev else None, summary["depth"],
        latest_run.started_at if latest_run else None, latest_run.status if latest_run else None, needs_human,
    )
    summary["status"] = status
    if status in ("not_run", "skipped", "pending"):
        return summary
    if status in ("running", "need_human"):
        summary["execution_id"] = latest_run.execution_id
        if status == "need_human":
            out = latest_run.output_json or {}
            summary["questions"] = out.get("questions") or []
    elif status == "failed":
        summary["execution_id"] = latest_run.execution_id
        out = latest_run.output_json if isinstance(latest_run.output_json, dict) else {}
        summary["last_error"] = str(out.get("summary") or out.get("error") or out.get("reason") or "测试分析执行失败")
    elif latest_ok is not None:
        # Never trust run.output_json alone: strictly derive status/conclusion/counts from verified DB artifacts
        # AND Step-2 snapshot/rule evidence (Findings 01, A, C).
        try:
            verified = await _load_and_verify_test_artifacts(db, story, track, latest_ok.execution_id, receipt=None)
            _verify_test_step2_ack(track, latest_ok, verified)
        except DomainError as exc:
            summary["status"] = "failed"
            summary["execution_id"] = latest_ok.execution_id
            summary["step2_verified"] = False
            summary["last_error"] = f"已登记的测试分析产物或取证步骤校验未通过：{exc.message}"
            summary["conclusion"] = None
            summary["counts"] = None
            return summary

        summary["status"] = "completed"
        summary["step2_verified"] = True
        summary["execution_id"] = latest_ok.execution_id
        summary["depth"] = verified["depth"] or summary["depth"]
        summary["conclusion"] = verified["conclusion"]
        summary["counts"] = verified["counts"]
        summary["has_rule_gap"] = verified["has_rule_gap"]
        summary["has_evidence_gap"] = verified["has_evidence_gap"]
        summary["unreadable_files"] = verified["unreadable_files"]
        summary["coverage_scope"] = verified["coverage_scope"]
        summary["pack_missing"] = verified["pack_missing"]
        summary["method"] = "STATIC_ANALYSIS"
        summary["executed_count"] = 0
        summary["report_artifact_id"] = verified["artifact_ids"].get("test-report.html")
        summary["cases_artifact_id"] = verified["artifact_ids"].get("test-cases.html")

        v_base = verified.get("baseline") or {}
        stale_reasons: list[str] = []
        run_fp = _code_tree_fp(v_base.get("code_tree_sha"))
        eff_cur_fp = current_fp or _code_tree_fp(track.code_tree_sha)
        if run_fp and eff_cur_fp and run_fp != eff_cur_fp:
            stale_reasons.append("代码指纹或基准提交 (base_commit) 已变更")
        if v_base.get("req_snapshot_sha") and story.req_snapshot_sha and v_base.get("req_snapshot_sha") != story.req_snapshot_sha:
            stale_reasons.append("需求快照已变更")
        if v_base.get("design_snapshot_sha") and track.design_snapshot_sha and v_base.get("design_snapshot_sha") != track.design_snapshot_sha:
            stale_reasons.append("设计快照已变更")
        if v_base.get("contract_version") is not None and int(v_base.get("contract_version") or 0) != int(story.api_contract_version or 0):
            stale_reasons.append("接口契约版本已变更")

        # Rule version check: prefer live current_rules_sha256 from Bridge; never fake "verified" when live check is unknown!
        eff_rules_sha = current_rules_sha256
        base_rules_sha = v_base.get("rules_sha256")
        if rules_check_status == "unknown":
            summary["rules_check_status"] = "unknown"
        elif eff_rules_sha and base_rules_sha:
            if eff_rules_sha != base_rules_sha:
                stale_reasons.append("规范规则版本已变更")
                summary["rules_check_status"] = "stale"
            else:
                summary["rules_check_status"] = "verified"
        else:
            # Never reuse an older historical event's rules_sha256 to claim current rules are verified!
            summary["rules_check_status"] = rules_check_status or "unknown"

        summary["is_stale"] = bool(stale_reasons)
        summary["stale_reasons"] = stale_reasons
    return summary


async def _serialize_track_inspection(db: AsyncSession, story: Story, track: Track) -> dict[str, Any]:
    active_run = (
        await db.execute(select(Run).where(Run.track_id == track.id, Run.status == "in_flight"))
    ).scalar_one_or_none()
    receipts = await receipt_states(db, [track.id]) if active_run else {}
    pending_gate = (
        await db.execute(select(Gate).where(Gate.track_id == track.id, Gate.status == "pending"))
    ).scalar_one_or_none()
    open_blockers = (
        await db.execute(
            select(func.count(SpecFinding.id)).where(
                SpecFinding.track_id == track.id,
                SpecFinding.status == "open",
                SpecFinding.severity == "blocker",
            )
        )
    ).scalar_one()
    last_done = (
        await db.execute(
            select(Run)
            .where(Run.track_id == track.id, Run.status != "in_flight", Run.role != "orchestrator")
            .order_by(desc(Run.finished_at), desc(Run.started_at))
            .limit(1)
        )
    ).scalar_one_or_none()
    latest_gate = (
        await db.execute(
            select(Gate)
            .where(Gate.track_id == track.id)
            .order_by(desc(Gate.created_at))
            .limit(1)
        )
    ).scalar_one_or_none()

    contract_drift_pending = (
        track.track_type == "frontend"
        and track.synced_contract_version < story.api_contract_version
        and bool(story.api_drift_summary)
    )

    last_out = (last_done.output_json or {}) if last_done else {}
    last_outcome = "failed" if last_done and last_done.status == "failed" else last_out.get("outcome")
    test_summary = await _build_test_analysis_summary(db, story, track)
    if track.current_stage == "TEST_ANALYSIS_RUNNING" and test_summary["status"] in ("need_human", "pending"):
        last_outcome = "need_human" if test_summary["status"] == "need_human" else None
    if track.current_stage.endswith("_CONFIRMING"):
        last_outcome = None
    return {
        "story": {
            "story_id": str(story.id),
            "story_key": story.story_key,
            "title": story.title,
            "external_source": story.external_source,
            "external_ref": story.external_ref,
            "req_status": story.req_status,
            "req_snapshot_sha": story.req_snapshot_sha,
            "figma_url": story.figma_url,
            "api_contract_status": story.api_contract_status,
            "api_target_group": story.api_target_group,
            "api_refs": story.api_refs,
            "api_contract_version": story.api_contract_version,
            "api_drift_summary": story.api_drift_summary,
            "status": story.status,
        },
        "track": {
            "track_id": str(track.id),
            "track_key": track.track_key,
            "track_type": track.track_type,
            "stack_profile": track.stack_profile,
            "flow_profile": track.flow_profile,
            "current_stage": track.current_stage,
            "phase": STAGE_TO_PHASE.get(track.current_stage, "unknown"),
            "status": track.status,
            "blocked_reason": track.blocked_reason,
            "version": track.version,
            "change_repos": track.change_repos,
            "reference_repos": track.reference_repos,
            "target_branch": track.target_branch,
            "git_bases": track.git_bases,
            "git_protocol": 1,
            "development_template": 2, "review_template": 2, "case_template": 3, "delivery_template": 2,
            "design_template": 2,
            "requirement_template": 2,
            "design_snapshot_sha": track.design_snapshot_sha,
            "code_tree_sha": track.code_tree_sha,
            "synced_contract_version": track.synced_contract_version,
            "contract_drift_pending": contract_drift_pending,
            "rework_count": track.rework_count,
            "consecutive_fail_count": track.consecutive_fail_count,
            "mr_links": track.mr_links,
        },
        "active_run": (
            {
                "run_id": str(active_run.id),
                "receipt_status": receipts.get(track.id),
                "role": active_run.role,
                "execution_id": active_run.execution_id,
                "engine": active_run.engine,
                "engine_session_id": active_run.engine_session_id,
                "spec_bundle_id": active_run.spec_bundle_id,
                "spec_acknowledged": active_run.spec_ack_at is not None,
                "loaded_rule_codes": active_run.loaded_rule_codes,
                "handoff": (active_run.input_scope or {}).get("_handoff"),
            }
            if active_run
            else None
        ),
        "pending_gate": (
            {
                "gate_id": str(pending_gate.id),
                "gate_type": pending_gate.gate_type,
                "summary": pending_gate.summary,
                "payload": pending_gate.payload,
                "choices": gate_choices(pending_gate.gate_type, pending_gate.payload or {}),
                "payload_sha256": pending_gate.payload_sha256,
            }
            if pending_gate
            else None
        ),
        "latest_gate": (
            {
                "gate_id": str(latest_gate.id),
                "gate_type": latest_gate.gate_type,
                "status": latest_gate.status,
                "decision": latest_gate.decision,
                "comment": latest_gate.comment,
                "channel": latest_gate.channel,
                "confirmed_options": (latest_gate.payload or {}).get("confirmed_options") or {},
                "decided_at": latest_gate.decided_at.isoformat() if latest_gate.decided_at else None,
            }
            if latest_gate
            else None
        ),
        "open_lint_blockers": int(open_blockers),
        "test_analysis": test_summary,
        "next_action": next_action(
            track.current_stage, track.status, active=bool(active_run), pending=bool(pending_gate),
            gate=latest_gate.gate_type if latest_gate else None,
            decision=latest_gate.decision if latest_gate and latest_gate.status != "expired" else None,
            outcome=last_outcome, contract_drift=contract_drift_pending,
        ),
        "last_completed_run": (
            {
                "run_id": str(last_done.id),
                "execution_id": last_done.execution_id,
                "role": last_done.role,
                "status": last_done.status,
                "output_json": last_done.output_json,
                "outcome": last_out.get("outcome") or last_done.status,
                "questions": last_out.get("questions") if last_out.get("outcome") == "need_human" else None,
                "summary": str(
                    ((last_done.output_json or {}) if isinstance(last_done.output_json, dict) else {}).get("summary") or ""
                )[:300],
                "finished_at": last_done.finished_at.isoformat() if last_done.finished_at else None,
            }
            if last_done
            else None
        ),
    }


async def _project_origins(db: AsyncSession, story: Story) -> dict[str, str]:
    """Send comparison keys, not the project's private clone URLs, to the Bridge."""
    if not story.project_id:
        return {}
    project = await db.get(Project, story.project_id)
    origins = {}
    for row in (project.repos_registry or []) if project else []:
        if not isinstance(row, dict):
            continue
        name, url = str(row.get("name") or "").strip(), str(row.get("git_url") or "").strip()
        if name and url:
            key = origin_id(url)
            if origins.setdefault(name, key) != key:
                origins[name] = ""  # contradictory registry entries never select a clone
    return origins


@router.get("/tracks/{track_id}")
async def inspect_track(
    track_id: str,
    lock_state_only: bool = False,
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    track = (await db.execute(select(Track).where(Track.id == _uuid(track_id, "track_id")))).scalar_one_or_none()
    if not track:
        raise DomainError("NOT_FOUND", f"未找到 Track: {track_id}", status_code=404)
    story = (await db.execute(select(Story).where(Story.id == track.story_id))).scalar_one()
    if lock_state_only:
        # Bridge polling does not need handoffs, artifacts, gate payloads or test ledgers.
        active = await db.scalar(select(Run.id).where(Run.track_id == track.id, Run.status == "in_flight").limit(1))
        stopped_writer = await db.scalar(select(Run.id).where(
            Run.track_id == track.id, Run.status == "cancelled", Run.role == "development"
        ).limit(1))
        gate = await db.scalar(select(Gate).where(Gate.track_id == track.id).order_by(desc(Gate.created_at)).limit(1))
        return {"ok": True, "data": {
            "story": {"story_key": story.story_key, "status": story.status},
            "track": {"track_id": str(track.id), "status": track.status, "current_stage": track.current_stage,
                      "target_branch": track.target_branch, "version": track.version},
            "active_run": bool(active), "cancelled_writer": bool(stopped_writer),
            "latest_gate": {"gate_type": gate.gate_type, "status": gate.status, "decision": gate.decision} if gate else None,
        }}
    data = await _serialize_track_inspection(db, story, track)
    if story.project_id:
        data["_repo_origins"] = await _project_origins(db, story)
    return {"ok": True, "data": data}


@router.get("/stories/{story_key}")
async def inspect_story(
    story_key: str,
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    story = (await db.execute(select(Story).where(Story.story_key == story_key))).scalar_one_or_none()
    if not story:
        raise DomainError("NOT_FOUND", f"未找到需求: {story_key}", status_code=404)
    tracks = (await db.execute(select(Track).where(Track.story_id == story.id).order_by(Track.created_at))).scalars().all()
    items = [await _serialize_track_inspection(db, story, t) for t in tracks]
    return {"ok": True, "data": {"story_key": story.story_key, "tracks": items}}


@router.get("/projects/{project_key}/test-policy")
async def get_project_test_policy(
    project_key: str,
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    proj = (await db.execute(select(Project).where(Project.project_key == project_key))).scalar_one_or_none()
    if not proj:
        raise DomainError("NOT_FOUND", f"未找到项目: {project_key}", status_code=404)
    rows = (
        await db.execute(
            select(TestAnalysisPolicy).where(
                TestAnalysisPolicy.scope_type == "project",
                TestAnalysisPolicy.scope_id == proj.id,
            )
        )
    ).scalars().all()
    return {
        "ok": True,
        "data": {
            "project_key": proj.project_key,
            "server_default_policy": settings.test_analysis_default_policy,
            "policies": [
                {
                    "track_type": r.track_type,
                    "policy": r.policy,
                    "reason": r.reason,
                    "updated_at": r.updated_at.isoformat() if r.updated_at else None,
                }
                for r in rows
            ],
        },
    }


@router.put("/projects/{project_key}/test-policy")
async def put_project_test_policy(
    project_key: str,
    req: ProjectTestPolicyReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    proj = (await db.execute(select(Project).where(Project.project_key == project_key))).scalar_one_or_none()
    if not proj:
        raise DomainError("NOT_FOUND", f"未找到项目: {project_key}", status_code=404)
    tt = (req.track_type or "").strip().lower()
    if not tt:
        raise DomainError("INVALID_TRACK_TYPE", "track_type 不能为空。")
    existing = (
        await db.execute(
            select(TestAnalysisPolicy).where(
                TestAnalysisPolicy.scope_type == "project",
                TestAnalysisPolicy.scope_id == proj.id,
                TestAnalysisPolicy.track_type == tt,
            )
        )
    ).scalar_one_or_none()
    if existing:
        existing.policy = req.policy
        existing.reason = (req.reason or "").strip() or None
        existing.updated_by = user.id
        existing.updated_at = utcnow()
    else:
        db.add(
            TestAnalysisPolicy(
                scope_type="project",
                scope_id=proj.id,
                track_type=tt,
                policy=req.policy,
                reason=(req.reason or "").strip() or None,
                updated_by=user.id,
            )
        )
    await db.commit()
    return {
        "ok": True,
        "data": {"project_key": proj.project_key, "track_type": tt, "policy": req.policy, "reason": req.reason},
    }


@router.post("/tracks/{track_id}/test-analysis/action")
async def track_test_analysis_action(
    track_id: str,
    req: TrackTestActionReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    story, track = await _lock_story_and_track(db, track_id)
    if story.status == "cancelled" or track.status != "active":
        raise DomainError("INVALID_STATE", f"当前状态 ({story.status}/{track.status}) 不允许执行测试分析操作。", status_code=409)

    visible_orgs = await _resolve_visible_org_ids(db, user)
    if not _can_mutate_track_sync(track, user, visible_orgs):
        raise DomainError("FORBIDDEN", "当前账号无权操作此 Track 的测试分析策略。", status_code=403)

    # Idempotency check via request_id against prior test_analysis_decided events
    if req.request_id:
        prior_evs = (
            await db.execute(
                select(Event)
                .where(Event.track_id == track.id, Event.event_type == "test_analysis_decided")
                .order_by(Event.seq.desc())
                .limit(20)
            )
        ).scalars().all()
        for pev in prior_evs:
            if isinstance(pev.payload, dict) and pev.payload.get("request_id") == req.request_id:
                return {
                    "ok": True,
                    "data": {
                        "idempotent_replay": True,
                        "action": req.action,
                        "current_stage": track.current_stage,
                        "version": track.version,
                    },
                }

    _check_cas(track, req.expected_version)

    inflight = (
        await db.execute(select(Run).where(Run.track_id == track.id, Run.status == "in_flight"))
    ).scalar_one_or_none()
    if inflight:
        raise DomainError(
            "TRACK_ALREADY_IN_FLIGHT",
            f"当前 Track 存在在途运行角色 ({inflight.role})，禁止并发调整或重跑测试分析。",
            status_code=409,
        )

    expired_gids: list[str] = []
    if req.action == "set_override":
        if not req.policy:
            raise DomainError("POLICY_REQUIRED", "set_override 必须提供 policy (inherit|full|light|skip)。")
        if req.policy == "skip" and not (req.reason or "").strip():
            raise DomainError("SKIP_REASON_REQUIRED", "显式跳过测试分析必须填写原因 (reason)。")
        existing = (
            await db.execute(
                select(TestAnalysisPolicy).where(
                    TestAnalysisPolicy.scope_type == "track",
                    TestAnalysisPolicy.scope_id == track.id,
                    TestAnalysisPolicy.track_type == track.track_type,
                )
            )
        ).scalar_one_or_none()
        if req.policy == "inherit":
            if existing:
                await db.delete(existing)
        elif existing:
            existing.policy = req.policy
            existing.reason = (req.reason or "").strip() or None
            existing.updated_by = user.id
            existing.updated_at = utcnow()
        else:
            db.add(
                TestAnalysisPolicy(
                    scope_type="track",
                    scope_id=track.id,
                    track_type=track.track_type,
                    policy=req.policy,
                    reason=(req.reason or "").strip() or None,
                    updated_by=user.id,
                )
            )
        track.version += 1
        await append_event(
            db,
            story_id=track.story_id,
            track_id=track.id,
            event_type="test_analysis_decided",
            actor=user.username,
            payload={
                "trigger_source": "manual_override",
                "policy": req.policy,
                "depth": req.policy if req.policy in ("full", "light", "skip") else None,
                "reason": (req.reason or "").strip() or f"人工设置 Track 覆盖策略为 {req.policy}",
                "request_id": req.request_id,
                "code_tree_sha": track.code_tree_sha,
            },
        )
    elif req.action == "skip":
        if track.current_stage != "TEST_ANALYSIS_RUNNING":
            raise DomainError(
                "INVALID_STAGE_TRANSITION",
                f"仅在 TEST_ANALYSIS_RUNNING 阶段允许跳过本轮测试分析，当前阶段为 {track.current_stage}。",
                status_code=409,
            )
        reason_txt = (req.reason or "").strip()
        if not reason_txt:
            raise DomainError("SKIP_REASON_REQUIRED", "跳过本轮测试分析必须填写原因 (reason)。")
        prev_stage = track.current_stage
        track.current_stage = "CODE_CONFIRMING"
        track.version += 1
        await append_event(
            db,
            story_id=track.story_id,
            track_id=track.id,
            event_type="test_analysis_decided",
            actor=user.username,
            payload={
                "trigger_source": "manual_skip",
                "policy": "skip",
                "depth": "skip",
                "reason": reason_txt,
                "request_id": req.request_id,
                "code_tree_sha": track.code_tree_sha,
            },
        )
        await append_event(
            db,
            story_id=track.story_id,
            track_id=track.id,
            event_type="stage_changed",
            actor=user.username,
            payload={"from": prev_stage, "to": "CODE_CONFIRMING", "reason": reason_txt},
        )
    elif req.action == "rerun":
        if track.current_stage not in ("CODE_CONFIRMING", "TEST_ANALYSIS_RUNNING"):
            raise DomainError(
                "INVALID_STAGE_TRANSITION",
                f"仅在 CODE_CONFIRMING 或 TEST_ANALYSIS_RUNNING 阶段允许重跑测试分析，当前阶段为 {track.current_stage}。",
                status_code=409,
            )
        ensure_pending(await select_round(db, story, track, ""))
        # Expire any pending confirm_code gate before moving back to TEST_ANALYSIS_RUNNING
        for old_g in (
            await db.execute(select(Gate).where(Gate.track_id == track.id, Gate.status == "pending"))
        ).scalars():
            old_g.status = "expired"
            expired_gids.append(str(old_g.id))
        depth = req.policy if req.policy in ("full", "light") else "full"
        prev_stage = track.current_stage
        track.current_stage = "TEST_ANALYSIS_RUNNING"
        track.version += 1
        await append_event(
            db,
            story_id=track.story_id,
            track_id=track.id,
            event_type="test_analysis_decided",
            actor=user.username,
            payload={
                "trigger_source": "manual_rerun",
                "policy": depth,
                "depth": depth,
                "reason": (req.reason or "").strip() or "人工发起重新测试分析",
                "request_id": req.request_id,
                "code_tree_sha": track.code_tree_sha,
            },
        )
        if prev_stage != "TEST_ANALYSIS_RUNNING":
            await append_event(
                db,
                story_id=track.story_id,
                track_id=track.id,
                event_type="stage_changed",
                actor=user.username,
                payload={"from": prev_stage, "to": "TEST_ANALYSIS_RUNNING", "reason": "manual_rerun"},
            )

    await _touch_story(db, track.story_id)
    await db.commit()
    for egid in expired_gids:
        gate_waiter.notify(egid)
    return {
        "ok": True,
        "data": {
            "action": req.action,
            "current_stage": track.current_stage,
            "version": track.version,
            "expired_gate_ids": expired_gids,
        },
    }


@router.post("/tracks/{track_id}/dispatch")
async def dispatch_role(
    track_id: str,
    req: DispatchReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    story, track = await _lock_story_and_track(db, track_id)
    if story.status == "cancelled":
        raise DomainError("STORY_CANCELLED", f"需求 {story.story_key} 已作废取消，禁止继续派发。", status_code=409)

    _check_cas(track, req.expected_version)
    check_can_dispatch(track.current_stage, track.status, req.role)

    inflight = (
        await db.execute(select(Run).where(Run.track_id == track.id, Run.status == "in_flight"))
    ).scalar_one_or_none()
    if inflight:
        raise DomainError(
            "TRACK_ALREADY_IN_FLIGHT",
            f"当前 Track 已有在途运行角色 ({inflight.role}, execution_id={inflight.execution_id})，禁止并发重复派发。",
            {"active_run_id": str(inflight.id), "execution_id": inflight.execution_id},
            status_code=409,
        )

    prev_run = (
        await db.execute(
            select(Run)
            .where(Run.track_id == track.id, Run.role == req.role, Run.engine == req.engine)
            .order_by(desc(Run.started_at))
            .limit(1)
        )
    ).scalar_one_or_none()

    raw_token = generate_run_token()
    exec_id = f"exec_{uuid.uuid4().hex[:12]}"
    bundle_id = req.spec_bundle_id or f"bundle_{track.stack_profile}_{req.role}"
    init_detail: dict[str, Any] | None = None
    if isinstance(req.scope, dict) and "_lint_required" in req.scope:
        init_detail = {"_lint_required": bool(req.scope.get("_lint_required"))}

    reserved = {"_review_state", "_capability_candidates", "_rule_selection", "_deferred_cases", "_file_index", "_layout_index", "_tweak_review", "_probes", "_suite", "_handoff", "_test", "mode", "suite_version", "selected_case_ids", "resume_plan"}
    effective_scope = {k: v for k, v in (req.scope or {}).items() if k not in reserved}
    handoff = await build_handoff(db, story, track, req.role, exec_id)
    if req.role in ("development", "code-review", "test-analysis"):
        try:
            handoff["quality_checks"] = await quality_issue.catalog_for(db, story, track)
        except ValueError as exc:
            raise DomainError("DESIGN_SCOPE_MISMATCH", "设计检查项与当前仓库不符，请核对已确认设计和仓库范围。", status_code=409) from exc
    if req.role in ("design", "development", "code-review", "test-analysis"):
        handoff["capabilities"] = await project_capabilities.applicable(db, story, track)
    effective_scope["_handoff"] = handoff
    if req.role == "test-analysis":
        task = await select_round(db, story, track, exec_id, handoff["quality_checks"])
        ensure_pending(task)
        if task["mode"] == "supplement" and (not req.specialist or req.specialist.case_template != 3):
            raise DomainError("TEST_UPGRADE_REQUIRED", "设计变更补测需要支持逐项预期的测试客户端。", status_code=409)
        if task.get("plan") is None and req.specialist and req.specialist.case_template:
            task.setdefault("case_template", req.specialist.case_template)
        if task.get("case_template") == 3:
            from spechub_content.testing import strategy
            task.setdefault("test_strategy", strategy(handoff))
            task["branch"] = track.target_branch
            handoff["test_strategy"] = task["test_strategy"]
        effective_scope["_deferred_cases"] = task.pop("_deferred_cases", None)
        effective_scope["_test"] = task
        selection = {k: task[k] for k in ("mode", "suite_version", "selected_case_ids")}
        selection["resume_plan"] = bool(task["plan"])
        if task.get("design_delta"):
            selection["design_delta"] = task["design_delta"]
        if task.get("case_template") == 3:
            selection["case_template"] = 3
        effective_scope.update(selection)
        handoff["test"] = selection
        latest_dec_ev = await latest_schedule(db, track.id)
        dec_p = dict(latest_dec_ev.payload or {}) if latest_dec_ev else {}
        srv_depth = str(dec_p.get("depth") or "full")
        if srv_depth not in ("full", "light"):
            srv_depth = "full"
        handoff["test"]["depth"] = srv_depth
        req_depth = effective_scope.get("depth")
        if req_depth is not None and str(req_depth) != srv_depth:
            raise DomainError(
                "DISPATCH_SCOPE_CONFLICT",
                f"派发参数 depth={req_depth} 与服务端锁定的测试策略深度 ({srv_depth}) 冲突。",
                {"expected_depth": srv_depth, "requested_depth": req_depth},
                status_code=409,
            )
        effective_scope.update(
            {
                "depth": srv_depth,
                "decision_reason": dec_p.get("reason") or "服务端测试分析策略触发",
                "track_type": track.track_type,
                "stack_profile": track.stack_profile,
                "change_repos": list(track.change_repos or []),
                "verification_method": "STATIC_ANALYSIS",
            }
        )

    await specialists.prepare(db, story, track, handoff, req.specialist, prev_run is not None)
    if req.specialist and req.specialist.knowledge and req.role in ("development", "design"):
        handoff["capability_candidates"] = await project_capabilities.recent_candidates(
            db, track, req.specialist.environment)
    run = Run(
        story_id=track.story_id,
        track_id=track.id,
        role=req.role,
        engine=req.engine,
        engine_session_id=None,
        execution_id=exec_id,
        run_token_hash=sha256_hex(raw_token),
        spec_bundle_id=bundle_id,
        status="in_flight",
        inherited_from=prev_run.id if prev_run else None,
        input_scope=effective_scope,
        usage_detail=init_detail,
    )
    track.version += 1
    db.add(run)
    await _touch_story(db, track.story_id)
    await db.flush()
    await append_event(
        db,
        story_id=track.story_id,
        track_id=track.id,
        event_type="track_dispatched",
        actor=user.username,
        payload={"run_id": str(run.id), "role": req.role, "execution_id": exec_id, "engine": req.engine,
                 "method": handoff.get("work", {}).get("method"),
                 "handoff_bytes": len(json.dumps(handoff, ensure_ascii=False, separators=(",", ":")).encode()),
                 **({"test_mode": task["mode"], "selection_count": len(task["selected_case_ids"]),
                     "history_count": len(task.get("history", [])),
                     "schedule_reason": effective_scope["decision_reason"]} if req.role == "test-analysis" else {})},
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise DomainError("TRACK_ALREADY_IN_FLIGHT", "并发冲突：已有在途 Run。", status_code=409) from None

    return {
        "ok": True,
        "data": {
            "run_id": str(run.id),
            "execution_id": exec_id,
            "run_token": raw_token,
            "spec_bundle_id": bundle_id,
            "scope": {k: v for k, v in effective_scope.items() if k not in ("_handoff", "_test", "_deferred_cases")},
            "handoff": handoff,
            "session_policy": "new",
            "resume_engine_session_id": None,
            "track_version": track.version,
        },
    }


@router.post("/runs/verify-token")
async def verify_run_token(
    req: VerifyTokenReq,
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    t_hash = sha256_hex(req.run_token)
    run = (await db.execute(select(Run).where(Run.run_token_hash == t_hash))).scalar_one_or_none()
    if not run:
        raise DomainError("RUN_TOKEN_INVALID", "无效的 run_token。", status_code=401)
    if run.status != "in_flight":
        raise DomainError(
            "RUN_NOT_IN_FLIGHT",
            f"该 run_token 对应的执行已结束 (status={run.status})，不可继续调用子角色工具。",
            status_code=403,
        )
    track = (await db.execute(select(Track).where(Track.id == run.track_id))).scalar_one()
    story = (await db.execute(select(Story).where(Story.id == run.story_id))).scalar_one()
    return {
        "ok": True,
        "data": {
            "run_id": str(run.id),
            "story_id": str(story.id),
            "story_key": story.story_key,
            "req_status": story.req_status,
            "external_source": story.external_source,
            "external_ref": story.external_ref,
            "track_id": str(track.id),
            "track_key": track.track_key,
            "stack_profile": track.stack_profile,
            "track_type": track.track_type,
            "current_stage": track.current_stage,
            "role": run.role,
            "execution_id": run.execution_id,
            "spec_bundle_id": run.spec_bundle_id,
            "_repo_origins": await _project_origins(db, story),
            **await specialists.worker_context(db, run, story, track),
            "spec_acknowledged": run.spec_ack_at is not None,
            "case_template": ((run.input_scope or {}).get("_test") or {}).get("case_template"),
            "test_scope_locked": "_test" in (run.input_scope or {}),
            "compact_test_plan": True,
            "allowed_check_ids": sorted(((run.input_scope or {}).get("_handoff") or {}).get("quality_checks") or {})
                if run.role == "test-analysis" else [],
            "dispatch_base_ref": (run.input_scope or {}).get("base_ref") if run.role == "development" else None,
            "retest_locations": ((run.input_scope or {}).get("_test") or {}).get("locations") or {},
            "test_plan_sha": _canonical_sha256(run.input_scope["_test"]["plan"])
                if ((run.input_scope or {}).get("_test") or {}).get("plan") else None,
            "loaded_rule_codes": run.loaded_rule_codes,
            "change_repos": track.change_repos,
            "reference_repos": track.reference_repos,
            "target_branch": track.target_branch,
            "git_bases": track.git_bases,
            "code_tree_sha": track.code_tree_sha,
        },
    }


class TestPlanRequest(VerifyTokenReq):
    compact: bool = False
    plan: dict[str, Any] | None = None


@router.post("/runs/test-plan")
async def lock_test_plan(req: TestPlanRequest, _: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    run = await db.scalar(select(Run).where(Run.run_token_hash == sha256_hex(req.run_token.strip())).with_for_update())
    if not run or run.status != "in_flight" or run.role != "test-analysis":
        raise DomainError("ROLE_FORBIDDEN", "仅在途测试执行可锁定计划。", status_code=403)
    scope = dict((run.input_scope or {}).get("_test") or {})
    if not scope:
        raise DomainError("TEST_SCOPE_REQUIRED", "缺少本轮测试范围。", status_code=409)
    if req.plan is not None:
        if (scope["plan"] is not None and _canonical_sha256(scope["plan"]) != _canonical_sha256(req.plan)
                and scope.get("_supplement_sha") != _canonical_sha256(req.plan)):
            raise DomainError("TEST_PLAN_CONFLICT", "禁止覆盖已锁定计划。", status_code=409)
        if scope["plan"] is None:
            try:
                if scope.get("case_template"):
                    if req.plan.get("schema_version") != str(scope["case_template"]) + ".0":
                        raise ValueError("请使用本轮派发的用例模板")
                    validate_template(req.plan)
                    if scope["case_template"] == 3:
                        from spechub_content.testing import check_plan
                        if scope["mode"] == "supplement":
                            scope["_supplement_sha"] = _canonical_sha256(req.plan)
                            req.plan = combine_supplement(scope, req.plan)
                            scope["selected_case_ids"] = [c["id"] for c in req.plan["cases"]]
                            scope.pop("retained_plan")
                        else:
                            check_plan(req.plan, run.input_scope["_handoff"].get("quality_checks", {}))
                index_cases(req.plan.get("cases"))
                validate_items(req.plan["cases"], ((run.input_scope or {}).get("_handoff") or {}).get("quality_checks", {}))
                index_cases(req.plan.get("points"))
            except ValueError as exc:
                raise DomainError("INVALID_TEST_PLAN", str(exc)) from exc
            scope["plan"] = req.plan
            run.input_scope = {**run.input_scope, "_test": scope}
            if scope["mode"] == "supplement":
                run.input_scope["selected_case_ids"] = scope["selected_case_ids"]
            await db.commit()
    return {"ok": True, "data": plan_response(scope, req.compact)}


@router.post("/runs/{run_id}/spec-ack")
async def acknowledge_spec(
    run_id: str,
    req: SpecAckReq,
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    run = (await db.execute(select(Run).where(Run.id == _uuid(run_id, "run_id")))).scalar_one_or_none()
    if not run or run.status != "in_flight":
        raise DomainError("RUN_NOT_IN_FLIGHT", "Run 不存在或已结束。")
    contract = ((run.input_scope or {}).get("_handoff") or {}).get("specialist") or {}
    if contract.get("rules") and run.role == "development":
        selection = req.selection.model_dump() if req.selection else {}
        if (req.spec_bundle_id != run.spec_bundle_id or not selection.get("rules_sha256")
                or selection.get("rule_codes") != req.rule_codes
                or selection.get("content_sha256") != contract["manifest"].get("content_sha256")):
            raise DomainError("SPEC_SELECTION_STALE", "规则领取必须绑定本轮内容版本。")
        run.input_scope = {**run.input_scope, "_rule_selection": selection}
    if run.spec_ack_at is None:
        run.spec_ack_at = utcnow()
    merged = list(dict.fromkeys([*(run.loaded_rule_codes or []), *req.rule_codes]))
    run.loaded_rule_codes = merged
    if run.role == "test-analysis" and isinstance(req.test_evidence, dict):
        detail = dict(run.usage_detail) if isinstance(run.usage_detail, dict) else {}
        phase = str(req.test_evidence.get("phase") or "")
        if phase == "step1":
            detail["_test_step1_ack"] = dict(req.test_evidence)
        elif phase == "step2":
            frozen = (run.input_scope or {}).get("_test")
            if frozen and (not frozen["plan"] or _canonical_sha256(frozen["plan"]) != req.test_evidence.get("plan_sha256")):
                raise DomainError("TEST_BASELINE_MISMATCH", "请先锁定本轮预期后再读取实现。", status_code=409)
            prev_s2 = detail.get("_test_step2_ack")
            if (
                isinstance(prev_s2, dict)
                and prev_s2.get("snapshot_ok") is True
                and req.test_evidence.get("snapshot_ok") is not True
            ):
                raise DomainError(
                    "TEST_SNAPSHOT_FAILED",
                    "已有成功的第二步取证记录，拒绝用缺少快照的选规结果覆盖降级。",
                    status_code=409,
                )
            detail["_test_step2_ack"] = dict(req.test_evidence)
        run.usage_detail = detail
    await db.commit()
    return {"ok": True, "data": {"run_id": str(run.id), "spec_acknowledged": True, "loaded_rule_codes": merged}}


@router.post("/tracks/{track_id}/lint-sync")
async def sync_lint_findings(
    track_id: str,
    req: LintSyncReq,
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    _, track = await _lock_story_and_track(db, track_id)
    r_uuid = _uuid(req.run_id, "run_id")
    run = (
        await db.execute(select(Run).where(Run.id == r_uuid, Run.track_id == track.id).with_for_update())
    ).scalar_one_or_none()
    if not run:
        raise DomainError("NOT_FOUND", "Run 不存在或不属于当前 Track。", status_code=404)
    if run.status != "in_flight":
        raise DomainError("RUN_NOT_IN_FLIGHT", "仅允许在途 Run 上报规范扫描结果。", status_code=409)

    if req.triggered_rule_codes:
        run.loaded_rule_codes = list(dict.fromkeys([*(run.loaded_rule_codes or []), *req.triggered_rule_codes]))

    track_repos = [str(r).strip() for r in (track.change_repos or []) if str(r).strip()]
    scanned_repos = (
        [str(r).strip() for r in req.scanned_repos if str(r).strip()]
        if req.scanned_repos is not None
        else list(track_repos)
    )
    if req.is_full_scan is not None:
        is_full_scan = bool(req.is_full_scan)
    else:
        is_full_scan = set(track_repos).issubset(set(scanned_repos)) if track_repos else True

    existing_rows = (await db.execute(select(SpecFinding).where(SpecFinding.track_id == track.id))).scalars().all()
    by_fp = {row.finding_fingerprint: row for row in existing_rows}
    incoming_fps = {item.finding_fingerprint for item in req.findings}

    def _finding_in_scan_scope(file_path: str) -> bool:
        fp_norm = str(file_path or "").replace("\\", "/").lstrip("/")
        if fp_norm.startswith("02-design/"):
            return req.scanned_design_sql or req.scanned_repos is None
        if req.scanned_repos is None:
            return True
        return any(fp_norm.startswith(f"{rn}/") for rn in scanned_repos)

    if req.scan_status == "ok" and scanned_repos and run.role != "design" and track.git_bases:
        _check_git_evidence(track, {"code_tree_sha": req.code_tree_sha}, branch=False)
        if set(req.code_tree_sha or {}) != set(scanned_repos):
            raise DomainError("GIT_BASE_MISMATCH", "扫描范围与仓库快照不一致。", status_code=409)
    # 1. ONLY close missing open findings when scan actually succeeded AND the finding belongs to scanned scope!
    if req.scan_status == "ok":
        for fp, row in by_fp.items():
            if fp not in incoming_fps and row.status == "open" and _finding_in_scan_scope(row.file_path):
                row.status = "fixed"
                row.resolved_in_run_id = r_uuid

    # 2. Upsert incoming findings (preserve human-approved 'exempted' status!)
    for item in req.findings:
        existing = by_fp.get(item.finding_fingerprint)
        if existing is None:
            new_f = SpecFinding(
                story_id=track.story_id,
                track_id=track.id,
                run_id=r_uuid,
                finding_fingerprint=item.finding_fingerprint,
                pack_name=item.pack_name,
                rule_code=item.rule_code,
                rule_title=item.rule_title,
                severity=item.severity,
                file_path=item.file_path,
                line_no=item.line_no,
                message=item.message,
                status="open",
            )
            db.add(new_f)
            by_fp[item.finding_fingerprint] = new_f
        elif existing.status == "fixed":
            existing.status = "open"
            existing.resolved_in_run_id = None
            existing.line_no = item.line_no
            existing.message = item.message

    run.usage_detail = {
        **(run.usage_detail or {}),
        "_lint_scan": {
            "scan_status": req.scan_status,
            "scanned_repos": scanned_repos,
            "triggered_codes": req.triggered_rule_codes,
            "is_full_scan": is_full_scan,
            "code_tree_sha": req.code_tree_sha,
            "linter_adapter": req.linter_adapter,
            "scanned_at": utcnow().isoformat(),
        },
    }

    await db.commit()

    open_list = []
    exempted_list = []
    active_blockers = 0
    for row in by_fp.values():
        if row.status == "open":
            if row.severity == "blocker":
                active_blockers += 1
            open_list.append(
                {
                    "finding_id": str(row.id),
                    "pack_name": row.pack_name,
                    "rule_code": row.rule_code,
                    "severity": row.severity,
                    "file_path": row.file_path,
                    "line_no": row.line_no,
                    "message": row.message,
                    "status": row.status,
                }
            )
        elif row.status == "exempted":
            exempted_list.append(
                {
                    "finding_id": str(row.id),
                    "rule_code": row.rule_code,
                    "file_path": row.file_path,
                    "status": "exempted",
                    "exemption_reason": row.exemption_reason,
                }
            )

    return {
        "ok": True,
        "data": {
            "active_blocker_count": active_blockers,
            "exempted_count": len(exempted_list),
            "open_findings": open_list,
            "exempted_findings": exempted_list,
        },
    }


def _validate_spec_compliance(
    loaded_rules: list[str],
    compliance_items: list[dict[str, Any]],
    open_finding_rules: set[str],
    exempted_rules: set[str],
    changed_files: list[str] | None,
    capability_paths: set | None = None,
) -> None:
    by_code = {item.get("rule_code"): item for item in compliance_items if isinstance(item, dict)}
    missing = [code for code in loaded_rules if code not in by_code and code not in exempted_rules]
    if missing:
        raise DomainError(
            "SELF_CHECK_INCOMPLETE",
            f"第 3 道规范对账未通过：以下已加载规则缺少 spec_compliance 自检结论: {missing}",
            {"missing_rule_codes": missing},
        )

    changed_set = set(changed_files) if changed_files is not None else None
    for code, item in by_code.items():
        st = item.get("status")
        if st == "compliant":
            if code in open_finding_rules:
                raise DomainError(
                    "SELF_CHECK_CONTRADICTED",
                    f"规则 {code} 在 spec_lint 机器扫描中仍存在未决违规，自检表禁止谎报为 compliant！",
                    {"contradicted_rule": code},
                )
            ev = item.get("evidence") or []
            if not isinstance(ev, list) or not ev:
                raise DomainError(
                    "SELF_CHECK_INCOMPLETE",
                    f"规则 {code} 标记为 compliant 时必须提供非空 evidence (包含本次改动文件与行号)。",
                )
            for e in ev:
                f_path = e.get("file") if isinstance(e, dict) else None
                line = e.get("line") if isinstance(e, dict) else None
                if not isinstance(f_path, str) or not f_path or type(line) is not int or line < 1:
                    raise DomainError(
                        "SELF_CHECK_INCOMPLETE",
                        f"规则 {code} 的 evidence 格式无效，必须包含真实 file 与正整数 line。",
                    )
                if "capability_id" in e:
                    if (isinstance(e["capability_id"], str) and
                            (code, f_path, line, e["capability_id"]) in (capability_paths or set())):
                        continue
                    raise DomainError("SELF_CHECK_INCOMPLETE", f"规则 {code} 的公共依据未登记、已撤销或配置指纹变化")
                if changed_set is not None and f_path not in changed_set:
                    raise DomainError(
                        "SELF_CHECK_INCOMPLETE",
                        f"规则 {code} 提供的证据文件 {f_path} 不在本次实际改动文件列表中，禁止用未改动历史文件凑数！",
                    )
        elif st == "not_applicable":
            reason = str(item.get("reason") or "").strip()
            if len(reason) < 4 or reason in ("略", "无", "不适用"):
                raise DomainError(
                    "SELF_CHECK_INCOMPLETE",
                    f"规则 {code} 标记为 not_applicable 时必须填写具体不适用原因（不少于4个字，禁填‘略/无’）。",
                )
        elif st == "exempted":
            if code not in exempted_rules:
                raise DomainError(
                    "ROLE_FORBIDDEN",
                    f"规则 {code} 尚未获得开发者人工批准豁免，子角色无权自行标记 exempted！",
                )
        else:
            raise DomainError("SELF_CHECK_INCOMPLETE", f"规则 {code} 的自检状态无效: {st}")


@router.post("/tracks/{track_id}/record")
async def record_run(
    track_id: str,
    req: RecordRunReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    story, track = await _lock_story_and_track(db, track_id)
    run = (
        await db.execute(
            select(Run).where(Run.id == _uuid(req.run_id, "run_id"), Run.track_id == track.id).with_for_update()
        )
    ).scalar_one_or_none()
    if not run:
        raise DomainError("NOT_FOUND", "Run 不存在。", status_code=404)
    if run.execution_id != req.execution_id:
        raise DomainError("EXECUTION_MISMATCH", "execution_id 与 run_id 不匹配。")
    if run.status != "in_flight":
        # Strict idempotency on identical retry (e.g. orchestrator + O3 backfill race); conflict -> 409
        expected_run_status = "succeeded" if req.outcome in ("succeeded", "need_human") else "failed"
        prior_out = run.output_json if isinstance(run.output_json, dict) else {}
        req_out = req.result_json if isinstance(req.result_json, dict) else {}
        prior_outcome = str(prior_out.get("outcome") or "").strip()
        if prior_outcome == "need_human" and req.outcome == "need_human" and not req_out.get("outcome"):
            req_out = {**req_out, "outcome": "need_human"}
        if (
            run.status == expected_run_status
            and prior_out == req_out
            and (not prior_outcome or prior_outcome == req.outcome)
        ):
            return {
                "ok": True,
                "data": {
                    "accepted": req.outcome != "failed",
                    "idempotent_replay": True,
                    "next_action": {"type": "inspect"},
                    "previous_stage": track.current_stage,
                    "next_stage": track.current_stage,
                    "track_status": track.status,
                    "version": track.version,
                    "consecutive_fail_count": track.consecutive_fail_count,
                    "usage_recorded": {
                        "model_name": run.model_name,
                        "total_tokens": run.total_tokens,
                        "source": run.usage_source,
                    },
                },
            }
        raise DomainError("EXECUTION_CONSUMED", f"execution_id={req.execution_id} 已消费，禁止重复提交。", status_code=409)

    if story.status == "cancelled" or track.status == "cancelled":
        raise DomainError("STORY_CANCELLED", "该需求或 Track 已作废取消，禁止记账。", status_code=409)
    _check_cas(track, req.expected_version)

    handoff = (run.input_scope or {}).get("_handoff")
    if handoff and req.outcome == "succeeded" and (run.role in ("development", "code-review", "test-analysis") or delivery.enabled(handoff)):
        if (handoff["req_snapshot_sha"] != story.req_snapshot_sha or handoff["design_snapshot_sha"] != track.design_snapshot_sha
                or handoff["contract_version"] != story.api_contract_version):
            raise DomainError("HANDOFF_STALE", "交接后需求、设计或契约已变化，请重新核对。", status_code=409)

    if req.outcome == "succeeded" and run.role in ("development", "code-review", "test-analysis", "delivery"):
        if run.role == "development":
            last_gp = await db.scalar(select(ToolCall).where(
                ToolCall.run_id == run.id, ToolCall.tool_name == "git_prepare_branch"
            ).order_by(ToolCall.created_at.desc(), ToolCall.id.desc()).limit(1))
            if last_gp and last_gp.status != "ok":
                raise DomainError("BRANCH_PREPARE_FAILED", "本轮最后一次分支准备失败，须先成功重试。", status_code=409)
        _check_git_evidence(track, dict(req.result_json or {}, repo_branches=req.repo_branches))
    exempted_rules = await specialists.check_record(db, track, run, req, handoff)
    if req.outcome == "succeeded" and delivery.enabled(handoff):
        docs = delivery.documents(req.result_json, story.story_key, track.track_key, track.target_branch, handoff["delivery"]["title"])
        for name, text in docs.items():
            path = f"tracks/{track.track_key}/04-delivery/{run.execution_id}/{name}"
            db.add(Artifact(story_id=story.id, track_id=track.id, kind="delivery_doc", rel_path=path, version=1,
                            sha256=hashlib.sha256(text.encode()).hexdigest(), content_text=text, uploaded_by=user.id))
    if req.outcome == "succeeded" and design_v2.enabled(handoff):
        await design_review.publish(db, story, track, run, req.result_json, user.id)
    if req.outcome == "succeeded" and requirement_analysis.enabled(handoff):
        await requirement_analysis.publish(db, story, track, run, req.result_json, user.id)

    # Record authoritative finish time first so single-run duration uses server wall-clock
    now_ts = utcnow()
    run.finished_at = now_ts
    if req.engine_session_id:
        run.engine_session_id = req.engine_session_id

    raw_inp = int(req.input_tokens or 0)
    raw_out = int(req.output_tokens or 0)
    raw_cache = int(req.cached_tokens or 0)
    raw_tot = int(req.total_tokens or (raw_inp + raw_out + raw_cache))
    existing_detail = dict(run.usage_detail) if isinstance(run.usage_detail, dict) else {}
    # Client diagnostics cannot supply the server's step acknowledgements or verification results.
    reserved_detail = {"_lint_scan", "_test_step1_ack", "_test_step2_ack", "_verified_test_summary", "_lint_required"}
    detail = {**existing_detail, **{k: v for k, v in (req.usage_detail or {}).items() if k not in reserved_detail}}

    # Deduplicate cumulative session totals when multiple Runs reuse the SAME `engine_session_id`
    final_inp, final_out, final_cache, final_tot = raw_inp, raw_out, raw_cache, raw_tot
    if run.engine_session_id and req.usage_source in _CUMULATIVE_USAGE_SOURCES:
        detail["cumulative_tokens"] = {
            "input": raw_inp,
            "output": raw_out,
            "cached": raw_cache,
            "total": raw_tot,
        }
        prev_same_sess = (
            await db.execute(
                select(Run)
                .where(
                    Run.engine_session_id == run.engine_session_id,
                    Run.id != run.id,
                    Run.role != "orchestrator",
                    Run.usage_source == req.usage_source,
                    Run.total_tokens > 0,
                    Run.status.in_(("succeeded", "failed", "cancelled")),
                )
                .order_by(desc(Run.finished_at), desc(Run.started_at))
                .limit(1)
            )
        ).scalar_one_or_none()
        if prev_same_sess is not None:
            prev_detail = prev_same_sess.usage_detail or {}
            prev_cum = prev_detail.get("cumulative_tokens") or {}
            p_inp = int(prev_cum.get("input", prev_same_sess.input_tokens or 0))
            p_out = int(prev_cum.get("output", prev_same_sess.output_tokens or 0))
            p_cache = int(prev_cum.get("cached", prev_same_sess.cached_tokens or 0))
            if raw_inp < p_inp or raw_out < p_out or raw_cache < p_cache:
                detail["delta_anomaly"] = True
            final_inp = max(0, raw_inp - p_inp)
            final_out = max(0, raw_out - p_out)
            final_cache = max(0, raw_cache - p_cache)
            final_tot = final_inp + final_out + final_cache
            detail["delta_from_run_id"] = str(prev_same_sess.id)

    run.model_name = req.model_name
    run.input_tokens = final_inp
    run.output_tokens = final_out
    run.cached_tokens = final_cache
    run.total_tokens = final_tot
    run.usage_source = req.usage_source

    # Always derive authoritative single-run duration from server wall-clock; keep caller value only for reference
    if req.duration_ms is not None:
        detail["caller_duration_ms"] = int(req.duration_ms)
    run.usage_detail = detail or None

    if run.started_at is not None:
        started = run.started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        run.duration_ms = max(0, int((now_ts - started).total_seconds() * 1000))
    else:
        run.duration_ms = None
    if isinstance(req.result_json, dict) and "outcome" in req.result_json and req.result_json.get("outcome") is not None:
        raw_r_out = str(req.result_json["outcome"]).strip()
        if raw_r_out not in ("succeeded", "need_human", "failed"):
            raise DomainError(
                "INVALID_OUTCOME",
                f"回执 result_json.outcome 取值非法: '{raw_r_out}'（仅允许 'succeeded' | 'need_human' | 'failed'，请勿写 'success'）。",
            )
        if raw_r_out != req.outcome:
            raise DomainError(
                "OUTCOME_MISMATCH",
                f"顶层 outcome ({req.outcome}) 与回执 result_json.outcome ({raw_r_out}) 不一致。",
            )

    if req.outcome == "succeeded":
        catalog = (handoff or {}).get("quality_checks", {})
        try:
            if run.role == "design":
                design_checks(req.result_json, track.change_repos or [])
            if run.role in ("development", "code-review"):
                field = "spec_compliance" if run.role == "development" else "open_findings"
                validate_items(req.result_json.get(field, []), catalog)
                verified_checks = req.result_json.get("quality_verifications", [])
                validate_items(verified_checks, catalog)
                if any(not c.get("check_id") or not c.get("evidence") for c in verified_checks):
                    raise ValueError("专项复核通过必须提供清单标识和证据")
                if run.role == "development":
                    codes = [item.get("rule_code") for item in req.result_json.get("spec_compliance", [])]
                    if any(not isinstance(code, str) or not code for code in codes) or len(set(codes)) != len(codes):
                        raise ValueError("自检规则标识缺失或重复")
                run.input_scope = {**(run.input_scope or {}), "_probes": req.evidence_probes}
                run.input_scope = {**run.input_scope, "_file_index": req.file_index, "_layout_index": req.layout_index}
        except ValueError as exc:
            raise DomainError("QUALITY_INVALID", str(exc)) from exc
    contract = (handoff or {}).get("specialist") or {}
    if (contract.get("knowledge") and req.outcome == "succeeded"
            and run.role in ("design", "development", "code-review")):
        candidates = project_capabilities.candidates(req.result_json, req.evidence_probes,
                                                   track.change_repos or [], contract.get("environment", ""))
        run.input_scope = {**(run.input_scope or {}), "_capability_candidates": candidates}
    run.output_json = ({**req.result_json, "outcome": "need_human"}
                       if req.outcome == "need_human" else req.result_json)
    await _touch_story(db, track.story_id)

    prev_stage = track.current_stage

    # Case 1: Ambiguity / proactive human clarification (NEVER counts as failure!)
    if req.outcome == "need_human":
        run.status = "succeeded"
        track.version += 1
        raw_qs = req.result_json.get("questions")
        if isinstance(raw_qs, list) and raw_qs:
            clean_qs = [str(q).strip() for q in raw_qs if str(q).strip()]
        else:
            fallback_msg = (
                req.result_json.get("summary")
                or req.result_json.get("message")
                or req.result_json.get("reason")
                or req.result_json.get("error")
                or ""
            )
            clean_qs = [str(fallback_msg).strip()] if str(fallback_msg).strip() else []
        await append_event(
            db,
            story_id=track.story_id,
            track_id=track.id,
            event_type="run_paused_need_human",
            actor=run.role,
            payload={"run_id": str(run.id), "questions": clean_qs},
        )
        await db.commit()
        return {
            "ok": True,
            "data": {
                "accepted": True,
                "next_action": next_action(track.current_stage, track.status, outcome="need_human"),
                "previous_stage": prev_stage,
                "next_stage": track.current_stage,
                "track_status": track.status,
                "version": track.version,
                "consecutive_fail_count": track.consecutive_fail_count,
            },
        }

    # Case 2: Execution failure -> increment consecutive_fail_count & trip circuit breaker at 3
    if req.outcome == "failed":
        run.status = "failed"
        track.consecutive_fail_count += 1
        track.version += 1
        tripped = track.consecutive_fail_count >= settings.max_consecutive_failures
        if tripped:
            track.status = "blocked"
            track.blocked_reason = f"连续失败满 {track.consecutive_fail_count} 次触发自动熔断"
            await append_event(
                db,
                story_id=track.story_id,
                track_id=track.id,
                event_type="circuit_broken",
                actor="system",
                payload={"consecutive_fail_count": track.consecutive_fail_count, "run_id": str(run.id)},
            )
        await db.commit()
        if tripped:
            raise DomainError(
                "CIRCUIT_BREAKER_TRIPPED",
                f"连续失败已满 {track.consecutive_fail_count} 次，系统已自动熔断暂停（status=blocked），请开发者介入排查。",
                {"consecutive_fail_count": track.consecutive_fail_count, "version": track.version},
            )
        return {
            "ok": True,
            "data": {
                "accepted": False,
                "next_action": next_action(track.current_stage, track.status, outcome="failed"),
                "previous_stage": prev_stage,
                "next_stage": track.current_stage,
                "track_status": track.status,
                "version": track.version,
                "consecutive_fail_count": track.consecutive_fail_count,
            },
        }

    # Case 3: outcome == "succeeded" -> run compliance gates for development / tweak
    if req.outcome != "succeeded":
        raise DomainError("INVALID_OUTCOME", f"不支持的 outcome 值: '{req.outcome}'。")

    if run.role == "development":
        if run.spec_ack_at is None:
            raise DomainError("SPEC_NOT_LOADED", "开发角色尚未完成规范领取确认，禁止提交结果。")

        # P0-4: Enforce complete, fresh lint scan when linter is enabled on this Run/Track
        lint_required = existing_detail.get("_lint_required")
        require_lint = bool(track.change_repos) and (lint_required is not False)
        lint_scan = existing_detail.get("_lint_scan") if isinstance(existing_detail.get("_lint_scan"), dict) else None
        if require_lint:
            if not lint_scan:
                raise DomainError(
                    "LINT_NOT_RUN",
                    "开发/微调阶段尚未执行本轮静态规范扫描 (spec_lint_files)，禁止推进至评审/确认阶段。",
                )
            sc_status = str(lint_scan.get("scan_status") or "")
            if sc_status == "plugin_missing":
                raise DomainError(
                    "LINT_PLUGIN_MISSING",
                    f"规范扫描插件缺失 ({lint_scan.get('linter_adapter') or 'unknown'})，不能视作扫描通过。",
                )
            if sc_status not in ("ok", "unconfigured"):
                raise DomainError("LINT_SCAN_FAILED", f"本轮规范扫描未成功完成 (status={sc_status})。")
            if sc_status == "ok":
                if not lint_scan.get("is_full_scan"):
                    raise DomainError(
                        "LINT_SCAN_INCOMPLETE",
                        "仅执行了局部仓库规范扫描，不能代表全部变更仓库通过，请执行全量 spec_lint_files。",
                        {"scanned_repos": lint_scan.get("scanned_repos"), "change_repos": track.change_repos},
                    )
                scan_sha = lint_scan.get("code_tree_sha")
                rec_sha = req.result_json.get("code_tree_sha") if isinstance(req.result_json, dict) else None
                if isinstance(scan_sha, dict) and isinstance(rec_sha, dict) and scan_sha != rec_sha:
                    raise DomainError(
                        "LINT_SCAN_STALE",
                        "代码在最近一次 spec_lint_files 之后发生了变动，请重新执行全量规范扫描。",
                    )

        findings = (await db.execute(select(SpecFinding).where(SpecFinding.track_id == track.id))).scalars().all()
        open_blockers = [f for f in findings if f.status == "open" and f.severity == "blocker"]
        if open_blockers:
            raise DomainError(
                "LINT_BLOCKERS_OPEN",
                f"仍存在 {len(open_blockers)} 个未解决且未获人工豁免的 blocker 级规范违规，禁止进入下一阶段。",
                {"blocker_rules": [f.rule_code for f in open_blockers]},
            )
        open_rule_codes = {f.rule_code for f in findings if f.status == "open"}
        exempted_rule_codes = {f.rule_code for f in findings if f.status == "exempted"}
        _validate_spec_compliance(
            run.loaded_rule_codes or [],
            req.result_json.get("spec_compliance", []),
            open_rule_codes,
            exempted_rule_codes,
            req.changed_files,
            project_capabilities.verified_paths(req.result_json.get("spec_compliance", []),
                await project_capabilities.applicable(db, story, track), req.evidence_probes, contract.get("environment", "")),
        )
        if "code_tree_sha" in req.result_json and isinstance(req.result_json["code_tree_sha"], dict):
            track.code_tree_sha = req.result_json["code_tree_sha"]

    if run.role == "test-analysis":
        # Strict contract, artifact integrity & isolation check for test-analysis receipts
        tc = str((req.result_json or {}).get("test_conclusion") or "").strip()
        if tc not in ("MATCH", "MISMATCH", "NEEDS_CONFIRMATION", "UNVERIFIED"):
            raise DomainError(
                "INVALID_TEST_RECEIPT",
                f"测试分析回执缺少合法的 test_conclusion（实际: {tc!r}，允许: MATCH|MISMATCH|NEEDS_CONFIRMATION|UNVERIFIED）。",
            )
        if "review_conclusion" in (req.result_json or {}):
            raise DomainError("ROLE_FORBIDDEN", "测试分析角色禁止在回执中写入 review_conclusion。")
        verified_test = await _load_and_verify_test_artifacts(
            db, story, track, run.execution_id, receipt=(req.result_json or {}), run=run
        )
        _verify_test_step2_ack(track, run, verified_test)
        if req.current_rules_sha256 and req.current_rules_sha256 != verified_test["baseline"].get("rules_sha256"):
            raise DomainError(
                "TEST_RULES_STALE",
                "记账前检测到规范规则已发生变化（新增/修改/移除），拒绝登记过期分析结果。",
                status_code=409,
            )
        run.usage_detail = {
            **(run.usage_detail or {}),
            "_verified_test_summary": verified_test,
            "_rules_check_status": req.rules_check_status or ("verified" if req.current_rules_sha256 else "unknown"),
        }
    elif "synced_contract_version" in req.result_json:
        track.synced_contract_version = int(req.result_json["synced_contract_version"])

    dev_warnings: list[str] = []
    test_decision_dict: dict[str, Any] | None = None
    test_decision_depth: str | None = None
    review_next = None
    if review_v2.enabled(handoff):
        review_next = review_cycle.publish(db, story, track, run, req, handoff, user.id)
        if review_next == "DEVELOPMENT_RUNNING":
            track.rework_count += 1
    require_review = False
    if prev_stage == "TWEAK_RUNNING" and run.role == "development":
        mode, files = await quality_issue.tweak_scope(db, track, req)
        require_review = mode in ("full", "incremental")
        run.input_scope = {**run.input_scope, "_tweak_review": {"mode": mode, "files": files}}
        if require_review:
            dev_warnings.append("微调含业务变更或缺少可核对的旧快照，须先独立复评。")
    if not review_next and not require_review and (prev_stage, run.role) in (("REVIEW_RUNNING", "code-review"), ("TWEAK_RUNNING", "development")):
        t_ov, t_ov_reason, p_pol = await _load_test_policy_context(db, story, track)
        decision = resolve_test_analysis_decision(
            track_override=t_ov,
            track_override_reason=t_ov_reason,
            project_policy=p_pol,
            stack_default_policy=req.stack_default_policy,
            server_default_policy=settings.test_analysis_default_policy,
            signals=req.test_analysis_signals,
            has_change_repos=bool(track.change_repos),
        )
        test_decision_depth = decision.depth
        test_decision_dict = decision.to_dict()
        if test_decision_depth in ("full", "light"):
            selection = await select_round(db, story, track, "")
            if selection.get("design_delta"):
                test_decision_dict["design_delta"] = selection["design_delta"]
            if empty_queue(selection):
                test_decision_depth = "skip"
                test_decision_dict.update(depth="skip", skip_code="no_mismatch", reason="本轮无待复测项，历史未决项交人工测试")
        await append_event(
            db,
            story_id=track.story_id,
            track_id=track.id,
            event_type="test_analysis_decided",
            actor=user.username,
            payload={
                "trigger_source": "review_completed" if prev_stage == "REVIEW_RUNNING" else "tweak_completed",
                "source_run_id": str(run.id),
                "source_execution_id": run.execution_id,
                **test_decision_dict,
                "code_tree_sha": track.code_tree_sha or (req.result_json or {}).get("code_tree_sha"),
                "current_rules_sha256": req.current_rules_sha256,
            },
        )

    next_stage = resolve_record_next_stage(
        track.current_stage,
        run.role,
        "succeeded",
        test_analysis_decision=test_decision_depth,
        require_review=require_review,
        review_next=review_next,
    )
    if not require_review and next_stage == "REVIEW_RUNNING" and (handoff or {}).get("fixes"):
        prior = await quality_issue.previous(db, story, track)
        current_fp = _code_tree_fp(req.result_json.get("code_tree_sha"))
        fixes = (req.result_json.get("development") or {}).get("fixes", []) if development.enabled(handoff) else []
        if prior and current_fp and prior.snapshot["code"] == digest(current_fp) and not any(
                f.get("counterevidence") for f in fixes):
            # Never infer a pass. Return to the same human gate with the original evidence.
            next_stage = "CODE_CONFIRMING"
            dev_warnings.append("定向返工后代码指纹未改变，未重复派发评审或测试，请核对整改依据。")
    if development.enabled(handoff):
        specialists.publish_development(db, story, track, run, req, handoff, existing_detail, user.id, exempted_rules)
    run.status = "succeeded"
    track.current_stage = next_stage
    track.consecutive_fail_count = 0
    if next_stage == "COMPLETED":
        track.status = "completed"
        track.completed_at = utcnow()
    track.version += 1

    await append_event(
        db,
        story_id=track.story_id,
        track_id=track.id,
        event_type="stage_changed",
        actor=user.username,
        payload={"from": prev_stage, "to": next_stage, "run_id": str(run.id), "role": run.role},
    )
    await db.commit()

    rec_data: dict[str, Any] = {
        "accepted": True,
        "previous_stage": prev_stage,
        "next_stage": next_stage,
        "next_action": next_action(next_stage, track.status),
        "track_status": track.status,
        "version": track.version,
        "consecutive_fail_count": 0,
        "usage_recorded": {
            "model_name": run.model_name,
            "total_tokens": run.total_tokens,
            "source": run.usage_source,
        },
    }
    if next_stage == "TEST_ANALYSIS_RUNNING":
        rec_data["next_action"]["mode"] = selection["mode"]
        if selection["mode"] == "retest":
            rec_data["next_action"]["case_count"] = len(selection["selected_case_ids"])
    if test_decision_dict is not None:
        rec_data["test_analysis_decision"] = test_decision_dict
    if dev_warnings:
        rec_data["warnings"] = dev_warnings
    return {"ok": True, "data": rec_data}


@router.post("/tracks/{track_id}/orchestrator-usage")
async def upsert_orchestrator_usage(
    track_id: str,
    req: OrchestratorUsageReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Idempotently record orchestrator (`spechub`) host session cumulative usage onto one `runs` row per Track/session."""
    t_uuid = _uuid(track_id, "track_id")
    track = (await db.execute(select(Track).where(Track.id == t_uuid))).scalar_one_or_none()
    if not track:
        raise DomainError("NOT_FOUND", "Track 不存在。", status_code=404)

    await _ensure_can_mutate_track(db, user, track)
    # One 1.x parent session can only supply cumulative usage to a single track.
    if req.engine == "opencode1":
        if not req.engine_session_id.strip() or req.usage_source != "oc1_session":
            raise DomainError("USAGE_INVALID", "缺少可核对的主会话用量。")
        exec_id = "orch_oc1_" + sha256_hex(req.engine_session_id)[:40]
    else:
        exec_id = f"orch_{str(t_uuid).replace('-', '')[:8]}_{sha256_hex(req.engine_session_id)[:16]}"
    total_val = req.total_tokens or (req.input_tokens + req.output_tokens + req.cached_tokens)

    def _apply_orch_fields(target: Run) -> None:
        if target.track_id != t_uuid:
            raise DomainError("USAGE_SESSION_SHARED", "主会话已绑定其他任务，不重复累计。", status_code=409)
        if req.engine == "opencode1" and target.total_tokens >= total_val:
            return
        target.model_name = req.model_name or target.model_name
        target.input_tokens = max(target.input_tokens or 0, req.input_tokens)
        target.output_tokens = max(target.output_tokens or 0, req.output_tokens)
        target.cached_tokens = max(target.cached_tokens or 0, req.cached_tokens)
        target.total_tokens = max(target.total_tokens or 0, total_val)
        target.usage_source = req.usage_source
        target.usage_detail = req.usage_detail
        if req.duration_ms is not None:
            target.duration_ms = max(target.duration_ms or 0, req.duration_ms)
        target.finished_at = utcnow()

    row = (
        await db.execute(select(Run).where(Run.execution_id == exec_id).with_for_update())
    ).scalar_one_or_none()
    if row is None:
        row = Run(
            story_id=track.story_id,
            track_id=t_uuid,
            role="orchestrator",
            engine=req.engine,
            engine_session_id=req.engine_session_id,
            execution_id=exec_id,
            run_token_hash=sha256_hex(f"orch:{t_uuid}:{req.engine_session_id}"),
            status="succeeded",
            model_name=req.model_name,
            input_tokens=req.input_tokens,
            output_tokens=req.output_tokens,
            cached_tokens=req.cached_tokens,
            total_tokens=total_val,
            usage_source=req.usage_source,
            usage_detail=req.usage_detail,
            duration_ms=req.duration_ms,
            finished_at=utcnow(),
        )
        db.add(row)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            row = (await db.execute(select(Run).where(Run.execution_id == exec_id).with_for_update())).scalar_one()
            _apply_orch_fields(row)
            await db.commit()
    else:
        _apply_orch_fields(row)
        await db.commit()
    return {"ok": True, "data": {"run_id": str(row.id), "total_tokens": row.total_tokens}}


@router.patch("/tracks/{track_id}/git-meta")
async def patch_git_meta(
    track_id: str,
    req: GitMetaPatchReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    story, track = await _lock_story_and_track(db, track_id)
    await _ensure_can_mutate_track(db, user, track)
    if req.expected_version is not None:
        _check_cas(track, req.expected_version)
    if req.code_tree_sha is not None:
        raise DomainError(
            "FIELD_READONLY",
            "禁止通过 PATCH /git-meta 直接改写 code_tree_sha（仅允许通过开发记账或确认点③快照锁定）。",
            status_code=403,
        )
    if req.target_branch is not None or req.git_bases is not None:
        run = await db.get(Run, _uuid(req.run_id, "run_id")) if req.run_id else None
        if (not run or run.track_id != track.id or run.status != "in_flight" or run.role != "development"
                or track.status != "active" or story.status == "cancelled"):
            raise DomainError("BRANCH_RUN_REQUIRED", "仅在途开发轮次可绑定分支，请更新 Bridge。", status_code=409)
        if not req.target_branch or len(req.target_branch) > 128 or req.target_branch in {"master","main","release","prod","production"}:
            raise DomainError("INVALID_BRANCH_NAME", "开发分支名无效。")
        if track.target_branch not in (req.previous_branch, req.target_branch):
            raise DomainError("BRANCH_MISMATCH", "分支绑定已变更，请重新核实。", status_code=409)
        bases = req.git_bases or {}
        if (not bases or set(bases) != set(track.change_repos or [])
                or any(not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", sha) for sha in bases.values())
                or (track.git_bases and track.git_bases != bases)):
            raise DomainError("GIT_BASE_MISMATCH", "仓库基线不完整或与首次绑定不一致。", status_code=409)
        if track.target_branch != req.target_branch or not track.git_bases:
            await append_event(db, story_id=story.id, track_id=track.id, event_type="git_binding_changed",
                               actor=str(user.id), payload=dict(previous_branch=track.target_branch,
                               target_branch=req.target_branch, git_bases=bases, run_id=req.run_id))
            track.target_branch = req.target_branch
            track.git_bases = bases
    if req.mr_links is not None:
        track.mr_links = req.mr_links
    await db.commit()
    return {"ok": True, "data": {"track_id": str(track.id), "target_branch": track.target_branch, "mr_links": track.mr_links}}


@router.post("/tracks/{track_id}/user-events")
async def handle_user_event(
    track_id: str,
    req: UserEventReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    story, track = await _lock_story_and_track(db, track_id)
    _check_cas(track, req.expected_version)
    await _ensure_can_mutate_track(db, user, track)

    if req.action in ("cancel_story", "cancel_track"):
        reason = str(req.payload.get("reason") or "用户取消")
        story.updated_at = utcnow()
        targets = [track]
        if req.action == "cancel_story":
            story.status = "cancelled"
            targets = list(
                (await db.execute(select(Track).where(Track.story_id == story.id).order_by(Track.id).with_for_update()))
                .scalars()
                .all()
            )
        expired_gids: list[str] = []
        for t in targets:
            t.status = "cancelled"
            t.version += 1
            for r in (await db.execute(select(Run).where(Run.track_id == t.id, Run.status == "in_flight"))).scalars():
                now_ts = utcnow()
                r.status = "cancelled"
                r.finished_at = now_ts
                if r.duration_ms is None and r.started_at is not None:
                    started = r.started_at
                    if started.tzinfo is None:
                        started = started.replace(tzinfo=timezone.utc)
                    r.duration_ms = max(0, int((now_ts - started).total_seconds() * 1000))
            for g in (await db.execute(select(Gate).where(Gate.track_id == t.id, Gate.status == "pending"))).scalars():
                g.status = "expired"
                expired_gids.append(str(g.id))
        await append_event(
            db,
            story_id=story.id,
            track_id=track.id,
            event_type="story_cancelled" if req.action == "cancel_story" else "track_cancelled",
            actor=user.username,
            payload={"reason": reason},
        )
        await db.commit()
        for egid in expired_gids:
            gate_waiter.notify(egid)
        return {"ok": True, "data": {"status": track.status, "version": track.version,
                                     "cancelled_track_ids": [str(t.id) for t in targets]}}

    if req.action == "approve_lint_exemption":
        reason = str(req.payload.get("reason") or "").strip()
        f_ids = req.payload.get("finding_ids") or []
        if len(reason) < 4 or not f_ids:
            raise DomainError("INVALID_EXEMPTION", "人工批准误报豁免必须传入 finding_ids 和不少于4个字的具体理由。")
        exempted_codes = []
        for fid in f_ids:
            finding = (
                await db.execute(select(SpecFinding).where(SpecFinding.id == _uuid(fid, "finding_id"), SpecFinding.track_id == track.id))
            ).scalar_one_or_none()
            if not finding:
                raise DomainError("NOT_FOUND", f"未找到违规记录: {fid}", status_code=404)
            finding.status = "exempted"
            finding.exemption_reason = reason
            finding.approved_by = user.id
            finding.approved_at = utcnow()
            exempted_codes.append(finding.rule_code)
        track.version += 1
        await _touch_story(db, story.id)
        await append_event(
            db,
            story_id=story.id,
            track_id=track.id,
            event_type="lint_exempted",
            actor=user.username,
            payload={"finding_ids": f_ids, "rule_codes": exempted_codes, "reason": reason},
        )
        await db.commit()
        return {"ok": True, "data": {"exempted_rules": exempted_codes, "version": track.version}}

    if req.action == "reset_circuit_breaker":
        if story.status == "cancelled" or track.status == "cancelled":
            raise DomainError("STORY_CANCELLED", "已作废的需求或 Track 不能通过解除熔断重新激活。", status_code=409)
        if track.status != "blocked":
            raise DomainError(
                "INVALID_STATE",
                f"仅处于已熔断阻塞 (blocked) 状态的 Track 允许解除熔断（当前状态：{track.status}）。",
                status_code=409,
            )
        track.status = "active"
        track.consecutive_fail_count = 0
        track.blocked_reason = None
        track.version += 1
        await _touch_story(db, story.id)
        await append_event(
            db,
            story_id=story.id,
            track_id=track.id,
            event_type="circuit_reset",
            actor=user.username,
            payload=req.payload,
        )
        await db.commit()
        return {"ok": True, "data": {"status": "active", "version": track.version}}

    if req.action == "ack_contract_sync":
        if story.status == "cancelled" or track.status != "active":
            raise DomainError("INVALID_STATE", f"当前状态 ({story.status}/{track.status}) 不允许确认契约同步。", status_code=409)
        ver = int(req.payload.get("contract_version", story.api_contract_version))
        track.synced_contract_version = ver
        track.version += 1
        await _touch_story(db, story.id)
        await append_event(
            db,
            story_id=story.id,
            track_id=track.id,
            event_type="contract_sync_acknowledged",
            actor=user.username,
            payload={"synced_contract_version": ver, "note": req.payload.get("note")},
        )
        await db.commit()
        return {"ok": True, "data": {"synced_contract_version": ver, "version": track.version}}

    if req.action == "complete_delivery":
        if story.status == "cancelled" or track.status != "active" or track.current_stage != "COMMIT_CONFIRMING":
            raise DomainError(
                "STAGE_MISMATCH",
                f"仅处于 COMMIT_CONFIRMING 的活跃 Track 可标记交付完成（当前：{story.status}/{track.status}/{track.current_stage}）。",
                status_code=409,
            )
        # Deterministic completion requires the LATEST git_authorize gate to be approved + valid delivery receipt
        gate_id = str(req.payload.get("gate_id") or "")
        latest_g4 = (
            await db.execute(
                select(Gate)
                .where(Gate.track_id == track.id, Gate.gate_type == "git_authorize")
                .order_by(desc(Gate.created_at))
                .limit(1)
            )
        ).scalar_one_or_none()
        if not latest_g4 or str(latest_g4.id) != str(_uuid(gate_id, "gate_id")) or latest_g4.status != "approved":
            raise DomainError(
                "GATE_NOT_APPROVED",
                "仅当最新一轮确认点④ (git_authorize) 已批准且 gate_id 匹配时，才允许标记交付完成。",
                status_code=409,
            )
        change_repos = [str(r).strip() for r in (track.change_repos or []) if str(r).strip()]
        v2_delivery = "delivery_plan" in (latest_g4.payload or {})
        if v2_delivery:
            receipt = delivery_receipt.completion(track, latest_g4, req.payload)
        else:
            receipt = req.payload.get("execution_receipt")
            if not isinstance(receipt, dict):
                receipt = (latest_g4.payload or {}).get("_delivery_receipt")
        if change_repos and not v2_delivery:
            if not isinstance(receipt, dict) or not isinstance(receipt.get("repos"), list):
                raise DomainError(
                    "DELIVERY_RECEIPT_MISSING",
                    "缺少当前提交授权对应的实际代码提交执行回执，请先执行 git_commit_push 或传入有效 execution_receipt。",
                )
            by_repo = {
                str(item.get("repo") or "").strip(): item
                for item in receipt.get("repos", [])
                if isinstance(item, dict) and str(item.get("repo") or "").strip()
            }
            missing_commits = [rn for rn in change_repos if not str((by_repo.get(rn) or {}).get("commit_sha") or "").strip()]
            if missing_commits:
                raise DomainError(
                    "DELIVERY_INCOMPLETE",
                    f"以下拟修改仓库缺少提交回执 (commit_sha): {', '.join(missing_commits)}。",
                    {"missing_repos": missing_commits},
                )
            commit_only = bool(receipt.get("commit_only") or req.payload.get("commit_only"))
            if not commit_only:
                failed_push = [
                    rn
                    for rn in change_repos
                    if (by_repo.get(rn) or {}).get("push_required") and not (by_repo.get(rn) or {}).get("pushed")
                ]
                if failed_push:
                    raise DomainError(
                        "DELIVERY_INCOMPLETE",
                        f"以下仓库远端推送未完成: {', '.join(failed_push)}（如仅需本地提交请标明 commit_only=true）。",
                        {"unpushed_repos": failed_push},
                    )

        track.current_stage = "COMPLETED"
        track.status = "completed"
        track.completed_at = utcnow()
        track.version += 1
        other_active = (
            await db.execute(
                select(func.count(Track.id)).where(
                    Track.story_id == story.id,
                    Track.status.notin_(("completed", "cancelled")),
                )
            )
        ).scalar_one()
        if int(other_active) == 0:
            story.status = "completed"
        story.updated_at = utcnow()
        await append_event(
            db,
            story_id=story.id,
            track_id=track.id,
            event_type="track_completed",
            actor=user.username,
            payload=({"gate_id": str(latest_g4.id), "binding": receipt["binding"], "source": receipt["source"]}
                     if v2_delivery else {**req.payload, "gate_id": str(latest_g4.id)}),
        )
        await db.commit()
        return {"ok": True, "data": {"current_stage": "COMPLETED", "status": "completed", "version": track.version}}

    raise DomainError("INVALID_ACTION", f"不支持的 user_event action: {req.action}")


# ==================== CONFIRMATION GATES ====================


def _check_git_evidence(track: Track, evidence: dict, *, branch: bool = True, authorize: bool = False) -> None:
    target = track.target_branch
    if branch and target:
        if any(evidence.get(k) and evidence[k] != target for k in ("local_branch", "server_target_branch", "target_branch")):
            raise DomainError("BRANCH_MISMATCH", "分支与当前绑定不一致，请先核实并同步。", status_code=409)
        if track.git_bases and evidence.get("repo_branches") != {r: target for r in track.change_repos}:
            raise DomainError("BRANCH_MISMATCH", "缺少真实分支证明或分支已变化，请更新 Bridge 并重新核验。", status_code=409)
    if track.git_bases:
        tree = evidence.get("code_tree_sha") or {}
        if authorize and tree != track.code_tree_sha:
            raise DomainError("CODE_TREE_MISMATCH", "代码指纹与确认点③不一致，请重新确认代码。", status_code=409)
        if (not isinstance(tree, dict) or not tree or any(
                not isinstance(info, dict) or repo not in track.git_bases or
                info.get("base_commit") != track.git_bases[repo] for repo, info in tree.items())
                or (branch and set(tree) != set(track.change_repos))):
            raise DomainError("GIT_BASE_MISMATCH", "代码快照与锁定基线不一致，请按原基线重新取证。", status_code=409)


def _require_complete_code_tree_sha(change_repos: list[str], payload: dict[str, Any]) -> None:
    """Enforce O4: confirm_code & git_authorize MUST carry non-empty code_tree_sha covering every change_repo."""
    repos = [r for r in (change_repos or []) if str(r).strip()]
    if not repos:
        return
    sha_map = payload.get("code_tree_sha") if isinstance(payload, dict) else None
    if not isinstance(sha_map, dict) or not sha_map:
        raise DomainError(
            "CODE_TREE_MISSING",
            "缺少有效的 code_tree_sha 代码指纹，禁止发起或通过代码/提交确认门禁。",
            {"expected_repos": repos},
            status_code=400,
        )
    missing: list[str] = []
    for rn in repos:
        entry = sha_map.get(rn)
        if not isinstance(entry, dict) or not str(entry.get("diff_sha256") or "").strip():
            missing.append(rn)
    if missing:
        raise DomainError(
            "CODE_TREE_MISSING",
            f"code_tree_sha 未覆盖全部拟修改仓库，缺少: {', '.join(missing)}。",
            {"missing_repos": missing, "expected_repos": repos},
            status_code=400,
        )


async def _compute_confirm_code_tweak_allowed(db: AsyncSession, track_id: uuid.UUID) -> bool:
    """Fail-closed server verdict: tweak is ONLY allowed when latest completed code-review passed and has no open major/blocker/critical findings."""
    rev_runs = (
        await db.execute(
            select(Run)
            .where(Run.track_id == track_id, Run.role == "code-review", Run.status == "succeeded")
            .order_by(Run.started_at.desc())
            .limit(5)
        )
    ).scalars().all()
    latest_rev = next(
        (
            r
            for r in rev_runs
            if isinstance(r.output_json, dict) and str(r.output_json.get("outcome") or "").strip().lower() != "need_human"
        ),
        None,
    )
    if not latest_rev or not isinstance(latest_rev.output_json, dict):
        return False
    db_verdict = str(
        latest_rev.output_json.get("review_conclusion")
        or latest_rev.output_json.get("review_verdict")
        or ""
    ).strip().lower()
    if db_verdict not in ("评审通过", "approved", "passed"):
        return False
    open_findings = (
        await db.execute(
            select(SpecFinding).where(SpecFinding.track_id == track_id, SpecFinding.status == "open")
        )
    ).scalars().all()
    if any(str(f.severity or "").lower() in ("blocker", "major", "critical") for f in open_findings):
        return False
    return True


def _norm_rel_path(raw: str) -> str:
    p = str(raw or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def _planned_file_covered(planned: str, changed_norms: list[str], changed_bases: set[str]) -> bool:
    p = _norm_rel_path(planned)
    if not p:
        return True
    if "/" not in p:
        return p in changed_bases
    suffix = "/" + p
    return any(c == p or c.endswith(suffix) for c in changed_norms)


@router.post("/gates")
async def request_gate(
    req: GateRequestReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    story, track = await _lock_story_and_track(db, req.track_id)
    if story.status == "cancelled" or track.status != "active":
        raise DomainError("INVALID_STATE", f"当前状态 ({story.status}/{track.status}) 不允许发起确认门禁。", status_code=409)
    _check_cas(track, req.expected_version)
    check_can_request_gate(track.current_stage, req.gate_type)

    enriched_payload = dict(req.payload or {})
    enriched_payload.pop("delivery_plan", None)
    enriched_payload.pop("_delivery_receipt", None)
    enriched_payload.pop("design_review", None)
    if req.gate_type == "confirm_design":
        review = await design_review.preview(db, story, track)
        if review:
            enriched_payload["design_review"] = review
    enriched_payload.pop("requirement_review", None)
    if req.gate_type == "confirm_design_scope":
        review = await requirement_analysis.preview(db, track)
        if review:
            enriched_payload["requirement_review"] = review
    for name in ("confirmed_options", "scope_gaps", "is_review_stale", "reviewed_diff_sha256",
                 "test_analysis_summary", "quality_report", "quality_summary"):
        enriched_payload.pop(name, None)
    if req.gate_type in ("confirm_code", "git_authorize"):
        _require_complete_code_tree_sha(track.change_repos or [], enriched_payload)
        _check_git_evidence(track, enriched_payload, authorize=req.gate_type == "git_authorize")
        if req.gate_type == "confirm_code" and track.git_bases and enriched_payload["code_tree_sha"] != track.code_tree_sha:
            raise DomainError("CODE_TREE_MISMATCH", "工作区已偏离开发记账快照，请先核实变更并恢复或重新评审。", status_code=409)

    if req.gate_type == "git_authorize":
        last = await db.scalar(select(Run).where(Run.track_id == track.id, Run.role == "delivery")
                               .order_by(Run.started_at.desc()).limit(1))
        handoff = (last.input_scope or {}).get("_handoff") if last else None
        if delivery.enabled(handoff):
            code_gate = await db.scalar(select(Gate).where(Gate.track_id == track.id, Gate.gate_type == "confirm_code")
                                        .order_by(Gate.created_at.desc()).limit(1))
            out = last.output_json or {}
            if (last.status != "succeeded" or out.get("outcome") != "succeeded" or not code_gate
                    or code_gate.decision != "approve" or str(code_gate.id) != handoff["delivery"]["approved_gate_id"]
                    or out.get("code_tree_sha") != track.code_tree_sha or track.code_tree_sha != enriched_payload["code_tree_sha"]
                    or handoff["workspace"]["branch"] != track.target_branch):
                raise DomainError("DELIVERY_STALE", "交付材料与当前批准范围不一致，请重新核实。", status_code=409)
            plan = delivery.authorization(out)
            local = enriched_payload.pop("commit_only", False)
            if type(local) is not bool:
                raise DomainError("INVALID_ARGUMENTS", "commit_only 必须为布尔值。")
            plan["commit_only"] = local
            for key in ("commit_message", "commit_messages", "mr_description", "choices", "changed_files"):
                enriched_payload.pop(key, None)
            enriched_payload.update(delivery_plan=plan, repos=list(plan["repos"]), api_preview_hash=plan["api_preview_hash"],
                                    target_branch=track.target_branch)

    # Expire any prior pending gate on this track
    expired_gids: list[str] = []
    try:
        for old_g in (await db.execute(select(Gate).where(Gate.track_id == track.id, Gate.status == "pending"))).scalars():
            old_g.status = "expired"
            expired_gids.append(str(old_g.id))
        await db.flush()

        if req.gate_type in ("confirm_code", "git_authorize"):
            cur_sha_map = enriched_payload.get("code_tree_sha")
            cur_fp = _code_tree_fp(cur_sha_map)
            latest_rev = (
                await db.execute(
                    select(Run)
                    .where(Run.track_id == track.id, Run.role == "code-review", Run.status == "succeeded")
                    .order_by(Run.started_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            rev_out = (latest_rev.output_json or {}) if latest_rev else {}
            rev_sha_map = rev_out.get("code_tree_sha") if isinstance(rev_out, dict) else None
            rev_fp = _code_tree_fp(rev_sha_map)
            if cur_fp:
                enriched_payload["current_diff_sha256"] = cur_fp
            if rev_fp:
                enriched_payload["reviewed_diff_sha256"] = rev_fp
                if cur_fp:
                    enriched_payload["is_review_stale"] = rev_fp != cur_fp

            if req.gate_type == "confirm_code":
                enriched_payload["tweak_allowed"] = await _compute_confirm_code_tweak_allowed(db, track.id)
                enriched_payload["test_analysis_summary"] = await _build_test_analysis_summary(
                    db,
                    story,
                    track,
                    current_fp=cur_fp,
                    current_rules_sha256=req.current_rules_sha256,
                    rules_check_status=req.rules_check_status,
                )

            # Detect planned design files missing from current changed_files (`scope_gaps`),
            # skipping `need_human` design rounds and matching normalized relative path suffixes first.
            des_runs = (
                await db.execute(
                    select(Run)
                    .where(Run.track_id == track.id, Run.role == "design", Run.status == "succeeded")
                    .order_by(Run.started_at.desc())
                    .limit(10)
                )
            ).scalars().all()
            planned_raw: list[Any] = []
            for dr in des_runs:
                dout = dr.output_json if isinstance(dr.output_json, dict) else {}
                if str(dout.get("outcome") or "").strip().lower() == "need_human":
                    continue
                cand = dout.get("planned_files") or dout.get("change_files") or []
                if isinstance(cand, list) and cand:
                    planned_raw = cand
                    break
            changed_raw = enriched_payload.get("changed_files") or []
            if planned_raw and isinstance(changed_raw, list):
                changed_norms = [_norm_rel_path(p) for p in changed_raw if p]
                changed_bases = {c.split("/")[-1] for c in changed_norms if c}
                gaps = [
                    str(pf)
                    for pf in planned_raw
                    if pf and not _planned_file_covered(str(pf), changed_norms, changed_bases)
                ]
                if gaps:
                    enriched_payload["scope_gaps"] = gaps[:12]

        menu = gate_choices(req.gate_type, enriched_payload)
        if not any(not item["disabled_reason"] for item in menu):
            raise DomainError("GATE_CHOICE_INVALID", "没有可用选项，请修正 choices 或省略该字段使用标准选项。")
        gate = Gate(
            story_id=track.story_id,
            track_id=track.id,
            gate_type=req.gate_type,
            status="pending",
            summary=req.summary,
            payload=enriched_payload,
            payload_sha256=_canonical_sha256(enriched_payload) if "delivery_plan" in enriched_payload else req.payload_sha256,
        )
        track.version += 1
        db.add(gate)
        await _touch_story(db, track.story_id)
        await db.flush()
        if req.gate_type == "confirm_code":
            await quality_issue.capture(db, story, track, gate, _code_tree_fp)
        await append_event(
            db,
            story_id=track.story_id,
            track_id=track.id,
            event_type="gate_requested",
            actor=user.username,
            payload={"gate_id": str(gate.id), "gate_type": req.gate_type, "payload_sha256": gate.payload_sha256},
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise DomainError("GATE_CONFLICT", "该 Track 刚刚已并发发起待确认门禁，请刷新重试。", status_code=409) from None
    for egid in expired_gids:
        gate_waiter.notify(egid)
    warnings: list[str] = []
    if req.gate_type == "confirm_design_scope":
        cr = (req.payload or {}).get("change_repos")
        if not isinstance(cr, list) or not cr:
            warnings.append("payload.change_repos 为空：确认放行前请先通过 repo_root 或让开发者指定至少 1 个拟修改仓库。")
    res_data: dict[str, Any] = {
        "gate_id": str(gate.id),
        "gate_type": gate.gate_type,
        "choices": menu,
        "payload_sha256": gate.payload_sha256,
        "status": "pending",
        "track_version": track.version,
    }
    if "delivery_plan" in enriched_payload:
        res_data["delivery_plan"] = enriched_payload["delivery_plan"]
    if warnings:
        res_data["warnings"] = warnings
    return {"ok": True, "data": res_data}


@router.post("/gates/{gate_id}/update-scope")
async def update_gate_scope(
    gate_id: str,
    req: GateScopeUpdateReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Safely revise `change_repos` on a pending Gate ① by expiring it and issuing a freshly hashed gate."""
    story, track, gate = await _lock_story_track_and_gate(db, gate_id)
    if gate.gate_type != "confirm_design_scope" or gate.status != "pending":
        raise DomainError("GATE_EXPIRED", "仅待处理的范围确认门禁 (confirm_design_scope) 允许更新仓库。", status_code=409)
    await _ensure_can_mutate_track(db, user, track)

    cleaned = _normalize_repo_list(req.change_repos)
    if not cleaned:
        raise DomainError("INVALID_SCOPE", "请至少指定 1 个拟修改仓库。")
    await _validate_repos_against_project(db, story.project_id, cleaned)

    new_payload = {**(gate.payload or {}), "change_repos": cleaned}
    if req.reference_repos is not None:
        new_payload["reference_repos"] = _normalize_repo_list(req.reference_repos)
    canonical = json.dumps(new_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    new_sha = sha256_hex(canonical)

    gate.status = "expired"
    await db.flush()
    new_gate = Gate(
        story_id=track.story_id,
        track_id=track.id,
        gate_type=gate.gate_type,
        status="pending",
        summary=gate.summary,
        payload=new_payload,
        payload_sha256=new_sha,
    )
    track.version += 1
    db.add(new_gate)
    await _touch_story(db, story.id)
    await db.flush()
    await append_event(
        db,
        story_id=story.id,
        track_id=track.id,
        event_type="gate_requested",
        actor=user.username,
        payload={"gate_id": str(new_gate.id), "gate_type": new_gate.gate_type, "payload_sha256": new_sha, "scope_updated": True},
    )
    await db.commit()
    gate_waiter.transfer_watcher(str(gate.id), str(new_gate.id))
    gate_waiter.notify(str(gate.id))
    return {
        "ok": True,
        "data": {
            "gate_id": str(new_gate.id),
            "payload": new_gate.payload,
            "choices": gate_choices(new_gate.gate_type, new_gate.payload),
            "payload_sha256": new_gate.payload_sha256,
            "track_version": track.version,
        },
    }


@router.post("/gates/{gate_id}/confirm")
async def confirm_gate(
    gate_id: str,
    req: GateConfirmReq,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    story, track, gate = await _lock_story_track_and_gate(db, gate_id)

    # Check authorization BEFORE idempotency so unauthorized users cannot probe gate state
    await _ensure_can_mutate_track(db, user, track)

    # Strict idempotency: only return 200 if decision AND snapshot hash match (includes `deferred`!)
    if gate.status in ("approved", "rejected", "tweak", "deferred"):
        confirmed = (gate.payload or {}).get("confirmed_options") or {}
        if (req.decision == gate.decision and req.payload_sha256 == gate.payload_sha256
                and req.options.get("choice_index") == confirmed.get("choice_index")
                and req.options.get("quality") == confirmed.get("quality")
                and ("quality" not in confirmed or (req.comment == gate.comment
                     and req.options.get("quality_sha") == confirmed.get("quality_sha")))):
            return {
                "ok": True,
                "data": {
                    "gate_id": str(gate.id),
                    "status": gate.status,
                    "decision": gate.decision,
                    "next_action": {"type": "inspect"},
                    "next_stage": track.current_stage,
                    "track_version": track.version,
                    "auto_wake_active": False,
                },
            }
        raise DomainError(
            "GATE_ALREADY_DECIDED",
            f"该确认门禁已被处理（当前结果：{gate.decision}），请刷新查看最新状态。",
            {
                "current_status": gate.status,
                "current_decision": gate.decision,
                "decided_at": gate.decided_at.isoformat() if gate.decided_at else None,
            },
            status_code=409,
        )
    if gate.status == "expired":
        raise DomainError("GATE_EXPIRED", "该确认门禁已过期，请使用最新发起的门禁。", status_code=409)

    if req.payload_sha256 != gate.payload_sha256:
        raise DomainError(
            "SNAPSHOT_MISMATCH",
            "快照 SHA256 不一致！被确认的文档或代码快照在门禁发起后发生了改动，请重新核实并重新发起门禁。",
            {"expected_sha256": gate.payload_sha256, "actual_sha256": req.payload_sha256},
            status_code=409,
        )

    if req.decision in ("reject", "tweak") and not (req.comment or "").strip():
        raise DomainError("COMMENT_REQUIRED", f"选择 {req.decision} 时必须填写具体意见 (comment)。")

    opts = dict(req.options)
    opts.pop("choice_label", None)
    # Older clients send just the decision. Numbered clients must match the frozen menu.
    if "choice_index" in opts:
        choice = checked_choice(gate.gate_type, gate.payload or {}, opts["choice_index"], req.decision)
        opts["choice_label"] = choice["label"]
    unlock_shared_req = bool(opts.get("unlock_shared_req"))
    if gate.gate_type == "confirm_design_scope" and req.decision == "reject" and unlock_shared_req:
        auth_hdr = (request.headers.get("authorization") or "").strip().lower()
        has_cookie = bool(request.cookies.get(SESSION_COOKIE_NAME) or request.cookies.get(LEGACY_KEY_COOKIE_NAME))
        sec_fetch_site = (request.headers.get("sec-fetch-site") or "").lower()
        if auth_hdr.startswith("bearer "):
            raise DomainError(
                "WEB_SESSION_REQUIRED",
                "解锁共享需求原文 (unlock_shared_req) 仅限网页端人工操作，禁止通过 Bridge Bearer Key 调用。",
                status_code=403,
            )
        if settings.auth_mode.lower() != "off" and not has_cookie:
            raise DomainError(
                "WEB_SESSION_REQUIRED",
                "解锁共享需求原文 (unlock_shared_req) 需要有效的网页登录会话 Cookie。",
                status_code=403,
            )
        # Note (P2-8): Under `auth_mode=off` (single-developer localhost mode), `Sec-Fetch-Site: same-origin`
        # guards against browser CSRF only and does NOT provide local script isolation; enable `auth_mode=key` for strong isolation.
        if not has_cookie and sec_fetch_site != "same-origin":
            raise DomainError(
                "WEB_SESSION_REQUIRED",
                "解锁共享需求原文 (unlock_shared_req) 仅限网页同源人工操作。",
                status_code=403,
            )
    if gate.gate_type in ("confirm_code", "git_authorize") and req.decision == "approve":
        _require_complete_code_tree_sha(track.change_repos or [], gate.payload or {})
        _check_git_evidence(track, gate.payload or {}, authorize=gate.gate_type == "git_authorize")
    review_passed = (
        await _compute_confirm_code_tweak_allowed(db, track.id) if gate.gate_type == "confirm_code" else False
    )
    revise_cases = isinstance(opts.get("quality"), list) and any(
        isinstance(row, dict) and row.get("action") == "revise" for row in opts["quality"])
    if revise_cases:
        _require_knowledge_web(request, "用例修订须由网页端人工确认")
    transition = resolve_gate_decision(
        gate.gate_type,
        track.current_stage,
        req.decision,
        story_req_already_confirmed=(story.req_status == "confirmed"),
        unlock_shared_req=unlock_shared_req,
        review_passed=review_passed, revise_cases=revise_cases,
    )

    warnings: list[str] = []
    # Handle explicit unlock of shared requirement doc on reject (multi-track safe)
    if gate.gate_type == "confirm_design_scope" and req.decision == "reject" and unlock_shared_req and story.req_status == "confirmed":
        story.req_status = "draft"
        story.req_snapshot_sha = None
        siblings = (
            await db.execute(select(Track).where(Track.story_id == story.id, Track.id != track.id))
        ).scalars().all()
        if siblings:
            sib_names = [f"{sb.track_key}({sb.current_stage})" for sb in siblings]
            warnings.append(f"已解锁共享需求原文，请留意受影响的关联端：{', '.join(sib_names)}")
        await append_event(
            db,
            story_id=story.id,
            track_id=track.id,
            event_type="shared_req_unlocked",
            actor=user.username,
            payload={"reason": req.comment or "", "affected_tracks": [sb.track_key for sb in siblings]},
        )

    # Apply locked metadata (NEVER let `options.change_repos` override frozen `gate.payload.change_repos`!)
    if gate.gate_type == "confirm_design_scope" and req.decision == "approve":
        await requirement_analysis.ensure_current(db, track, gate.payload.get("requirement_review"))
        frozen_repos = _normalize_repo_list(gate.payload.get("change_repos") or [])
        if "change_repos" in opts and opts.get("change_repos") is not None:
            opt_repos = _normalize_repo_list(opts.get("change_repos"))
            if sorted(opt_repos) != sorted(frozen_repos):
                raise DomainError(
                    "SNAPSHOT_MISMATCH",
                    "确认时不允许通过 options.change_repos 篡改冻结仓库范围！如需调整仓库，请先更新范围并重新生成确认快照。",
                    {"frozen_change_repos": frozen_repos, "requested_change_repos": opt_repos},
                    status_code=409,
                )
        change_repos = frozen_repos
        if not change_repos:
            raise DomainError("INVALID_SCOPE", "确认点①必须指定至少 1 个可修改仓库 (change_repos)。")
        await _validate_repos_against_project(db, story.project_id, change_repos)
        track.change_repos = change_repos
        track.reference_repos = _normalize_repo_list(gate.payload.get("reference_repos") or [])
        if gate.payload.get("figma_url"):
            story.figma_url = gate.payload["figma_url"]
        if story.req_status != "confirmed":
            story.req_status = "confirmed"
            story.req_snapshot_sha = gate.payload_sha256

        # Persist Track-level scope tailoring notes ONLY when explicitly provided via `options.scope_notes`
        scope_notes = str(opts.get("scope_notes") or "").strip()
        if scope_notes:
            gate.payload = {**(gate.payload or {}), "scope_notes": scope_notes}
            note_rel = f"tracks/{track.track_key}/01-scope-decisions.md"
            note_body = f"# {story.story_key} ({track.track_key}) 范围裁剪与补充口径\n\n{scope_notes}\n"
            note_sha = sha256_hex(note_body)
            max_v = int(
                (
                    await db.execute(
                        select(func.coalesce(func.max(Artifact.version), 0)).where(
                            Artifact.story_id == story.id,
                            Artifact.track_id == track.id,
                            Artifact.rel_path == note_rel,
                        )
                    )
                ).scalar_one()
            )
            db.add(
                Artifact(
                    story_id=story.id,
                    track_id=track.id,
                    kind="scope_decisions",
                    rel_path=note_rel,
                    version=max_v + 1,
                    sha256=note_sha,
                    content_text=note_body,
                    uploaded_by=user.id,
                )
            )

    if transition.lock_design_sha:
        if gate.payload.get("design_review") != await design_review.preview(db, story, track):
            raise design_review.stale()
        track.design_snapshot_sha = gate.payload_sha256
        ref_repos_opt = opts.get("reference_repos") if isinstance(opts.get("reference_repos"), list) else None
        ref_repos_pl = gate.payload.get("reference_repos") if isinstance(gate.payload.get("reference_repos"), list) else None
        merged_refs = _normalize_repo_list(ref_repos_opt if ref_repos_opt is not None else (ref_repos_pl or []))
        if merged_refs:
            track.reference_repos = merged_refs
    if transition.lock_code_sha and isinstance(gate.payload.get("code_tree_sha"), dict):
        track.code_tree_sha = gate.payload["code_tree_sha"]
    if transition.increment_rework:
        track.rework_count += 1

    if "quality" in opts:
        report = await db.get(QualityReport, gate.id)
        if (gate.gate_type != "confirm_code" or not report or report.baseline != quality_issue.baseline(story, track)
                or opts.get("quality_sha") != report.summary["sha256"]):
            raise DomainError("QUALITY_STALE", "质量报告版本已变化，请重新查看", status_code=409)
        quality_issue.decide(report, opts["quality"], req.decision, user.username, req.comment)
        for row in opts["quality"]:
            if row.get("knowledge"):
                _require_knowledge_web(request)
                project_capabilities.register(db, story, track, report, row, user)
    if opts:
        gate.payload = {**(gate.payload or {}), "confirmed_options": opts}

    status_map = {"approve": "approved", "reject": "rejected", "tweak": "tweak", "defer": "deferred"}
    gate.status = status_map[req.decision]
    gate.decision = req.decision
    gate.comment = req.comment
    gate.decided_by = user.id
    gate.channel = req.channel
    gate.decided_at = utcnow()

    track.current_stage = transition.next_stage
    track.version += 1
    story.updated_at = utcnow()

    await append_event(
        db,
        story_id=story.id,
        track_id=track.id,
        event_type="gate_decided",
        actor=user.username,
        payload={
            "gate_id": str(gate.id),
            "gate_type": gate.gate_type,
            "decision": req.decision,
            "channel": req.channel,
            "next_stage": transition.next_stage,
        },
    )
    # Commit DB FIRST, then wake long-polling clients!
    await db.commit()
    watcher = gate_waiter.get_watcher_for_gate(str(gate.id))
    if req.channel == "web" and watcher and req.decision != "defer":
        gate_waiter.mark_wake_triggered(str(track.id), str(watcher.get("session_title") or ""), str(gate.id))
    gate_waiter.notify(str(gate.id))

    res_payload = {
        "gate_id": str(gate.id),
        "status": gate.status,
        "decision": gate.decision,
        "comment": gate.comment,
        "channel": gate.channel,
        "next_action": next_action(track.current_stage, track.status, gate=gate.gate_type, decision=gate.decision),
        "next_stage": track.current_stage,
        "track_version": track.version,
        "payload": gate.payload,
        "auto_wake_active": bool(watcher) and req.decision != "defer",
        "auto_wake_session_title": str(watcher.get("session_title") or "") if watcher else "",
    }
    if warnings:
        res_payload["warnings"] = warnings
    return {"ok": True, "data": res_payload}


@router.post("/gates/{gate_id}/delivery-receipt")
async def record_delivery_receipt(
    gate_id: str,
    req: DeliveryReceiptReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Attach verified commit/push execution receipt to an approved Gate #4 (`git_authorize`)."""
    _, track, gate = await _lock_story_track_and_gate(db, gate_id)
    await _ensure_can_mutate_track(db, user, track)
    if gate.gate_type != "git_authorize" or gate.status != "approved":
        raise DomainError("GATE_NOT_APPROVED", "仅已批准的确认点④ (git_authorize) 允许写入交付执行回执。", status_code=409)
    receipt = {
        "repos": req.repos,
        "commit_only": bool(req.commit_only),
        "mr_links": req.mr_links or [],
        "recorded_at": utcnow().isoformat(),
    }
    if "delivery_plan" in (gate.payload or {}):
        latest = await db.scalar(select(Gate.id).where(
            Gate.track_id == track.id, Gate.gate_type == "git_authorize"
        ).order_by(Gate.created_at.desc()).limit(1))
        if latest != gate.id or track.current_stage != "COMMIT_CONFIRMING" or track.status != "active":
            raise DomainError("DELIVERY_STALE", "提交授权已失效。", status_code=409)
        receipt.update(binding=req.binding, source=req.source)
        delivery_receipt.verify(track, gate, receipt)
        saved = gate.payload.get("_delivery_receipt")
        if saved:
            if any(saved.get(k) != receipt[k] for k in ("binding", "source", "repos", "commit_only", "mr_links")):
                raise DomainError("DELIVERY_STALE", "本轮已登记不同的执行结果，不能覆盖。", status_code=409)
            return {"ok": True, "data": {"gate_id": str(gate.id), "recorded_repos": len(req.repos)}}
    gate.payload = {**(gate.payload or {}), "_delivery_receipt": receipt}
    await db.commit()
    return {"ok": True, "data": {"gate_id": str(gate.id), "recorded_repos": len(req.repos)}}


@router.post("/tracks/{track_id}/reopen-commit-gate")
async def reopen_commit_gate(
    track_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Re-open a freshly pending Gate #4 (`git_authorize`) ONLY when the latest Gate #4 is `deferred`."""
    story, track = await _lock_story_and_track(db, track_id)
    await _ensure_can_mutate_track(db, user, track)
    if story.status == "cancelled" or track.status != "active" or track.current_stage != "COMMIT_CONFIRMING":
        raise DomainError(
            "STAGE_MISMATCH",
            f"仅处于 COMMIT_CONFIRMING 的活跃需求允许恢复提交确认（当前：{story.status}/{track.status}/{track.current_stage}）。",
            status_code=409,
        )
    existing_pending = (
        await db.execute(select(Gate).where(Gate.track_id == track.id, Gate.status == "pending"))
    ).scalar_one_or_none()
    if existing_pending:
        raise DomainError("GATE_CONFLICT", "当前已存在待确认门禁，请直接刷新处理。", status_code=409)

    latest_g4 = (
        await db.execute(
            select(Gate)
            .where(Gate.track_id == track.id, Gate.gate_type == "git_authorize")
            .order_by(desc(Gate.created_at))
            .limit(1)
        )
    ).scalar_one_or_none()
    if not latest_g4 or latest_g4.status != "deferred":
        raise DomainError(
            "NOT_DEFERRED",
            f"当前最新提交授权门禁并非已暂缓状态（当前：{latest_g4.status if latest_g4 else '无'}），不可重复恢复。",
            status_code=409,
        )
    last_def = latest_g4

    new_payload = {k: v for k, v in (last_def.payload or {}).items() if k not in ("confirmed_options", "_delivery_receipt")}
    _require_complete_code_tree_sha(track.change_repos or [], new_payload)
    new_gate = Gate(
        story_id=track.story_id,
        track_id=track.id,
        gate_type="git_authorize",
        status="pending",
        summary=last_def.summary,
        payload=new_payload,
        payload_sha256=last_def.payload_sha256,
    )
    track.version += 1
    db.add(new_gate)
    await _touch_story(db, track.story_id)
    await db.flush()
    await append_event(
        db,
        story_id=track.story_id,
        track_id=track.id,
        event_type="gate_requested",
        actor=user.username,
        payload={
            "gate_id": str(new_gate.id),
            "gate_type": "git_authorize",
            "payload_sha256": new_gate.payload_sha256,
            "reopened_from_gate_id": str(last_def.id),
        },
    )
    await db.commit()
    return {
        "ok": True,
        "data": {
            "gate_id": str(new_gate.id),
            "gate_type": new_gate.gate_type,
            "status": new_gate.status,
            "payload": new_gate.payload,
            "choices": gate_choices(new_gate.gate_type, new_gate.payload),
            "payload_sha256": new_gate.payload_sha256,
            "track_version": track.version,
        },
    }


class _WakeReceiptReq(BaseModel):
    delivered: bool
    error: str | None = None
    session_title: str | None = None


@router.post("/gates/{gate_id}/wake-receipt")
async def report_gate_wake_receipt(
    gate_id: str,
    req: _WakeReceiptReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Report actual Bridge -> OpenCode wakeup delivery status so Web UI never fakes success (N4)."""
    g_uuid = _uuid(gate_id, "gate_id")
    gate = (await db.execute(select(Gate).where(Gate.id == g_uuid))).scalar_one_or_none()
    if not gate:
        raise DomainError("NOT_FOUND", "门禁记录不存在。", status_code=404)
    track = (await db.execute(select(Track).where(Track.id == gate.track_id))).scalar_one()
    await _ensure_can_mutate_track(db, user, track)
    gate_waiter.report_wake_result(
        str(track.id),
        str(gate.id),
        delivered=bool(req.delivered),
        error=(req.error or ""),
        session_title=(req.session_title or ""),
    )
    return {"ok": True, "data": {"gate_id": str(gate.id), "delivered": bool(req.delivered)}}


@router.get("/gates/{gate_id}")
async def get_or_wait_gate(
    gate_id: str,
    wait: int = Query(default=0, ge=0, le=120),
    watcher_session: str = Query(default=""),
    watcher_title: str = Query(default=""),
    watcher_ver: str = Query(default=""),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    g_uuid = _uuid(gate_id, "gate_id")
    gate = (await db.execute(select(Gate).where(Gate.id == g_uuid))).scalar_one_or_none()
    if not gate:
        raise DomainError("NOT_FOUND", "门禁记录不存在。", status_code=404)
    track = (await db.execute(select(Track).where(Track.id == gate.track_id))).scalar_one()
    await _ensure_can_mutate_track(db, user, track)

    if gate.status == "pending" and watcher_session.strip():
        gate_waiter.record_watcher(str(gate.id), str(track.id), watcher_session, watcher_title, watcher_ver)

    if gate.status == "pending" and wait > 0:
        gid_str = str(gate.id)
        # N5: Subscribe BEFORE releasing the DB transaction, then double-check status once.
        ev = gate_waiter.subscribe(gid_str)
        try:
            await db.rollback()
            gate = (await db.execute(select(Gate).where(Gate.id == g_uuid))).scalar_one()
            track = (await db.execute(select(Track).where(Track.id == gate.track_id))).scalar_one()
            if gate.status == "pending":
                await db.rollback()
                await gate_waiter.wait_event(ev, float(wait))
                gate = (await db.execute(select(Gate).where(Gate.id == g_uuid))).scalar_one()
                track = (await db.execute(select(Track).where(Track.id == gate.track_id))).scalar_one()
        finally:
            gate_waiter.unsubscribe(gid_str, ev)

    data: dict[str, Any] = {
        "gate_id": str(gate.id),
        "track_id": str(track.id),
        "gate_type": gate.gate_type,
        "status": gate.status,
        "decision": gate.decision,
        "comment": gate.comment,
        "channel": gate.channel,
        "payload": gate.payload,
        "payload_sha256": gate.payload_sha256,
        "next_stage": track.current_stage,
        "track_version": track.version,
    }
    if gate.status == "pending":
        data["choices"] = gate_choices(gate.gate_type, gate.payload or {})
    if gate.status == "expired":
        latest_g = (
            await db.execute(
                select(Gate).where(Gate.track_id == track.id).order_by(Gate.created_at.desc()).limit(1)
            )
        ).scalar_one_or_none()
        if latest_g and latest_g.id != gate.id:
            data["latest_gate"] = {
                "gate_id": str(latest_g.id),
                "gate_type": latest_g.gate_type,
                "status": latest_g.status,
                "decision": latest_g.decision,
                "comment": latest_g.comment,
                "channel": latest_g.channel,
                "payload": latest_g.payload,
                "choices": gate_choices(latest_g.gate_type, latest_g.payload or {}),
                "payload_sha256": latest_g.payload_sha256,
                "next_stage": track.current_stage,
                "track_version": track.version,
            }
        elif track.current_stage == "TEST_ANALYSIS_RUNNING":
            latest_dec_ev = await latest_schedule(db, track.id)
            dec_p = dict(latest_dec_ev.payload or {}) if latest_dec_ev else {}
            if dec_p.get("trigger_source") == "manual_rerun":
                data["expired_reason"] = "manual_rerun"
                data["rerun_decision"] = dec_p
                data["story_key"] = (
                    await db.execute(select(Story.story_key).where(Story.id == track.story_id))
                ).scalar_one_or_none() or ""
    return {"ok": True, "data": data}


# ==================== ARTIFACTS, CONTRACTS & AUDIT ====================


@router.post("/stories/{story_id}/artifacts")
async def upload_artifacts(
    story_id: str,
    req: ArtifactUploadReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    s_uuid = _uuid(story_id, "story_id")
    # Recording locks Story before Run. Use the same order while uploading
    # so a fast receipt watcher cannot deadlock with the final artifact batch.
    story = await db.scalar(select(Story).where(Story.id == s_uuid).with_for_update())
    if not story:
        raise DomainError("NOT_FOUND", "Story 不存在。", status_code=404)

    t_uuid = _uuid(req.track_id, "track_id") if req.track_id else None
    track_obj: Track | None = None
    if t_uuid is not None:
        track_obj = (await db.execute(select(Track).where(Track.id == t_uuid))).scalar_one_or_none()
        if not track_obj or track_obj.story_id != s_uuid:
            raise DomainError("INVALID_TRACK", "指定的 track_id 不存在或不属于该 Story。", status_code=400)
    if req.story_title and req.story_title.strip():
        story.title = req.story_title.strip()

    receipt_seen = False
    committed = []
    reserved_req_files = ("01-requirement/req.md", "01-requirement/raw-source.md")
    for item in req.files:
        norm_rel = posixpath.normpath(str(item.rel_path).replace("\\", "/").lstrip("/"))
        if norm_rel in ("", ".") or norm_rel.startswith("../") or ".." in norm_rel.split("/"):
            raise DomainError("INVALID_ARTIFACT_PATH", f"非法的产物相对路径: {item.rel_path!r}", status_code=400)
        lower_path = norm_rel.lower()
        if lower_path in reserved_req_files:
            if story.req_status == "confirmed":
                raise DomainError(
                    "REQ_IMMUTABLE",
                    f"共享需求原文 {norm_rel} 在确认点①已锁定为只读基线，禁止覆盖篡改！"
                    "如需补充业务澄清，请追加至 01-requirement/clarifications.md；本端范围裁剪请记录在确认点① scope_notes 中。",
                    status_code=409,
                )
            if norm_rel != lower_path:
                raise DomainError("INVALID_ARTIFACT_PATH", f"保留需求文件路径必须全小写: {lower_path}", status_code=400)
        if t_uuid is None and lower_path.startswith("tracks/"):
            raise DomainError("INVALID_ARTIFACT_PATH", "共享层产物不得写入 tracks/ 命名空间。", status_code=400)
        if track_obj is not None and not lower_path.startswith("01-requirement/"):
            expected_prefix = f"tracks/{track_obj.track_key}/"
            if not norm_rel.startswith(expected_prefix):
                raise DomainError("INVALID_ARTIFACT_PATH", f"Track 产物路径必须位于 {expected_prefix} 下。", status_code=400)
            sub_rel = norm_rel[len(expected_prefix) :]
            if sub_rel.lower().startswith("04-delivery/exec_"):
                raise DomainError("ROLE_FORBIDDEN", "分轮交付材料由系统生成。", status_code=403)
            if sub_rel.lower().startswith("03-review/") and sub_rel.lower().endswith(("/review.html", "/sql-review.html")):
                raise DomainError("ROLE_FORBIDDEN", "V2 评审报告由系统生成。", status_code=403)
            if sub_rel.lower().startswith(development.DIRECTORY) and sub_rel.lower().endswith("/" + development.REPORT):
                raise DomainError("ROLE_FORBIDDEN", "开发实施与自检记录由系统生成。", status_code=403)
            if sub_rel.lower() == design_v2.REPORT:
                raise DomainError("ROLE_FORBIDDEN", "技术设计说明书由系统生成。", status_code=403)
            if sub_rel.lower().startswith("01-analysis/"):
                raise DomainError("ROLE_FORBIDDEN", "需求分析报告由系统生成。", status_code=403)
            if sub_rel.lower().startswith("context/"):
                raise DomainError("ROLE_FORBIDDEN", "交接索引由系统管理。", status_code=403)
            if sub_rel.lower().startswith(".receipts/"):
                if receipt_seen:
                    raise DomainError("RECEIPT_DUPLICATE", "每批仅能提交一份本轮回执。")
                receipt_seen = True
                await _ensure_can_mutate_track(db, user, track_obj)
                active = await db.scalar(select(Run).where(
                    Run.track_id == track_obj.id, Run.status == "in_flight"
                ).with_for_update())
                if not active or sub_rel != f".receipts/{active.execution_id}.json":
                    raise DomainError("RECEIPT_MISMATCH", "只能提交该任务当前在途执行的回执。", status_code=409)
                try:
                    parse_receipt(item.content_text, execution_id=active.execution_id, run_id=str(active.id),
                                  track_id=str(track_obj.id), role=active.role)
                except ReceiptError as exc:
                    raise DomainError(exc.code, str(exc), status_code=400) from exc
            if sub_rel.lower().startswith("03-test/"):
                parts = sub_rel.split("/")
                if len(parts) < 3:
                    raise DomainError("INVALID_ARTIFACT_PATH", f"测试分析产物路径必须包含 execution_id: {norm_rel}", status_code=400)
                exec_seg = parts[1]
                valid_run = (
                    await db.execute(
                        select(Run).where(
                            Run.track_id == track_obj.id,
                            Run.role == "test-analysis",
                            Run.execution_id == exec_seg,
                        ).with_for_update()
                    )
                ).scalar_one_or_none()
                if valid_run is not None and valid_run.status != "in_flight":
                    raise DomainError("EXECUTION_CONSUMED", "已结束执行的测试产物不可覆盖。", status_code=409)
                if valid_run is None:
                    raise DomainError(
                        "INVALID_TEST_EXECUTION",
                        f"测试产物目录对应的 execution_id ({exec_seg}) 不属于当前 Track 的 test-analysis 执行。",
                        status_code=400,
                    )
        if lower_path.endswith(FORBIDDEN_CODE_EXTS):
            raise DomainError(
                "SOURCE_CODE_UPLOAD_FORBIDDEN",
                f"安全红线拦截：严禁将业务源代码文件 ({norm_rel}) 上传至中心数据库！",
            )
        actual_sha = sha256_hex(item.content_text)
        if actual_sha != item.sha256:
            raise DomainError("ARTIFACT_SHA_MISMATCH", f"产物 {norm_rel} 的 SHA256 校验不匹配。")

        latest_stmt = select(Artifact.version, Artifact.sha256, Artifact.kind).where(
            Artifact.story_id == s_uuid,
            Artifact.track_id.is_(None) if t_uuid is None else Artifact.track_id == t_uuid,
            Artifact.rel_path == norm_rel,
        )
        latest = (await db.execute(latest_stmt.order_by(Artifact.version.desc()).limit(1))).first()
        if (latest and track_obj is not None and not lower_path.startswith("01-requirement/")
                and sub_rel.startswith(("03-test/", ".receipts/"))
                and latest.sha256 == item.sha256 and latest.kind == item.kind):
            committed.append({"rel_path": norm_rel, "version": latest.version, "sha256": item.sha256})
            continue
        next_ver = latest.version + 1 if latest else 1
        art = Artifact(
            story_id=s_uuid,
            track_id=t_uuid,
            kind=item.kind,
            rel_path=norm_rel,
            version=next_ver,
            sha256=item.sha256,
            content_text=item.content_text,
            uploaded_by=user.id,
        )
        db.add(art)
        committed.append({"rel_path": norm_rel, "version": next_ver, "sha256": item.sha256})

    story.updated_at = utcnow()
    await db.commit()
    return {"ok": True, "data": {"story_title": story.title, "committed": committed}}


@router.get("/stories/{story_id}/artifacts/latest")
async def get_latest_artifacts(
    story_id: str,
    track_id: str | None = Query(default=None),
    include_content: bool = Query(default=True),
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return latest version per `(track_id, rel_path)`.

    `include_content` defaults to `True` so Bridge disk sync continues to receive
    full file contents unchanged. Web Console passes `include_content=false` and
    fetches individual artifact bodies on demand via `GET /api/v1/artifacts/{id}`.
    """
    s_uuid = _uuid(story_id, "story_id")
    if include_content:
        stmt = select(Artifact).where(Artifact.story_id == s_uuid).order_by(Artifact.rel_path, desc(Artifact.version))
        rows = (await db.execute(stmt)).scalars().all()
        seen: set[tuple[str | None, str]] = set()
        latest: list[dict[str, Any]] = []
        for r in rows:
            t_str = str(r.track_id) if r.track_id else None
            if track_id and t_str is not None and t_str != track_id:
                continue
            key = (t_str, r.rel_path)
            if key in seen:
                continue
            seen.add(key)
            latest.append(
                {
                    "artifact_id": str(r.id),
                    "rel_path": r.rel_path,
                    "kind": r.kind,
                    "version": r.version,
                    "sha256": r.sha256,
                    "track_id": t_str,
                    "size_bytes": len((r.content_text or "").encode("utf-8")),
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "content_text": r.content_text,
                }
            )
        return {"ok": True, "data": latest}

    # Avoid transferring large `content_text` payloads over DB wire when metadata only.
    meta_stmt = (
        select(
            Artifact.id,
            Artifact.track_id,
            Artifact.kind,
            Artifact.rel_path,
            Artifact.version,
            Artifact.sha256,
            Artifact.created_at,
            func.octet_length(Artifact.content_text).label("size_bytes"),
        )
        .where(Artifact.story_id == s_uuid)
        .order_by(Artifact.rel_path, desc(Artifact.version))
    )
    meta_rows = (await db.execute(meta_stmt)).all()
    seen_meta: set[tuple[str | None, str]] = set()
    latest_meta: list[dict[str, Any]] = []
    for row in meta_rows:
        t_str = str(row.track_id) if row.track_id else None
        if track_id and t_str is not None and t_str != track_id:
            continue
        key = (t_str, row.rel_path)
        if key in seen_meta:
            continue
        seen_meta.add(key)
        latest_meta.append(
            {
                "artifact_id": str(row.id),
                "rel_path": row.rel_path,
                "kind": row.kind,
                "version": row.version,
                "sha256": row.sha256,
                "track_id": t_str,
                "size_bytes": int(row.size_bytes or 0),
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
        )
    return {"ok": True, "data": latest_meta}


@router.get("/artifacts/versions")
async def list_artifact_versions(
    story_id: str,
    rel_path: str,
    track_id: str | None = Query(default=None),
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """List version metadata (newest first, up to 50) for an exact artifact path."""
    s_uuid = _uuid(story_id, "story_id")
    conds = [Artifact.story_id == s_uuid, Artifact.rel_path == rel_path]
    if track_id:
        conds.append(Artifact.track_id == _uuid(track_id, "track_id"))
    else:
        conds.append(Artifact.track_id.is_(None))
    stmt = (
        select(
            Artifact.id,
            Artifact.version,
            Artifact.sha256,
            Artifact.created_at,
            func.octet_length(Artifact.content_text).label("size_bytes"),
        )
        .where(*conds)
        .order_by(desc(Artifact.version))
        .limit(50)
    )
    rows = (await db.execute(stmt)).all()
    return {
        "ok": True,
        "data": [
            {
                "artifact_id": str(r.id),
                "version": r.version,
                "sha256": r.sha256,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "size_bytes": int(r.size_bytes or 0),
            }
            for r in rows
        ],
    }


@router.get("/artifacts/{artifact_id}")
async def get_artifact_detail(
    artifact_id: str,
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Fetch a single artifact's metadata and full `content_text`."""
    a_uuid = _uuid(artifact_id, "artifact_id")
    row = (await db.execute(select(Artifact).where(Artifact.id == a_uuid))).scalar_one_or_none()
    if row is None:
        raise DomainError("ARTIFACT_NOT_FOUND", f"未找到产物 {artifact_id}。", status_code=404)
    return {
        "ok": True,
        "data": {
            "artifact_id": str(row.id),
            "story_id": str(row.story_id),
            "rel_path": row.rel_path,
            "kind": row.kind,
            "version": row.version,
            "sha256": row.sha256,
            "track_id": str(row.track_id) if row.track_id else None,
            "size_bytes": len((row.content_text or "").encode("utf-8")),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "content_text": row.content_text,
        },
    }


@router.post("/stories/{story_id}/contracts/publish-callback")
async def contract_publish_callback(
    story_id: str,
    req: ContractPublishCallbackReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    story = (await db.execute(select(Story).where(Story.id == _uuid(story_id, "story_id")))).scalar_one_or_none()
    if not story:
        raise DomainError("NOT_FOUND", "Story 不存在。", status_code=404)
    gate = (await db.execute(select(Gate).where(Gate.id == _uuid(req.gate_id, "gate_id")))).scalar_one_or_none()
    if not gate or gate.status != "approved":
        raise DomainError("GATE_NOT_APPROVED", "关联的确认门禁未获批准，拒绝更新契约基线。")
    expected_preview = (gate.payload or {}).get("api_preview_hash")
    if expected_preview and expected_preview != req.preview_hash:
        raise DomainError("SNAPSHOT_MISMATCH", "preview_hash 与门禁批准时的接口预览哈希不一致！")

    story.api_contract_status = req.publish_mode
    story.api_target_group = req.target_group
    story.api_refs = req.api_refs
    story.api_contract_version += 1
    story.api_contract_hash = req.preview_hash
    if req.drift_summary:
        story.api_drift_summary = req.drift_summary

    await append_event(
        db,
        story_id=story.id,
        track_id=gate.track_id,
        event_type="contract_published",
        actor=user.username,
        payload={
            "publish_mode": req.publish_mode,
            "api_contract_version": story.api_contract_version,
            "drift_count": len(req.drift_summary),
        },
    )
    await db.commit()
    return {
        "ok": True,
        "data": {
            "api_contract_status": story.api_contract_status,
            "api_contract_version": story.api_contract_version,
        },
    }


@router.post("/audit/tool-calls")
async def record_tool_calls(
    req: ToolCallBatchReq,
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    for item in req.items:
        db.add(
            ToolCall(
                track_id=_uuid(item.track_id) if item.track_id else None,
                run_id=_uuid(item.run_id) if item.run_id else None,
                tool_name=item.tool_name,
                role=item.role,
                status=item.status,
                error_code=item.error_code,
                duration_ms=item.duration_ms,
                summary=item.summary,
            )
        )
    await db.commit()
    return {"ok": True, "data": {"recorded": len(req.items)}}


# ==================== BOARD & METRICS ====================


@router.get("/system/info")
async def system_info(
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    story_cnt = int((await db.execute(select(func.count(Story.id)))).scalar_one())
    track_cnt = int((await db.execute(select(func.count(Track.id)))).scalar_one())
    user_cnt = int((await db.execute(select(func.count(User.id)))).scalar_one())
    org_cnt = int((await db.execute(select(func.count(Organization.id)))).scalar_one())
    role_cnt = int((await db.execute(select(func.count(Role.id)))).scalar_one())
    db_scheme = settings.database_url.split("://", 1)[0].split("+", 1)[0]
    return {
        "ok": True,
        "data": {
            "service": "spechub-server",
            "auth_mode": settings.auth_mode,
            "max_consecutive_failures": settings.max_consecutive_failures,
            "db_engine": "PostgreSQL" if "postgres" in db_scheme else db_scheme,
            "story_count": story_cnt,
            "track_count": track_cnt,
            "user_count": user_cnt,
            "org_count": org_cnt,
            "role_count": role_cnt,
        },
    }


@router.get("/board/stories")
async def board_stories(
    org_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    all_users = {u.id: u for u in (await db.execute(select(User))).scalars().all()}
    all_orgs = list((await db.execute(select(Organization).order_by(Organization.sort_order, Organization.created_at))).scalars().all())
    org_by_id = {o.id: o for o in all_orgs}
    org_paths = build_org_path_map(all_orgs)
    visible_orgs = await _resolve_visible_org_ids(db, user)
    filter_org_set = compute_org_descendants(all_orgs, _uuid(org_id, "org_id")) if org_id else None
    # Apply visibility before the history limit. Open work never ages out of the board.
    visible = select(Track.story_id)
    if visible_orgs is not None:
        visible = visible.where(or_(Track.owner_id == user.id, Track.org_id.in_(visible_orgs)))
    if filter_org_set is not None:
        visible = visible.outerjoin(User, Track.owner_id == User.id).where(
            func.coalesce(Track.org_id, User.org_id).in_(filter_org_set)
        )
    current = visible.where(Track.status.in_(("active", "blocked")))
    history = select(Story.id).where(Story.id.not_in(current))
    if visible_orgs is not None or filter_org_set is not None:
        history = history.where(Story.id.in_(visible))
    history_ids = (await db.scalars(history.order_by(Story.updated_at.desc(), Story.id).limit(301))).all()
    stories = (await db.scalars(
        select(Story).where(or_(Story.id.in_(current), Story.id.in_(history_ids[:300])))
        .order_by(Story.updated_at.desc(), Story.id)
    )).all()
    story_ids = [s.id for s in stories]
    tracks_by_story: dict[uuid.UUID, list[Track]] = {}
    for track in await db.scalars(select(Track).where(Track.story_id.in_(story_ids)).order_by(Track.created_at)):
        tracks_by_story.setdefault(track.story_id, []).append(track)

    all_projects = {p.id: p for p in (await db.execute(select(Project))).scalars().all()}
    pending_gates_rows = (
        await db.execute(select(Gate).where(Gate.story_id.in_(story_ids), Gate.status == "pending"))
    ).scalars().all()
    pending_by_track = {g.track_id: g for g in pending_gates_rows}

    latest_g4_rows = (
        await db.execute(
            select(Gate)
            .where(Gate.story_id.in_(story_ids), Gate.gate_type == "git_authorize")
            .order_by(desc(Gate.created_at))
        )
    ).scalars().all()
    latest_g4_by_track: dict[uuid.UUID, Gate] = {}
    for g4 in latest_g4_rows:
        latest_g4_by_track.setdefault(g4.track_id, g4)
    deferred_by_track: dict[uuid.UUID, Gate] = {
        tid: g4 for tid, g4 in latest_g4_by_track.items() if g4.status == "deferred"
    }

    quality = {}
    reports = await db.execute(select(QualityReport.track_id, QualityReport.gate_id, QualityReport.summary)
        .join(Gate).where(Gate.story_id.in_(story_ids), Gate.status != "expired")
        .order_by(QualityReport.created_at.desc()))
    for tid, gid, summary in reports:
        quality.setdefault(tid, dict(summary, gate_id=str(gid)))
    # Keep all runs in the totals, including runs without model metadata.
    model = func.nullif(func.trim(Run.model_name), "")
    ranked = select(
        Run.track_id, model.label("model"),
        func.sum(Run.total_tokens).over(partition_by=Run.track_id).label("tokens"),
        func.sum(Run.duration_ms).filter(Run.role != "orchestrator").over(
            partition_by=Run.track_id
        ).label("duration"),
        func.row_number().over(
            partition_by=Run.track_id,
            order_by=(model.is_(None), Run.started_at.desc(), Run.id.desc()),
        ).label("pos"),
    ).where(Run.story_id.in_(story_ids)).subquery()
    run_rows = (await db.execute(
        select(ranked.c.track_id, ranked.c.tokens, ranked.c.model, ranked.c.duration).where(ranked.c.pos == 1)
    )).all()
    run_stats_by_track = {
        tid: (int(tok or 0), name or "", int(duration or 0)) for tid, tok, name, duration in run_rows
    }

    progress_by_track = await board_progress(db, story_ids)
    active_runs = dict((await db.execute(
        select(Run.track_id, Run.started_at).where(Run.story_id.in_(story_ids), Run.status == "in_flight")
    )).all())

    receipts = await receipt_states(db, list(active_runs))
    cards = []
    for s in stories:
        tracks = tracks_by_story.get(s.id, [])
        track_items = []
        for t in tracks:
            if not _track_visible_to_user(t, user, visible_orgs):
                continue
            eff_org_id = t.org_id or (all_users[t.owner_id].org_id if (t.owner_id and t.owner_id in all_users) else None)
            if filter_org_set is not None and eff_org_id not in filter_org_set:
                continue
            owner = all_users.get(t.owner_id) if t.owner_id else None
            t_org = org_by_id.get(eff_org_id) if eff_org_id else None
            pg = pending_by_track.get(t.id)
            dg = deferred_by_track.get(t.id) if (pg is None and t.current_stage == "COMMIT_CONFIRMING") else None
            pg_payload: dict[str, Any] | None = None
            if pg is not None:
                pg_payload = dict(pg.payload or {})
                # Keep the menu frozen across channels. confirm_gate checks the latest review again.
            tot_tok, last_model, ai_duration = run_stats_by_track.get(t.id, (0, "", 0))
            track_items.append(
                {
                    "track_id": str(t.id),
                    "track_key": t.track_key,
                    "track_type": t.track_type,
                    "stack_profile": t.stack_profile,
                    "owner_username": owner.username if owner else "",
                    "owner_display_name": owner.display_name if owner else "未分配",
                    "org_id": str(eff_org_id) if eff_org_id else None,
                    "org_name": t_org.name if t_org else "未分配组织",
                    "org_path": org_paths.get(eff_org_id, "") if eff_org_id else "",
                    "can_mutate": _can_mutate_track_sync(t, user, visible_orgs),
                    "current_stage": t.current_stage,
                    "status": t.status,
                    "version": t.version,
                    "change_repos": t.change_repos or [],
                    "reference_repos": t.reference_repos or [],
                    "target_branch": t.target_branch or "",
                    "rework_count": t.rework_count,
                    "consecutive_fail_count": t.consecutive_fail_count,
                    "blocked_reason": t.blocked_reason,
                    "total_tokens": tot_tok,
                    "ai_duration_ms": ai_duration,
                    "quality": quality.get(t.id),
                    "has_active_run": t.id in active_runs,
                    "receipt_status": receipts.get(t.id),
                    "active_run_started_at": active_runs[t.id].isoformat() if t.id in active_runs else None,
                    "workflow": {
                        **progress_by_track.get(t.id, {}),
                        "commit_authorized": bool(t.id in latest_g4_by_track and latest_g4_by_track[t.id].status == "approved"),
                    },
                    "auto_wake": gate_waiter.get_wake_state(str(t.id), str(pg.id) if pg else None),
                    "last_model": last_model,
                    "updated_at": t.updated_at.isoformat() if t.updated_at else None,
                    "completed_at": t.completed_at.isoformat() if t.completed_at else None,
                    "mr_links": t.mr_links or [],
                    "contract_drift_pending": (
                        t.track_type == "frontend"
                        and t.synced_contract_version < s.api_contract_version
                        and bool(s.api_drift_summary)
                    ),
                    "last_deferred_gate": (
                        {
                            "gate_id": str(dg.id),
                            "summary": dg.summary,
                            "comment": dg.comment,
                            "decided_at": dg.decided_at.isoformat() if dg.decided_at else None,
                        }
                        if dg
                        else None
                    ),
                    "pending_gate": (
                        {
                            "gate_id": str(pg.id),
                            "gate_type": pg.gate_type,
                            "summary": pg.summary,
                            "payload": pg_payload or {},
                            "choices": gate_choices(pg.gate_type, pg_payload or {}),
                            "payload_sha256": pg.payload_sha256,
                            "created_at": pg.created_at.isoformat() if pg.created_at else None,
                        }
                        if pg
                        else None
                    ),
                }
            )
        if not track_items and (visible_orgs is not None or filter_org_set is not None):
            continue
        proj = all_projects.get(s.project_id) if s.project_id else None
        reg_repos = [
            str(entry.get("name") or "").strip()
            for entry in ((proj.repos_registry if proj else None) or [])
            if isinstance(entry, dict) and str(entry.get("name") or "").strip()
        ]
        cards.append(
            {
                "story_id": str(s.id),
                "story_key": s.story_key,
                "title": s.title,
                "project_key": proj.project_key if proj else None,
                "project_repos": reg_repos,
                "external_source": s.external_source,
                "external_ref": s.external_ref,
                "status": s.status,
                "req_status": s.req_status,
                "api_contract_status": s.api_contract_status,
                "api_contract_version": s.api_contract_version,
                "updated_at": s.updated_at.isoformat() if s.updated_at else None,
                "tracks": track_items,
            }
        )
    return {"ok": True, "data": cards, "history_limited": len(history_ids) > 300}


def _percentile_int(values: list[int], pct: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * pct)))
    return int(ordered[idx])


@router.get("/tracks/{track_id}/trace")
async def track_trace(
    track_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    t_uuid = _uuid(track_id, "track_id")
    track = (await db.execute(select(Track).where(Track.id == t_uuid))).scalar_one_or_none()
    if not track or not _track_visible_to_user(track, user, await _resolve_visible_org_ids(db, user)):
        raise DomainError("NOT_FOUND", "Track 不存在。", status_code=404)
    story = (await db.execute(select(Story).where(Story.id == track.story_id))).scalar_one()

    runs = (await db.execute(select(Run).where(Run.track_id == t_uuid).order_by(Run.started_at))).scalars().all()
    gates = (await db.execute(select(Gate).where(Gate.track_id == t_uuid).order_by(Gate.created_at))).scalars().all()
    findings = (
        await db.execute(select(SpecFinding).where(SpecFinding.track_id == t_uuid).order_by(desc(SpecFinding.created_at)))
    ).scalars().all()
    events = (await db.execute(select(Event).where(Event.track_id == t_uuid).order_by(Event.created_at))).scalars().all()
    tool_calls = (
        await db.execute(select(ToolCall).where(ToolCall.track_id == t_uuid).order_by(ToolCall.created_at))
    ).scalars().all()

    timeline: list[dict[str, Any]] = []
    for ev in events:
        timeline.append(
            {
                "ts": ev.created_at.isoformat() if ev.created_at else "",
                "kind": "event",
                "title": ev.event_type,
                "actor": ev.actor,
                "status": "warn" if ev.event_type in ("circuit_broken", "run_paused_need_human") else "info",
                "detail": ev.payload,
            }
        )
    for tc in tool_calls:
        timeline.append(
            {
                "ts": tc.created_at.isoformat() if tc.created_at else "",
                "kind": "tool_call",
                "title": tc.tool_name,
                "actor": tc.role,
                "status": tc.status,
                "error_code": tc.error_code,
                "duration_ms": tc.duration_ms,
                "detail": tc.summary or {},
            }
        )
    timeline.sort(key=lambda x: x["ts"], reverse=True)

    return {
        "ok": True,
        "data": {
            "story_key": story.story_key,
            "story_title": story.title,
            "track_id": str(track.id),
            "track_key": track.track_key,
            "current_stage": track.current_stage,
            "status": track.status,
            "rework_count": track.rework_count,
            "consecutive_fail_count": track.consecutive_fail_count,
            "created_at": track.created_at.isoformat() if track.created_at else None,
            "completed_at": track.completed_at.isoformat() if track.completed_at else None,
            "runs": [
                {
                    "run_id": str(r.id),
                    "result": stage_result(r.role, r.output_json),
                    "role": r.role,
                    "execution_id": r.execution_id,
                    "engine": r.engine,
                    "engine_session_id": r.engine_session_id,
                    "spec_acknowledged": r.spec_ack_at is not None,
                    "model_name": r.model_name or "unknown",
                    "status": r.status,
                    "input_tokens": r.input_tokens,
                    "output_tokens": r.output_tokens,
                    "cached_tokens": r.cached_tokens,
                    "total_tokens": r.total_tokens,
                    "usage_source": r.usage_source,
                    "duration_ms": r.duration_ms,
                    "started_at": r.started_at.isoformat() if r.started_at else None,
                    "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                }
                for r in runs
            ],
            "gates": [
                {
                    "gate_id": str(g.id),
                    "gate_type": g.gate_type,
                    "status": g.status,
                    "decision": g.decision,
                    "channel": g.channel,
                    "comment": g.comment,
                    "scope_notes": ((g.payload or {}).get("confirmed_options") or {}).get("scope_notes")
                        if g.gate_type == "confirm_design_scope" and g.decision == "approve" else None,
                    "summary": g.summary,
                    "wait_ms": (
                        int((g.decided_at - g.created_at).total_seconds() * 1000)
                        if g.decided_at and g.created_at
                        else None
                    ),
                    "created_at": g.created_at.isoformat() if g.created_at else None,
                    "decided_at": g.decided_at.isoformat() if g.decided_at else None,
                }
                for g in gates
            ],
            "findings": [
                {
                    "rule_code": f.rule_code,
                    "severity": f.severity,
                    "status": f.status,
                    "file_path": f.file_path,
                    "line_no": f.line_no,
                    "message": f.message,
                    "exemption_reason": f.exemption_reason,
                }
                for f in findings
            ],
            "timeline": timeline[:150],
        },
    }


@router.get("/metrics/overview")
async def metrics_overview(
    since_hours: int | None = Query(default=None, ge=1, le=720),
    exclude_cancelled: bool = Query(default=False),
    org_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cutoff = (utcnow() - timedelta(hours=since_hours)) if since_hours else None

    all_orgs = list((await db.execute(select(Organization).order_by(Organization.sort_order, Organization.created_at))).scalars().all())
    org_paths = build_org_path_map(all_orgs)
    all_users_map = {u.id: u for u in (await db.execute(select(User))).scalars().all()}
    visible_orgs = await _resolve_visible_org_ids(db, user)
    filter_org_set = compute_org_descendants(all_orgs, _uuid(org_id, "org_id")) if org_id else None

    all_stories = (await db.execute(select(Story))).scalars().all()
    cancelled_story_ids = {s.id for s in all_stories if s.status == "cancelled"}
    all_tracks = (await db.execute(select(Track))).scalars().all()
    if exclude_cancelled:
        all_tracks = [t for t in all_tracks if t.status != "cancelled" and t.story_id not in cancelled_story_ids]

    def _eff_org_id(t: Track) -> uuid.UUID | None:
        if t.org_id:
            return t.org_id
        if t.owner_id and t.owner_id in all_users_map:
            return all_users_map[t.owner_id].org_id
        return None

    # Scope tracks by user data_scope & requested org_id
    all_tracks = [t for t in all_tracks if _track_visible_to_user(t, user, visible_orgs)]
    if filter_org_set is not None:
        all_tracks = [t for t in all_tracks if _eff_org_id(t) in filter_org_set]
    valid_track_ids = {t.id for t in all_tracks}

    restrict_tracks = exclude_cancelled or visible_orgs is not None or filter_org_set is not None

    def scoped(query, entity, timestamp=None):
        if restrict_tracks:
            query = query.where(entity.track_id.in_(valid_track_ids))
        if timestamp is not None and cutoff is not None:
            query = query.where(timestamp >= cutoff)
        return query

    # Avoid loading handoffs, case ledgers and result bodies on every metrics refresh.
    runs = select(
        Run.track_id, Run.role, Run.status, Run.started_at, Run.duration_ms, Run.model_name,
        Run.input_tokens, Run.output_tokens, Run.cached_tokens, Run.total_tokens,
    )
    gates = select(Gate.track_id, Gate.gate_type, Gate.status, Gate.decision, Gate.created_at, Gate.decided_at)
    findings = select(SpecFinding.rule_code, SpecFinding.status)
    pauses = select(Event.actor).where(Event.event_type == "run_paused_need_human")
    all_runs = (await db.execute(scoped(runs, Run, Run.started_at))).all()
    all_gates = (await db.execute(scoped(gates, Gate, Gate.created_at))).all()
    all_findings = (await db.execute(scoped(findings, SpecFinding, SpecFinding.created_at))).all()
    need_human_events = (await db.execute(scoped(pauses, Event, Event.created_at))).all()

    # Live alerts are scoped by visibility, independent of the reporting window.
    live = select(Run.track_id, Run.execution_id, Run.role, Run.started_at).where(Run.status == "in_flight")
    live_runs = (await db.execute(scoped(live, Run))).all()
    blocked_now = [t for t in all_tracks if t.status == "blocked"]

    calls = select(ToolCall)
    if visible_orgs is not None or filter_org_set is not None:
        calls = calls.where(ToolCall.track_id.in_(valid_track_ids))
    elif exclude_cancelled:
        calls = calls.where(or_(ToolCall.track_id.is_(None), ToolCall.track_id.in_(valid_track_ids)))
    if cutoff is not None:
        calls = calls.where(ToolCall.created_at >= cutoff)
    call_rows = (await db.scalars(calls.order_by(ToolCall.created_at.desc(), ToolCall.id.desc()).limit(5001))).all()
    all_calls = call_rows[:5000]
    if restrict_tracks:
        valid_story_ids = {t.story_id for t in all_tracks}
        all_stories = [s for s in all_stories if (not exclude_cancelled or s.status != "cancelled") and (s.id in valid_story_ids if (visible_orgs is not None or filter_org_set is not None) else True)]

    if cutoff is not None:
        active_in_window_tids = {r.track_id for r in all_runs} | {g.track_id for g in all_gates}
        all_tracks = [
            t
            for t in all_tracks
            if t.id in active_in_window_tids
            or (t.created_at and t.created_at >= cutoff)
            or (t.completed_at and t.completed_at >= cutoff)
        ]
        window_story_ids = {t.story_id for t in all_tracks}
        all_stories = [s for s in all_stories if s.id in window_story_ids]

    all_stories_cnt = len(all_stories)

    # 1. Track & Story summary
    total_tracks = len(all_tracks)
    completed_tracks = sum(1 for t in all_tracks if t.status == "completed")
    active_tracks = sum(1 for t in all_tracks if t.status == "active")
    blocked_tracks = sum(1 for t in all_tracks if t.status == "blocked")
    first_pass_tracks = sum(1 for t in all_tracks if t.status == "completed" and t.rework_count == 0)

    # 2. Model breakdown (exclude orchestrator session-span durations from per-run averages!)
    by_model: dict[str, dict[str, Any]] = {}
    for r in all_runs:
        m = r.model_name or "unknown"
        st = by_model.setdefault(
            m,
            {
                "model_name": m,
                "runs": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cached_tokens": 0,
                "total_tokens": 0,
                "ai_duration_ms": 0,
                "duration_samples": 0,
            },
        )
        st["runs"] += 1
        st["input_tokens"] += int(r.input_tokens or 0)
        st["output_tokens"] += int(r.output_tokens or 0)
        st["cached_tokens"] += int(r.cached_tokens or 0)
        st["total_tokens"] += int(r.total_tokens or 0)
        if r.role != "orchestrator" and r.duration_ms is not None:
            st["ai_duration_ms"] += int(r.duration_ms)
            st["duration_samples"] += 1

    models_list = []
    for st in sorted(by_model.values(), key=lambda x: x["total_tokens"], reverse=True):
        denom = st["input_tokens"] + st["cached_tokens"]
        st["cache_hit_rate"] = round(st["cached_tokens"] / denom, 4) if denom > 0 else 0.0
        st["avg_duration_ms"] = int(st["ai_duration_ms"] / st["duration_samples"]) if st["duration_samples"] else 0
        models_list.append(st)

    # 3. Role / stage breakdown (orchestrator keeps token totals, never session-span avg_duration_ms)
    need_human_by_role: dict[str, int] = {}
    for ev in need_human_events:
        need_human_by_role[ev.actor] = need_human_by_role.get(ev.actor, 0) + 1

    by_role: dict[str, dict[str, Any]] = {}
    for r in all_runs:
        rs = by_role.setdefault(
            r.role,
            {
                "role": r.role,
                "runs": 0,
                "succeeded": 0,
                "failed": 0,
                "in_flight": 0,
                "total_tokens": 0,
                "total_duration_ms": 0,
                "duration_samples": 0,
                "need_human_count": need_human_by_role.get(r.role, 0),
            },
        )
        rs["runs"] += 1
        if r.status in ("succeeded", "failed", "in_flight"):
            rs[r.status] += 1
        rs["total_tokens"] += int(r.total_tokens or 0)
        if r.role != "orchestrator" and r.duration_ms is not None:
            rs["total_duration_ms"] += int(r.duration_ms)
            rs["duration_samples"] += 1

    roles_list = []
    for rs in by_role.values():
        roles_list.append(
            {
                "role": rs["role"],
                "runs": rs["runs"],
                "succeeded": rs["succeeded"],
                "failed": rs["failed"],
                "in_flight": rs["in_flight"],
                "total_tokens": rs["total_tokens"],
                "avg_tokens": int(rs["total_tokens"] / rs["runs"]) if rs["runs"] else 0,
                "avg_duration_ms": int(rs["total_duration_ms"] / rs["duration_samples"]) if rs["duration_samples"] else 0,
                "need_human_count": rs["need_human_count"],
            }
        )

    # 4. Tool call latency & error heatmap + error_code Top N
    by_tool: dict[str, dict[str, Any]] = {}
    by_err: dict[str, dict[str, Any]] = {}
    recent_errors: list[dict[str, Any]] = []
    tool_error_count = 0

    for tc in all_calls:
        ts = by_tool.setdefault(
            tc.tool_name,
            {"tool_name": tc.tool_name, "calls": 0, "errors": 0, "durations": []},
        )
        ts["calls"] += 1
        if tc.duration_ms is not None:
            ts["durations"].append(int(tc.duration_ms))
        if tc.status != "ok":
            ts["errors"] += 1
            tool_error_count += 1
            code = tc.error_code or "UNKNOWN"
            es = by_err.setdefault(
                code,
                {"error_code": code, "count": 0, "tools": set(), "roles": set(), "last_message": "", "last_at": ""},
            )
            es["count"] += 1
            es["tools"].add(tc.tool_name)
            es["roles"].add(tc.role)
            msg = (tc.summary or {}).get("message") or (tc.summary or {}).get("exception") or ""
            if not es["last_at"]:
                es["last_message"] = str(msg)[:160]
                es["last_at"] = tc.created_at.isoformat() if tc.created_at else ""
            if len(recent_errors) < 20:
                recent_errors.append(
                    {
                        "created_at": tc.created_at.isoformat() if tc.created_at else "",
                        "track_id": str(tc.track_id) if tc.track_id else None,
                        "role": tc.role,
                        "tool_name": tc.tool_name,
                        "status": tc.status,
                        "error_code": code,
                        "duration_ms": tc.duration_ms,
                        "message": str(msg)[:180],
                    }
                )

    tools_list = []
    for ts in sorted(by_tool.values(), key=lambda x: (x["errors"], x["calls"]), reverse=True):
        durs = ts["durations"]
        tools_list.append(
            {
                "tool_name": ts["tool_name"],
                "calls": ts["calls"],
                "errors": ts["errors"],
                "error_rate": round(ts["errors"] / ts["calls"], 4) if ts["calls"] else 0.0,
                "avg_ms": int(sum(durs) / len(durs)) if durs else 0,
                "p95_ms": _percentile_int(durs, 0.95),
            }
        )

    error_codes_list = [
        {
            "error_code": es["error_code"],
            "count": es["count"],
            "tools": sorted(es["tools"]),
            "roles": sorted(es["roles"]),
            "last_message": es["last_message"],
            "last_at": es["last_at"],
        }
        for es in sorted(by_err.values(), key=lambda x: x["count"], reverse=True)
    ]

    # 5. Gate decision stats
    by_gate: dict[str, dict[str, Any]] = {}
    for g in all_gates:
        gs = by_gate.setdefault(
            g.gate_type,
            {"gate_type": g.gate_type, "total": 0, "approve": 0, "reject": 0, "tweak": 0, "pending": 0, "wait_ms_list": []},
        )
        gs["total"] += 1
        if g.status == "pending":
            gs["pending"] += 1
        elif g.decision in ("approve", "reject", "tweak"):
            gs[g.decision] += 1
        if g.decided_at and g.created_at:
            gs["wait_ms_list"].append(int((g.decided_at - g.created_at).total_seconds() * 1000))

    gates_list = [
        {
            "gate_type": gs["gate_type"],
            "total": gs["total"],
            "approve": gs["approve"],
            "reject": gs["reject"],
            "tweak": gs["tweak"],
            "pending": gs["pending"],
            "avg_wait_s": round(sum(gs["wait_ms_list"]) / len(gs["wait_ms_list"]) / 1000.0, 1) if gs["wait_ms_list"] else 0.0,
        }
        for gs in by_gate.values()
    ]

    # 6. Spec findings & exemption rate by rule
    by_rule: dict[str, dict[str, Any]] = {}
    rule_status_flat: dict[tuple[str, str], int] = {}
    for f in all_findings:
        rule_status_flat[(f.rule_code, f.status)] = rule_status_flat.get((f.rule_code, f.status), 0) + 1
        rs = by_rule.setdefault(f.rule_code, {"rule_code": f.rule_code, "total": 0, "open": 0, "fixed": 0, "exempted": 0})
        rs["total"] += 1
        if f.status in ("open", "fixed", "exempted"):
            rs[f.status] += 1

    rules_summary = [
        {**rs, "exemption_rate": round(rs["exempted"] / rs["total"], 4) if rs["total"] else 0.0}
        for rs in sorted(by_rule.values(), key=lambda x: x["total"], reverse=True)
    ]

    total_inp = sum(int(r.input_tokens or 0) for r in all_runs)
    total_cached = sum(int(r.cached_tokens or 0) for r in all_runs)
    total_tokens = sum(int(r.total_tokens or 0) for r in all_runs)
    total_calls_cnt = len(all_calls)
    now_ref = utcnow()
    receipt_by_track = await receipt_states(db, [r.track_id for r in live_runs])
    receipt_alerts = [
        {"track_id": str(r.track_id), "execution_id": r.execution_id, "role": r.role,
         "receipt_status": receipt_by_track[r.track_id]}
        for r in live_runs if r.track_id in receipt_by_track
    ]
    stuck_runs = [
        {
            "execution_id": r.execution_id,
            "role": r.role,
            "track_id": str(r.track_id),
            "elapsed_s": int((now_ref - r.started_at).total_seconds()) if r.started_at else 0,
            "started_at": r.started_at.isoformat() if r.started_at else None,
        }
        for r in live_runs
        if r.started_at and (now_ref - r.started_at).total_seconds() >= 600
    ]
    blocked_items = [
        {
            "track_id": str(t.id),
            "track_key": t.track_key,
            "current_stage": t.current_stage,
            "blocked_reason": t.blocked_reason or "",
            "consecutive_fail_count": t.consecutive_fail_count,
        }
        for t in blocked_now
    ]

    # 7. Per-organization rollup summary (includes descendants for parent orgs)
    runs_by_track: dict[uuid.UUID, list[Row[Any]]] = {}
    for r in all_runs:
        runs_by_track.setdefault(r.track_id, []).append(r)

    orgs_summary: list[dict[str, Any]] = []
    for o in all_orgs:
        if visible_orgs is not None and o.id not in visible_orgs:
            continue
        if filter_org_set is not None and o.id not in filter_org_set:
            continue
        sub_ids = compute_org_descendants(all_orgs, o.id)
        o_tracks = [t for t in all_tracks if _eff_org_id(t) in sub_ids]
        o_done = [t for t in o_tracks if t.status == "completed"]
        o_fp = sum(1 for t in o_done if t.rework_count == 0)
        o_runs = [r for t in o_tracks for r in runs_by_track.get(t.id, [])]
        o_tok = sum(int(r.total_tokens or 0) for r in o_runs)
        o_inp = sum(int(r.input_tokens or 0) for r in o_runs)
        o_cache = sum(int(r.cached_tokens or 0) for r in o_runs)
        o_dur_list = [
            sum(int(r.duration_ms or 0) for r in runs_by_track.get(t.id, []) if r.role != "orchestrator" and r.duration_ms is not None)
            for t in o_tracks
        ]
        o_dur_nonzero = [d for d in o_dur_list if d > 0]
        orgs_summary.append(
            {
                "org_id": str(o.id),
                "org_code": o.org_code,
                "org_name": o.name,
                "org_path": org_paths.get(o.id, o.name),
                "parent_id": str(o.parent_id) if o.parent_id else None,
                "active_members": sum(1 for u in all_users_map.values() if u.status == "active" and u.org_id in sub_ids),
                "total_tracks": len(o_tracks),
                "active_tracks": sum(1 for t in o_tracks if t.status == "active"),
                "completed_tracks": len(o_done),
                "first_pass_rate": round(o_fp / len(o_done), 4) if o_done else None,
                "total_tokens": o_tok,
                "cache_hit_rate": round(o_cache / (o_inp + o_cache), 4) if (o_inp + o_cache) > 0 else 0.0,
                "avg_ai_duration_ms": int(sum(o_dur_nonzero) / len(o_dur_nonzero)) if o_dur_nonzero else 0,
            }
        )

    # 8. Daily trend buckets (7 days default, 14 days for 30d window)
    trend_days = 14 if (since_hours is not None and since_hours > 168) else 7
    local_now = now_ref.astimezone()
    if cutoff is not None:
        trend_days = min(trend_days, 1 + (local_now.date() - cutoff.astimezone().date()).days)
    day_keys: list[tuple[str, str]] = []
    trend_map: dict[str, dict[str, Any]] = {}
    for offset in range(trend_days - 1, -1, -1):
        d = (local_now - timedelta(days=offset)).date()
        iso_k = d.isoformat()
        lbl = d.strftime("%m-%d")
        day_keys.append((iso_k, lbl))
        trend_map[iso_k] = {"iso_date": iso_k, "date": lbl, "tracks": 0, "completed": 0, "tokens": 0}
    for t in all_tracks:
        if t.created_at and (cutoff is None or t.created_at >= cutoff):
            k = t.created_at.astimezone().date().isoformat()
            if k in trend_map:
                trend_map[k]["tracks"] += 1
        if t.completed_at and t.status == "completed" and (cutoff is None or t.completed_at >= cutoff):
            k = t.completed_at.astimezone().date().isoformat()
            if k in trend_map:
                trend_map[k]["completed"] += 1
    for r in all_runs:
        if r.started_at:
            k = r.started_at.astimezone().date().isoformat()
            if k in trend_map:
                trend_map[k]["tokens"] += int(r.total_tokens or 0)
    daily_trend = [trend_map[iso_k] for iso_k, _ in day_keys]

    return {
        "ok": True,
        "data": {
            "total_stories": all_stories_cnt,
            "total_tracks": total_tracks,
            "active_tracks": active_tracks,
            "blocked_tracks": blocked_tracks,
            "completed_tracks": completed_tracks,
            "first_pass_rate": round(first_pass_tracks / completed_tracks, 4) if completed_tracks else None,
            "total_tokens": total_tokens,
            "cache_hit_rate": round(total_cached / (total_inp + total_cached), 4) if (total_inp + total_cached) > 0 else 0.0,
            "total_tool_calls": total_calls_cnt,
            "tool_error_count": tool_error_count,
            "tool_error_rate": round(tool_error_count / total_calls_cnt, 4) if total_calls_cnt else 0.0,
            "exempted_findings": sum(1 for f in all_findings if f.status == "exempted"),
            "stuck_runs": stuck_runs,
            "receipt_alerts": receipt_alerts,
            "blocked_items": blocked_items,
            "orgs_summary": orgs_summary,
            "daily_trend": daily_trend,
            "models": models_list,
            "roles": roles_list,
            "tools": tools_list,
            "error_codes": error_codes_list,
            "gates": gates_list,
            "rules_summary": rules_summary,
            "tool_calls_limited": len(call_rows) > 5000,
            "recent_errors": recent_errors,
            "findings_by_rule": [
                {"rule_code": rc, "status": st, "count": cnt} for (rc, st), cnt in rule_status_flat.items()
            ],
        },
    }


@router.get("/tracks/{track_id}/quality/{gate_id}")
async def quality_detail(track_id: str, gate_id: str, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    track = await db.get(Track, _uuid(track_id, "track_id"))
    if not track or not _track_visible_to_user(track, user, await _resolve_visible_org_ids(db, user)):
        raise DomainError("NOT_FOUND", "未找到可查看的任务", status_code=404)
    report = await db.get(QualityReport, _uuid(gate_id, "gate_id"))
    if not report or report.track_id != track.id:
        raise DomainError("NOT_FOUND", "未找到对应质量报告", status_code=404)
    history = await db.execute(select(QualityReport.gate_id, Gate.status, Gate.decided_at)
        .join(Gate).where(QualityReport.track_id == track.id, Gate.status != "expired")
        .order_by(QualityReport.created_at.desc()))
    story = await db.get(Story, track.story_id)
    return {"ok": True, "data": dict(snapshot=report.snapshot, decisions=report.decisions,
            scopes=project_capabilities.allowed_scopes(user, story),
            capabilities=await project_capabilities.applicable(db, story, track),
            summary=report.summary, history=[dict(gate_id=str(gid), status=status, at=at)
                                             for gid, status, at in history])}


def _require_knowledge_web(request: Request, message="共享依据仅可由网页端人工维护") -> None:
    session = request.cookies.get(SESSION_COOKIE_NAME) or request.cookies.get(LEGACY_KEY_COOKIE_NAME)
    if (request.headers.get("authorization") or request.headers.get("sec-fetch-site") != "same-origin"
            or (settings.auth_mode.lower() != "off" and not session)):
        raise DomainError("WEB_SESSION_REQUIRED", message, status_code=403)


@router.post("/quality/capabilities/{entry_id}/revoke")
async def revoke_capability(entry_id: str, request: Request, user: User = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    _require_knowledge_web(request)
    _require_perm(user, "admin:projects")
    entry = await db.get(ProjectCapability, _uuid(entry_id, "entry_id"), with_for_update=True)
    if not entry or (entry.scope == "company" and user.role_code != "admin"):
        raise DomainError("NOT_FOUND", "未找到可维护的依据", status_code=404)
    if not entry.revoked_at:
        entry.revoked_by, entry.revoked_at = user.id, utcnow()
        await db.commit()
    return {"ok": True, "data": {"revoked": True}}
