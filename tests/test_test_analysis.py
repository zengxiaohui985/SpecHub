"""Unit & PG17 E2E tests for the independent Test Analysis Agent (docs/optimization/27).

Covers AT01-AT14 core behaviors:
- Policy precedence & risk-based auto decision (full / light / skip / missing-signals gap)
- State machine transitions: review -> test-analysis -> confirm_code, skip path, failure -> retry/skip, tweak re-evaluation
- Two-step workflow enforcement: test_plan_save before git_review_snapshot, tamper protection on Step-1 expected values
- Strict validation: duplicate IDs, dangling refs, out-of-range line numbers, forged executed_count, XSS escaping
- Compliance engine: diff_text + tag matching for Service-only edits, zero cross-stack bleed when profile unconfigured
- Isolation: test-analysis cannot write outside 03-test/<exec_id>/, cannot bypass review_conclusion / tweak_allowed
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
from legacy_dispatch import legacy_dispatch
from pg_isolation import _drop_ephemeral_db, isolated_pg_server

from spechub_bridge.compliance_engine import PackManager
from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.executors.git_exec import build_review_snapshot
from spechub_bridge.executors.test_report_exec import (
    classify_snapshot_risk_signals,
    compute_test_conclusion,
    render_test_analysis_report,
    save_test_plan,
)
from spechub_bridge.local_store import BridgeError
from spechub_bridge.server import SpecHubBridgeRuntime
from spechub_content.compiler import UNIVERSAL_ROLE_META, compile_opencode_target
from spechub_server.services.state_machine import (
    ALL_STAGES,
    STAGE_ALLOWED_DISPATCH_ROLES,
    STAGE_TO_PHASE,
    resolve_record_next_stage,
)
from spechub_server.services.test_policy import resolve_test_analysis_decision

TONGBAN_PACK_DIR = Path(
    os.getenv("SPECHUB_TEST_PACK_DIR") or (Path(__file__).resolve().parents[2] / "tongban-java-pack")
)


@pytest.fixture(scope="module")
def live_pg_server() -> str:
    """Run FastAPI server against a brand-new ephemeral PostgreSQL DB (never touches shared DBs)."""
    with isolated_pg_server("test_analysis", port=18766, test_analysis_default_policy="off", auth_mode="off") as (base, _db_url):
        yield base


# ==================== 1. Pure Unit Tests: Policy, State Machine, Classifier ====================


def test_policy_precedence_and_auto_risk_decision() -> None:
    # Default off -> skip (legacy project compatibility AT14)
    d_off = resolve_test_analysis_decision(server_default_policy="off")
    assert d_off.depth == "skip" and d_off.configured_policy == "off"

    # Manual without explicit override -> skip without extra wait
    d_man = resolve_test_analysis_decision(project_policy="manual")
    assert d_man.depth == "skip" and d_man.configured_policy == "manual"

    # Track override beats project off (AT07)
    d_ov = resolve_test_analysis_decision(project_policy="off", track_override="full", track_override_reason="试点验证")
    assert d_ov.depth == "full" and d_ov.source_scope == "track"

    # Auto priority 1: high risk -> full (AT06)
    d_p1 = resolve_test_analysis_decision(
        project_policy="auto",
        signals={"classified": True, "risk_tags": ["core_submit", "local_logic"]},
    )
    assert d_p1.depth == "full" and not d_p1.has_gap

    # Auto priority 2: missing classification -> full with gap (never silent skip)
    d_p2 = resolve_test_analysis_decision(project_policy="auto", signals=None, has_change_repos=True)
    assert d_p2.depth == "full" and d_p2.has_gap

    # Auto priority 3: bounded local logic -> light (AT06)
    d_p3 = resolve_test_analysis_decision(
        project_policy="auto",
        signals={"classified": True, "risk_tags": ["local_logic"]},
    )
    assert d_p3.depth == "light"

    # Auto priority 4: pure docs/comments -> skip (AT06)
    d_p4 = resolve_test_analysis_decision(
        project_policy="auto",
        signals={"classified": True, "risk_tags": ["docs_only"]},
    )
    assert d_p4.depth == "skip"

    # Explicit light with high-risk signal flags upgrade suggestion gap
    d_light_warn = resolve_test_analysis_decision(
        project_policy="auto",
        track_override="light",
        signals={"classified": True, "risk_tags": ["auth_or_perm"]},
    )
    assert d_light_warn.depth == "light" and d_light_warn.has_gap


def test_state_machine_test_analysis_transitions() -> None:
    assert "TEST_ANALYSIS_RUNNING" in ALL_STAGES
    assert STAGE_TO_PHASE["TEST_ANALYSIS_RUNNING"] == "review"
    assert STAGE_ALLOWED_DISPATCH_ROLES["TEST_ANALYSIS_RUNNING"] == ("test-analysis",)

    assert resolve_record_next_stage("REVIEW_RUNNING", "code-review", "succeeded", test_analysis_decision="full") == "TEST_ANALYSIS_RUNNING"
    assert resolve_record_next_stage("REVIEW_RUNNING", "code-review", "succeeded", test_analysis_decision="light") == "TEST_ANALYSIS_RUNNING"
    assert resolve_record_next_stage("REVIEW_RUNNING", "code-review", "succeeded", test_analysis_decision="skip") == "CODE_CONFIRMING"
    assert resolve_record_next_stage("REVIEW_RUNNING", "code-review", "succeeded") == "CODE_CONFIRMING"
    assert resolve_record_next_stage("TWEAK_RUNNING", "development", "succeeded", test_analysis_decision="full") == "TEST_ANALYSIS_RUNNING"
    assert resolve_record_next_stage("TWEAK_RUNNING", "development", "succeeded", test_analysis_decision="skip") == "CODE_CONFIRMING"
    assert resolve_record_next_stage("TEST_ANALYSIS_RUNNING", "test-analysis", "succeeded") == "CODE_CONFIRMING"


def test_snapshot_classifier_docs_style_and_high_risk() -> None:
    docs_sig = classify_snapshot_risk_signals(
        {"snapshots": [{"changed_files": ["README.md"], "diff": "+# updated docs\n"}]}
    )
    assert docs_sig["risk_tags"] == ["docs_only"]

    style_non_int = classify_snapshot_risk_signals(
        {"snapshots": [{"changed_files": ["app.css"], "diff": "+.btn { color: #333; }\n"}]}
    )
    assert style_non_int["risk_tags"] == ["non_interactive_style"]

    style_int = classify_snapshot_risk_signals(
        {"snapshots": [{"changed_files": ["app.css"], "diff": "+.btn { display: none; }\n"}]}
    )
    assert "style_interactive" in style_int["risk_tags"]

    third_party = classify_snapshot_risk_signals(
        {"snapshots": [{"changed_files": ["BornService.java"], "diff": "+restTemplate.postForObject(url, req, String.class);\n"}]}
    )
    assert "third_party_call" in third_party["risk_tags"]

    # Finding 03 regressions:
    # 1. Replacing persistence call with comment MUST NOT be comments_only
    rm_persist = classify_snapshot_risk_signals(
        {"snapshots": [{"changed_files": ["OrderService.java"], "diff": "-orderRepo.save(entity);\n+// removed\n"}]}
    )
    assert "comments_only" not in rm_persist["risk_tags"]
    assert "persistence_write" in rm_persist["risk_tags"]

    # 2. Pure comment control
    pure_cmt = classify_snapshot_risk_signals(
        {"snapshots": [{"changed_files": ["Util.java"], "diff": "-// old note\n+// new note\n"}]}
    )
    assert pure_cmt["risk_tags"] == ["comments_only"]

    # 3. Interactive CSS spacing & deletion MUST be style_interactive
    css_pe = classify_snapshot_risk_signals(
        {"snapshots": [{"changed_files": ["btn.css"], "diff": "+.btn { pointer-events: none; }\n"}]}
    )
    assert "style_interactive" in css_pe["risk_tags"]

    css_rm_dn = classify_snapshot_risk_signals(
        {"snapshots": [{"changed_files": ["panel.css"], "diff": "-.panel { display: none; }\n"}]}
    )
    assert "style_interactive" in css_rm_dn["risk_tags"]

    # 4. CamelCase core submit path (like 生育金 78155) -> full
    born_sig = classify_snapshot_risk_signals(
        {
            "snapshots": [
                {
                    "changed_files": ["onething-born-sh/src/main/java/com/tongban/BornMotherServiceImpl.java"],
                    "diff": "@@ -795,2 +795,3 @@ public void submitMotherForm() {\n+filterItems(items);\n",
                }
            ]
        }
    )
    assert "core_submit" in born_sig["risk_tags"]

    # 5. `border` must NOT falsely trigger `core_submit` via `order`
    border_sig = classify_snapshot_risk_signals(
        {"snapshots": [{"changed_files": ["card.css"], "diff": "+.card { border: 1px solid #ccc; }\n"}]}
    )
    assert border_sig["risk_tags"] == ["non_interactive_style"]


def test_compliance_engine_no_cross_stack_bleed_and_diff_tag_match() -> None:
    pm = PackManager([str(TONGBAN_PACK_DIR)])
    # Unconfigured frontend profile must NOT accidentally load Java rules
    fe_rules = pm.select_rules_for_context(stack_profile="vue-frontend", role="test-analysis", changed_files=["App.vue"])
    assert fe_rules == []

    # Service-only edit with third-party call & auth tag MUST hit security rules (AT05)
    be_rules = pm.select_rules_for_context(
        stack_profile="java-backend",
        role="test-analysis",
        changed_files=["src/main/java/com/demo/BornMotherServiceImpl.java"],
        diff_text="RestTemplate rt = new RestTemplate(); MultipartFile f;",
        extra_tags=["auth_or_perm"],
    )
    codes = {r["rule_code"] for r in be_rules}
    assert "TEST-BE-Requirement-First" in codes
    assert "SEC-Auth-Data-Perm" in codes
    assert "SEC-File-Access" in codes
    assert "SEC-Explicit-Timeout" in codes


def test_plan_and_report_validation_anti_tamper_and_xss(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repos" / "demo-repo"
    (repo_dir / ".git").mkdir(parents=True)
    src_file = repo_dir / "src" / "DemoService.java"
    src_file.parent.mkdir(parents=True)
    src_file.write_text("line1\nline2\nline3\nline4\nline5\n", encoding="utf-8")

    out_dir = tmp_path / "ws" / "03-test" / "exec_test1"
    plan = {
        "points": [{"id": "TP01", "rule": "暂停期内过滤生育金", "basis": "禅道 78155"}],
        "cases": [
            {
                "id": "BE-01",
                "point_ids": ["TP01"],
                "title": "混合事项 <script>alert(1)</script>",
                "input": {"items": ["A", "B"]},
                "steps": ["提交"],
                "expected": "保留出生医学证明",
            }
        ],
    }
    saved1 = save_test_plan(plan, out_dir)
    saved2 = save_test_plan(plan, out_dir)
    assert saved2["idempotent_replay"] is True
    assert saved1["plan_sha256"] == saved2["plan_sha256"]

    # Modifying plan must raise TEST_PLAN_CONFLICT
    with pytest.raises(BridgeError) as conflict_err:
        save_test_plan({**plan, "points": [{"id": "TP01", "rule": "改了", "basis": "改了"}]}, out_dir)
    assert conflict_err.value.code == "TEST_PLAN_CONFLICT"

    base_result: dict[str, Any] = {
        "points": plan["points"],
        "cases": [
            {
                **plan["cases"][0],
                "status": "MISMATCH",
                "inferred": "代码错误地把全部事项都过滤了",
                "evidence": [{"repo": "demo-repo", "file": "src/DemoService.java", "lines": ["2-4"]}],
                "retest": "混合提交核对",
            }
        ],
        "branches": [{"id": "BR01", "condition": "暂停期内", "case_ids": ["BE-01"]}],
        "rules": [{"rule_code": "SEC-Input-And-SQL-Bind", "applicable": True, "case_ids": ["BE-01"]}],
        "findings": [
            {
                "id": "F-01",
                "case_ids": ["BE-01"],
                "trigger": "暂停期混合事项",
                "impact": "出生证明丢失",
                "suggestion": "仅过滤目标编码",
            }
        ],
        "limitations": ["未连数据库"],
    }

    # AT09: Forged executed_count rejected
    with pytest.raises(BridgeError) as e_exec:
        render_test_analysis_report(
            result={**base_result, "executed_count": 1},
            output_dir=out_dir,
            story_key="SH-1",
            track_key="backend",
            execution_id="exec_test1",
            depth="full",
            code_tree_sha={},
            code_roots=[str(tmp_path / "repos")],
            allowed_repos=["demo-repo"],
        )
    assert e_exec.value.code == "FORGED_EXECUTION_COUNT"

    # AT09: Tampering Step-1 expected value rejected
    tampered_cases = [{**base_result["cases"][0], "expected": "被篡改的预期"}]
    with pytest.raises(BridgeError) as e_tamp:
        render_test_analysis_report(
            result={**base_result, "cases": tampered_cases},
            output_dir=out_dir,
            story_key="SH-1",
            track_key="backend",
            execution_id="exec_test1",
            depth="full",
            code_tree_sha={},
            code_roots=[str(tmp_path / "repos")],
            allowed_repos=["demo-repo"],
        )
    assert e_tamp.value.code == "PLAN_TAMPERED"

    # AT09: Out-of-range line number rejected
    bad_ev_cases = [{**base_result["cases"][0], "evidence": [{"repo": "demo-repo", "file": "src/DemoService.java", "lines": ["1-999"]}]}]
    with pytest.raises(BridgeError) as e_line:
        render_test_analysis_report(
            result={**base_result, "cases": bad_ev_cases},
            output_dir=out_dir,
            story_key="SH-1",
            track_key="backend",
            execution_id="exec_test1",
            depth="full",
            code_tree_sha={},
            code_roots=[str(tmp_path / "repos")],
            allowed_repos=["demo-repo"],
        )
    assert e_line.value.code == "INVALID_TEST_EVIDENCE"

    # Valid MISMATCH render + XSS escaping check (AT08 & AT11)
    rendered = render_test_analysis_report(
        result=base_result,
        output_dir=out_dir,
        story_key="SH-1",
        track_key="backend",
        execution_id="exec_test1",
        depth="full",
        code_tree_sha={"demo-repo": {"base_commit": "abc", "diff_sha256": "def"}},
        code_roots=[str(tmp_path / "repos")],
        allowed_repos=["demo-repo"],
        required_rule_codes=["SEC-Input-And-SQL-Bind"],
    )
    assert rendered["test_conclusion"] == "MISMATCH"
    assert rendered["executed_count"] == 0
    rep_html = (out_dir / "test-report.html").read_text(encoding="utf-8")
    assert "静态分析，实际执行 0 条" in rep_html
    assert "<script>" not in rep_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rep_html

    # Empty or all NOT_APPLICABLE never produces MATCH
    assert compute_test_conclusion({"MATCH": 0, "NOT_APPLICABLE": 2}, 2) == "UNVERIFIED"
    assert compute_test_conclusion({}, 0) == "UNVERIFIED"
    # Finding 05: applicable mandatory rule gap caps conclusion at UNVERIFIED (while MISMATCH stays highest)
    assert compute_test_conclusion({"MATCH": 1}, 1, has_rule_gap=True) == "UNVERIFIED"
    assert compute_test_conclusion({"MATCH": 1, "MISMATCH": 1}, 2, has_rule_gap=True) == "MISMATCH"

    # Finding 05: input/steps/point_ids tamper rejected even if `expected` stays identical
    with pytest.raises(BridgeError) as e_inp:
        render_test_analysis_report(
            result={
                **base_result,
                "cases": [{**base_result["cases"][0], "input": {"items": ["A"]}, "steps": [], "point_ids": []}],
            },
            output_dir=out_dir,
            story_key="SH-1",
            track_key="backend",
            execution_id="exec_test1",
            depth="full",
            code_tree_sha={},
            code_roots=[str(tmp_path / "repos")],
            allowed_repos=["demo-repo"],
        )
    assert e_inp.value.code == "PLAN_TAMPERED"

    # Finding 05: empty lines on MATCH/MISMATCH rejected
    with pytest.raises(BridgeError) as e_nolines:
        render_test_analysis_report(
            result={
                **base_result,
                "cases": [{**base_result["cases"][0], "evidence": [{"repo": "demo-repo", "file": "src/DemoService.java", "lines": []}]}],
            },
            output_dir=out_dir,
            story_key="SH-1",
            track_key="backend",
            execution_id="exec_test1",
            depth="full",
            code_tree_sha={},
            code_roots=[str(tmp_path / "repos")],
            allowed_repos=["demo-repo"],
        )
    assert e_nolines.value.code == "MISSING_EVIDENCE"

    # Finding 05: dangling rule case_ids rejected
    with pytest.raises(BridgeError) as e_dangling_rule:
        render_test_analysis_report(
            result={
                **base_result,
                "rules": [{"rule_code": "SEC-Input-And-SQL-Bind", "applicable": True, "case_ids": ["NO-SUCH"]}],
            },
            output_dir=out_dir,
            story_key="SH-1",
            track_key="backend",
            execution_id="exec_test1",
            depth="full",
            code_tree_sha={},
            code_roots=[str(tmp_path / "repos")],
            allowed_repos=["demo-repo"],
        )
    assert e_dangling_rule.value.code == "DANGLING_REFERENCE"

    # Finding 05: only applicable mandatory rule with gap_reason & empty case_ids -> UNVERIFIED (not MATCH)
    gap_dir = tmp_path / "ws" / "03-test" / "exec_gap"
    gap_plan = {
        "points": [{"id": "TP1", "rule": "r", "basis": "b"}],
        "cases": [{"id": "C1", "point_ids": ["TP1"], "title": "t", "input": {"k": 1}, "steps": ["s"], "expected": "e"}],
    }
    save_test_plan(gap_plan, gap_dir)
    gap_res = render_test_analysis_report(
        result={
            "points": gap_plan["points"],
            "cases": [
                {
                    **gap_plan["cases"][0],
                    "status": "MATCH",
                    "inferred": "ok",
                    "evidence": [{"repo": "demo-repo", "file": "src/DemoService.java", "lines": ["1-2"]}],
                    "retest": "rt",
                }
            ],
            "rules": [{"rule_code": "SEC-Auth-Data-Perm", "applicable": True, "case_ids": [], "gap_reason": "缺权限配置"}],
            "findings": [],
        },
        output_dir=gap_dir,
        story_key="SH-1",
        track_key="backend",
        execution_id="exec_gap",
        depth="full",
        code_tree_sha={"demo-repo": {"base_commit": "abc", "diff_sha256": "111"}},
        code_roots=[str(tmp_path / "repos")],
        allowed_repos=["demo-repo"],
    )
    assert gap_res["test_conclusion"] == "UNVERIFIED"
    assert gap_res["has_rule_gap"] is True

    # Finding 06: mismatched baseline.code_tree_sha rejected instead of silently overwritten
    with pytest.raises(BridgeError) as e_base:
        render_test_analysis_report(
            result={
                **base_result,
                "baseline": {"code_tree_sha": {"demo-repo": {"base_commit": "old", "diff_sha256": "000"}}},
            },
            output_dir=out_dir,
            story_key="SH-1",
            track_key="backend",
            execution_id="exec_test1",
            depth="full",
            code_tree_sha={"demo-repo": {"base_commit": "new", "diff_sha256": "999"}},
            code_roots=[str(tmp_path / "repos")],
            allowed_repos=["demo-repo"],
        )
    assert e_base.value.code == "TEST_BASELINE_MISMATCH"

    # Finding 07: NEEDS_CONFIRMATION with only `question` renders visibly in BOTH HTML files
    q_dir = tmp_path / "ws" / "03-test" / "exec_q"
    save_test_plan(gap_plan, q_dir)
    q_text = "结束秒 10:00:00.500 是否也应过滤？"
    render_test_analysis_report(
        result={
            "points": gap_plan["points"],
            "cases": [{**gap_plan["cases"][0], "status": "NEEDS_CONFIRMATION", "question": q_text, "inferred": ""}],
            "rules": [],
            "findings": [],
        },
        output_dir=q_dir,
        story_key="SH-1",
        track_key="backend",
        execution_id="exec_q",
        depth="full",
        code_tree_sha={},
        code_roots=[str(tmp_path / "repos")],
        allowed_repos=["demo-repo"],
    )
    assert q_text in (q_dir / "test-report.html").read_text(encoding="utf-8")
    assert q_text in (q_dir / "test-cases.html").read_text(encoding="utf-8")


def test_compiler_includes_test_analysis_role(tmp_path: Path) -> None:
    assert "test-analysis" in UNIVERSAL_ROLE_META
    out_dir = tmp_path / "opencode_cfg"
    compile_opencode_target(
        target_opencode_dir=out_dir,
        stack_profile="java-backend",
        pack_paths=[str(TONGBAN_PACK_DIR)],
    )
    agent_md = out_dir / "agents" / "spechub-test-analysis.md"
    assert agent_md.is_file()
    content = agent_md.read_text(encoding="utf-8")
    assert "test_plan_save" in content and "test_finalize(run_token=..., result=...)" in content
    assert "test_finalize(run_token=...)" in content and "test_report_render(" not in content
    # Finding 08: frontend generic analysis & pack_missing boundary guidance included
    assert "草稿恢复" in content and "pack_missing" in content


# ==================== 2. Real PG17 E2E: Full Lifecycle, Policy, Gate #3 & Isolation ====================


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True)
    (repo_dir / "src").mkdir(exist_ok=True)
    (repo_dir / "src" / "BornService.java").write_text(
        "public class BornService {\n    public void submit() {\n        // old\n    }\n}\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)


def test_test_analysis_full_e2e_on_pg17(
    live_pg_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".spechub"))
    code_root = tmp_path / "repos"
    repo_dir = code_root / "born-repo"
    _init_git_repo(repo_dir)

    cfg = LocalBridgeConfig(
        server_url=live_pg_server,
        workspace_root=str(tmp_path / "ws"),
        code_roots=[str(code_root)],
        pack_paths=[str(TONGBAN_PACK_DIR)],
    )
    rt = SpecHubBridgeRuntime(cfg)
    http = httpx.Client(base_url=live_pg_server, timeout=10.0)

    # 1. Create project & enable project-level policy = auto for backend
    r_proj = http.post("/api/v1/projects", json={"project_key": "ta-pilot", "name": "TA Pilot"})
    assert r_proj.status_code == 200
    r_pol = http.put(
        "/api/v1/projects/ta-pilot/test-policy",
        json={"track_type": "backend", "policy": "auto", "reason": "试点开启自动策略"},
    )
    assert r_pol.status_code == 200

    # 2. Initialize story/track and fast-forward through req -> design -> dev -> review
    init_res = rt.task_init(
        project_key="ta-pilot",
        title="生育金暂停过滤试点",
        track_type="backend",
        stack_profile="java-backend",
    )
    assert init_res["ok"]
    tid = init_res["data"]["track_id"]
    ver = init_res["data"]["version"]

    # Requirement
    d_req = legacy_dispatch(rt, track_id=tid, role="requirement", expected_version=ver)["data"]
    ver = d_req["track_version"]
    rt.artifact_commit(
        run_token=d_req["run_token"],
        files=[{"rel_path": "01-requirement/req.md", "kind": "requirement_doc", "content": "# 需求\n暂停期内过滤生育金\n"}],
    )
    ver = rt.task_record(
        track_id=tid, run_id=d_req["run_id"], execution_id=d_req["execution_id"],
        expected_version=ver, outcome="succeeded", result_json={"summary": "ok"},
    )["data"]["version"]
    g1 = rt.gate_request(
        track_id=tid, gate_type="confirm_design_scope", expected_version=ver,
        summary="确认范围", payload={"change_repos": ["born-repo"]},
    )["data"]
    ver = g1["track_version"]
    ver = rt.gate_confirm(
        gate_id=g1["gate_id"], decision="approve", payload_sha256=g1["payload_sha256"],
        options={"change_repos": ["born-repo"]},
    )["data"]["track_version"]

    # Design
    d_des = legacy_dispatch(rt, track_id=tid, role="design", expected_version=ver)["data"]
    ver = d_des["track_version"]
    ver = rt.task_record(
        track_id=tid, run_id=d_des["run_id"], execution_id=d_des["execution_id"],
        expected_version=ver, outcome="succeeded", result_json={"summary": "design ok"},
    )["data"]["version"]
    g2 = rt.gate_request(
        track_id=tid, gate_type="confirm_design", expected_version=ver,
        summary="确认设计", payload={"design_doc": "02-design/design.md"},
    )["data"]
    ver = g2["track_version"]
    ver = rt.gate_confirm(gate_id=g2["gate_id"], decision="approve", payload_sha256=g2["payload_sha256"])["data"]["track_version"]

    d_dev = legacy_dispatch(rt, track_id=tid, role="development", expected_version=ver)["data"]
    # Development: introduce a high-risk submit/third-party change
    (repo_dir / "src" / "BornService.java").write_text(
        "public class BornService {\n    public void submit() {\n        // new submit filter\n        String s = \"filtered\";\n    }\n}\n",
        encoding="utf-8",
    )
    ver = d_dev["track_version"]
    rules_dev = rt.spec_get_rules(run_token=d_dev["run_token"])["data"]["rules"]
    rt.spec_lint_files(run_token=d_dev["run_token"], ack_spec_bundle_id=d_dev["spec_bundle_id"])
    ver = rt.task_record(
        track_id=tid, run_id=d_dev["run_id"], execution_id=d_dev["execution_id"],
        expected_version=ver, outcome="succeeded",
        result_json={
            "summary": "dev ok",
            "spec_compliance": [
                {"rule_code": r["rule_code"], "status": "compliant", "evidence": [{"file": "src/BornService.java", "line": 3}]}
                for r in rules_dev
            ],
        },
    )["data"]["version"]

    # Code Review: deliberately mark review NOT passed (Major issue) to verify AT13 later
    d_rev = legacy_dispatch(rt, track_id=tid, role="code-review", expected_version=ver)["data"]
    ver = d_rev["track_version"]
    rev_rec = rt.task_record(
        track_id=tid, run_id=d_rev["run_id"], execution_id=d_rev["execution_id"],
        expected_version=ver, outcome="succeeded",
        result_json={"summary": "review found major", "review_conclusion": "评审不通过"},
    )["data"]
    # Auto policy must route straight to TEST_ANALYSIS_RUNNING (full)
    assert rev_rec["next_stage"] == "TEST_ANALYSIS_RUNNING"
    assert rev_rec["test_analysis_decision"]["depth"] == "full"
    ver = rev_rec["version"]

    # 3. Dispatch test-analysis role & verify two-step gate + write isolation
    d_ta = rt.task_dispatch(track_id=tid, role="test-analysis", expected_version=ver)["data"]
    ver = d_ta["track_version"]
    ta_tok = d_ta["run_token"]
    ta_exec = d_ta["execution_id"]

    # Step-1 gate: calling git_review_snapshot BEFORE test_plan_save must fail!
    blocked_snap = rt.git_review_snapshot(run_token=ta_tok)
    assert blocked_snap["ok"] is False and blocked_snap["code"] == "TEST_PLAN_REQUIRED"

    # Step-1: save test-plan.json
    plan = {
        "points": [{"id": "TP01", "rule": "暂停期过滤生育金", "basis": "01-requirement/req.md"}],
        "cases": [
            {
                "id": "BE-01",
                "point_ids": ["TP01"],
                "title": "暂停期提交",
                "input": {"date": "2027-01-05"},
                "steps": ["调用 submit"],
                "module": "申报", "category": "正常流程", "priority": "P1", "preconditions": [], "expected": "执行过滤逻辑",
            }
        ],
    }
    p_res = rt.test_plan_save(run_token=ta_tok, plan=plan)
    assert p_res["ok"] is True

    # Step-2: now git_review_snapshot & spec_get_rules succeed
    snap_ok = rt.git_review_snapshot(run_token=ta_tok)
    assert snap_ok["ok"] is True
    rules_ta = rt.spec_get_rules(run_token=ta_tok)["data"]["rules"]
    loaded_codes = [r["rule_code"] for r in rules_ta]

    # Keep one discrepancy so the manual retest and skip checks below have work
    render_res = rt.test_report_render(
        run_token=ta_tok,
        result={
            "points": plan["points"],
            "cases": [
                {
                    **plan["cases"][0],
                    "status": "MISMATCH",
                    "inferred": "submit 未过滤",
                    "evidence": [{"repo": "born-repo", "file": "src/BornService.java", "lines": ["2-4"]}],
                    "retest": "调用 submit 核对过滤结果",
                }
            ],
            "branches": [{"id": "BR01", "condition": "默认路径", "case_ids": ["BE-01"]}],
            "rules": [{"rule_code": rc, "applicable": True, "case_ids": ["BE-01"]} for rc in loaded_codes],
            "findings": [{"id": "F1", "case_ids": ["BE-01"], "trigger": "暂停期", "impact": "误提交", "suggestion": "过滤"}],
            "limitations": ["静态推演，未连接数据库"],
        },
    )
    assert render_res["ok"] is True
    assert render_res["data"]["test_conclusion"] == "MISMATCH"

    # Isolation check: test-analysis cannot write to 02-design/ or overwrite test-report.html via content
    bad_write = rt.artifact_commit(
        run_token=ta_tok,
        files=[{"rel_path": "02-design/design.md", "kind": "design_doc", "content": "hack"}],
    )
    assert bad_write["ok"] is False and bad_write["code"] == "ROLE_FORBIDDEN"

    bad_content_override = rt.artifact_commit(
        run_token=ta_tok,
        files=[{"rel_path": f"03-test/{ta_exec}/test-report.html", "kind": "test_report_html", "content": "forged"}],
    )
    assert bad_content_override["ok"] is False and bad_content_override["code"] == "ROLE_FORBIDDEN"

    # Valid commit of generated 4 artifacts (no content field) + receipt
    receipt_obj = {
        "outcome": "succeeded",
        "test_conclusion": render_res["data"]["test_conclusion"],
        "counts": render_res["data"]["counts"],
        "depth": render_res["data"]["depth"],
        "code_tree_sha": render_res["data"]["code_tree_sha"],
        "baseline": render_res["data"]["baseline"],
        "artifact_shas": render_res["data"]["artifact_shas"],
    }
    commit_res = rt.artifact_commit(
        run_token=ta_tok,
        files=[
            {"rel_path": f"03-test/{ta_exec}/test-plan.json", "kind": "test_plan_json"},
            {"rel_path": f"03-test/{ta_exec}/test-result.json", "kind": "test_result_json"},
            {"rel_path": f"03-test/{ta_exec}/test-cases.html", "kind": "test_cases_html"},
            {"rel_path": f"03-test/{ta_exec}/test-report.html", "kind": "test_report_html"},
            {"rel_path": f".receipts/{ta_exec}.json", "kind": "handoff_json", "content": json.dumps(receipt_obj)},
        ],
    )
    assert commit_res["ok"] is True

    # Record test-analysis -> advances to CODE_CONFIRMING
    ta_rec = rt.task_record(
        track_id=tid, run_id=d_ta["run_id"], execution_id=ta_exec,
        expected_version=ver, outcome="succeeded", result_json=receipt_obj,
    )["data"]
    assert ta_rec["next_stage"] == "CODE_CONFIRMING"
    ver = ta_rec["version"]

    url = f"/api/v1/tracks/{tid}"

    def set_future_policy(policy, version):
        res = http.post(url + "/test-analysis/action", json={
            "action": "set_override", "policy": policy, "expected_version": version, "reason": "仅改变后续策略",
        })
        assert res.status_code == 200
        return res.json()["data"]["version"]

    ver = set_future_policy("skip", ver)
    summary = http.get(url).json()["data"]["test_analysis"]
    assert summary["track_override"] == "skip" and summary["conclusion"] == "MISMATCH"
    assert summary["progress_execution_id"] == ta_exec

    # 4. Request Gate #3 (confirm_code) -> verify AT13 & Finding 02 real artifact HTTP 200 HTML preview
    g3 = rt.gate_request(
        track_id=tid, gate_type="confirm_code", expected_version=ver,
        summary="代码评审与测试分析确认",
        payload={"code_tree_sha": snap_ok["data"]["code_tree_sha"]},
    )["data"]
    ver = g3["track_version"]
    g3_detail = http.get(f"/api/v1/gates/{g3['gate_id']}").json()["data"]
    assert g3_detail["payload"]["tweak_allowed"] is False  # AT13 preserved!
    ta_sum = g3_detail["payload"]["test_analysis_summary"]
    assert ta_sum["status"] == "completed"
    assert ta_sum["conclusion"] == "MISMATCH"
    assert ta_sum["executed_count"] == 0
    assert ta_sum["report_artifact_id"] is not None
    assert ta_sum["cases_artifact_id"] is not None

    # Finding 02: verify both artifact IDs resolve via detail API (no broken /raw route!)
    r_rep = http.get(f"/api/v1/artifacts/{ta_sum['report_artifact_id']}")
    assert r_rep.status_code == 200
    assert ta_exec in r_rep.json()["data"]["content_text"]
    r_cases = http.get(f"/api/v1/artifacts/{ta_sum['cases_artifact_id']}")
    assert r_cases.status_code == 200
    assert "BE-01" in r_cases.json()["data"]["content_text"]
    assert "/api/v1/artifacts/${encodeURIComponent(taSum.report_artifact_id)}/raw" not in (
        Path(__file__).resolve().parents[1] / "packages/server/src/spechub_server/web_ui.py"
    ).read_text(encoding="utf-8")

    # 5. Rerun from CODE_CONFIRMING expires pending Gate #3 (with manual_rerun metadata for wake!)
    r_rerun = http.post(
        f"/api/v1/tracks/{tid}/test-analysis/action",
        json={"action": "rerun", "expected_version": ver, "policy": "light", "reason": "复核重跑", "request_id": "req-rerun-1"},
    )
    assert r_rerun.status_code == 200
    rr_data = r_rerun.json()["data"]
    assert rr_data["current_stage"] == "TEST_ANALYSIS_RUNNING"
    assert g3["gate_id"] in rr_data["expired_gate_ids"]
    ver = rr_data["version"]

    ver = set_future_policy("full", ver)
    pending = http.get(url).json()["data"]["test_analysis"]
    assert pending["status"] == "pending" and pending["conclusion"] is None
    assert pending["depth"] == "light" and pending["progress_execution_id"] == ta_exec

    # Finding 08: old gate exposes manual_rerun reason so Bridge watcher can wake session
    old_g3 = http.get(f"/api/v1/gates/{g3['gate_id']}").json()["data"]
    assert old_g3["status"] == "expired"
    assert old_g3["expired_reason"] == "manual_rerun"
    assert old_g3["next_stage"] == "TEST_ANALYSIS_RUNNING"

    assert old_g3["rerun_decision"]["depth"] == "light"

    # Finding 01 (P0): dispatching rerun & recording MATCH with ZERO artifacts MUST be rejected!
    d_ta2 = rt.task_dispatch(track_id=tid, role="test-analysis", expected_version=ver)["data"]
    assert d_ta2["scope"]["depth"] == "light"
    ver = d_ta2["track_version"]
    fake_rec = rt.task_record(
        track_id=tid, run_id=d_ta2["run_id"], execution_id=d_ta2["execution_id"],
        expected_version=ver, outcome="succeeded", result_json={"test_conclusion": "MATCH"},
    )
    assert fake_rec["ok"] is False
    assert fake_rec["code"] == "TEST_ARTIFACTS_MISSING"
    # Confirm track did NOT advance to CODE_CONFIRMING and summary is NOT completed/MATCH
    tr_after = http.get(f"/api/v1/tracks/{tid}").json()["data"]
    assert tr_after["track"]["current_stage"] == "TEST_ANALYSIS_RUNNING"
    assert tr_after["test_analysis"]["status"] == "running"
    # Fail out run cleanly so manual skip check can proceed
    ver = rt.task_record(
        track_id=tid, run_id=d_ta2["run_id"], execution_id=d_ta2["execution_id"],
        expected_version=ver, outcome="failed", result_json={"error": "abort probe"},
    )["data"]["version"]

    # Idempotent replay with same request_id
    r_rerun_dup = http.post(
        f"/api/v1/tracks/{tid}/test-analysis/action",
        json={"action": "rerun", "expected_version": ver, "policy": "light", "reason": "复核重跑", "request_id": "req-rerun-1"},
    )
    assert r_rerun_dup.status_code == 200 and r_rerun_dup.json()["data"]["idempotent_replay"] is True

    # Manual skip from TEST_ANALYSIS_RUNNING returns to CODE_CONFIRMING with explicit reason
    r_skip = http.post(
        f"/api/v1/tracks/{tid}/test-analysis/action",
        json={"action": "skip", "expected_version": ver, "reason": "本轮人工确认跳过重跑"},
    )
    assert r_skip.status_code == 200
    assert r_skip.json()["data"]["current_stage"] == "CODE_CONFIRMING"
    board = http.get("/api/v1/board/stories").json()["data"]
    assert next(t["workflow"]["test"] for s in board for t in s["tracks"] if t["track_id"] == tid) == "skipped"

    ver = set_future_policy("full", r_skip.json()["data"]["version"])
    skipped = http.get(url).json()["data"]["test_analysis"]
    assert skipped["status"] == "skipped" and skipped["conclusion"] is None
    assert skipped["progress"]["counts"]["MISMATCH"] == 1
    assert skipped["latest_decision"]["trigger_source"] == "manual_skip"
    for _ in range(2):
        waiting = http.get(url).json()["data"]
        assert not waiting["pending_gate"] and not waiting["active_run"]
        assert waiting["track"]["version"] == ver
    resumed = rt.gate_request(track_id=tid, gate_type="confirm_code", expected_version=ver,
                              summary="跳过后确认代码", payload={})["data"]
    ver = resumed["track_version"]
    for _ in range(2):
        gate = http.get(url).json()["data"]["pending_gate"]
        assert gate["gate_id"] == resumed["gate_id"]
        assert gate["payload"]["test_analysis_summary"]["status"] == "skipped"


    # Finding 06: base_commit change with identical diff_sha256 MUST count as stale fingerprint!
    from spechub_server.api.routes import _code_tree_fp
    fp1 = _code_tree_fp({"born-repo": {"base_commit": "aaa", "diff_sha256": "same"}})
    fp2 = _code_tree_fp({"born-repo": {"base_commit": "bbb", "diff_sha256": "same"}})
    assert fp1 != fp2

    # Finding 04: untracked new text file triggers SEC-File-Access & SEC-Explicit-Timeout via real Bridge path!
    (repo_dir / "src" / "ImportService.java").write_text(
        "public class ImportService { MultipartFile f; RestTemplate rt = new RestTemplate(); }\n",
        encoding="utf-8",
    )
    r_re3 = http.post(
        f"/api/v1/tracks/{tid}/test-analysis/action",
        json={"action": "rerun", "expected_version": ver, "policy": "full", "reason": "验证未跟踪新文件"},
    )
    ver = r_re3.json()["data"]["version"]
    d_ta3 = rt.task_dispatch(track_id=tid, role="test-analysis", expected_version=ver)["data"]
    ta3_tok = d_ta3["run_token"]
    assert d_ta3["scope"]["selected_case_ids"] == ["BE-01"]
    assert rt.test_plan_save(run_token=ta3_tok)["ok"]
    # Call real spec_get_rules (no manual diff_text!) and verify untracked file body matched both rules
    rules_ut = rt.spec_get_rules(run_token=ta3_tok)["data"]["rules"]
    ut_codes = {r["rule_code"] for r in rules_ut}
    assert "SEC-File-Access" in ut_codes
    assert "SEC-Explicit-Timeout" in ut_codes
    # Verify default git_review_snapshot stays compact (does not leak raw untracked_texts dict)
    snap3 = rt.git_review_snapshot(run_token=ta3_tok)
    assert snap3["ok"] is True
    assert "untracked_texts" not in snap3["data"]["snapshots"][0]
    # Finding 06: modifying file after Step-2 snapshot read MUST fail test_report_render with TEST_SNAPSHOT_STALE!
    (repo_dir / "src" / "ImportService.java").write_text(
        "public class ImportService { MultipartFile f; RestTemplate rt = new RestTemplate(); // drifted }\n",
        encoding="utf-8",
    )
    stale_render = rt.test_report_render(
        run_token=ta3_tok,
        result={
            "points": plan["points"],
            "cases": [{**plan["cases"][0], "status": "MATCH", "inferred": "ok", "evidence": [{"repo": "born-repo", "file": "src/BornService.java", "lines": ["2-4"]}], "retest": "rt"}],
            "rules": [{"rule_code": rc, "applicable": True, "case_ids": ["BE-01"]} for rc in ut_codes],
            "findings": [],
        },
    )
    assert stale_render["ok"] is False and stale_render["code"] == "TEST_SNAPSHOT_STALE"

    # Finding 08: MCP task_init exposes test_analysis_policy & test_analysis_reason
    from spechub_bridge.server import create_mcp_server
    mcp_srv = create_mcp_server(rt)
    tools = asyncio.run(mcp_srv.list_tools())
    ti_tool = next(t for t in tools if t.name == "task_init")
    props = (ti_tool.input_schema or {}).get("properties") or {}
    assert "test_analysis_policy" in props and "test_analysis_reason" in props


# ==================== 3. Round-2 Permanent Regressions (doc 31 Findings A, B, C, D, E) ====================


def _advance_to_test_analysis(
    rt: SpecHubBridgeRuntime,
    http: httpx.Client,
    project_key: str,
    repo_name: str,
    *,
    prepare_branch: bool = False,
    add_import_service: bool = False,
    track_type: str = "backend",
    stack_profile: str = "java-backend",
) -> tuple[str, int, dict[str, Any]]:
    http.post("/api/v1/projects", json={"project_key": project_key, "name": project_key})
    http.put(
        f"/api/v1/projects/{project_key}/test-policy",
        json={"track_type": track_type, "policy": "always", "reason": "r2 regression"},
    )
    init_res = rt.task_init(project_key=project_key, title=f"R2-{project_key}", track_type=track_type, stack_profile=stack_profile)
    tid = init_res["data"]["track_id"]
    ver = init_res["data"]["version"]

    d_req = legacy_dispatch(rt, track_id=tid, role="requirement", expected_version=ver)["data"]
    ver = d_req["track_version"]
    rt.artifact_commit(
        run_token=d_req["run_token"],
        files=[{"rel_path": "01-requirement/req.md", "kind": "requirement_doc", "content": "# 需求\n校验导入与提交\n"}],
    )
    ver = rt.task_record(
        track_id=tid, run_id=d_req["run_id"], execution_id=d_req["execution_id"],
        expected_version=ver, outcome="succeeded", result_json={"summary": "ok"},
    )["data"]["version"]
    g1 = rt.gate_request(
        track_id=tid, gate_type="confirm_design_scope", expected_version=ver,
        summary="scope", payload={"change_repos": [repo_name]},
    )["data"]
    ver = rt.gate_confirm(
        gate_id=g1["gate_id"], decision="approve", payload_sha256=g1["payload_sha256"],
        options={"change_repos": [repo_name]},
    )["data"]["track_version"]

    d_des = legacy_dispatch(rt, track_id=tid, role="design", expected_version=ver)["data"]
    ver = d_des["track_version"]
    ver = rt.task_record(
        track_id=tid, run_id=d_des["run_id"], execution_id=d_des["execution_id"],
        expected_version=ver, outcome="succeeded", result_json={"summary": "ok", "quality_checks": [
            dict(check_id="apply.create", repo=repo_name, scenario="create", subject="apply", expected="正常")
        ] if project_key == "quality-retest" else []},
    )["data"]["version"]
    g2 = rt.gate_request(
        track_id=tid, gate_type="confirm_design", expected_version=ver,
        summary="design", payload={"design_doc": "02-design/design.md"},
    )["data"]
    ver = rt.gate_confirm(gate_id=g2["gate_id"], decision="approve", payload_sha256=g2["payload_sha256"])["data"]["track_version"]

    d_dev = legacy_dispatch(rt, track_id=tid, role="development", expected_version=ver)["data"]
    ver = d_dev["track_version"]
    if prepare_branch:
        rt.spec_get_rules(run_token=d_dev["run_token"])
        assert rt.git_prepare_branch(run_token=d_dev["run_token"])["ok"]
    if add_import_service:
        repo_dir = Path(rt.cfg.code_roots[0]) / repo_name
        (repo_dir / "src" / "ImportService.java").write_text(
            "public class ImportService { MultipartFile f; RestTemplate rt = new RestTemplate(); }\n",
            encoding="utf-8",
        )
    if rt.cfg.code_roots:
        bs_file = Path(rt.cfg.code_roots[0]) / repo_name / "src" / "BornService.java"
        if bs_file.is_file():
            bs_file.write_text(
                "public class BornService {\n    public void submit() {\n        // r2 change\n    }\n}\n",
                encoding="utf-8",
            )
    rules_dev = rt.spec_get_rules(run_token=d_dev["run_token"])["data"]["rules"]
    rt.spec_lint_files(run_token=d_dev["run_token"], ack_spec_bundle_id=d_dev["spec_bundle_id"])
    spec_comp = (
        [
            {"rule_code": r["rule_code"], "status": "compliant", "evidence": [{"file": "src/BornService.java", "line": 3}]}
            for r in rules_dev
        ]
        if rt.cfg.code_roots
        else [
            {"rule_code": r["rule_code"], "status": "not_applicable", "reason": "本用例模拟无代码根目录场景，用于验证缺口拦截"}
            for r in rules_dev
        ]
    )
    if project_key == "quality-retest":
        spec_comp[0]["check_id"] = "apply.create"
    dev_rec = rt.task_record(
        track_id=tid, run_id=d_dev["run_id"], execution_id=d_dev["execution_id"],
        expected_version=ver, outcome="succeeded",
        result_json={"summary": "ok", "spec_compliance": spec_comp},
    )
    assert dev_rec["ok"] is True, dev_rec
    ver = dev_rec["data"]["version"]

    d_rev = legacy_dispatch(rt, track_id=tid, role="code-review", expected_version=ver)["data"]
    ver = d_rev["track_version"]
    rev_rec = rt.task_record(
        track_id=tid, run_id=d_rev["run_id"], execution_id=d_rev["execution_id"],
        expected_version=ver, outcome="succeeded",
        result_json={"summary": "rev ok", "review_conclusion": "评审通过"},
    )["data"]
    assert rev_rec["next_stage"] == "TEST_ANALYSIS_RUNNING"
    ver = rev_rec["version"]
    d_ta = rt.task_dispatch(track_id=tid, role="test-analysis", expected_version=ver)["data"]
    return tid, d_ta["track_version"], d_ta


def test_r2_finding_b_real_git_comment_false_skips_and_controls() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "r2-comment-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True, capture_output=True)

        (repo / "Rate.java").write_text("class Rate {\n  double calc(double base) {\n    return base\n      * 0.50;\n  }\n}\n", encoding="utf-8")
        (repo / "Claim.vue").write_text('<template>\n  <!-- submit --> <button @click="draft">Go</button>\n</template>\n', encoding="utf-8")
        (repo / "Pure.java").write_text("class Pure {\n  // old comment\n  int x = 1;\n}\n", encoding="utf-8")
        (repo / "Pure.vue").write_text("<template>\n  <!-- old note -->\n  <div>ok</div>\n</template>\n", encoding="utf-8")
        (repo / "Plain.css").write_text(".card { color: #333; }\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)

        # Case 1: Rate.java (`* 0.50;` -> `* 0.75;`) MUST NOT be comments_only / skip!
        (repo / "Rate.java").write_text("class Rate {\n  double calc(double base) {\n    return base\n      * 0.75;\n  }\n}\n", encoding="utf-8")
        sig_rate = classify_snapshot_risk_signals(build_review_snapshot(repos=["r2-comment-repo"], code_roots=[td]))
        dec_rate = resolve_test_analysis_decision(project_policy="auto", signals=sig_rate, has_change_repos=True)
        assert "comments_only" not in sig_rate["risk_tags"]
        assert dec_rate.depth in ("light", "full")
        subprocess.run(["git", "checkout", "--", "Rate.java"], cwd=repo, check=True, capture_output=True)

        # Case 2: Claim.vue (`<!-- submit --> <button @click="draft">` -> `@click="submit"`) MUST NOT skip!
        (repo / "Claim.vue").write_text('<template>\n  <!-- submit --> <button @click="submit">Go</button>\n</template>\n', encoding="utf-8")
        sig_vue = classify_snapshot_risk_signals(build_review_snapshot(repos=["r2-comment-repo"], code_roots=[td]))
        dec_vue = resolve_test_analysis_decision(project_policy="auto", signals=sig_vue, has_change_repos=True)
        assert "comments_only" not in sig_vue["risk_tags"]
        assert dec_vue.depth in ("light", "full")
        subprocess.run(["git", "checkout", "--", "Claim.vue"], cwd=repo, check=True, capture_output=True)

        # Controls: pure Java comment, pure Vue HTML comment, pure non-interactive CSS -> skip
        (repo / "Pure.java").write_text("class Pure {\n  // new comment\n  int x = 1;\n}\n", encoding="utf-8")
        sig_pj = classify_snapshot_risk_signals(build_review_snapshot(repos=["r2-comment-repo"], code_roots=[td]))
        assert sig_pj["risk_tags"] == ["comments_only"]
        subprocess.run(["git", "checkout", "--", "Pure.java"], cwd=repo, check=True, capture_output=True)

        (repo / "Pure.vue").write_text("<template>\n  <!-- new note -->\n  <div>ok</div>\n</template>\n", encoding="utf-8")
        sig_pv = classify_snapshot_risk_signals(build_review_snapshot(repos=["r2-comment-repo"], code_roots=[td]))
        assert sig_pv["risk_tags"] == ["comments_only"]
        subprocess.run(["git", "checkout", "--", "Pure.vue"], cwd=repo, check=True, capture_output=True)

        (repo / "Plain.css").write_text(".card { color: #666; }\n", encoding="utf-8")
        sig_css = classify_snapshot_risk_signals(build_review_snapshot(repos=["r2-comment-repo"], code_roots=[td]))
        assert sig_css["risk_tags"] == ["non_interactive_style"]


@pytest.mark.parametrize(
    "scenario,expected_error",
    [
        ("full_valid", None),
        ("step1_only_no_snapshot", "TEST_SNAPSHOT_REQUIRED"),
        ("plan_only_no_rules_no_snapshot", "TEST_SNAPSHOT_REQUIRED"),
        ("snapshot_plus_step1_only", "TEST_STEP2_RULES_REQUIRED"),
        ("full_valid_mismatch", None),
    ],
)
def test_r2_finding_a_step2_lock_matrix(
    live_pg_server: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_error: str | None,
) -> None:
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / f".sh_{scenario}"))
    code_root = tmp_path / "repos"
    repo_dir = code_root / "born-repo"
    _init_git_repo(repo_dir)
    cfg = LocalBridgeConfig(
        server_url=live_pg_server,
        workspace_root=str(tmp_path / "ws"),
        code_roots=[str(code_root)],
        pack_paths=[str(TONGBAN_PACK_DIR)],
    )
    rt = SpecHubBridgeRuntime(cfg)
    http = httpx.Client(base_url=live_pg_server, timeout=10.0)
    tid, ver, d_ta = _advance_to_test_analysis(rt, http, f"r2-a-{scenario}", "born-repo", add_import_service=True)
    tok = d_ta["run_token"]
    exec_id = d_ta["execution_id"]

    plan = {
        "points": [{"id": "TP01", "rule": "导入与调用合规", "basis": "01-requirement/req.md"}],
        "cases": [{"id": "BE-01", "point_ids": ["TP01"], "title": "提交", "input": {"k": 1}, "steps": ["调用"], "module": "申报", "category": "正常流程", "priority": "P1", "preconditions": [], "expected": "正常"}],
    }
    loaded_rules: list[dict[str, Any]] = []

    if scenario in ("step1_only_no_snapshot", "snapshot_plus_step1_only"):
        loaded_rules = rt.spec_get_rules(run_token=tok)["data"]["rules"]
    rt.test_plan_save(run_token=tok, plan=plan)

    if scenario == "snapshot_plus_step1_only":
        assert rt.git_review_snapshot(run_token=tok)["ok"] is True
    elif scenario in ("full_valid", "full_valid_mismatch"):
        assert rt.git_review_snapshot(run_token=tok)["ok"] is True
        s2 = rt.spec_get_rules(run_token=tok)
        assert s2["ok"] is True and s2["data"]["phase"] == "step2"
        loaded_rules = s2["data"]["rules"]
        codes = {r["rule_code"] for r in loaded_rules}
        assert "SEC-File-Access" in codes and "SEC-Explicit-Timeout" in codes

    is_mismatch = scenario == "full_valid_mismatch"
    case_obj: dict[str, Any] = {
        **plan["cases"][0],
        "status": "MISMATCH" if is_mismatch else "MATCH",
        "inferred": "存在明确偏差" if is_mismatch else "符合预期",
        "evidence": [{"repo": "born-repo", "file": "src/BornService.java", "lines": ["1-3"]}],
        "retest": "复测",
    }
    render_res = rt.test_report_render(
        run_token=tok,
        result={
            "points": plan["points"],
            "cases": [case_obj],
            "rules": [{"rule_code": r["rule_code"], "applicable": True, "case_ids": ["BE-01"]} for r in loaded_rules],
            "findings": ([{"id": "F-1", "case_ids": ["BE-01"], "trigger": "t", "impact": "i", "suggestion": "s"}] if is_mismatch else []),
        },
    )
    if expected_error is not None:
        assert render_res["ok"] is False
        assert render_res["code"] == expected_error
        return

    assert render_res["ok"] is True
    receipt = {
        "outcome": "succeeded",
        "test_conclusion": render_res["data"]["test_conclusion"],
        "counts": render_res["data"]["counts"],
        "depth": render_res["data"]["depth"],
        "code_tree_sha": render_res["data"]["code_tree_sha"],
        "baseline": render_res["data"]["baseline"],
        "artifact_shas": render_res["data"]["artifact_shas"],
    }
    assert rt.artifact_commit(
        run_token=tok,
        files=[
            {"rel_path": f"03-test/{exec_id}/test-plan.json", "kind": "test_plan_json"},
            {"rel_path": f"03-test/{exec_id}/test-result.json", "kind": "test_result_json"},
            {"rel_path": f"03-test/{exec_id}/test-cases.html", "kind": "test_cases_html"},
            {"rel_path": f"03-test/{exec_id}/test-report.html", "kind": "test_report_html"},
            {"rel_path": f".receipts/{exec_id}.json", "kind": "handoff_json", "content": json.dumps(receipt)},
        ],
    )["ok"] is True
    rec = rt.task_record(
        track_id=tid, run_id=d_ta["run_id"], execution_id=exec_id,
        expected_version=ver, outcome="succeeded", result_json=receipt,
    )
    assert rec["ok"] is True and rec["data"]["next_stage"] == "CODE_CONFIRMING"
    g3 = rt.gate_request(
        track_id=tid, gate_type="confirm_code", expected_version=rec["data"]["version"],
        summary="g3", payload={},
    )["data"]
    ta_sum = http.get(f"/api/v1/gates/{g3['gate_id']}").json()["data"]["payload"]["test_analysis_summary"]
    assert ta_sum["status"] == "completed"
    assert ta_sum["step2_verified"] is True
    assert ta_sum["rules_check_status"] == "verified"
    assert ta_sum["is_stale"] is False
    assert ta_sum["conclusion"] == ("MISMATCH" if is_mismatch else "MATCH")


def test_r2_finding_a_snapshot_fail_and_pack_missing_and_finding_c_rule_drift(
    live_pg_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".sh_ac"))
    code_root = tmp_path / "repos"
    repo_dir = code_root / "born-repo"
    _init_git_repo(repo_dir)
    # Copy tongban-java-pack into a temp mutable pack dir so we can safely test rule mutations!
    pack_copy = tmp_path / "temp-java-pack"
    shutil.copytree(TONGBAN_PACK_DIR, pack_copy)
    sec_idx = pack_copy / "skills" / "security-standards" / "spec_index.yaml"

    http = httpx.Client(base_url=live_pg_server, timeout=10.0)
    plan = {
        "points": [{"id": "TP01", "rule": "r", "basis": "01-requirement/req.md"}],
        "cases": [{"id": "BE-01", "point_ids": ["TP01"], "title": "t", "input": {"k": 1}, "steps": ["s"], "module": "申报", "category": "正常流程", "priority": "P1", "preconditions": [], "expected": "e"}],
    }

    # Subcase A1: Step-2 spec_get_rules fails closed when snapshot fails (empty code_roots during test-analysis)
    rt_setup = SpecHubBridgeRuntime(LocalBridgeConfig(server_url=live_pg_server, workspace_root=str(tmp_path / "ws_bad"), code_roots=[str(code_root)], pack_paths=[str(pack_copy)]))
    tid_bad, _v_bad, d_bad = _advance_to_test_analysis(rt_setup, http, "r2-snap-fail", "born-repo", add_import_service=True)
    rt_bad = SpecHubBridgeRuntime(LocalBridgeConfig(server_url=live_pg_server, workspace_root=str(tmp_path / "ws_bad"), code_roots=[], pack_paths=[str(pack_copy)]))
    rt_bad.test_plan_save(run_token=d_bad["run_token"], plan=plan)
    fail_s2 = rt_bad.spec_get_rules(run_token=d_bad["run_token"])
    assert fail_s2["ok"] is False and fail_s2["code"] == "REPO_NOT_FOUND"

    # Subcase A2: Frontend without pack -> completed with UNVERIFIED (never clean green MATCH!)
    code_root = tmp_path / "repos_fe"
    _init_git_repo(code_root / "born-repo")
    rt_fe = SpecHubBridgeRuntime(LocalBridgeConfig(server_url=live_pg_server, workspace_root=str(tmp_path / "ws_fe"), code_roots=[str(code_root)], pack_paths=[str(pack_copy)]))
    tid_fe, ver_fe, d_fe = _advance_to_test_analysis(rt_fe, http, "r2-fe-nopack", "born-repo", track_type="frontend", stack_profile="vue-frontend", add_import_service=True)
    rt_fe.test_plan_save(run_token=d_fe["run_token"], plan=plan)
    s2_fe = rt_fe.spec_get_rules(run_token=d_fe["run_token"])
    assert s2_fe["ok"] is True and s2_fe["data"]["pack_missing"] is True and s2_fe["data"]["rules"] == []
    fe_ren = rt_fe.test_report_render(
        run_token=d_fe["run_token"],
        result={
            "points": plan["points"],
            "cases": [{**plan["cases"][0], "status": "MATCH", "inferred": "ok", "evidence": [{"repo": "born-repo", "file": "src/BornService.java", "lines": ["1-2"]}], "retest": "rt"}],
            "rules": [],
            "findings": [],
        },
    )
    assert fe_ren["ok"] is True and fe_ren["data"]["pack_missing"] is True
    assert fe_ren["data"]["test_conclusion"] == "UNVERIFIED"

    # Subcase C: Full valid run -> mutate Pack rule file -> render/record blocked & Gate #3 marks stale!
    code_root = tmp_path / "repos_c"
    _init_git_repo(code_root / "born-repo")
    rt = SpecHubBridgeRuntime(LocalBridgeConfig(server_url=live_pg_server, workspace_root=str(tmp_path / "ws_c"), code_roots=[str(code_root)], pack_paths=[str(pack_copy)]))
    tid_c, ver_c, d_c = _advance_to_test_analysis(rt, http, "r2-c-drift", "born-repo", add_import_service=True)
    tok_c, exec_c = d_c["run_token"], d_c["execution_id"]
    rt.test_plan_save(run_token=tok_c, plan=plan)
    rules_c = rt.spec_get_rules(run_token=tok_c)["data"]["rules"]
    orig_yaml = sec_idx.read_text(encoding="utf-8")

    # Mutate rule ID BEFORE render -> SPEC_CONTENT_STALE
    sec_idx.write_text(orig_yaml.replace("SEC-File-Access", "SEC-File-Access-V2"), encoding="utf-8")
    stale_ren = rt.test_report_render(
        run_token=tok_c,
        result={
            "points": plan["points"],
            "cases": [{**plan["cases"][0], "status": "MATCH", "inferred": "ok", "evidence": [{"repo": "born-repo", "file": "src/BornService.java", "lines": ["1-2"]}], "retest": "rt"}],
            "rules": [{"rule_code": r["rule_code"], "applicable": True, "case_ids": ["BE-01"]} for r in rules_c],
            "findings": [],
        },
    )
    assert stale_ren["ok"] is False and stale_ren["code"] == "SPEC_CONTENT_STALE"

    # Restore Pack -> render, commit & record succeed -> mutate Pack BEFORE Gate #3!
    sec_idx.write_text(orig_yaml, encoding="utf-8")
    ren_ok = rt.test_report_render(
        run_token=tok_c,
        result={
            "points": plan["points"],
            "cases": [{**plan["cases"][0], "status": "MATCH", "inferred": "ok", "evidence": [{"repo": "born-repo", "file": "src/BornService.java", "lines": ["1-2"]}], "retest": "rt"}],
            "rules": [{"rule_code": r["rule_code"], "applicable": True, "case_ids": ["BE-01"]} for r in rules_c],
            "findings": [],
        },
    )
    assert ren_ok["ok"] is True
    receipt_c = {
        "outcome": "succeeded",
        "test_conclusion": ren_ok["data"]["test_conclusion"],
        "counts": ren_ok["data"]["counts"],
        "depth": ren_ok["data"]["depth"],
        "code_tree_sha": ren_ok["data"]["code_tree_sha"],
        "baseline": ren_ok["data"]["baseline"],
        "artifact_shas": ren_ok["data"]["artifact_shas"],
    }
    rt.artifact_commit(
        run_token=tok_c,
        files=[
            {"rel_path": f"03-test/{exec_c}/test-plan.json", "kind": "test_plan_json"},
            {"rel_path": f"03-test/{exec_c}/test-result.json", "kind": "test_result_json"},
            {"rel_path": f"03-test/{exec_c}/test-cases.html", "kind": "test_cases_html"},
            {"rel_path": f"03-test/{exec_c}/test-report.html", "kind": "test_report_html"},
            {"rel_path": f".receipts/{exec_c}.json", "kind": "handoff_json", "content": json.dumps(receipt_c)},
        ],
    )
    rec_c = rt.task_record(
        track_id=tid_c, run_id=d_c["run_id"], execution_id=exec_c,
        expected_version=ver_c, outcome="succeeded", result_json=receipt_c,
    )
    assert rec_c["ok"] is True
    ver_c = rec_c["data"]["version"]

    # 1) Unchanged rule -> verified & fresh
    g3_ok = rt.gate_request(track_id=tid_c, gate_type="confirm_code", expected_version=ver_c, summary="g3", payload={})["data"]
    ver_c = g3_ok["track_version"]
    sum_ok = http.get(f"/api/v1/gates/{g3_ok['gate_id']}").json()["data"]["payload"]["test_analysis_summary"]
    assert sum_ok["is_stale"] is False and sum_ok["rules_check_status"] == "verified"

    # 2) Rule text changed -> stale!
    sec_idx.write_text(orig_yaml.replace("资源归属权限", "资源归属权限与审计日志"), encoding="utf-8")
    g3_mod = rt.gate_request(track_id=tid_c, gate_type="confirm_code", expected_version=ver_c, summary="g3m", payload={})["data"]
    ver_c = g3_mod["track_version"]
    sum_mod = http.get(f"/api/v1/gates/{g3_mod['gate_id']}").json()["data"]["payload"]["test_analysis_summary"]
    assert sum_mod["is_stale"] is True and sum_mod["rules_check_status"] == "stale"
    assert "规范规则版本已变更" in sum_mod["stale_reasons"]

    # 3) New rule added -> stale!
    sec_idx.write_text(
        orig_yaml + '\n  - match_files: ["**/*.java"]\n    rules:\n      - rule_code: SEC-New-Added\n        severity: blocker\n        summary: "新增规则"\n',
        encoding="utf-8",
    )
    g3_add = rt.gate_request(track_id=tid_c, gate_type="confirm_code", expected_version=ver_c, summary="g3a", payload={})["data"]
    ver_c = g3_add["track_version"]
    assert http.get(f"/api/v1/gates/{g3_add['gate_id']}").json()["data"]["payload"]["test_analysis_summary"]["rules_check_status"] == "stale"

    # 4) Original rule removed -> stale!
    sec_idx.write_text(orig_yaml.replace("SEC-File-Access", "SEC-Removed-Placeholder"), encoding="utf-8")
    g3_rm = rt.gate_request(track_id=tid_c, gate_type="confirm_code", expected_version=ver_c, summary="g3r", payload={})["data"]
    ver_c = g3_rm["track_version"]
    assert http.get(f"/api/v1/gates/{g3_rm['gate_id']}").json()["data"]["payload"]["test_analysis_summary"]["rules_check_status"] == "stale"

    # 5) Bridge without pack_paths -> rules_check_status == "unknown" (never fakes verified!)
    rt_nopack = SpecHubBridgeRuntime(LocalBridgeConfig(server_url=live_pg_server, workspace_root=str(tmp_path / "ws_np"), code_roots=[str(code_root)], pack_paths=[]))
    g3_np = rt_nopack.gate_request(track_id=tid_c, gate_type="confirm_code", expected_version=ver_c, summary="g3np", payload={})["data"]
    assert http.get(f"/api/v1/gates/{g3_np['gate_id']}").json()["data"]["payload"]["test_analysis_summary"]["rules_check_status"] == "unknown"


def test_r2_finding_d_board_has_active_run_and_finding_e_db_guard(live_pg_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Finding E: safety guard MUST refuse to drop non-owned / fixed DB names
    for forbidden in ("spechub", "spechub_test", "postgres"):
        with pytest.raises(RuntimeError):
            asyncio.run(_drop_ephemeral_db(forbidden))

    # Finding D: web_ui must check `t.has_active_run` and show running state vs idle retry/skip
    ui_src = (Path(__file__).resolve().parents[1] / "packages/server/src/spechub_server/web_ui.py").read_text(encoding="utf-8")
    assert "t.has_active_run || t.active_run" in ui_src
    assert "独立测试分析执行中" in ui_src

    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".sh_d"))
    code_root = tmp_path / "repos"
    _init_git_repo(code_root / "born-repo")
    rt = SpecHubBridgeRuntime(LocalBridgeConfig(server_url=live_pg_server, workspace_root=str(tmp_path / "ws_d"), code_roots=[str(code_root)], pack_paths=[str(TONGBAN_PACK_DIR)]))
    http = httpx.Client(base_url=live_pg_server, timeout=10.0)
    tid, ver, d_ta = _advance_to_test_analysis(rt, http, "r2-d-state", "born-repo")

    board_run = http.get("/api/v1/board/stories").json()["data"]
    card_run = next(tr for st in board_run for tr in st["tracks"] if tr["track_id"] == tid)
    assert card_run["current_stage"] == "TEST_ANALYSIS_RUNNING"
    assert card_run["has_active_run"] is True
    assert card_run["workflow"]["test"] == "in_flight"
    assert card_run["active_run_started_at"]

    rt.task_record(
        track_id=tid, run_id=d_ta["run_id"], execution_id=d_ta["execution_id"],
        expected_version=ver, outcome="failed", result_json={"error": "simulated fail"},
    )
    board_fail = http.get("/api/v1/board/stories").json()["data"]
    card_fail = next(tr for st in board_fail for tr in st["tracks"] if tr["track_id"] == tid)
    assert card_fail["current_stage"] == "TEST_ANALYSIS_RUNNING"
    assert card_fail["has_active_run"] is False
    assert card_fail["workflow"]["test"] == "failed"


def test_clarification_is_not_a_missing_report(live_pg_server, tmp_path, monkeypatch):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".sh"))
    root = tmp_path / "repos"
    _init_git_repo(root / "born-repo")
    rt = SpecHubBridgeRuntime(LocalBridgeConfig(
        server_url=live_pg_server, workspace_root=str(tmp_path / "ws"),
        code_roots=[str(root)], pack_paths=[str(TONGBAN_PACK_DIR)],
    ))
    with httpx.Client(base_url=live_pg_server, timeout=10) as http:
        tid, ver, run = _advance_to_test_analysis(rt, http, "clarification", "born-repo")
        url = f"/api/v1/tracks/{tid}"
        for explicit in (False, True):
            if explicit:
                run = rt.task_dispatch(track_id=tid, role="test-analysis", expected_version=ver)["data"]
                ver = run["track_version"]
            msg = {"questions": ["如何确定受理日期？"]}
            if explicit:
                msg["outcome"] = "need_human"
            args = dict(track_id=tid, run_id=run["run_id"], execution_id=run["execution_id"],
                        expected_version=ver, outcome="need_human", result_json=msg)
            rec = rt.task_record(**args)["data"]
            assert rec["consecutive_fail_count"] == 0
            ver = rec["version"]
            assert rt.task_record(**args)["data"]["idempotent_replay"]
            summary = http.get(url).json()["data"]["test_analysis"]
            assert summary["status"] == "need_human" and summary["last_error"] is None
            assert summary["questions"] == msg["questions"]
            board = http.get("/api/v1/board/stories").json()["data"]
            assert next(t["workflow"]["test"] for s in board for t in s["tracks"] if t["track_id"] == tid) == "need_human"


@pytest.mark.parametrize("mixed", [False, True], ids=["matched", "unresolved"])
def test_frozen_suite_rework_pg(live_pg_server, tmp_path, monkeypatch, mixed):
    """Use real gate rejection, modified Git tree, review and record transactions each time."""
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".sh"))
    root = tmp_path / "repos"
    repo = root / "born-repo"
    _init_git_repo(repo)
    rt = SpecHubBridgeRuntime(LocalBridgeConfig(server_url=live_pg_server, workspace_root=str(tmp_path / "ws"),
                                code_roots=[str(root)], pack_paths=[str(TONGBAN_PACK_DIR)]))
    http = httpx.Client(base_url=live_pg_server, timeout=10)
    tid, ver, dispatch = _advance_to_test_analysis(rt, http, "suite-mixed" if mixed else "suite-rework", "born-repo", prepare_branch=True)
    assert dispatch["work_brief"]["method"] == "test-analysis.initial"
    point = dict(id="P", rule="提交过滤", basis="req.md")
    cases = [dict(id=f"C{i}", point_ids=["P"], module="申报", category="正常流程", priority="P1", preconditions=[], input={}, steps=["提交"], title=f"场景{i}", expected=f"预期{i}") for i in range(40)]
    plan = dict(points=[point], cases=cases[:35])
    first = dispatch["execution_id"]
    assert rt.test_plan_save(run_token=dispatch["run_token"], plan=plan)["ok"]
    # Interrupted after generation. Switch to a fresh Run and recover without sending plan.
    ver = rt.task_record(track_id=tid, run_id=dispatch["run_id"], execution_id=first, expected_version=ver,
                         outcome="failed", result_json={"error": "interrupt"}, engine_session_id="ses_old")["data"]["version"]
    runs = []
    for n, (size, failed) in enumerate([(40, 5), (5, 1), (1, 0)]):
        d = rt.task_dispatch(track_id=tid, role="test-analysis", expected_version=ver, engine_session_id="ses_old",
                             scope={"mode": "initial", "selected_case_ids": ["fake"], "_test": {}})["data"]
        if mixed and n == 1:
            # Asking for clarification during a retest must preserve the last
            # verified ledger and the exact set of five cases on resume.
            rec = rt.task_record(track_id=tid, run_id=d["run_id"], execution_id=d["execution_id"],
                                 expected_version=d["track_version"], outcome="need_human",
                                 result_json={"questions": ["是否按受理日期过滤？"]})["data"]
            paused = http.get(f"/api/v1/tracks/{tid}").json()["data"]["test_analysis"]
            assert paused["status"] == "need_human" and paused["last_error"] is None
            assert paused["progress_execution_id"] == runs[-1]
            assert paused["progress"]["counts"]["MISMATCH"] == size
            assert paused["progress"]["counts"]["MATCH"] == 33
            d = rt.task_dispatch(track_id=tid, role="test-analysis", expected_version=rec["version"])["data"]
        assert d["session_policy"] == "new" and d["resume_engine_session_id"] is None
        tok, eid, scope = d["run_token"], d["execution_id"], d["scope"]
        runs.append(eid)
        assert scope["suite_version"] == first and scope["resume_plan"]
        assert scope["mode"] == ("retest" if n else "initial")
        assert scope["selected_case_ids"] == ([] if not n else [c["id"] for c in cases[-size:]])
        entry = Path(d["workspace_dir"]) / d["handoff_rel_path"]
        assert tok not in entry.read_text() and "rev ok" not in entry.read_text()
        assert json.loads(entry.read_text())["test"]["suite_version"] == first
        inspection = rt.task_inspect(run_token=tok)["data"]
        assert "test_analysis" not in inspection and "last_completed_run" not in inspection
        assert inspection["active_run"]["engine_session_id"] is None
        assert rt.git_review_snapshot(run_token=tok, view="files")["code"] == "TEST_PLAN_REQUIRED"
        saved = rt.test_plan_save(run_token=tok)["data"]
        chosen = saved["plan"]["cases"]
        assert len(chosen) == (size if n else 35)
        if n:
            assert rt.test_plan_save(run_token=tok, plan=plan)["code"] == "TEST_PLAN_CONFLICT"
            assert set(saved["locations"]) == set(scope["selected_case_ids"])
        snap = rt.git_review_snapshot(run_token=tok, view="files", suffix="Service.java")["data"]
        assert snap["total"] == 1 and "snapshots" not in snap
        if n:
            assert set(snap["retest_focus"]) == set(scope["selected_case_ids"])
            assert set(saved["previous_rule_codes"]) == set(scope["selected_case_ids"])
            for positions in snap["retest_focus"].values():
                assert positions[0]["file"] == "src/BornService.java"
                assert positions[0]["previous_lines"] == ["2-4"]
        selected = rt.spec_get_rules(run_token=tok)["data"]["rules"]
        ids = [c["id"] for c in cases[-size:]]
        bad = ids[len(ids)-failed:]
        updates = [dict(id=k, status="MISMATCH" if k in bad else "MATCH", inferred="核对提交逻辑",
                        evidence=[dict(repo="born-repo", file="src/BornService.java", lines=["2-4"])]) for k in ids]
        if mixed and not n:
            updates[0].update(status="NEEDS_CONFIRMATION", question="受理条件需要业务确认")
            updates[1].update(status="UNVERIFIED", retest="等待测试环境")
        result = dict(case_results=updates[:len(chosen)],
                      rules=[dict(rule_code=r["rule_code"], applicable=True, case_ids=ids) for r in selected],
                      findings=[dict(id="F", case_ids=bad, trigger="提交", impact="误提交", suggestion="过滤")] if bad else [])
        if not n:
            result["extra_cases"] = [{**c, **u} for c, u in zip(cases[35:], updates[35:])]
        if n == 1:
            for invalid in (updates[1:], updates + updates[:1], updates + [dict(updates[0], id="C0")],
                            [dict(updates[0], expected="变更"), *updates[1:]]):
                assert rt.test_report_render(run_token=tok, result=dict(result, case_results=invalid))["code"] == "TEST_SUITE_CONFLICT"
        if mixed:
            track_dir = Path(d["workspace_dir"]) / "tracks" / "backend"
            out = track_dir / "03-test" / eid
            local_receipt = track_dir / ".receipts" / f"{eid}.json"
            assert rt.test_finalize(run_token=tok)["code"] == "TEST_RESULT_REQUIRED"
            request = rt.api.request
            uploads = []

            def lose_ack(method, path, **kwargs):
                res = request(method, path, **kwargs)
                if method == "POST" and path.endswith("/artifacts"):
                    uploads.append(res["committed"])
                    if len(uploads) == 1:
                        raise BridgeError("OFFLINE_OR_TIMEOUT", "lost ack")
                return res

            with monkeypatch.context() as m:
                m.setattr(rt.api, "request", lose_ack)
                interrupted = rt.test_finalize(run_token=tok, result=result)
                assert interrupted.get("code") == "OFFLINE_OR_TIMEOUT", interrupted
                assert not local_receipt.exists()
                m.setattr(rt, "test_report_render", lambda **kwargs: pytest.fail("rendered twice"))
                assert rt.test_finalize(run_token=tok, result={})["code"] == "TEST_FINALIZE_CONFLICT"
                src = repo / "src" / "BornService.java"
                original = src.read_bytes()
                src.write_bytes(original + b"// drift\n")
                assert rt.test_finalize(run_token=tok)["code"] == "TEST_SNAPSHOT_STALE"
                src.write_bytes(original)
                html = out / "test-report.html"
                saved = html.read_bytes()
                html.write_text("tampered")
                assert rt.test_finalize(run_token=tok)["code"] == "TEST_ARTIFACT_CHANGED"
                html.write_bytes(saved)
                assert not local_receipt.exists()
                response = rt.test_finalize(run_token=tok)
                assert response["ok"], response
                assert response["data"]["receipt_ready"] and local_receipt.exists()
                assert "artifact_shas" not in response["data"] and "files" not in response["data"]
                assert rt.test_finalize(run_token=tok, result=result) == response
                assert len(uploads) == 3 and uploads[0] == uploads[1] == uploads[2]
            report = json.loads((out / ".finalize.json").read_text())["report"]
            report["files"] = {name: {"path": out / name} for name in report["artifact_shas"]}
        else:
            response = rt.test_report_render(run_token=tok, result=result)
            assert response["ok"], response
            report = response["data"]
        progress = report["progress"]
        assert progress["current_count"] == size and progress["historical_match"] == 40-size-(2 if mixed and n else 0)
        assert progress["counts"]["MATCH"] == 40-failed-(2 if mixed else 0) and report["executed_count"] == 0
        doc = json.loads(Path(report["files"]["test-result.json"]["path"]).read_text())
        assert len(doc["ledger"]) == 40 and len(doc["cases"]) == size
        assert doc["ledger"][0]["execution_id"] == runs[0]
        assert "累计符合" in Path(report["files"]["test-report.html"]["path"]).read_text()
        receipt = {k: report[k] for k in ("counts", "test_conclusion", "baseline", "depth", "artifact_shas", "code_tree_sha")}
        receipt.update(outcome="succeeded", execution_id=eid)
        files = [dict(rel_path=f"03-test/{eid}/{fn}", kind=fn.replace("-", "_").replace(".", "_"))
                 for fn in report["files"]]
        files.append(dict(rel_path=f".receipts/{eid}.json", kind="handoff_json", content=json.dumps(receipt)))
        if not mixed:
            assert rt.artifact_commit(run_token=tok, files=files)["ok"]
        if n == 1:
            wrong = rt.task_record(track_id=tid, run_id=d["run_id"], execution_id=eid, expected_version=d["track_version"],
                                   outcome="succeeded", result_json=dict(receipt, suite_version="superseded"))
            assert not wrong["ok"] and wrong["code"] == "TEST_BASELINE_MISMATCH"
        rec = rt.task_record(track_id=tid, run_id=d["run_id"], execution_id=eid, expected_version=d["track_version"],
                             outcome="succeeded")
        assert rec["ok"], rec
        ver = rec["data"]["version"]
        again = http.post(f"/api/v1/tracks/{tid}/record", json=dict(
            run_id=d["run_id"], execution_id=eid, expected_version=d["track_version"],
            outcome="succeeded", result_json=receipt))
        assert again.json()["data"]["idempotent_replay"] and again.json()["data"]["version"] == ver
        board = http.get("/api/v1/board/stories").json()["data"]
        flow = next(t["workflow"] for s in board for t in s["tracks"] if t["track_id"] == tid)
        assert flow["test"] == "completed" and flow["test_conclusion"] == ("MISMATCH" if failed else "MATCH")
        assert flow["test_progress"] == progress and flow["progress_execution_id"] == eid
        assert flow["test_mode"] == ("retest" if n else "initial")
        gate = rt.gate_request(track_id=tid, gate_type="confirm_code", expected_version=ver, summary="返工", payload={})["data"]
        q = http.get(f"/api/v1/tracks/{tid}/quality/{gate['gate_id']}").json()["data"]
        assert q["snapshot"]["counts"]["MATCH"] == size - failed - (2 if mixed and not n else 0)
        assert q["snapshot"]["finding_count"] == int(bool(failed))
        if not failed:
            summary = http.get(f"/api/v1/tracks/{tid}").json()["data"]["pending_gate"]["payload"]["test_analysis_summary"]
            assert summary["conclusion"] == "MATCH" and summary["counts"]["MATCH"] == 1
            assert summary["progress"]["counts"]["MATCH"] == (38 if mixed else 40)
            assert summary["progress"]["counts"]["NEEDS_CONFIRMATION"] == int(mixed)
            assert summary["progress"]["counts"]["UNVERIFIED"] == int(mixed)
            blocked = http.post(f"/api/v1/tracks/{tid}/test-analysis/action",
                                json=dict(action="rerun", expected_version=gate["track_version"], policy="full"))
            assert blocked.status_code == 409 and "TEST_QUEUE_EMPTY" in blocked.text
        targeted = mixed and not n
        if targeted:
            issue = next(i for i in q["snapshot"]["issues"] if i["kind"] == "deviation")
            url = f"/api/v1/gates/{gate['gate_id']}/confirm"
            body = dict(decision="reject", comment="修改公共方法", payload_sha256=gate["payload_sha256"],
                        options=dict(quality_sha="unrelated", quality=[dict(id=issue["id"], action="fix")]))
            assert http.post(url, json=body).status_code == 409
            body["options"]["quality_sha"] = q["summary"]["sha256"]
            ver = http.post(url, json=body).json()["data"]["track_version"]
            assert http.post(url, json=body).json()["data"]["track_version"] == ver
        else:
            ver = rt.gate_confirm(gate_id=gate["gate_id"], decision="reject", comment="修改公共方法",
                                  payload_sha256=gate["payload_sha256"])["data"]["track_version"]
        dev = legacy_dispatch(rt, track_id=tid, role="development", expected_version=ver)["data"]
        assert rt.test_finalize(run_token=dev["run_token"])["code"] == "ROLE_FORBIDDEN"
        handoff = json.loads((Path(dev["workspace_dir"]) / dev["handoff_rel_path"]).read_text())
        if targeted:
            assert handoff["fixes"][0]["id"] == issue["id"] and not handoff["sources"]
            assert handoff["fixes"][0]["targets"][0]["cases"] == bad
        else:
            assert handoff["sources"]["test-analysis"]["mismatches"] == bad
            assert handoff["sources"]["test-analysis"]["receipt_available"]
        assert handoff["decisions"][0]["comment"] == "修改公共方法"
        source = repo / "src" / "BornService.java"
        source.write_text(source.read_text() + f"// rework {n}\n")
        rules = rt.spec_get_rules(run_token=dev["run_token"])["data"]["rules"]
        rt.spec_lint_files(run_token=dev["run_token"], ack_spec_bundle_id=dev["spec_bundle_id"])
        compliance = [dict(rule_code=r["rule_code"], status="compliant", evidence=[dict(file="src/BornService.java", line=3)]) for r in rules]
        ver = rt.task_record(track_id=tid, run_id=dev["run_id"], execution_id=dev["execution_id"],
                             expected_version=dev["track_version"], outcome="succeeded",
                             result_json=dict(spec_compliance=compliance))["data"]["version"]
        review = legacy_dispatch(rt, track_id=tid, role="code-review", expected_version=ver)["data"]
        if targeted:
            scoped = json.loads((Path(review["workspace_dir"]) / review["handoff_rel_path"]).read_text())
            assert "fixes" not in scoped and not scoped["sources"]
            assert "born-repo/src/BornService.java" in scoped["review_delta"]
        if not n:
            unchanged = source.read_text()
            source.write_text(unchanged + "// changed during review")
            stale = rt.task_record(track_id=tid, run_id=review["run_id"], execution_id=review["execution_id"],
                                   expected_version=review["track_version"], outcome="succeeded",
                                   result_json=dict(review_conclusion="评审通过"))
            assert stale["code"] == "REVIEW_SNAPSHOT_STALE"
            source.write_text(unchanged)
        recorded = rt.task_record(track_id=tid, run_id=review["run_id"], execution_id=review["execution_id"],
                                  expected_version=review["track_version"], outcome="succeeded",
                                  result_json=dict(review_conclusion="评审通过"))["data"]
        assert recorded["next_stage"] == ("TEST_ANALYSIS_RUNNING" if failed else "CODE_CONFIRMING")
        ver = recorded["version"]
    assert recorded["test_analysis_decision"]["depth"] == "skip"
    board = http.get("/api/v1/board/stories").json()["data"]
    final = next(t["workflow"] for s in board for t in s["tracks"] if t["track_id"] == tid)
    assert final["test"] == "no_retest"
    assert final["test_progress"]["counts"]["MATCH"] == (38 if mixed else 40)
    assert len(set(runs + [first])) == 4


def test_dispatch_workspace_and_watcher_failures(live_pg_server, tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".sh"))
    root = tmp_path / "repos"
    _init_git_repo(root / "born-repo")
    rt = SpecHubBridgeRuntime(LocalBridgeConfig(
        server_url=live_pg_server, workspace_root=str(tmp_path / "ws"),
        code_roots=[str(root)], pack_paths=[str(TONGBAN_PACK_DIR)],
    ))
    with httpx.Client(base_url=live_pg_server, timeout=10) as http:
        tid, ver, run = _advance_to_test_analysis(rt, http, "dispatch-preflight", "born-repo")
        version = rt.task_record(track_id=tid, run_id=run["run_id"], execution_id=run["execution_id"],
                                 expected_version=ver, outcome="failed", result_json={"error": "interrupted"})["data"]["version"]

        def unavailable(*args, **kwargs):
            raise OSError("workspace unavailable")

        def locked():
            raise sqlite3.OperationalError("outbox unavailable")

        def dispatch():
            return rt.task_dispatch(track_id=tid, role="test-analysis", expected_version=version)

        with monkeypatch.context() as m:
            m.setattr(rt.store, "get_workspace_dir", unavailable)
            assert dispatch()["code"] == "WORKSPACE_NOT_READY"
        with monkeypatch.context() as m:
            m.setattr("spechub_bridge.server.tempfile.NamedTemporaryFile", unavailable)
            assert dispatch()["code"] == "WORKSPACE_NOT_READY"
        state = http.get(f"/api/v1/tracks/{tid}").json()["data"]
        assert state["active_run"] is None and state["track"]["version"] == version
        assert state["track"]["consecutive_fail_count"] == 1

        with monkeypatch.context() as m:
            m.setattr(rt, "_cfg_from_disk", True)
            m.setattr(rt, "_foreground_v1", False)
            m.setattr(rt, "_maybe_reload_config", lambda: None)
            m.setattr(rt, "_check_and_bind_orchestrator_session", lambda *a, **kw: ("demo", "demo"))
            m.setattr("spechub_bridge.server.discover_opencode_url", lambda *_: "")
            m.setattr(rt.store, "drain_outbox", locked)
            m.setattr(rt.wake_watcher, "start_receipt_backfill", unavailable)
            result = dispatch()
        assert result["ok"] and result["data"]["receipt_watch_warning"]
        state = http.get(f"/api/v1/tracks/{tid}").json()["data"]
        assert state["active_run"]["execution_id"] == result["data"]["execution_id"]
        assert state["track"]["version"] == version + 1


@pytest.mark.parametrize("changed", [True, False])
def test_quality_cross_check_and_manual_exclusion_pg(live_pg_server, tmp_path, monkeypatch, changed):
    """One dismissed failure and one targeted repair, isolated DB + real Bridge + Git."""
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".sh"))
    root = tmp_path / "repos"
    repo = root / "born-repo"
    _init_git_repo(repo)
    rt = SpecHubBridgeRuntime(LocalBridgeConfig(server_url=live_pg_server, workspace_root=str(tmp_path / "ws"),
                                code_roots=[str(root)], pack_paths=[str(TONGBAN_PACK_DIR)]))
    http = httpx.Client(base_url=live_pg_server, timeout=10)
    tid, ver, run = _advance_to_test_analysis(rt, http, "quality-retest", "born-repo", prepare_branch=True)
    tok = run["run_token"]
    cases = [dict(id="C1", check_id="apply.create", module="申报", category="正常流程", priority="P1", preconditions=[], input={}, steps=["提交"], title="首次提交", expected="正常", point_ids=["P1"]),
             dict(id="C2", module="申报", category="正常流程", priority="P1", preconditions=[], input={}, steps=["提交"], title="重新提交", expected="正常", point_ids=["P2"])]
    plan = dict(points=[dict(id="P1", rule="首次提交", basis="req"), dict(id="P2", rule="重提", basis="req")],
                cases=cases)
    invalid = rt.test_plan_save(run_token=tok, plan=dict(plan, cases=[dict(cases[0], expected="", check_id="unknown"), cases[1]]))
    assert invalid["code"] == "INVALID_TEST_PLAN" and len(invalid["details"]["errors"]) >= 2
    patch = dict(draft_id=invalid["details"]["draft_id"], cases=[dict(id="C1", expected="正常", check_id="apply.create")])
    saved = rt.test_plan_save(run_token=tok, plan=patch)
    assert saved["ok"] and saved["data"]["case_count"] == 2, saved
    assert rt.git_review_snapshot(run_token=tok)["ok"]
    rules = rt.spec_get_rules(run_token=tok)["data"]["rules"]
    result = dict(case_results=[dict(id=c["id"], status="MISMATCH", inferred="待修正",
                  evidence=[dict(repo="born-repo", file="src/BornService.java", lines=["2-3"])]) for c in cases],
                  rules=[dict(rule_code=r["rule_code"], applicable=True, case_ids=["C1", "C2"]) for r in rules],
                  findings=[dict(id="F"+c["id"], case_ids=[c["id"]], trigger=c["title"], impact="影响", suggestion="检查")
                            for c in cases])
    broken = dict(result, case_results=[dict(result["case_results"][0], evidence=[]), result["case_results"][1]],
                  rules=["bad"])
    rejected = rt.test_finalize(run_token=tok, result=broken)
    assert not rejected["ok"] and len(rejected["details"]["errors"]) >= 2, rejected
    done = rt.test_finalize(run_token=tok, result=dict(draft_id=rejected["details"]["draft_id"],
                            case_results=[result["case_results"][0]], rules=result["rules"]))
    assert done["ok"], done
    rec = rt.task_record(track_id=tid, run_id=run["run_id"], execution_id=run["execution_id"],
                         expected_version=ver, outcome="succeeded")
    assert rec["ok"], rec
    gate = rt.gate_request(track_id=tid, gate_type="confirm_code", expected_version=rec["data"]["version"],
                           summary="确认", payload={})["data"]
    url = f"/api/v1/tracks/{tid}/quality/{gate['gate_id']}"
    report = http.get(url).json()["data"]
    assert report["summary"]["conflicts"] == 1 and report["summary"]["retest"] == 2
    assert len(report["snapshot"]["issues"]) == 2
    choices = [dict(id=i["id"], action="false_positive" if i["conflict"] else "fix",
                    reason="统一处理" if i["conflict"] else "重提需调整") for i in report["snapshot"]["issues"]]
    if not changed:
        assert "repo" in report["scopes"]
        ref = report["snapshot"]["candidates"][0]
        next(r for r in choices if r["action"]=="false_positive")["knowledge"] = dict(
            scope="repo", repo=ref["repo"], file=ref["path"], line=ref["line"], sha256=ref["sha256"],
            condition="仅首次提交", basis="公共服务已处理", rule_code="APPLY")
    response = http.post(f"/api/v1/gates/{gate['gate_id']}/confirm", headers={"sec-fetch-site":"same-origin"}, json=dict(
        decision="reject", comment="修正重提", payload_sha256=gate["payload_sha256"],
        options=dict(quality_sha=report["summary"]["sha256"], quality=choices)))
    assert response.status_code == 200, response.text
    revised = http.get(url).json()["data"]
    assert revised["summary"]["retest"] == 1 and revised["snapshot"]["totals"]["MISMATCH"] == 2
    dev = legacy_dispatch(rt, track_id=tid, role="development", expected_version=response.json()["data"]["track_version"])["data"]
    handoff = json.loads((Path(dev["workspace_dir"]) / dev["handoff_rel_path"]).read_text())
    assert len(handoff["fixes"]) == 1 and handoff["fixes"][0]["targets"][0]["cases"] == ["C2"]
    source = repo / "src" / "BornService.java"
    if changed:
        source.write_text(source.read_text() + "// new submission\n")
    else:
        cap = handoff["capabilities"][0]
        assert cap["local"] == "verified"
        revoked = http.post(f"/api/v1/quality/capabilities/{cap['id']}/revoke", headers={"sec-fetch-site":"same-origin"})
        assert revoked.status_code == 200 and not http.get(url).json()["data"]["capabilities"]
    rules = rt.spec_get_rules(run_token=dev["run_token"])["data"]["rules"]
    rt.spec_lint_files(run_token=dev["run_token"], ack_spec_bundle_id=dev["spec_bundle_id"])
    compliance = [dict(rule_code=r["rule_code"], status="compliant", evidence=[dict(file="src/BornService.java", line=3)])
                  for r in rules]
    ver = rt.task_record(track_id=tid, run_id=dev["run_id"], execution_id=dev["execution_id"],
                         expected_version=dev["track_version"], outcome="succeeded",
                         result_json=dict(spec_compliance=compliance))["data"]["version"]
    if not changed:
        next_gate = rt.gate_request(track_id=tid, gate_type="confirm_code", expected_version=ver,
                                    summary="未发生变更", payload={})["data"]
        again = http.get(f"/api/v1/tracks/{tid}/quality/{next_gate['gate_id']}").json()["data"]
        assert again["snapshot"]["no_change"] and len(again["history"]) == 2
        return
    review = legacy_dispatch(rt, track_id=tid, role="code-review", expected_version=ver)["data"]
    record = rt.task_record(track_id=tid, run_id=review["run_id"], execution_id=review["execution_id"],
                            expected_version=review["track_version"], outcome="succeeded",
                            result_json=dict(review_conclusion="评审通过"))["data"]
    retest = rt.task_dispatch(track_id=tid, role="test-analysis", expected_version=record["version"])["data"]
    assert retest["scope"]["selected_case_ids"] == ["C2"]
    assert rt.test_plan_save(run_token=retest["run_token"])["data"]["case_count"] == 1
    token = retest["run_token"]
    assert rt.git_review_snapshot(run_token=token)["ok"]
    rules = rt.spec_get_rules(run_token=token)["data"]["rules"]
    only = dict(case_results=[dict(id="C2", status="MATCH", inferred="已整改",
        evidence=[dict(repo="born-repo", file="src/BornService.java", lines=["2-3"])])],
        rules=[dict(rule_code=r["rule_code"], applicable=True, case_ids=["C2"]) for r in rules], findings=[])
    assert rt.test_finalize(run_token=token, result=only)["ok"]
    recorded = rt.task_record(track_id=tid, run_id=retest["run_id"], execution_id=retest["execution_id"],
                              expected_version=retest["track_version"], outcome="succeeded")
    last_gate = rt.gate_request(track_id=tid, gate_type="confirm_code", expected_version=recorded["data"]["version"],
                                summary="待确认", payload={})["data"]
    final = http.get(f"/api/v1/tracks/{tid}/quality/{last_gate['gate_id']}").json()["data"]
    assert final["summary"]["retest"] == 0 and final["summary"]["counts"]["MISMATCH"] == 1
    blocked = http.post(f"/api/v1/tracks/{tid}/test-analysis/action",
                        json=dict(action="rerun", expected_version=last_gate["track_version"], policy="full"))
    assert blocked.status_code == 409 and "TEST_QUEUE_EMPTY" in blocked.text
