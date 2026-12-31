"""Pydantic v2 request schemas for SpecHub Server `/api/v1`."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateOrgReq(StrictModel):
    org_code: str
    name: str
    parent_id: str | None = None
    leader_user_id: str | None = None
    sort_order: int = 0


class UpdateOrgReq(StrictModel):
    name: str | None = None
    parent_id: str | None = None
    clear_parent: bool = False
    leader_user_id: str | None = None
    clear_leader: bool = False
    sort_order: int | None = None
    status: Literal["active", "disabled"] | None = None


class CreateRoleReq(StrictModel):
    role_code: str
    name: str
    description: str = ""
    data_scope: Literal["all", "org_and_children", "self"] = "org_and_children"
    permissions: list[str] = Field(default_factory=list)


class UpdateRoleReq(StrictModel):
    name: str | None = None
    description: str | None = None
    data_scope: Literal["all", "org_and_children", "self"] | None = None
    permissions: list[str] | None = None
    status: Literal["active", "disabled"] | None = None


class CreateUserReq(StrictModel):
    username: str
    display_name: str
    org_id: str | None = None
    role_id: str | None = None
    role_code: str | None = None
    password: str | None = None
    must_change_password: bool = True


class UpdateUserReq(StrictModel):
    display_name: str | None = None
    org_id: str | None = None
    role_id: str | None = None
    role_code: str | None = None
    status: Literal["active", "disabled"] | None = None
    reset_password: bool = False
    new_password: str | None = None
    must_change_password: bool | None = None
    reset_key: bool = False


class LoginReq(StrictModel):
    username: str | None = None
    password: str | None = None
    personal_key: str | None = None


class ChangePasswordReq(StrictModel):
    old_password: str
    new_password: str


class CreateProjectReq(StrictModel):
    project_key: str
    name: str
    repos_registry: list[dict[str, Any]] = Field(default_factory=list)
    default_profiles: dict[str, Any] = Field(default_factory=dict)


class TaskInitReq(StrictModel):
    story_key: str | None = None
    project_key: str | None = None
    external_source: str = "inline"
    external_ref: str | None = None
    title: str | None = None
    figma_url: str | None = None
    track_type: str
    track_key: str | None = None
    stack_profile: str | None = None
    flow_profile: str = "standard"
    workspace_hint: str | None = None
    test_analysis_policy: Literal["inherit", "full", "light", "skip"] | None = None
    test_analysis_reason: str | None = None


class ProjectTestPolicyReq(StrictModel):
    track_type: str  # "backend" | "frontend" | "all"
    policy: Literal["always", "auto", "manual", "off"]
    reason: str | None = None


class TrackTestActionReq(StrictModel):
    action: Literal["set_override", "rerun", "skip"]
    expected_version: int
    policy: Literal["inherit", "full", "light", "skip"] | None = None
    reason: str | None = None
    request_id: str | None = None


class SkillReference(StrictModel):
    native: str = Field(min_length=1, max_length=160)
    indexed: bool
    required: bool


class RuleManifest(StrictModel):
    content_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    profiles: dict[str, str]
    skills: dict[str, SkillReference]


class RuleSelection(StrictModel):
    content_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    rules_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    rule_codes: list[str]
    code_tree_sha: dict[str, dict[str, str]]


class SpecialistContract(StrictModel):
    delivery_template: Literal[2] | None = None
    review_template: Literal[2] | None = None
    development_template: Literal[2] | None = None
    design_template: Literal[2] | None = None
    requirement_template: Literal[2] | None = None
    case_template: Literal[2, 3] | None = None
    version: Literal[1]
    methods: Literal[True] = True
    rules: bool
    preflight: Literal[True] = True
    knowledge: Literal[True] = True
    environment: str = Field(default="", max_length=64, pattern=r"^[a-zA-Z0-9_.-]*$")
    manifest: RuleManifest | None = None


class DispatchReq(StrictModel):
    specialist: SpecialistContract | None = None
    role: str
    expected_version: int
    engine: str
    engine_session_id: str | None = None
    spec_bundle_id: str | None = None
    scope: dict[str, Any] = Field(default_factory=dict)


class VerifyTokenReq(StrictModel):
    run_token: str


class SpecAckReq(StrictModel):
    selection: RuleSelection | None = None
    spec_bundle_id: str | None = None
    rule_codes: list[str] = Field(default_factory=list)
    test_evidence: dict[str, Any] | None = None


class RecordRunReq(StrictModel):
    repo_branches: dict[str, str] = Field(default_factory=dict)
    run_id: str
    execution_id: str
    expected_version: int
    outcome: Literal["succeeded", "failed", "need_human"]
    engine_session_id: str | None = None
    result_json: dict[str, Any] = Field(default_factory=dict)
    changed_files: list[str] | None = None
    file_index: dict[str, str | None] = Field(default_factory=dict)
    layout_index: dict[str, str] = Field(default_factory=dict)
    evidence_probes: dict[str, dict[str, Any]] = Field(default_factory=dict)
    test_analysis_signals: dict[str, Any] | None = None
    stack_default_policy: str | None = None
    current_rules_sha256: str | None = None
    rules_check_status: str | None = None
    model_name: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    usage_source: str = "unavailable"
    usage_detail: dict[str, Any] | None = None
    duration_ms: int | None = None


class UserEventReq(StrictModel):
    expected_version: int
    action: str
    payload: dict[str, Any] = Field(default_factory=dict)


class GitMetaPatchReq(StrictModel):
    git_bases: dict[str, str] | None = None
    previous_branch: str | None = None
    run_id: str | None = None
    target_branch: str | None = None
    code_tree_sha: dict[str, Any] | None = None
    mr_links: list[dict[str, Any]] | None = None
    expected_version: int | None = None


class GateRequestReq(StrictModel):
    track_id: str
    gate_type: str
    expected_version: int
    summary: str
    payload: dict[str, Any] = Field(default_factory=dict)
    payload_sha256: str
    current_rules_sha256: str | None = None
    rules_check_status: str | None = None


class GateConfirmReq(StrictModel):
    decision: str  # "approve" | "reject" | "tweak" | "defer"
    payload_sha256: str
    comment: str | None = None
    channel: str = "terminal"
    options: dict[str, Any] = Field(default_factory=dict)


class GateScopeUpdateReq(StrictModel):
    change_repos: list[str]
    reference_repos: list[str] | None = None


class LintFindingItem(StrictModel):
    finding_fingerprint: str
    pack_name: str
    rule_code: str
    rule_title: str
    severity: str
    file_path: str
    line_no: int | None = None
    message: str


class LintSyncReq(StrictModel):
    run_id: str
    findings: list[LintFindingItem]
    triggered_rule_codes: list[str] = Field(default_factory=list)
    scanned_repos: list[str] | None = None
    scan_status: Literal["ok", "unconfigured", "plugin_missing", "failed"] = "ok"
    is_full_scan: bool | None = None
    code_tree_sha: dict[str, Any] | None = None
    linter_adapter: str | None = None
    scanned_design_sql: bool = False


class DeliveryReceiptReq(StrictModel):
    binding: dict[str, Any] | None = None
    source: Literal["bridge", "manual"] = "bridge"
    repos: list[dict[str, Any]] = Field(default_factory=list)
    commit_only: bool = False
    mr_links: list[dict[str, Any]] | None = None


class ContractPublishCallbackReq(StrictModel):
    gate_id: str
    target_group: str
    publish_mode: str  # "draft_mock" | "published"
    preview_hash: str
    api_refs: list[dict[str, Any]] = Field(default_factory=list)
    drift_summary: list[dict[str, Any]] = Field(default_factory=list)


class ArtifactItemReq(StrictModel):
    rel_path: str
    kind: str
    sha256: str
    content_text: str


class ArtifactUploadReq(StrictModel):
    track_id: str | None = None
    story_title: str | None = None
    files: list[ArtifactItemReq]


class ToolCallAuditItem(StrictModel):
    track_id: str | None = None
    run_id: str | None = None
    tool_name: str
    role: str
    status: str
    error_code: str | None = None
    duration_ms: int
    summary: dict[str, Any] = Field(default_factory=dict)


class ToolCallBatchReq(StrictModel):
    items: list[ToolCallAuditItem]


class OrchestratorUsageReq(StrictModel):
    engine: str = "opencode2"
    engine_session_id: str
    model_name: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    usage_source: str = "oc2_session_v2"
    usage_detail: dict[str, Any] | None = None
    duration_ms: int | None = None
