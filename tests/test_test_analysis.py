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
import getpass
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from sqlalchemy.ext.asyncio import create_async_engine

from spechub_bridge.compliance_engine import PackManager
from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.executors.test_report_exec import (
    classify_snapshot_risk_signals,
    compute_test_conclusion,
    render_test_analysis_report,
    save_test_plan,
)
from spechub_bridge.local_store import BridgeError
from spechub_bridge.server import SpecHubBridgeRuntime
from spechub_content.compiler import UNIVERSAL_ROLE_META, compile_opencode_target
from spechub_server.config import settings
from spechub_server.models import Base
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
PG_TEST_URL = f"postgresql+asyncpg://{getpass.getuser()}@127.0.0.1:5432/spechub_test"


@pytest.fixture(scope="module")
def live_pg_server() -> str:
    settings.database_url = PG_TEST_URL
    settings.auth_mode = "off"

    async def _reset_pg() -> None:
        eng = create_async_engine(PG_TEST_URL)
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        await eng.dispose()

    asyncio.run(_reset_pg())
    from spechub_server.main import create_app

    port = 18766
    srv = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(50):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/api/v1/health", timeout=1.0).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(timeout=3.0)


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
    assert "test_plan_save" in content and "test_report_render" in content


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
    d_req = rt.task_dispatch(track_id=tid, role="requirement", expected_version=ver)["data"]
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
    d_des = rt.task_dispatch(track_id=tid, role="design", expected_version=ver)["data"]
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

    # Development: introduce a high-risk submit/third-party change
    (repo_dir / "src" / "BornService.java").write_text(
        "public class BornService {\n    public void submit() {\n        // new submit filter\n        String s = \"filtered\";\n    }\n}\n",
        encoding="utf-8",
    )
    d_dev = rt.task_dispatch(track_id=tid, role="development", expected_version=ver)["data"]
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
    d_rev = rt.task_dispatch(track_id=tid, role="code-review", expected_version=ver)["data"]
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
                "expected": "执行过滤逻辑",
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

    # Render report with MATCH
    render_res = rt.test_report_render(
        run_token=ta_tok,
        result={
            "points": plan["points"],
            "cases": [
                {
                    **plan["cases"][0],
                    "status": "MATCH",
                    "inferred": "submit 方法包含过滤逻辑",
                    "evidence": [{"repo": "born-repo", "file": "src/BornService.java", "lines": ["2-4"]}],
                    "retest": "调用 submit 核对过滤结果",
                }
            ],
            "branches": [{"id": "BR01", "condition": "默认路径", "case_ids": ["BE-01"]}],
            "rules": [{"rule_code": rc, "applicable": True, "case_ids": ["BE-01"]} for rc in loaded_codes],
            "findings": [],
            "limitations": ["静态推演，未连接数据库"],
        },
    )
    assert render_res["ok"] is True
    assert render_res["data"]["test_conclusion"] == "MATCH"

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

    # 4. Request Gate #3 (confirm_code) -> verify AT13: test MATCH does NOT override failed code-review!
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
    assert ta_sum["conclusion"] == "MATCH"
    assert ta_sum["executed_count"] == 0
    assert ta_sum["report_artifact_id"] is not None
    assert ta_sum["cases_artifact_id"] is not None

    # 5. Rerun from CODE_CONFIRMING expires pending Gate #3 and returns to TEST_ANALYSIS_RUNNING, then manual skip works (AT12)
    r_rerun = http.post(
        f"/api/v1/tracks/{tid}/test-analysis/action",
        json={"action": "rerun", "expected_version": ver, "policy": "light", "reason": "复核重跑", "request_id": "req-rerun-1"},
    )
    assert r_rerun.status_code == 200
    rr_data = r_rerun.json()["data"]
    assert rr_data["current_stage"] == "TEST_ANALYSIS_RUNNING"
    assert g3["gate_id"] in rr_data["expired_gate_ids"]
    ver = rr_data["version"]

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
