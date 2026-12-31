"""Pure, deterministic 11-stage state machine for Story + Track orchestration.

Stages (mapped to 5 board phases):
1. Requirement & Scope: REQUIREMENT_RUNNING -> SCOPE_CONFIRMING
2. Design:              DESIGN_RUNNING <-> DESIGN_CONFIRMING
3. Development:         DEVELOPMENT_RUNNING
4. Review & Tweak:      REVIEW_RUNNING -> remediation, premise check, test or CODE_CONFIRMING <-> TWEAK_RUNNING
5. Delivery & Commit:   DELIVERY_RUNNING -> COMMIT_CONFIRMING -> COMPLETED
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

ALL_STAGES: Final[tuple[str, ...]] = (
    "REQUIREMENT_RUNNING",
    "SCOPE_CONFIRMING",
    "DESIGN_RUNNING",
    "DESIGN_CONFIRMING",
    "DEVELOPMENT_RUNNING",
    "REVIEW_RUNNING",
    "TEST_ANALYSIS_RUNNING",
    "CODE_CONFIRMING",
    "TWEAK_RUNNING",
    "DELIVERY_RUNNING",
    "COMMIT_CONFIRMING",
    "COMPLETED",
)

STAGE_TO_PHASE: Final[dict[str, str]] = {
    "REQUIREMENT_RUNNING": "requirement",
    "SCOPE_CONFIRMING": "requirement",
    "DESIGN_RUNNING": "design",
    "DESIGN_CONFIRMING": "design",
    "DEVELOPMENT_RUNNING": "development",
    "REVIEW_RUNNING": "review",
    "TEST_ANALYSIS_RUNNING": "review",
    "CODE_CONFIRMING": "review",
    "TWEAK_RUNNING": "review",
    "DELIVERY_RUNNING": "delivery",
    "COMMIT_CONFIRMING": "delivery",
    "COMPLETED": "completed",
}

# Which sub-agent role is allowed to be dispatched in each stage
STAGE_ALLOWED_DISPATCH_ROLES: Final[dict[str, tuple[str, ...]]] = {
    "REQUIREMENT_RUNNING": ("requirement",),
    "DESIGN_RUNNING": ("design",),
    "DEVELOPMENT_RUNNING": ("development",),
    "REVIEW_RUNNING": ("code-review",),
    "TEST_ANALYSIS_RUNNING": ("test-analysis",),
    "TWEAK_RUNNING": ("development",),
    "DELIVERY_RUNNING": ("delivery",),
    # COMMIT_CONFIRMING is strictly reserved for Gate #4 (`git_authorize`) & deterministic `complete_delivery`
}

# Stage transitions upon a successful sub-agent run (`task_record` with outcome == "succeeded")
RECORD_SUCCESS_NEXT_STAGE: Final[dict[tuple[str, str], str]] = {
    ("REQUIREMENT_RUNNING", "requirement"): "SCOPE_CONFIRMING",
    ("DESIGN_RUNNING", "design"): "DESIGN_CONFIRMING",
    ("DEVELOPMENT_RUNNING", "development"): "REVIEW_RUNNING",
    ("REVIEW_RUNNING", "code-review"): "CODE_CONFIRMING",
    ("TEST_ANALYSIS_RUNNING", "test-analysis"): "CODE_CONFIRMING",
    # Key rule: tweak skips re-running full code-review and returns straight to CODE_CONFIRMING
    ("TWEAK_RUNNING", "development"): "CODE_CONFIRMING",
    ("DELIVERY_RUNNING", "delivery"): "COMMIT_CONFIRMING",
}

# Expected stage for each gate_type
GATE_REQUIRED_STAGE: Final[dict[str, str]] = {
    "confirm_design_scope": "SCOPE_CONFIRMING",
    "confirm_design": "DESIGN_CONFIRMING",
    "confirm_code": "CODE_CONFIRMING",
    "git_authorize": "COMMIT_CONFIRMING",
}


class DomainError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.status_code = status_code


@dataclass(frozen=True)
class GateTransitionResult:
    next_stage: str
    increment_rework: bool = False
    lock_story_req: bool = False
    lock_design_sha: bool = False
    lock_code_sha: bool = False


def check_can_dispatch(current_stage: str, track_status: str, role: str) -> None:
    if track_status == "blocked":
        raise DomainError(
            "CIRCUIT_BREAKER_TRIPPED",
            "当前 Track 已触发熔断或被阻塞，请先人工排查后通过 task_user_event(reset_circuit_breaker) 解除。",
        )
    if track_status != "active":
        raise DomainError(
            "INVALID_STAGE_TRANSITION",
            f"当前 Track 状态为 {track_status}，不可派发子角色。",
        )
    allowed = STAGE_ALLOWED_DISPATCH_ROLES.get(current_stage, ())
    if role not in allowed:
        raise DomainError(
            "INVALID_STAGE_TRANSITION",
            f"阶段 {current_stage} 不允许派发角色 {role}（允许角色: {list(allowed)}）。",
            {"current_stage": current_stage, "requested_role": role, "allowed_roles": list(allowed)},
        )


def resolve_record_next_stage(
    current_stage: str,
    role: str,
    outcome: str,
    *,
    test_analysis_decision: str | None = None,
    require_review: bool = False,
    review_next: str | None = None,
) -> str:
    if outcome in ("need_human", "failed"):
        # Stay in the current stage; caller handles circuit breaker count for 'failed' (NOT for 'need_human')
        return current_stage
    if outcome != "succeeded":
        raise DomainError("INVALID_OUTCOME", f"未知的 outcome: {outcome}")

    if review_next is not None:
        if (current_stage, role) != ("REVIEW_RUNNING", "code-review") or review_next not in (
                "DESIGN_RUNNING", "DEVELOPMENT_RUNNING", "REVIEW_RUNNING", "CODE_CONFIRMING"):
            raise DomainError("INVALID_STAGE_TRANSITION", "评审只能退回设计、定向整改、复核前提或进入人工确认。")
        return review_next
    if require_review and (current_stage, role) == ("TWEAK_RUNNING", "development"):
        return "REVIEW_RUNNING"
    # Conditional routing after code-review or tweak succeeds:
    # enter TEST_ANALYSIS_RUNNING only when resolved test policy selects 'full' or 'light'.
    if (current_stage, role) in (("REVIEW_RUNNING", "code-review"), ("TWEAK_RUNNING", "development")):
        if test_analysis_decision in ("full", "light"):
            return "TEST_ANALYSIS_RUNNING"
        return "CODE_CONFIRMING"

    next_stage = RECORD_SUCCESS_NEXT_STAGE.get((current_stage, role))
    if not next_stage:
        raise DomainError(
            "INVALID_STAGE_TRANSITION",
            f"阶段 {current_stage} 下角色 {role} 完成无合法跳转目标。",
        )
    return next_stage


def check_can_request_gate(current_stage: str, gate_type: str) -> None:
    expected = GATE_REQUIRED_STAGE.get(gate_type)
    if not expected:
        valid_types = ", ".join(GATE_REQUIRED_STAGE.keys())
        raise DomainError(
            "INVALID_GATE_TYPE",
            f"未知的门禁类型: {gate_type}（合法值仅限: {valid_types}）",
            {"valid_gate_types": list(GATE_REQUIRED_STAGE.keys())},
        )
    if current_stage != expected:
        raise DomainError(
            "INVALID_STAGE_TRANSITION",
            f"门禁 {gate_type} 仅允许在阶段 {expected} 发起，当前阶段为 {current_stage}。",
            {"expected_stage": expected, "current_stage": current_stage},
        )


def resolve_gate_decision(
    gate_type: str,
    current_stage: str,
    decision: str,
    *,
    story_req_already_confirmed: bool = False,
    unlock_shared_req: bool = False,
    review_passed: bool = False,
    revise_cases: bool = False,
) -> GateTransitionResult:
    check_can_request_gate(current_stage, gate_type)

    if decision not in ("approve", "reject", "tweak", "defer"):
        raise DomainError("INVALID_DECISION", f"不支持的决策值: {decision}")

    if decision == "defer" and gate_type != "git_authorize":
        raise DomainError("DEFER_NOT_ALLOWED", "defer 暂缓提交仅适用于确认点④ (git_authorize)。")

    if decision == "tweak" and gate_type != "confirm_code":
        raise DomainError("TWEAK_NOT_ALLOWED", "tweak 微调快路径仅适用于确认点③ (confirm_code)。")

    if gate_type == "confirm_design_scope":
        if decision == "approve":
            return GateTransitionResult(next_stage="DESIGN_RUNNING", lock_story_req=True)
        if story_req_already_confirmed and not unlock_shared_req:
            raise DomainError(
                "REQ_ALREADY_LOCKED",
                "共享需求原文已由其他端确认锁定，无法直接退回原地卡死。"
                "若只是本端范围裁剪，请选择 approve 并填写 scope_notes；"
                "若确认共享原文有误需重提，请显式传入 options.unlock_shared_req=true。",
                status_code=409,
            )
        return GateTransitionResult(next_stage="REQUIREMENT_RUNNING")

    if gate_type == "confirm_design":
        if decision == "approve":
            return GateTransitionResult(next_stage="DEVELOPMENT_RUNNING", lock_design_sha=True)
        return GateTransitionResult(next_stage="DESIGN_RUNNING")

    if gate_type == "confirm_code":
        if decision == "approve":
            return GateTransitionResult(next_stage="DELIVERY_RUNNING", lock_code_sha=True)
        if decision == "reject":
            if revise_cases:
                return GateTransitionResult(next_stage="TEST_ANALYSIS_RUNNING")
            return GateTransitionResult(next_stage="DEVELOPMENT_RUNNING", increment_rework=True)
        # decision == "tweak": only permitted when latest code-review passed (no unresolved Blocker/Major)
        if not review_passed:
            raise DomainError(
                "TWEAK_NOT_ALLOWED",
                "最近一轮代码评审未通过（存在 Blocker/Major 问题），不允许走 tweak 微调免重评，请选择 reject 返工并重审。",
            )
        return GateTransitionResult(next_stage="TWEAK_RUNNING")

    if gate_type == "git_authorize":
        if decision == "approve":
            # Stays in COMMIT_CONFIRMING with approved gate so deterministic push/publish/MR can execute,
            # or moves to COMPLETED once push is recorded.
            return GateTransitionResult(next_stage="COMMIT_CONFIRMING")
        if decision == "defer":
            # Hold in COMMIT_CONFIRMING without re-running delivery so user can commit later in 1 click.
            return GateTransitionResult(next_stage="COMMIT_CONFIRMING")
        return GateTransitionResult(next_stage="DELIVERY_RUNNING")

    raise DomainError("INVALID_GATE_TYPE", f"未处理的门禁类型: {gate_type}")


def next_action(stage, status, *, active=False, pending=False, gate=None, decision=None,
                outcome=None, contract_drift=False):
    """Advice only. Existing transition checks, CAS and human gates remain authoritative."""
    if status != "active":
        return {"type": "resolve_block" if status == "blocked" else "stop"}
    if pending:
        return {"type": "wait_gate"}
    if active:
        return {"type": "wait_run"}
    if outcome == "need_human":
        return {"type": "clarify"}
    if outcome == "failed":
        return {"type": "inspect_failure"}
    if stage == "COMMIT_CONFIRMING" and gate == "git_authorize":
        if decision == "defer":
            return {"type": "deferred"}
        if decision == "approve":
            return {"type": "check_delivery_receipt"}
    if contract_drift:
        return {"type": "check_contract"}
    if stage in STAGE_ALLOWED_DISPATCH_ROLES:
        return {"type": "dispatch", "role": STAGE_ALLOWED_DISPATCH_ROLES[stage][0]}
    for name, required in GATE_REQUIRED_STAGE.items():
        if stage == required:
            return {"type": "request_gate", "gate_type": name}
    return {"type": "inspect"}
