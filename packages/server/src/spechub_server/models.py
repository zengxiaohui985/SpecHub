"""Authoritative SQLAlchemy 2.0 ORM schema (Organizations, RBAC Roles, Users, Sessions + Core SDD Tables).

Security invariant: business source code and raw git diffs are NEVER stored here.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import CHAR, TypeDecorator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> uuid.UUID:
    return uuid.uuid4()


class GUID(TypeDecorator[uuid.UUID]):
    """Platform-independent UUID type (uses native UUID on PostgreSQL, CHAR(36) elsewhere)."""

    impl = CHAR(36)
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PGUUID(as_uuid=True))
        return dialect.type_descriptor(CHAR(36))

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return None
        if dialect.name == "postgresql":
            return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
        return str(value)

    def process_result_value(self, value: Any, dialect: Any) -> uuid.UUID | None:
        if value is None:
            return None
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


JSONType = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    pass


# 1. projects
class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    project_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    repos_registry: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    default_profiles: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


# 2. organizations (multi-level tree)
class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (Index("idx_orgs_parent_status", "parent_id", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    org_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("organizations.id"), nullable=True)
    leader_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("users.id", use_alter=True, name="fk_orgs_leader_user"),
        nullable=True,
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


# 3. roles (standard RBAC: user -> role -> permissions + data_scope)
class Role(Base):
    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    role_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    data_scope: Mapped[str] = mapped_column(String(24), nullable=False, default="org_and_children")
    permissions: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


# 4. users
class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("idx_users_org_status", "org_id", "status"),
        Index("idx_users_role", "role_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    key_hash: Mapped[str] = mapped_column(CHAR(64), unique=True, nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    org_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("organizations.id"), nullable=True)
    role_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("roles.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    # Runtime-attached RBAC context populated by `auth.attach_user_context`
    @property
    def role_code(self) -> str:
        role = getattr(self, "_role", None)
        return str(role.role_code) if role is not None else ""

    @property
    def role_name(self) -> str:
        role = getattr(self, "_role", None)
        return str(role.name) if role is not None else "未分配角色"

    @property
    def permissions(self) -> list[str]:
        role = getattr(self, "_role", None)
        if role is None or role.status != "active":
            return []
        return list(role.permissions or [])

    @property
    def data_scope(self) -> str:
        role = getattr(self, "_role", None)
        return str(role.data_scope) if role is not None else "self"

    @property
    def org_name(self) -> str:
        org = getattr(self, "_org", None)
        return str(org.name) if org is not None else "未分配组织"

    def has_perm(self, perm: str) -> bool:
        return perm in self.permissions

    @property
    def is_admin(self) -> bool:
        return self.role_code == "admin" or any(p.startswith("admin:") for p in self.permissions)


# 5. user_sessions (Web HttpOnly session tokens, decoupled from CLI personal keys)
class UserSession(Base):
    __tablename__ = "user_sessions"
    __table_args__ = (Index("idx_sessions_user", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False)
    token_hash: Mapped[str] = mapped_column(CHAR(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# 3. stories
class Story(Base):
    __tablename__ = "stories"
    __table_args__ = (
        Index("idx_stories_project_status", "project_id", "status"),
        Index("idx_stories_external", "external_source", "external_ref"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    story_key: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("projects.id"), nullable=True)
    external_source: Mapped[str] = mapped_column(String(32), nullable=False, default="inline")
    external_ref: Mapped[str | None] = mapped_column(String(256), nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    req_status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    req_snapshot_sha: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    figma_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    api_contract_status: Mapped[str] = mapped_column(String(24), nullable=False, default="none")
    api_target_group: Mapped[str | None] = mapped_column(String(128), nullable=True)
    api_refs: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    api_contract_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    api_contract_hash: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    api_drift_summary: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


# 4. tracks
class Track(Base):
    __tablename__ = "tracks"
    __table_args__ = (
        UniqueConstraint("story_id", "track_key", name="uq_tracks_story_key"),
        Index("idx_tracks_owner_status", "owner_id", "status"),
        Index("idx_tracks_stage", "current_stage"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    story_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("stories.id"), nullable=False)
    track_key: Mapped[str] = mapped_column(String(64), nullable=False)
    track_type: Mapped[str] = mapped_column(String(32), nullable=False)
    stack_profile: Mapped[str] = mapped_column(String(64), nullable=False, default="java-backend")
    flow_profile: Mapped[str] = mapped_column(String(32), nullable=False, default="standard")
    owner_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("users.id"), nullable=True)
    org_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("organizations.id"), nullable=True, index=True)
    current_stage: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    blocked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    change_repos: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    reference_repos: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    git_bases: Mapped[dict[str, str] | None] = mapped_column(JSONType, nullable=True)
    target_branch: Mapped[str | None] = mapped_column(String(128), nullable=True)
    design_snapshot_sha: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    code_tree_sha: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    synced_contract_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rework_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    consecutive_fail_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mr_links: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    workspace_hint: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# 5. runs
class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        Index(
            "uq_runs_track_inflight",
            "track_id",
            unique=True,
            postgresql_where=text("status = 'in_flight'"),
            sqlite_where=text("status = 'in_flight'"),
        ),
        Index("idx_runs_session_lookup", "track_id", "role", "engine", "started_at"),
        Index("idx_runs_metrics_model", "model_name", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    story_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("stories.id"), nullable=False)
    track_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("tracks.id"), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    engine: Mapped[str] = mapped_column(String(32), nullable=False)
    engine_session_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    execution_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    run_token_hash: Mapped[str] = mapped_column(CHAR(64), unique=True, nullable=False)
    spec_bundle_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    spec_ack_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    loaded_rule_codes: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="in_flight")
    inherited_from: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("runs.id"), nullable=True)
    input_scope: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    output_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cached_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    usage_source: Mapped[str] = mapped_column(String(32), nullable=False, default="unavailable")
    usage_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# 6. gates
class Gate(Base):
    __tablename__ = "gates"
    __table_args__ = (
        Index(
            "uq_gates_track_pending",
            "track_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    story_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("stories.id"), nullable=False)
    track_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("tracks.id"), nullable=False)
    gate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    payload_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("users.id"), nullable=True)
    channel: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# 7. events
class Event(Base):
    __tablename__ = "events"
    __table_args__ = (UniqueConstraint("story_id", "seq", name="uq_events_story_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("stories.id"), nullable=False)
    track_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("tracks.id"), nullable=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# 8. artifacts
class Artifact(Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        Index("idx_artifacts_story_track_path", "story_id", "track_id", "rel_path", "version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    story_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("stories.id"), nullable=False)
    track_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("tracks.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    rel_path: Mapped[str] = mapped_column(String(256), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# 9. spec_rules
class SpecRule(Base):
    __tablename__ = "spec_rules"

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    pack_name: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    stack_type: Mapped[str] = mapped_column(String(32), nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    content_md: Mapped[str] = mapped_column(Text, nullable=False)
    good_example: Mapped[str | None] = mapped_column(Text, nullable=True)
    bad_example: Mapped[str | None] = mapped_column(Text, nullable=True)
    machine_lint: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rule_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


# 10. spec_findings (NO hard FK to spec_rules so Plan A local packs work seamlessly)
class SpecFinding(Base):
    __tablename__ = "spec_findings"
    __table_args__ = (
        UniqueConstraint("track_id", "finding_fingerprint", name="uq_findings_track_fp"),
        Index("idx_findings_rule_status", "rule_code", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    story_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("stories.id"), nullable=False)
    track_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("tracks.id"), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("runs.id"), nullable=False)
    resolved_in_run_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("runs.id"), nullable=True)
    finding_fingerprint: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    pack_name: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_title: Mapped[str] = mapped_column(String(256), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    line_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    exemption_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# 11. tool_calls
class ToolCall(Base):
    __tablename__ = "tool_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    track_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("tracks.id"), nullable=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("runs.id"), nullable=True)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# 12. test_analysis_policies (Project-level & Track-level overrides for Test Analysis Agent)
class TestAnalysisPolicy(Base):
    __tablename__ = "test_analysis_policies"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_id", "track_type", name="uq_test_policy_scope_type"),
        Index("idx_test_policy_scope", "scope_type", "scope_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)  # "project" | "track"
    scope_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    track_type: Mapped[str] = mapped_column(String(32), nullable=False)  # "backend" | "frontend" | "all"
    policy: Mapped[str] = mapped_column(String(16), nullable=False)  # always|auto|manual|off|full|light|skip
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class QualityReport(Base):
    """One immutable evidence snapshot per code gate. Decisions are written only in gate transaction."""
    __tablename__ = "quality_reports"
    __table_args__ = (Index("idx_quality_track_created", "track_id", "created_at"),)
    gate_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("gates.id"), primary_key=True)
    track_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("tracks.id"), nullable=False)
    baseline: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    decisions: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ProjectCapability(Base):
    """Human-confirmed context, never a lint exemption."""
    __tablename__ = "project_capabilities"
    __table_args__ = (Index("idx_capability_project_scope", "project_id", "scope"),)
    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("projects.id"))
    scope: Mapped[str] = mapped_column(String(20), nullable=False)
    repo: Mapped[str] = mapped_column(String(256), nullable=False)
    gate_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("gates.id"), nullable=False)
    issue_id: Mapped[str] = mapped_column(String(24), nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    approved_by: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("users.id"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
