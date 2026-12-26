"""Pure deterministic policy resolver for the independent Test Analysis Agent.

Implements Section 2.1 of `docs/optimization/27-SpecHub独立测试Agent落地方案.md`:
- Precedence: Track override > Project track_type policy > Stack default > Server default (`settings.test_analysis_default_policy`)
- Risk-based auto decision (never purely by file count or line count)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

PROJECT_POLICIES: Final[tuple[str, ...]] = ("always", "auto", "manual", "off")
TRACK_OVERRIDE_POLICIES: Final[tuple[str, ...]] = ("inherit", "full", "light", "skip")

# Priority 1: High-risk signals -> always `full`
HIGH_RISK_SIGNALS: Final[frozenset[str]] = frozenset(
    {
        "new_feature",
        "new_api",
        "core_submit",
        "auth_or_perm",
        "sensitive_data",
        "file_handling",
        "third_party_call",
        "persistence_write",
        "state_transition",
        "contract_change",
    }
)

# Priority 3: Bounded local logic / UI interaction -> `light`
LIGHT_RISK_SIGNALS: Final[frozenset[str]] = frozenset(
    {
        "local_logic",
        "single_validation",
        "ui_interaction",
        "style_interactive",
    }
)

# Priority 4: Confirmed pure non-behavioral edits -> `skip`
SKIP_SAFE_SIGNALS: Final[frozenset[str]] = frozenset(
    {
        "docs_only",
        "comments_only",
        "format_only",
        "non_interactive_style",
    }
)


@dataclass(frozen=True)
class TestPolicyDecision:
    configured_policy: str
    source_scope: str  # "track" | "project" | "stack" | "server_default"
    depth: str  # "full" | "light" | "skip"
    reason: str
    triggered_signals: list[str]
    has_gap: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "configured_policy": self.configured_policy,
            "source_scope": self.source_scope,
            "depth": self.depth,
            "reason": self.reason,
            "triggered_signals": list(self.triggered_signals),
            "has_gap": self.has_gap,
        }


def resolve_test_analysis_decision(
    *,
    track_override: str | None = None,
    track_override_reason: str | None = None,
    project_policy: str | None = None,
    stack_default_policy: str | None = None,
    server_default_policy: str = "off",
    signals: dict[str, Any] | None = None,
    has_change_repos: bool = False,
) -> TestPolicyDecision:
    """Resolve final test analysis depth (`full` | `light` | `skip`) with deterministic priority."""
    # 1. Track-level explicit override always wins
    ov = (track_override or "").strip().lower()
    if ov in ("full", "light", "skip"):
        reason = (track_override_reason or "").strip() or f"本 Track 显式指定策略为 {ov}"
        sig_list = _extract_signals(signals)
        has_high = bool(set(sig_list) & HIGH_RISK_SIGNALS)
        if ov == "light" and has_high:
            reason = f"{reason}（检测到高风险信号，建议升级完整分析）"
        return TestPolicyDecision(
            configured_policy=ov,
            source_scope="track",
            depth=ov,
            reason=reason,
            triggered_signals=sig_list,
            has_gap=(ov == "light" and has_high),
        )

    # 2. Project > Stack > Server default
    if project_policy and project_policy.strip().lower() in PROJECT_POLICIES:
        eff_policy = project_policy.strip().lower()
        src = "project"
    elif stack_default_policy and stack_default_policy.strip().lower() in PROJECT_POLICIES:
        eff_policy = stack_default_policy.strip().lower()
        src = "stack"
    else:
        eff_policy = (server_default_policy or "off").strip().lower()
        if eff_policy not in PROJECT_POLICIES:
            eff_policy = "off"
        src = "server_default"

    sig_list = _extract_signals(signals)
    if eff_policy == "off":
        return TestPolicyDecision(
            configured_policy="off",
            source_scope=src,
            depth="skip",
            reason="测试分析策略为 off（默认跳过）",
            triggered_signals=sig_list,
        )
    if eff_policy == "manual":
        return TestPolicyDecision(
            configured_policy="manual",
            source_scope=src,
            depth="skip",
            reason="测试分析策略为 manual，本次未显式指定执行",
            triggered_signals=sig_list,
        )
    if eff_policy == "always":
        return TestPolicyDecision(
            configured_policy="always",
            source_scope=src,
            depth="full",
            reason="测试分析策略为 always（每次执行完整分析）",
            triggered_signals=sig_list,
        )

    # 3. `auto` mode: highest-risk hit wins (Priority 1 -> 2 -> 3 -> 4)
    sig_set = set(sig_list)
    high_hits = sorted(sig_set & HIGH_RISK_SIGNALS)
    if high_hits:
        return TestPolicyDecision(
            configured_policy="auto",
            source_scope=src,
            depth="full",
            reason=f"自动策略命中高风险信号: {', '.join(high_hits)}",
            triggered_signals=sig_list,
        )

    # Priority 2: Missing classification / empty snapshot with change repos / unknown executable
    missing_classification = not isinstance(signals, dict) or not signals.get("classified")
    snapshot_empty = bool(isinstance(signals, dict) and signals.get("snapshot_empty"))
    unknown_exec = "unknown_executable" in sig_set or bool(isinstance(signals, dict) and signals.get("unknown_executable"))
    if missing_classification or (has_change_repos and snapshot_empty) or unknown_exec:
        gap_reasons: list[str] = []
        if missing_classification:
            gap_reasons.append("缺少文件风险分类信号")
        if has_change_repos and snapshot_empty:
            gap_reasons.append("存在变更仓库但快照为空")
        if unknown_exec:
            gap_reasons.append("包含未识别的可执行文件")
        return TestPolicyDecision(
            configured_policy="auto",
            source_scope=src,
            depth="full",
            reason=f"自动策略证据不足以排除高风险（{'；'.join(gap_reasons)}），降级为完整分析并披露缺口",
            triggered_signals=sig_list,
            has_gap=True,
        )

    # Priority 3: Local bounded change or UI interaction
    light_hits = sorted(sig_set & LIGHT_RISK_SIGNALS)
    if light_hits:
        return TestPolicyDecision(
            configured_policy="auto",
            source_scope=src,
            depth="light",
            reason=f"自动策略判定为局部逻辑或交互调整: {', '.join(light_hits)}",
            triggered_signals=sig_list,
        )

    # Priority 4: Confirmed pure docs / comments / formatting / non-interactive style
    if sig_set and sig_set.issubset(SKIP_SAFE_SIGNALS):
        return TestPolicyDecision(
            configured_policy="auto",
            source_scope=src,
            depth="skip",
            reason=f"自动策略确认全部为非行为改动: {', '.join(sorted(sig_set))}",
            triggered_signals=sig_list,
        )

    # Conservative fallback: never silently skip when evidence is ambiguous
    return TestPolicyDecision(
        configured_policy="auto",
        source_scope=src,
        depth="full",
        reason="自动策略未能确认属于可跳过变更，默认执行完整分析并披露缺口",
        triggered_signals=sig_list,
        has_gap=True,
    )


def _extract_signals(signals: dict[str, Any] | None) -> list[str]:
    if not isinstance(signals, dict):
        return []
    raw = signals.get("risk_tags") or signals.get("signals") or []
    if not isinstance(raw, list):
        return []
    return sorted({str(x).strip() for x in raw if str(x).strip()})
