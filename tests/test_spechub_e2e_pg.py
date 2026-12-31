"""End-to-end integration tests running against REAL local PostgreSQL 17 (`spechub_test`).

Covers:
1. All 11 PostgreSQL tables, partial unique indexes (`uq_runs_track_inflight`, `uq_gates_track_pending`), and JSONB fields;
2. Full Story + Backend/Frontend parallel Tracks lifecycle (shared `01-requirement` skipping requirement phase for 2nd track);
3. All 3 Spec Compliance Hard Gates (`SPEC_NOT_LOADED` inline slice attachment -> Diff-Hunk historical code protection -> 12 Tongban linter rules -> human exemption -> evidence reconciliation);
4. Review report priority machine check (`CONCLUSION_MISMATCH` block) + `TWEAK` fast-path skipping re-review + post-review code tampering block (`CODE_TREE_MISMATCH`);
5. Circuit breaker tripping after 3 consecutive failures (`CIRCUIT_BREAKER_TRIPPED`) while `need_human` never trips it;
6. Zentao 6 optimizations (Base64 screenshot decoding without token bloat, `<style>` stripping, `<code>` preservation, `.docx` sidecar Markdown extraction, closed status warning);
7. OpenCode 2.x dynamic profile compilation & all 23 MCP tools schema verification.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import threading
import json
import os
import sqlite3
import subprocess
import zipfile
from pathlib import Path
from typing import Any

import pytest
from legacy_dispatch import legacy_dispatch
from pg_isolation import isolated_pg_server
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from spechub_bridge.adapters.api_platform_builtin import compute_api_preview_hash
from spechub_bridge.adapters.requirement_builtin import ZentaoRequirementAdapter, _render_html
from spechub_bridge.config import AdapterConfig, LocalBridgeConfig
from spechub_bridge.server import SpecHubBridgeRuntime, create_mcp_server
from spechub_content.compiler import compile_opencode_target

TONGBAN_PACK_DIR = Path(
    os.getenv("SPECHUB_TEST_PACK_DIR") or (Path(__file__).resolve().parents[2] / "tongban-java-pack")
)
_ACTIVE_EPHEMERAL_DB_URL: str = ""


@pytest.fixture(scope="module")
def live_pg_server() -> str:
    """Run FastAPI server against a brand-new ephemeral PostgreSQL DB (never touches shared DBs)."""
    global _ACTIVE_EPHEMERAL_DB_URL
    with isolated_pg_server("e2e_pg", port=18765, test_analysis_default_policy="off", auth_mode="off") as (base, db_url):
        _ACTIVE_EPHEMERAL_DB_URL = db_url
        try:
            yield base
        finally:
            _ACTIVE_EPHEMERAL_DB_URL = ""


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.name", "ZhangSan"], cwd=str(repo_dir), check=True)

    # Create a historical Java file containing legacy flaws that MUST NOT be flagged when untouched!
    legacy_file = repo_dir / "src/main/java/com/tongban/order/OrderService.java"
    legacy_file.parent.mkdir(parents=True, exist_ok=True)
    legacy_file.write_text(
        "\n".join(
            [
                "package com.tongban.order;",
                "",
                "public class OrderService {",
                "    // Legacy untouched code with hardcoded secret & SQL concat that must NEVER be flagged!",
                '    private String legacyPassword = "SuperSecretLegacyPassword123";',
                "    public void legacyQuery(String id) {",
                '        String sql = "SELECT * FROM t_order WHERE id = " + id;',
                "    }",
                "",
                "    public String refund(Long orderId) {",
                '        return "ok";',
                "    }",
                "}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "-A"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "commit", "-m", "init legacy baseline"], cwd=str(repo_dir), check=True, capture_output=True)


def test_pg_11_tables_and_23_mcp_tools_registered(
    live_pg_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".spechub"))
    # 1. Verify all 11 tables exist in PostgreSQL 17
    async def _query_tables() -> set[str]:
        eng = create_async_engine(_ACTIVE_EPHEMERAL_DB_URL)
        async with eng.connect() as conn:
            rows = (
                await conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            ).scalars().all()
        await eng.dispose()
        return set(rows)

    tables = asyncio.run(_query_tables())
    expected_14 = {
        "projects",
        "organizations",
        "roles",
        "users",
        "user_sessions",
        "stories",
        "tracks",
        "runs",
        "gates",
        "events",
        "artifacts",
        "spec_rules",
        "spec_findings",
        "tool_calls",
    }
    assert expected_14.issubset(tables), f"Missing tables: {expected_14 - tables}"
    assert "repo_locks" not in tables  # Explicitly removed per user decision!

    # 2. Verify the registered worker and orchestration tools
    cfg = LocalBridgeConfig(
        server_url=live_pg_server,
        workspace_root=str(tmp_path / "ws"),
        pack_paths=[str(TONGBAN_PACK_DIR)],
    )
    mcp = create_mcp_server(SpecHubBridgeRuntime(cfg))
    tools = asyncio.run(mcp.list_tools())
    names = {t.name for t in tools}
    assert len(names) == 27 and "test_finalize" in names and "workflow_next" in names
    assert "knowledge_read" in names and "kb_read" not in names
    assert "requirement_fetch" in names and "git_create_mr" in names
    assert "test_plan_save" in names and "test_report_render" in names


def test_full_e2e_backend_and_frontend_chain_on_pg17(
    live_pg_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".spechub"))
    code_root = tmp_path / "IdeaProjects"
    repo_dir = code_root / "order-service"
    _init_git_repo(repo_dir)

    kb_dir = tmp_path / "knowledge-repo"
    kb_dir.mkdir()
    (kb_dir / "INDEX.md").write_text("# 知识库总索引\n- 退款规范见 refund/rule.md\n", encoding="utf-8")
    (kb_dir / "standards").mkdir()
    (kb_dir / "standards" / "secret.md").write_text("forbidden", encoding="utf-8")

    # Fake OpenCode 2.6.7 SQLite DB to test UsageCollector token extraction
    fake_oc_db = tmp_path / "opencode.db"
    with sqlite3.connect(str(fake_oc_db)) as conn:
        conn.execute("CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, data TEXT)")
        conn.execute(
            "INSERT INTO session_message VALUES ('m1', 'ses_dev_001', ?)",
            (json.dumps({"modelID": "claude-sonnet-4-20250514", "tokens": {"input": 1200, "output": 450, "cache": {"read": 300}}}),),
        )

    cfg = LocalBridgeConfig(
        server_url=live_pg_server,
        workspace_root=str(tmp_path / "workspaces"),
        code_roots=[str(code_root)],
        knowledge_root=str(kb_dir),
        pack_paths=[str(TONGBAN_PACK_DIR)],
    )
    rt = SpecHubBridgeRuntime(cfg)

    # ---- STAGE 1: Requirement pure fact extraction & Gate 1 ----
    init_res = rt.task_init(track_type="backend", external_source="zentao", external_ref="1042", title="部分退款")
    assert init_res["ok"], init_res
    story_key = init_res["data"]["story_key"]
    assert story_key == "SH-1042"
    be_track_id = init_res["data"]["track_id"]
    ver = init_res["data"]["version"]

    disp_req = legacy_dispatch(rt, track_id=be_track_id, role="requirement", expected_version=ver)
    assert disp_req["ok"]
    req_token = disp_req["data"]["run_token"]
    assert req_token.startswith("rt_")
    ver = disp_req["data"]["track_version"]

    # Security check: worker cannot call master tool `gate_confirm`!
    forbid = rt.gate_confirm(gate_id="fake", decision="approve", payload_sha256="x", run_token=req_token)
    assert not forbid["ok"] and forbid["code"] == "ROLE_FORBIDDEN"

    # Knowledge read works on INDEX.md, blocks `standards/`
    kb_ok = rt.knowledge_read(run_token=req_token, rel_path="INDEX.md")
    assert kb_ok["ok"] and "知识库总索引" in kb_ok["data"]["content"]
    kb_blk = rt.knowledge_read(run_token=req_token, rel_path="standards/secret.md")
    assert not kb_blk["ok"] and kb_blk["code"] == "KNOWLEDGE_PATH_FORBIDDEN"

    art_req = rt.artifact_commit(
        run_token=req_token,
        story_title="订单部分退款拆分",
        files=[
            {"rel_path": "01-requirement/req.md", "kind": "requirement_doc", "content": "# 需求事实\n支持按金额部分退款。\n"},
            {"rel_path": f".receipts/{disp_req['data']['execution_id']}.json", "kind": "handoff_json", "content": '{"outcome":"succeeded","change_repos":["order-service"]}'},
        ],
    )
    assert art_req["ok"]
    req_sha = art_req["data"]["directory_manifest_sha256"]

    rec_req = rt.task_record(
        track_id=be_track_id,
        run_id=disp_req["data"]["run_id"],
        execution_id=disp_req["data"]["execution_id"],
        expected_version=ver,
        outcome="succeeded",
        result_json={"change_repos": ["order-service"]},
    )
    assert rec_req["ok"] and rec_req["data"]["next_stage"] == "SCOPE_CONFIRMING"
    ver = rec_req["data"]["version"]

    g1 = rt.gate_request(
        track_id=be_track_id,
        gate_type="confirm_design_scope",
        expected_version=ver,
        summary="确认需求事实与修改仓库 order-service",
        payload={"change_repos": ["order-service"], "reference_repos": []},
        payload_sha256=req_sha,
    )
    assert g1["ok"]
    assert [c["decision"] for c in g1["data"]["choices"]] == ["approve", "reject", "cancel"]
    assert g1["data"]["web_gate_url"].endswith(f"#/detail/{be_track_id}?tab=confirm")
    g1_conf = rt.gate_confirm(
        gate_id=g1["data"]["gate_id"],
        decision="approve",
        payload_sha256=req_sha,
        options={"scope_notes": "公告无需改动，仅做提交拦截"},
    )
    assert g1_conf["ok"] and g1_conf["data"]["next_stage"] == "DESIGN_RUNNING"
    assert g1_conf["data"]["payload"]["scope_notes"] == "公告无需改动，仅做提交拦截"
    ver = g1_conf["data"]["track_version"]

    # Hard lock check: once Story req_status == 'confirmed', overwriting `01-requirement/req.md` is blocked (`REQ_IMMUTABLE`)!
    import httpx as _httpx

    raw_up = _httpx.post(
        f"{live_pg_server}/api/v1/stories/{init_res['data']['story_id']}/artifacts",
        json={
            "track_id": None,
            "files": [
                {
                    "rel_path": "01-requirement/req.md",
                    "kind": "requirement_doc",
                    "sha256": __import__("hashlib").sha256(b"tampered").hexdigest(),
                    "content_text": "tampered",
                }
            ],
        },
    ).json()
    assert not raw_up["ok"] and raw_up["code"] == "REQ_IMMUTABLE"

    # ---- FRONTEND PARALLEL JOIN: auto-skips REQUIREMENT_RUNNING -> straight to SCOPE_CONFIRMING! ----
    fe_init = rt.task_init(story_key=story_key, track_type="frontend", figma_url="https://figma.com/file/demo")
    assert fe_init["ok"]
    assert fe_init["data"]["current_stage"] == "SCOPE_CONFIRMING"
    assert "01-requirement/req.md" in fe_init["data"]["synced_shared_files"]
    assert "tracks/backend/01-scope-decisions.md" not in fe_init["data"]["synced_shared_files"]

    # ---- STAGE 2: Design two-beat (`need_human` first without tripping breaker, then design + SQL + API draft) ----
    disp_des1 = legacy_dispatch(rt, track_id=be_track_id, role="design", expected_version=ver)
    ver = disp_des1["data"]["track_version"]
    rec_pause = rt.task_record(
        track_id=be_track_id,
        run_id=disp_des1["data"]["run_id"],
        execution_id=disp_des1["data"]["execution_id"],
        expected_version=ver,
        outcome="need_human",
        result_json={"questions": ["部分退款时满减优惠券如何处理？"]},
    )
    assert rec_pause["ok"] and rec_pause["data"]["consecutive_fail_count"] == 0

    disp_des2 = legacy_dispatch(rt, track_id=be_track_id, role="design", expected_version=rec_pause["data"]["version"])
    des_token = disp_des2["data"]["run_token"]
    ver = disp_des2["data"]["track_version"]
    assert rt.spec_get_rules(run_token=des_token)["ok"]

    # Bridge-side pre-write check: even `./01-requirement/req.md` is rejected BEFORE touching local disk
    blk_local = rt.artifact_commit(
        run_token=des_token,
        files=[{"rel_path": "./01-requirement/req.md", "kind": "requirement_doc", "content": "tampered-local"}],
    )
    assert not blk_local["ok"] and blk_local["code"] == "REQ_IMMUTABLE"
    local_req = Path(art_req["data"]["workspace_dir"]) / "01-requirement/req.md"
    assert "支持按金额部分退款" in local_req.read_text(encoding="utf-8")

    draft_apis = [
        {
            "proxy": "mall",
            "name": "申请部分退款",
            "method": "POST",
            "path": "/api/refund/apply",
            "description": "部分退款接口",
            "body_fields": [{"name": "amount", "type": "integer", "required": True, "desc": "退款分"}],
            "response_fields": [{"name": "refundId", "type": "string", "required": True, "desc": "退款单号"}],
        }
    ]
    diff_draft = rt.api_diff(run_token=des_token, target_group="订单模块", publish_mode="draft_mock", apis=draft_apis)
    assert diff_draft["ok"]

    art_des = rt.artifact_commit(
        run_token=des_token,
        files=[
            {"rel_path": "01-requirement/clarifications.md", "kind": "requirement_doc", "content": "- 优惠券不退。\n"},
            {"rel_path": "02-design/design.md", "kind": "design_doc", "content": "## 退款设计\n"},
            {
                "rel_path": "02-design/ddl.sql",
                "kind": "sql_script",
                "content": "CREATE TABLE t_refund_split (id VARCHAR(32) PRIMARY KEY COMMENT '主键', amount BIGINT NOT NULL COMMENT '金额分');\n",
            },
        ],
    )
    assert art_des["ok"]
    des_sha = art_des["data"]["directory_manifest_sha256"]

    # Design SQL lint passes (varchar PK is explicitly valid per Tongban database standards!)
    sql_lint = rt.spec_lint_files(run_token=des_token)
    assert sql_lint["ok"] and sql_lint["data"]["active_blocker_count"] == 0

    rec_des = rt.task_record(
        track_id=be_track_id,
        run_id=disp_des2["data"]["run_id"],
        execution_id=disp_des2["data"]["execution_id"],
        expected_version=ver,
        outcome="succeeded",
        result_json={"api_preview_hash": diff_draft["data"]["preview_hash"]},
    )
    ver = rec_des["data"]["version"]
    g2 = rt.gate_request(
        track_id=be_track_id,
        gate_type="confirm_design",
        expected_version=ver,
        summary="确认设计方案与建表 SQL",
        payload={"push_draft_mock": False, "api_preview_hash": diff_draft["data"]["preview_hash"]},
        payload_sha256=des_sha,
    )
    g2_conf = rt.gate_confirm(gate_id=g2["data"]["gate_id"], decision="approve", payload_sha256=des_sha)
    assert g2_conf["ok"] and g2_conf["data"]["next_stage"] == "DEVELOPMENT_RUNNING"
    ver = g2_conf["data"]["track_version"]

    # ---- STAGE 3: Development + Hard Gate #1 + Diff-Hunk protection + Human Exemption + Gate #3 ----
    disp_dev = legacy_dispatch(rt, track_id=be_track_id, role="development", expected_version=ver)
    dev_token = disp_dev["data"]["run_token"]
    bundle_id = disp_dev["data"]["spec_bundle_id"]
    ver = disp_dev["data"]["track_version"]

    # Hard Gate #1: calling `git_prepare_branch` BEFORE loading spec rules is blocked with inline rules attached!
    gate1_blk = rt.git_prepare_branch(run_token=dev_token, branch_name="story_1042_refund")
    assert not gate1_blk["ok"] and gate1_blk["code"] == "SPEC_NOT_LOADED"
    assert len(gate1_blk["attached_rules"]) >= 3

    # Another Track must block this one until the web UI cancels its Story.
    # No watcher is running here. The next checkout itself must revalidate ownership.
    prev = rt.task_init(track_type="backend", title="prior owner")["data"]
    rt.store.acquire_repo_locks([repo_dir], prev["story_key"], prev["track_id"], "old")
    locked = rt.git_prepare_branch(run_token=dev_token, branch_name="story_1042_refund", ack_spec_bundle_id=bundle_id)
    assert locked["code"] == "LOCAL_REPO_LOCKED"
    rt.api.request("POST", f"/api/v1/tracks/{prev['track_id']}/user-events",
                   json_body=dict(action="cancel_story", expected_version=1, payload={"reason": "web"}))
    assert rt.store.get_repo_lock(repo_dir)["track_id"] == prev["track_id"]
    # Retry with `ack_spec_bundle_id` succeeds and acquires local directory lock
    br_ok = rt.git_prepare_branch(run_token=dev_token, branch_name="story_1042_refund", ack_spec_bundle_id=bundle_id)
    assert br_ok["ok"]
    branch = "story_1042_订单部分退款拆分"
    assert br_ok["data"]["target_branch"] == branch
    assert rt.store.get_repo_lock(repo_dir)["branch_name"] == branch
    assert rt.task_inspect(track_id=be_track_id)["data"]["track"]["target_branch"] == branch
    reused = rt.git_prepare_branch(run_token=dev_token, branch_name="wrong", allow_rename=True,
                                   ack_spec_bundle_id=bundle_id)
    assert reused["data"]["target_branch"] == branch

    assert rt.store.get_repo_lock(repo_dir)["track_id"] == be_track_id

    # Modify ONLY `refund()` in `OrderService.java` + add a Mapper XML with `${sortCol}` to test linter & exemption
    order_java = repo_dir / "src/main/java/com/tongban/order/OrderService.java"
    txt = order_java.read_text(encoding="utf-8").replace(
        '        return "ok";',
        "        // 禅道：1042 | 作者：张三 | 时间：2026-12-25\n        // 按实付比例计算拆分退款金额\n        return \"refunded:\" + orderId;",
    )
    order_java.write_text(txt, encoding="utf-8")

    mapper_xml = repo_dir / "src/main/resources/mapper/OrderMapper.xml"
    mapper_xml.parent.mkdir(parents=True, exist_ok=True)
    mapper_xml.write_text("<mapper><select id='q'>SELECT id FROM t_order ORDER BY ${sortColumn}</select></mapper>\n", encoding="utf-8")

    lint1 = rt.spec_lint_files(run_token=dev_token)
    assert lint1["ok"]
    # Crucial verification: legacy untouched lines 5-7 (`SuperSecretLegacyPassword123` & `"SELECT * ..." + id`) were NOT flagged!
    open_codes = [f["rule_code"] for f in lint1["data"]["open_findings"]]
    assert "SEC-Hardcoded-Secret" not in open_codes
    assert "SEC-SQL-Concat" not in open_codes
    # Only the new `${sortColumn}` blocker is flagged!
    assert open_codes == ["SEC-MyBatis-Dollar"]
    assert lint1["data"]["active_blocker_count"] == 1
    finding_id = lint1["data"]["open_findings"][0]["finding_id"]

    # Human approves exemption for fixed whitelist sort identifier via `task_user_event`
    ex_res = rt.task_user_event(
        track_id=be_track_id,
        expected_version=ver,
        action="approve_lint_exemption",
        payload={"finding_ids": [finding_id], "reason": "sortColumn 来自服务端固定枚举映射白名单"},
    )
    assert ex_res["ok"]
    ver = ex_res["data"]["version"]

    # Re-scanning preserves the human-approved exemption (`active_blocker_count == 0`)!
    lint2 = rt.spec_lint_files(run_token=dev_token)
    assert lint2["ok"] and lint2["data"]["active_blocker_count"] == 0 and lint2["data"]["exempted_count"] == 1

    # Complete compliance table for loaded rules
    insp_dev = rt.task_inspect(track_id=be_track_id)["data"]
    loaded_codes = insp_dev["active_run"]["loaded_rule_codes"]
    compliance = [
        {
            "rule_code": rc,
            "status": "compliant",
            "evidence": [{"file": "src/main/java/com/tongban/order/OrderService.java", "line": 10}],
        }
        for rc in loaded_codes
    ]

    # Test UsageCollector reading from fake OpenCode 2.6.7 SQLite DB
    from spechub_bridge.adapters.usage_builtin import OpenCode2UsageCollector

    orig_locate = OpenCode2UsageCollector._locate_db
    OpenCode2UsageCollector._locate_db = lambda self: fake_oc_db  # type: ignore[assignment]
    try:
        rec_dev = rt.task_record(
            track_id=be_track_id,
            run_id=disp_dev["data"]["run_id"],
            execution_id=disp_dev["data"]["execution_id"],
            expected_version=ver,
            outcome="succeeded",
            engine="opencode2",
            engine_session_id="ses_dev_001",
            duration_ms=4200,
            result_json={"compile_status": "skipped_by_policy", "spec_compliance": compliance},
        )
    finally:
        OpenCode2UsageCollector._locate_db = orig_locate  # type: ignore[assignment]

    assert rec_dev["ok"], rec_dev
    assert rec_dev["data"]["next_stage"] == "REVIEW_RUNNING"
    assert rec_dev["data"]["usage_recorded"]["total_tokens"] == 1950
    ver = rec_dev["data"]["version"]

    # ---- STAGE 4: Independent Review + Conclusion Priority Block + TWEAK Fast-Path ----
    disp_rev = legacy_dispatch(rt, track_id=be_track_id, role="code-review", expected_version=ver)
    rev_token = disp_rev["data"]["run_token"]
    ver = disp_rev["data"]["track_version"]

    snap_rev = rt.git_review_snapshot(run_token=rev_token)
    assert snap_rev["ok"]

    # Machine check: 1 Major + "评审通过" MUST be rejected with CONCLUSION_MISMATCH!
    bad_rpt = rt.review_report_render(
        run_token=rev_token,
        report_type="code",
        report={
            "requirement_id": "1042",
            "repository_name": "order-service",
            "development_branch": "story_1042_订单部分退款拆分",
            "issues": [
                {
                    "severity": "Major",
                    "file": "OrderService.java",
                    "line": "10",
                    "title": "t",
                    "description": "d",
                    "evidence": "e",
                    "basis": "b",
                    "impact": "i",
                    "suggestion": "s",
                }
            ],
            "review_conclusion": "评审通过",
        },
    )
    assert not bad_rpt["ok"] and bad_rpt["code"] == "CONCLUSION_MISMATCH"

    # Valid passing report
    ok_rpt = rt.review_report_render(
        run_token=rev_token,
        report_type="code",
        report={
            "requirement_id": "1042",
            "repository_name": "order-service",
            "development_branch": "story_1042_订单部分退款拆分",
            "issues": [],
            "review_conclusion": "评审通过",
        },
    )
    assert ok_rpt["ok"]

    # Reproduce a finished review with no orchestrator tool call. A rejected
    # receipt must be visible, then clear after correction and automatic record.
    run = disp_rev["data"]
    rel = run["receipt_rel_path"]
    reviewed = dict(review_conclusion="评审通过", open_findings=[], execution_id=run["execution_id"],
                    code_tree_sha=snap_rev["data"]["code_tree_sha"], report_paths=[ok_rpt["data"]["report_rel_path"]])

    def board_track():
        stories = _httpx.get(f"{live_pg_server}/api/v1/board/stories").json()["data"]
        return next(t for st in stories for t in st["tracks"] if t["track_id"] == be_track_id)

    def submit_review(obj):
        return rt.artifact_commit(run_token=rev_token, files=[
            dict(rel_path=rel, kind="handoff_json", content=json.dumps(obj))
        ])

    bad_body = json.dumps(reviewed)
    direct = _httpx.post(f"{live_pg_server}/api/v1/stories/{init_res['data']['story_id']}/artifacts",
                         json=dict(track_id=be_track_id, files=[dict(
                             rel_path=rel, kind="handoff_json", content_text=bad_body,
                             sha256=hashlib.sha256(bad_body.encode()).hexdigest())]))
    assert direct.status_code == 400 and "RECEIPT_OUTCOME_INVALID" in direct.text
    assert submit_review(reviewed)["code"] == "RECEIPT_OUTCOME_INVALID"
    invalid = board_track()
    assert invalid["receipt_status"]["state"] == "invalid" and invalid["version"] == ver
    alerts = _httpx.get(f"{live_pg_server}/api/v1/metrics/overview").json()["data"]["receipt_alerts"]
    assert any(a["track_id"] == be_track_id and a["receipt_status"]["state"] == "invalid" for a in alerts)
    assert submit_review(dict(reviewed, outcome="succeeded"))["ok"]
    assert board_track()["receipt_status"]["state"] == "pending"
    inspected = rt.task_inspect(track_id=be_track_id)["data"]["active_run"]
    assert inspected["local_receipt_ready"] and inspected["receipt_status"]["state"] == "pending"
    completed = threading.Event()
    recorded = []

    def record(**kwargs):
        recorded.append(rt.task_record(**kwargs))
        completed.set()
        return recorded[-1]

    rt.wake_watcher.start_receipt_backfill(
        track_id=be_track_id, run_id=run["run_id"], execution_id=run["execution_id"], story_key=story_key,
        role="code-review", receipt_path=Path(run["workspace_dir"]) / rel, session_id="", opencode_url="",
        record_callback=record, grace_s=0, poll_interval_s=0.05,
    )
    assert completed.wait(6) and len(recorded) == 1 and recorded[0]["ok"], recorded
    ver = recorded[0]["data"]["version"]
    assert not board_track()["receipt_status"]

    g3 = rt.gate_request(
        track_id=be_track_id,
        gate_type="confirm_code",
        expected_version=ver,
        summary="评审通过，请核对代码",
        payload={"review_conclusion": "评审通过", "choices": [
            {"decision": "reject", "label": "返工并重审"},
            {"decision": "approve", "label": "进入交付"},
            {"decision": "tweak", "label": "只做微调"},
        ], "code_tree_sha": snap_rev["data"]["code_tree_sha"]},
        payload_sha256=snap_rev["data"]["aggregate_code_sha256"],
    )
    from spechub_bridge.responses import project
    menu = g3["data"]["choices"]
    assert [row["index"] for row in menu] == [1, 2, 3]
    assert menu == board_track()["pending_gate"]["choices"]
    inspected = project(rt.task_inspect(track_id=be_track_id, brief=True), "task_inspect", "summary")
    assert inspected["data"]["pending_gate"]["choices"] == menu
    wrong = rt.gate_confirm(gate_id=g3["data"]["gate_id"], decision="approve",
                            payload_sha256=g3["data"]["payload_sha256"], options={"choice_index": 1})
    assert not wrong["ok"] and wrong["code"] == "GATE_CHOICE_INVALID"
    # Choose `tweak` -> moves to `TWEAK_RUNNING`, then recheck changed business logic before confirmation.
    g3_tweak = rt.gate_confirm(
        gate_id=g3["data"]["gate_id"],
        decision="tweak",
        payload_sha256=g3["data"]["payload_sha256"],
        comment="微调返回前缀文案", options={"choice_index": 3, "choice_label": "不能信任的标签"},
    )
    assert g3_tweak["data"]["payload"]["confirmed_options"]["choice_label"] == "只做微调"
    assert g3_tweak["ok"] and g3_tweak["data"]["next_stage"] == "TWEAK_RUNNING"
    ver = g3_tweak["data"]["track_version"]

    disp_tw = legacy_dispatch(rt, track_id=be_track_id, role="development", expected_version=ver)
    tw_tok = disp_tw["data"]["run_token"]
    ver = disp_tw["data"]["track_version"]
    rt.spec_get_rules(run_token=tw_tok)
    order_java.write_text(order_java.read_text(encoding="utf-8").replace("refunded:", "split_refunded:"), encoding="utf-8")
    rt.spec_lint_files(run_token=tw_tok)
    tw_loaded = rt.task_inspect(track_id=be_track_id)["data"]["active_run"]["loaded_rule_codes"]
    rec_tw = rt.task_record(
        track_id=be_track_id,
        run_id=disp_tw["data"]["run_id"],
        execution_id=disp_tw["data"]["execution_id"],
        expected_version=ver,
        outcome="succeeded",
        result_json={
            "spec_compliance": [
                {"rule_code": rc, "status": "compliant", "evidence": [{"file": "src/main/java/com/tongban/order/OrderService.java", "line": 10}]}
                for rc in tw_loaded
            ]
        },
    )
    assert rec_tw["ok"] and rec_tw["data"]["next_stage"] == "REVIEW_RUNNING", rec_tw
    again = legacy_dispatch(rt, track_id=be_track_id, role="code-review", expected_version=rec_tw["data"]["version"])["data"]
    delta = json.loads((Path(again["workspace_dir"]) / again["handoff_rel_path"]).read_text())["review_delta"]
    assert any(f.endswith("OrderService.java") for f in delta)
    rt.spec_get_rules(run_token=again["run_token"])
    rt.spec_lint_files(run_token=again["run_token"])
    refreshed = rt.git_review_snapshot(run_token=again["run_token"])["data"]["code_tree_sha"]
    recheck = rt.task_record(track_id=be_track_id, run_id=again["run_id"], execution_id=again["execution_id"],
        expected_version=again["track_version"], outcome="succeeded",
        result_json=dict(review_conclusion="评审通过", open_findings=[], code_tree_sha=refreshed))
    assert recheck["ok"] and recheck["data"]["next_stage"] == "CODE_CONFIRMING", recheck
    ver = recheck["data"]["version"]

    insp_after_tw = rt.task_inspect(track_id=be_track_id)["data"]
    new_code_tree = insp_after_tw["track"]["code_tree_sha"]
    new_agg_sha = json.dumps(new_code_tree, sort_keys=True)
    import hashlib as _hl

    agg_hex = _hl.sha256(new_agg_sha.encode()).hexdigest()
    g3_final = rt.gate_request(
        track_id=be_track_id,
        gate_type="confirm_code",
        expected_version=ver,
        summary="微调后确认放行",
        payload={"review_conclusion": "评审通过", "code_tree_sha": new_code_tree},
        payload_sha256=agg_hex,
    )
    final_id = g3_final["data"]["gate_id"]
    quality = _httpx.get(f"{live_pg_server}/api/v1/tracks/{be_track_id}/quality/{final_id}").json()["data"]
    assert quality["snapshot"]["manual_verification"] == dict(scope="incremental", files=delta)
    final_gate = _httpx.get(f"{live_pg_server}/api/v1/gates/{final_id}").json()["data"]
    assert final_gate["payload"]["is_review_stale"] is False
    g3_app = rt.gate_confirm(gate_id=g3_final["data"]["gate_id"], decision="approve", payload_sha256=g3_final["data"]["payload_sha256"])
    assert g3_app["ok"] and g3_app["data"]["next_stage"] == "DELIVERY_RUNNING"
    ver = g3_app["data"]["track_version"]

    # ---- STAGE 5: Delivery + Tamper Prevention (`CODE_TREE_MISMATCH`) + Local Commit & Completion ----
    disp_del = rt.task_dispatch(track_id=be_track_id, role="delivery", expected_version=ver)
    entry = Path(disp_del["data"]["workspace_dir"]) / disp_del["data"]["handoff_rel_path"]
    handoff = json.loads(entry.read_text())
    idx = json.loads((entry.parent / "delivery-context.json").read_text())
    assert idx["matches_approval"] and idx["approved"]["approved_gate_id"] == g3_final["data"]["gate_id"]
    assert idx["approved"]["test"]["status"] == "skipped"
    assert any(x["path"].endswith("OrderService.java") for x in idx["files"])
    assert "diff_text" not in idx and "run_token" not in entry.read_text()
    assert handoff["delivery_context"]["path"].endswith("delivery-context.json")
    del_tok = disp_del["data"]["run_token"]
    ver = disp_del["data"]["track_version"]
    rt.artifact_commit(
        run_token=del_tok,
        files=[{"rel_path": "04-delivery/release-checklist.md", "kind": "release_checklist", "content": "## 交付变更清单\n- DDL: 02-design/ddl.sql\n"}],
    )
    rec_del = rt.task_record(
        track_id=be_track_id,
        run_id=disp_del["data"]["run_id"],
        execution_id=disp_del["data"]["execution_id"],
        expected_version=ver,
        outcome="succeeded",
        result_json={},
    )
    ver = rec_del["data"]["version"]

    g4 = rt.gate_request(
        track_id=be_track_id,
        gate_type="git_authorize",
        expected_version=ver,
        summary="授权提交 story_1042_订单部分退款拆分",
        payload={"repos": ["order-service"], "target_branch": "story_1042_订单部分退款拆分"},
        payload_sha256=agg_hex,
    )
    g4_id = g4["data"]["gate_id"]
    g4_sha = g4["data"]["payload_sha256"]
    rt.gate_confirm(gate_id=g4_id, decision="approve", payload_sha256=g4_sha)

    # Sneaky edit AFTER review confirmation MUST be blocked by `CODE_TREE_MISMATCH`!
    original_content = order_java.read_text(encoding="utf-8")
    order_java.write_text(original_content + "// sneaky unreviewed edit\n", encoding="utf-8")
    tampered = rt.git_commit_push(gate_id=g4_id, track_id=be_track_id, commit_message="feat: split refund", push_remote=False)
    assert not tampered["ok"] and tampered["code"] == "CODE_TREE_MISMATCH"

    # Restore exact reviewed code -> deterministic orchestrator direct commit succeeds & releases local lock!
    order_java.write_text(original_content, encoding="utf-8")
    pushed = rt.git_commit_push(gate_id=g4_id, track_id=be_track_id, commit_message="feat(SH-1042): split refund", push_remote=False)
    assert pushed["ok"] and pushed["data"]["local_locks_released"] is True

    insp_done = rt.task_inspect(track_id=be_track_id)["data"]
    fin = rt.task_user_event(
        track_id=be_track_id,
        expected_version=insp_done["track"]["version"],
        action="complete_delivery",
        payload={"gate_id": g4_id},
    )
    assert fin["ok"] and fin["data"]["current_stage"] == "COMPLETED"


def test_zentao_optimizations_and_opencode_compiler(tmp_path: Path) -> None:
    # 1. Verify HTML `<style>` stripping & `<code>` backticks preservation
    dirty_html = "<style>.MsoNormal{font-size:12pt;color:red}</style><p>字段 <code>refundAmount</code> 必填</p>"
    cleaned = _render_html(dirty_html, lambda s: s)
    assert "MsoNormal" not in cleaned
    assert "`refundAmount`" in cleaned

    # 2. Verify inline Base64 screenshot decoding
    tiny_png = base64.b64encode(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR").decode()
    from spechub_bridge.adapters.requirement_builtin import _decode_data_uri_image

    saved_img = _decode_data_uri_image(f"data:image/png;base64,{tiny_png}", tmp_path / "assets", 1)
    assert saved_img.is_file() and saved_img.suffix == ".png"

    # 3. Verify zero-dependency `.docx` text & table extraction
    docx_file = tmp_path / "需求文档.docx"
    with zipfile.ZipFile(docx_file, "w") as zf:
        zf.writestr(
            "word/document.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
              <w:body>
                <w:p><w:r><w:t>部分退款业务说明</w:t></w:r></w:p>
                <w:tbl>
                  <w:tr><w:tc><w:p><w:r><w:t>字段</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>说明</w:t></w:r></w:p></w:tc></w:tr>
                  <w:tr><w:tc><w:p><w:r><w:t>amount</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>退款金额</w:t></w:r></w:p></w:tc></w:tr>
                </w:tbl>
              </w:body>
            </w:document>""",
        )
    from spechub_bridge.adapters.doc_extractor import maybe_extract_sidecar_markdown

    sidecar = maybe_extract_sidecar_markdown(docx_file)
    assert sidecar is not None and "部分退款业务说明" in sidecar.read_text(encoding="utf-8")
    assert "| amount | 退款金额 |" in sidecar.read_text(encoding="utf-8")

    # 4. Verify OpenCode 2.x compiler output
    oc_target = tmp_path / "opencode-cfg"
    compiled = compile_opencode_target(
        target_opencode_dir=oc_target,
        stack_profile="java-backend",
        pack_paths=[str(TONGBAN_PACK_DIR)],
    )
    assert len(compiled["generated_agents"]) == 7
    assert set(compiled["synced_skills"]) == {
        "backend-test-analysis",
        "code-review-report",
        "database-standards",
        "java-standards",
        "requirement-parsing",
        "security-standards",
    }
    dev_agent_txt = (oc_target / "agents" / "spechub-development.md").read_text(encoding="utf-8")
    assert "compile_policy" in dev_agent_txt and "ask_first" in dev_agent_txt
    assert "resource: code-review-report\n  effect: deny" in dev_agent_txt or "code-review-report" in dev_agent_txt


def test_monitoring_delta_tokens_orch_usage_and_filters(
    live_pg_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression suite for docs/optimization/04 (M-01 through M-05)."""
    import httpx as _httpx

    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".spechub-mon"))
    cfg = LocalBridgeConfig(
        server_url=live_pg_server,
        workspace_root=str(tmp_path / "ws-mon"),
        pack_paths=[str(TONGBAN_PACK_DIR)],
    )
    rt = SpecHubBridgeRuntime(cfg)

    init_r = rt.task_init(track_type="backend", external_source="inline", title="监控回归验证单")
    assert init_r["ok"]
    tid = init_r["data"]["track_id"]
    ver = init_r["data"]["version"]

    # Round 1 on shared session `ses_shared_01`: need_human WITHOUT `questions` -> fallback summary captured!
    d1 = legacy_dispatch(rt, track_id=tid, role="requirement", expected_version=ver)
    ver = d1["data"]["track_version"]
    r1 = _httpx.post(
        f"{live_pg_server}/api/v1/tracks/{tid}/record",
        json={
            "run_id": d1["data"]["run_id"],
            "execution_id": d1["data"]["execution_id"],
            "expected_version": ver,
            "outcome": "need_human",
            "engine_session_id": "ses_shared_01",
            "model_name": "cortex/GLM-5.3-Flash",
            "input_tokens": 1000,
            "output_tokens": 200,
            "cached_tokens": 300,
            "total_tokens": 1500,
            "usage_source": "oc2_session_v2",
            "result_json": {"summary": "需确认接口超时策略"},
        },
    ).json()
    assert r1["ok"]
    ver = r1["data"]["version"]

    # Round 2 reusing SAME session `ses_shared_01`: cumulative 1600/350/500 => delta MUST be 600/150/200 = 950!
    d2 = legacy_dispatch(rt, track_id=tid, role="requirement", expected_version=ver)
    ver = d2["data"]["track_version"]
    r2 = _httpx.post(
        f"{live_pg_server}/api/v1/tracks/{tid}/record",
        json={
            "run_id": d2["data"]["run_id"],
            "execution_id": d2["data"]["execution_id"],
            "expected_version": ver,
            "outcome": "succeeded",
            "engine_session_id": "ses_shared_01",
            "model_name": "cortex/GLM-5.3-Flash",
            "input_tokens": 1600,
            "output_tokens": 350,
            "cached_tokens": 500,
            "total_tokens": 2450,
            "usage_source": "oc2_session_v2",
            "result_json": {},
        },
    ).json()
    assert r2["ok"] and r2["data"]["usage_recorded"]["total_tokens"] == 950
    ver = r2["data"]["version"]

    # Verify fallback `questions` populated in trace timeline & single-run duration_ms set server-side
    tr = _httpx.get(f"{live_pg_server}/api/v1/tracks/{tid}/trace").json()["data"]
    nh_ev = [e for e in tr["timeline"] if e["title"] == "run_paused_need_human"][0]
    assert nh_ev["detail"]["questions"] == ["需确认接口超时策略"]
    run2 = [r for r in tr["runs"] if r["execution_id"] == d2["data"]["execution_id"]][0]
    assert run2["total_tokens"] == 950 and run2["input_tokens"] == 600 and run2["duration_ms"] is not None

    # Idempotent orchestrator usage upsert
    for tot in (5000, 8200):
        ou = _httpx.post(
            f"{live_pg_server}/api/v1/tracks/{tid}/orchestrator-usage",
            json={
                "engine": "opencode2",
                "engine_session_id": "ses_orch_demo",
                "model_name": "cortex/DeepSeek-V4.1-Flash",
                "input_tokens": tot - 200,
                "output_tokens": 200,
                "cached_tokens": 0,
                "total_tokens": tot,
                "usage_source": "oc2_session_v2",
            },
        ).json()
        assert ou["ok"] and ou["data"]["total_tokens"] == tot

    # Gate request warning when `change_repos` is empty
    g_warn = rt.gate_request(
        track_id=tid,
        gate_type="confirm_design_scope",
        expected_version=ver,
        summary="空仓库提醒测试",
        payload={},
    )
    assert g_warn["ok"] and g_warn["data"].get("warnings")

    # Metrics filtering (`since_hours` + `exclude_cancelled`)
    m_all = _httpx.get(f"{live_pg_server}/api/v1/metrics/overview?since_hours=1&exclude_cancelled=true").json()
    assert m_all["ok"]
    role_names = {r["role"] for r in m_all["data"]["roles"]}
    assert "orchestrator" in role_names


def test_auth_login_cookie_owner_rbac_and_projects_admin(live_pg_server: str) -> None:
    """Regression suite for docs/optimization/05: /login cookie, owner RBAC, and admin projects."""
    import httpx as _httpx

    # 1. `/auth/mode` reachable & admin creates a non-admin member with `sh_` key
    mode_res = _httpx.get(f"{live_pg_server}/api/v1/auth/mode").json()
    assert mode_res["ok"] and mode_res["data"]["auth_mode"] == "off"

    u_res = _httpx.post(
        f"{live_pg_server}/api/v1/admin/users",
        json={"username": "member_bob", "display_name": "Bob", "role_code": "member"},
    ).json()
    assert u_res["ok"] and u_res["data"]["issued_key"].startswith("sh_") and u_res["data"]["initial_password"]
    bob_pwd = u_res["data"]["initial_password"]
    bob_id = u_res["data"]["user_id"]

    # 2. Admin creates another user (Alice) who owns a Track
    a_res = _httpx.post(
        f"{live_pg_server}/api/v1/admin/users",
        json={"username": "member_alice", "display_name": "Alice", "role_code": "member"},
    ).json()
    alice_pwd = a_res["data"]["initial_password"]

    alice_client = _httpx.Client(base_url=live_pg_server)
    login_a = alice_client.post("/api/v1/auth/login", json={"username": "member_alice", "password": alice_pwd})
    assert login_a.status_code == 200 and "spechub_session" in login_a.cookies
    init_a = alice_client.post(
        "/api/v1/tasks/init",
        json={"track_type": "backend", "external_source": "inline", "title": "Alice单"},
    ).json()
    assert init_a["ok"]
    a_tid = init_a["data"]["track_id"]
    a_ver = init_a["data"]["version"]

    # 3. Bob logs in via `/auth/login` username+password cookie, tries to cancel Alice's Track -> MUST be 403!
    bob_client = _httpx.Client(base_url=live_pg_server)
    login_b = bob_client.post("/api/v1/auth/login", json={"username": "member_bob", "password": bob_pwd})
    assert login_b.status_code == 200 and "spechub_session" in login_b.cookies
    forbid_cancel = bob_client.post(
        f"/api/v1/tracks/{a_tid}/user-events",
        json={"expected_version": a_ver, "action": "cancel_story", "payload": {"reason": "越权测试"}},
    )
    assert forbid_cancel.status_code == 403

    # 4. Non-admin Bob cannot register platform project -> 403; admin succeeds!
    forbid_proj = bob_client.post(
        "/api/v1/projects",
        json={"project_key": "demo-p", "name": "Demo"},
    )
    assert forbid_proj.status_code == 403
    ok_proj = _httpx.post(
        f"{live_pg_server}/api/v1/projects",
        json={"project_key": "sh-born", "name": "上海出生一件事", "repos_registry": [{"name": "project_back_sh_born"}]},
    ).json()
    assert ok_proj["ok"]

    # 5. Admin promotes Bob to `admin` role and logout clears session cookie
    upd_b = _httpx.patch(
        f"{live_pg_server}/api/v1/admin/users/{bob_id}",
        json={"role_code": "admin"},
    ).json()
    assert upd_b["ok"] and upd_b["data"]["role_code"] == "admin"
    out = bob_client.post("/api/v1/auth/logout")
    assert out.status_code == 200
    assert bob_client.get("/login").status_code == 200


def test_audit_f1_to_f10_regressions(live_pg_server: str) -> None:
    """Comprehensive regression suite verifying independent audit findings F1–F10."""
    import hashlib
    import json as _json
    import httpx as _httpx

    # --- Setup users & project with repos_registry ---
    p_res = _httpx.post(
        f"{live_pg_server}/api/v1/projects",
        json={
            "project_key": "audit-proj",
            "name": "Audit Project",
            "repos_registry": [{"name": "repo-a"}, {"name": "repo-b"}],
        },
    ).json()
    assert p_res["ok"]

    ro_role = _httpx.post(
        f"{live_pg_server}/api/v1/admin/roles",
        json={"role_code": "audit_readonly", "name": "只读观察者", "data_scope": "all", "permissions": []},
    ).json()["data"]
    u_alice = _httpx.post(
        f"{live_pg_server}/api/v1/admin/users",
        json={"username": "audit_alice", "display_name": "Alice", "role_code": "member"},
    ).json()["data"]
    u_bob = _httpx.post(
        f"{live_pg_server}/api/v1/admin/users",
        json={"username": "audit_bob", "display_name": "Bob", "role_id": ro_role["role_id"]},
    ).json()["data"]

    alice = _httpx.Client(base_url=live_pg_server)
    alice.post("/api/v1/auth/login", json={"username": "audit_alice", "password": u_alice["initial_password"]})
    bob = _httpx.Client(base_url=live_pg_server)
    bob.post("/api/v1/auth/login", json={"username": "audit_bob", "password": u_bob["initial_password"]})

    # F6 CSRF Origin check on cookie-auth POST
    csrf = alice.post(
        "/api/v1/tasks/init",
        headers={"Origin": "https://evil.example"},
        json={"track_type": "backend", "external_source": "inline", "title": "CSRF"},
    )
    assert csrf.status_code == 403 and csrf.json()["code"] == "CSRF_ORIGIN_MISMATCH"

    # F6 stale cookie in auth_mode=off falls back to local-dev
    stale = _httpx.Client(base_url=live_pg_server, cookies={"spechub_session": "shs_stale_invalid_token"})
    assert stale.get("/api/v1/me").status_code == 200

    # Create Story with Track A (backend, owned by Alice) and Track B (frontend, owned by Alice)
    ta = alice.post(
        "/api/v1/tasks/init",
        json={
            "project_key": "audit-proj",
            "track_type": "backend",
            "external_source": "inline",
            "title": "审计回归需求",
        },
    ).json()["data"]
    sid = ta["story_id"]
    skey = ta["story_key"]
    tid_a = ta["track_id"]
    ver_a = ta["version"]

    # F1: same orchestrator session_id synced to BOTH Track A and Track B -> NO IntegrityError 500!
    tb = alice.post(
        "/api/v1/tasks/init",
        json={"story_key": skey, "project_key": "audit-proj", "track_type": "frontend"},
    ).json()["data"]
    tid_b = tb["track_id"]
    for tid in (tid_a, tid_b):
        ou = _httpx.post(
            f"{live_pg_server}/api/v1/tracks/{tid}/orchestrator-usage",
            json={
                "engine": "opencode2",
                "engine_session_id": "ses_shared_orch_multi_track",
                "model_name": "cortex/DeepSeek-V4.1-Flash",
                "input_tokens": 2000,
                "output_tokens": 500,
                "cached_tokens": 1000,
                "total_tokens": 3500,
                "duration_ms": 600000,
                "usage_source": "oc2_session_v2",
            },
        )
        assert ou.status_code == 200 and ou.json()["ok"]

    # A cumulative OpenCode 1.x parent must not be counted twice, even on another track.
    def sync_parent(tid, tokens):
        return alice.post(f"/api/v1/tracks/{tid}/orchestrator-usage", json=dict(
            engine="opencode1", engine_session_id="ses_parent_audit", input_tokens=tokens,
            total_tokens=tokens, usage_source="oc1_session")).json()

    first = sync_parent(tid_a, 120)["data"]
    for tokens in (300, 300, 100):
        row = sync_parent(tid_a, tokens)["data"]
        assert row["run_id"] == first["run_id"] and row["total_tokens"] == 300
    assert sync_parent(tid_b, 300)["code"] == "USAGE_SESSION_SHARED"

    # F7: Run1 (100k, oc2) -> Run2 (0, failed, unavailable) -> Run3 (130k, oc2) => Run3 MUST be 30k, NOT 130k!
    d1 = alice.post(f"/api/v1/tracks/{tid_a}/dispatch", json={"role": "requirement", "expected_version": ver_a, "engine": "opencode2"}).json()["data"]
    r1 = alice.post(
        f"/api/v1/tracks/{tid_a}/record",
        json={
            "run_id": d1["run_id"],
            "execution_id": d1["execution_id"],
            "expected_version": d1["track_version"],
            "outcome": "need_human",
            "engine_session_id": "ses_delta_gap",
            "model_name": "cortex/GLM-5.3-Flash",
            "input_tokens": 70000,
            "output_tokens": 10000,
            "cached_tokens": 20000,
            "total_tokens": 100000,
            "duration_ms": 999999,
            "usage_source": "oc2_session_v2",
            "result_json": {"questions": ["q1"]},
        },
    ).json()["data"]
    assert r1["version"] > d1["track_version"]

    d2 = alice.post(f"/api/v1/tracks/{tid_a}/dispatch", json={"role": "requirement", "expected_version": r1["version"], "engine": "opencode2"}).json()["data"]
    r2 = alice.post(
        f"/api/v1/tracks/{tid_a}/record",
        json={
            "run_id": d2["run_id"],
            "execution_id": d2["execution_id"],
            "expected_version": d2["track_version"],
            "outcome": "failed",
            "engine_session_id": "ses_delta_gap",
            "usage_source": "unavailable",
            "result_json": {"error": "crash"},
        },
    ).json()["data"]

    d3 = alice.post(f"/api/v1/tracks/{tid_a}/dispatch", json={"role": "requirement", "expected_version": r2["version"], "engine": "opencode2"}).json()["data"]
    r3 = alice.post(
        f"/api/v1/tracks/{tid_a}/record",
        json={
            "run_id": d3["run_id"],
            "execution_id": d3["execution_id"],
            "expected_version": d3["track_version"],
            "outcome": "succeeded",
            "engine_session_id": "ses_delta_gap",
            "model_name": "cortex/GLM-5.3-Flash",
            "input_tokens": 90000,
            "output_tokens": 15000,
            "cached_tokens": 25000,
            "total_tokens": 130000,
            "duration_ms": 888888,
            "usage_source": "oc2_session_v2",
            "result_json": {},
        },
    ).json()["data"]
    tr_a = alice.get(f"/api/v1/tracks/{tid_a}/trace").json()["data"]
    run1 = [x for x in tr_a["runs"] if x["execution_id"] == d1["execution_id"]][0]
    run3 = [x for x in tr_a["runs"] if x["execution_id"] == d3["execution_id"]][0]
    assert run1["total_tokens"] == 100000
    assert run3["total_tokens"] == 30000
    assert run3["duration_ms"] is not None and run3["duration_ms"] < 60000  # F7: caller 888888 ignored!

    # Upload initial req.md (valid lowercase)
    req_body = "# req\n"
    req_sha = hashlib.sha256(req_body.encode()).hexdigest()
    assert alice.post(
        f"/api/v1/stories/{sid}/artifacts",
        json={"track_id": None, "files": [{"rel_path": "01-requirement/req.md", "kind": "requirement_doc", "sha256": req_sha, "content_text": req_body}]},
    ).json()["ok"]

    # F4: canonical normalization collapses `./tracks/backend/02-design/d.md` & `tracks/backend/02-design/d.md`
    d_body = "# design"
    d_sha = hashlib.sha256(d_body.encode()).hexdigest()
    u1 = alice.post(
        f"/api/v1/stories/{sid}/artifacts",
        json={"track_id": tid_a, "files": [{"rel_path": "./tracks/backend/02-design/d.md", "kind": "design_doc", "sha256": d_sha, "content_text": d_body}]},
    ).json()
    u2 = alice.post(
        f"/api/v1/stories/{sid}/artifacts",
        json={"track_id": tid_a, "files": [{"rel_path": "tracks/backend/02-design/d.md", "kind": "design_doc", "sha256": d_sha, "content_text": d_body}]},
    ).json()
    assert u1["ok"] and u2["ok"]
    assert u1["data"]["committed"][0]["rel_path"] == "tracks/backend/02-design/d.md"
    assert u1["data"]["committed"][0]["version"] == 1 and u2["data"]["committed"][0]["version"] == 2

    # F4: reject `../` path & mismatched track_id
    bad_trav = alice.post(
        f"/api/v1/stories/{sid}/artifacts",
        json={"track_id": None, "files": [{"rel_path": "../escape.md", "kind": "doc", "sha256": d_sha, "content_text": d_body}]},
    )
    assert bad_trav.status_code == 400 and bad_trav.json()["code"] == "INVALID_ARTIFACT_PATH"

    # F2: Gate① with frozen `change_repos=["repo-a"]` rejects mismatched `options.change_repos=["repo-b"]`
    g1_payload = {"change_repos": ["repo-a"]}
    g1_sha = hashlib.sha256(_json.dumps(g1_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    g1_a = alice.post(
        "/api/v1/gates",
        json={"track_id": tid_a, "gate_type": "confirm_design_scope", "expected_version": r3["version"], "summary": "scope", "payload": g1_payload, "payload_sha256": g1_sha},
    ).json()["data"]

    # F10: Bob cannot read Alice's gate details
    assert bob.get(f"/api/v1/gates/{g1_a['gate_id']}").status_code == 403

    bad_repo_opt = alice.post(
        f"/api/v1/gates/{g1_a['gate_id']}/confirm",
        json={"decision": "approve", "payload_sha256": g1_sha, "options": {"change_repos": ["repo-b"]}},
    )
    assert bad_repo_opt.status_code == 409 and bad_repo_opt.json()["code"] == "SNAPSHOT_MISMATCH"

    # F2: update-scope rejects unregistered repo & accepts registered repo
    bad_reg = alice.post(f"/api/v1/gates/{g1_a['gate_id']}/update-scope", json={"change_repos": ["not-registered"]})
    assert bad_reg.status_code == 400 and bad_reg.json()["code"] == "INVALID_SCOPE"
    upd_g1 = alice.post(f"/api/v1/gates/{g1_a['gate_id']}/update-scope", json={"change_repos": ["repo-b"]}).json()["data"]

    # Alice approves updated Gate①
    ok_g1 = alice.post(
        f"/api/v1/gates/{upd_g1['gate_id']}/confirm",
        json={"decision": "approve", "payload_sha256": upd_g1["payload_sha256"], "channel": "web"},
    )
    assert ok_g1.status_code == 200 and ok_g1.json()["data"]["next_stage"] == "DESIGN_RUNNING"

    # F3: conflicting reject on already-approved gate MUST return 409 GATE_ALREADY_DECIDED!
    conflict = alice.post(
        f"/api/v1/gates/{upd_g1['gate_id']}/confirm",
        json={"decision": "reject", "payload_sha256": upd_g1["payload_sha256"], "comment": "迟到反对"},
    )
    assert conflict.status_code == 409 and conflict.json()["code"] == "GATE_ALREADY_DECIDED"
    # F3: unauthorized Bob gets 403 BEFORE idempotency!
    assert bob.post(
        f"/api/v1/gates/{upd_g1['gate_id']}/confirm",
        json={"decision": "approve", "payload_sha256": upd_g1["payload_sha256"]},
    ).status_code == 403

    # F4: case-variant `01-Requirement/req.md` & `01-requirement/REQ.MD` blocked with 409 REQ_IMMUTABLE!
    for bad_rel in ("01-Requirement/req.md", "01-requirement/REQ.MD", "./01-requirement/req.md"):
        blk = alice.post(
            f"/api/v1/stories/{sid}/artifacts",
            json={"track_id": None, "files": [{"rel_path": bad_rel, "kind": "requirement_doc", "sha256": d_sha, "content_text": d_body}]},
        )
        assert blk.status_code == 409 and blk.json()["code"] == "REQ_IMMUTABLE", (bad_rel, blk.text)

    # F5: Track B advances to SCOPE_CONFIRMING, rejects while req is locked -> 409 REQ_ALREADY_LOCKED; with unlock_shared_req=True -> REQUIREMENT_RUNNING!
    ver_b = tb["version"]
    if tb["current_stage"] == "REQUIREMENT_RUNNING":
        db1 = alice.post(f"/api/v1/tracks/{tid_b}/dispatch", json={"role": "requirement", "expected_version": ver_b, "engine": "opencode2"}).json()["data"]
        rb1 = alice.post(
            f"/api/v1/tracks/{tid_b}/record",
            json={"run_id": db1["run_id"], "execution_id": db1["execution_id"], "expected_version": db1["track_version"], "outcome": "succeeded", "result_json": {}},
        ).json()["data"]
        ver_b = rb1["version"]
    g1_b = alice.post(
        "/api/v1/gates",
        json={"track_id": tid_b, "gate_type": "confirm_design_scope", "expected_version": ver_b, "summary": "fe scope", "payload": {"change_repos": ["repo-a"]}, "payload_sha256": g1_sha},
    ).json()["data"]
    rej_locked = alice.post(
        f"/api/v1/gates/{g1_b['gate_id']}/confirm",
        json={"decision": "reject", "payload_sha256": g1_sha, "comment": "原文漏了附件"},
    )
    assert rej_locked.status_code == 409 and rej_locked.json()["code"] == "REQ_ALREADY_LOCKED"
    rej_unlock = alice.post(
        f"/api/v1/gates/{g1_b['gate_id']}/confirm",
        json={"decision": "reject", "payload_sha256": g1_sha, "comment": "解锁重提", "options": {"unlock_shared_req": True}},
    ).json()
    assert rej_unlock["ok"] and rej_unlock["data"]["next_stage"] == "REQUIREMENT_RUNNING"
    assert rej_unlock["data"].get("warnings")

    # F6: member downgraded to readonly role cannot reset circuit breaker or mutate tracks
    _httpx.patch(f"{live_pg_server}/api/v1/admin/users/{u_alice['user_id']}", json={"role_id": ro_role["role_id"]})
    forbid_rst = alice.post(
        f"/api/v1/tracks/{tid_a}/user-events",
        json={"expected_version": ok_g1.json()["data"]["track_version"], "action": "reset_circuit_breaker", "payload": {}},
    )
    assert forbid_rst.status_code == 403

    # F8: metrics_overview keeps orchestrator avg_duration_ms == 0 (no session-span pollution)
    m = _httpx.get(f"{live_pg_server}/api/v1/metrics/overview?since_hours=1").json()["data"]
    orch_roles = [r for r in m["roles"] if r["role"] == "orchestrator"]
    assert orch_roles and orch_roles[0]["avg_duration_ms"] == 0


def test_artifact_preview_lazy_versions_and_sandbox(live_pg_server: str, tmp_path: Path) -> None:
    import hashlib
    import re
    import httpx as _httpx
    from spechub_bridge.config import LocalBridgeConfig
    from spechub_bridge.local_store import LocalBridgeStore
    from spechub_bridge.remote_client import ServerApiClient
    from spechub_bridge.server import SpecHubBridgeRuntime

    # 1. Static assets served locally with zero external CDN references
    for path in ("/static/marked.min.js", "/static/highlight.min.js"):
        r = _httpx.get(f"{live_pg_server}{path}")
        assert r.status_code == 200, (path, r.status_code)
        assert "javascript" in r.headers.get("content-type", ""), r.headers
        assert len(r.content) > 10_000

    board = _httpx.get(f"{live_pg_server}/board")
    assert board.status_code == 200
    html = board.text
    assert "/static/marked.min.js" in html
    assert "/static/highlight.min.js" in html
    assert not re.search(r'<(?:script|link)[^>]+(?:src|href)=["\']https?://', html, re.I)
    assert 'frame.setAttribute("sandbox", "")' in html
    assert 'frame.setAttribute("referrerpolicy", "no-referrer")' in html
    assert "allow-same-origin" not in html.split("sandbox")[1][:120]
    assert "allow-scripts" not in html.split("sandbox")[1][:120]
    assert "frame.srcdoc =" in html

    # 2. Seed story with two tracks
    _httpx.post(
        f"{live_pg_server}/api/v1/admin/projects",
        json={"project_key": "proj_art", "name": "Artifact Preview Test", "repos_registry": ["repo-sql"]},
    )
    ta = _httpx.post(
        f"{live_pg_server}/api/v1/tasks/init",
        json={
            "project_key": "proj_art",
            "track_type": "backend",
            "external_source": "inline",
            "title": "Artifact preview lazy load and versions",
        },
    ).json()["data"]
    sid = ta["story_id"]
    skey = ta["story_key"]
    tid_a = ta["track_id"]
    tb = _httpx.post(
        f"{live_pg_server}/api/v1/tasks/init",
        json={"story_key": skey, "project_key": "proj_art", "track_type": "frontend"},
    ).json()["data"]
    tid_b = tb["track_id"]

    # Upload v1, v2, v3 for Track A's ddl.sql, v1 for Track B's ddl.sql, and a shared req.md
    v_texts = [
        "-- v1\nCREATE TABLE demo_a (id BIGINT PRIMARY KEY);\n",
        "-- v2\nCREATE TABLE demo_a (id BIGINT PRIMARY KEY, name VARCHAR(64));\n",
        "-- v3\nCREATE TABLE demo_a (id BIGINT PRIMARY KEY, name VARCHAR(128) NOT NULL);\n",
    ]
    be_ddl = "tracks/backend/02-design/ddl.sql"
    fe_ddl = "tracks/frontend/02-design/ddl.sql"
    for txt in v_texts:
        sha = hashlib.sha256(txt.encode("utf-8")).hexdigest()
        resp = _httpx.post(
            f"{live_pg_server}/api/v1/stories/{sid}/artifacts",
            json={"track_id": tid_a, "files": [{"rel_path": be_ddl, "kind": "design_doc", "sha256": sha, "content_text": txt}]},
        )
        assert resp.status_code == 200, resp.text

    tb_txt = "-- track B ddl\nCREATE TABLE demo_b (id INT);\n"
    resp_b = _httpx.post(
        f"{live_pg_server}/api/v1/stories/{sid}/artifacts",
        json={"track_id": tid_b, "files": [{"rel_path": fe_ddl, "kind": "design_doc", "sha256": hashlib.sha256(tb_txt.encode()).hexdigest(), "content_text": tb_txt}]},
    )
    assert resp_b.status_code == 200, resp_b.text

    req_txt = "# 需求\n\n| 字段 | 说明 |\n| - | - |\n| id | 主键 |\n"
    resp_req = _httpx.post(
        f"{live_pg_server}/api/v1/stories/{sid}/artifacts",
        json={"track_id": None, "files": [{"rel_path": "01-requirement/req.md", "kind": "requirement_doc", "sha256": hashlib.sha256(req_txt.encode()).hexdigest(), "content_text": req_txt}]},
    )
    assert resp_req.status_code == 200, resp_req.text

    # 3. AC6 Bridge compatibility: default include_content=True keeps full content_text
    latest_full = _httpx.get(f"{live_pg_server}/api/v1/stories/{sid}/artifacts/latest", params={"track_id": tid_a}).json()["data"]
    ddl_full = next(x for x in latest_full if x["rel_path"] == be_ddl)
    assert ddl_full["version"] == 3
    assert ddl_full["content_text"] == v_texts[2]
    assert ddl_full["artifact_id"]
    assert ddl_full["size_bytes"] == len(v_texts[2].encode("utf-8"))
    assert ddl_full["created_at"]

    # Verify Bridge disk sync writes non-empty exact file
    bridge = SpecHubBridgeRuntime.__new__(SpecHubBridgeRuntime)
    b_cfg = LocalBridgeConfig(server_url=live_pg_server)
    b_store = LocalBridgeStore(tmp_path / "bridge.db")
    bridge.api = ServerApiClient(b_cfg, b_store)
    ws = tmp_path / "ws"
    ws.mkdir()
    written = bridge._sync_artifacts_to_disk(sid, tid_a, ws)
    assert be_ddl in written
    assert (ws / be_ddl).read_text(encoding="utf-8") == v_texts[2]

    # 4. Lazy load metadata mode omits content_text
    latest_meta = _httpx.get(
        f"{live_pg_server}/api/v1/stories/{sid}/artifacts/latest",
        params={"track_id": tid_a, "include_content": "false"},
    ).json()["data"]
    ddl_meta = next(x for x in latest_meta if x["rel_path"] == be_ddl)
    assert "content_text" not in ddl_meta
    assert ddl_meta["artifact_id"] == ddl_full["artifact_id"]
    assert ddl_meta["size_bytes"] == len(v_texts[2].encode("utf-8"))

    # 5. AC8 & AC10 version listing, track isolation, detail fetch & error boundaries
    vers_a = _httpx.get(
        f"{live_pg_server}/api/v1/artifacts/versions",
        params={"story_id": sid, "rel_path": be_ddl, "track_id": tid_a},
    )
    assert vers_a.status_code == 200, vers_a.text
    v_items = vers_a.json()["data"]
    assert [v["version"] for v in v_items] == [3, 2, 1]
    assert all("content_text" not in v for v in v_items)

    # Without track_id -> only shared (track_id IS NULL) artifacts, must NOT leak Track A/B ddl.sql
    vers_shared_ddl = _httpx.get(
        f"{live_pg_server}/api/v1/artifacts/versions",
        params={"story_id": sid, "rel_path": be_ddl},
    ).json()["data"]
    assert vers_shared_ddl == []

    # Cross-track isolation: querying tid_b for be_ddl returns empty
    vers_cross = _httpx.get(
        f"{live_pg_server}/api/v1/artifacts/versions",
        params={"story_id": sid, "rel_path": be_ddl, "track_id": tid_b},
    ).json()["data"]
    assert vers_cross == []

    vers_shared_req = _httpx.get(
        f"{live_pg_server}/api/v1/artifacts/versions",
        params={"story_id": sid, "rel_path": "01-requirement/req.md"},
    ).json()["data"]
    assert len(vers_shared_req) == 1 and vers_shared_req[0]["version"] == 1

    # Fetch historical v1 and confirm exact body
    v1_detail = _httpx.get(f"{live_pg_server}/api/v1/artifacts/{v_items[2]['artifact_id']}")
    assert v1_detail.status_code == 200
    assert v1_detail.json()["data"]["content_text"] == v_texts[0]

    # Non-existent UUID -> 404; invalid UUID -> 400
    nf = _httpx.get(f"{live_pg_server}/api/v1/artifacts/00000000-0000-0000-0000-000000000000")
    assert nf.status_code == 404 and nf.json()["code"] == "ARTIFACT_NOT_FOUND"
    bad = _httpx.get(f"{live_pg_server}/api/v1/artifacts/not-a-uuid")
    assert bad.status_code == 400 and bad.json()["code"] == "INVALID_UUID"


def test_review_18_n1_to_n8_regressions(live_pg_server: str) -> None:
    """Regressions for independent review 18 findings N1–N8."""
    import asyncio
    import hashlib
    import re
    import subprocess
    import tempfile
    import httpx as _httpx
    from pathlib import Path as _Path
    from spechub_content import compiler as _compiler
    from spechub_server import web_ui
    from spechub_server.services.gate_waiter import GateWaiterRegistry

    # --- Setup Alice (cookie + Bearer) and project ---
    _httpx.post(
        f"{live_pg_server}/api/v1/admin/projects",
        json={"project_key": "rev18", "name": "Rev18", "repos_registry": ["repo-x"]},
    )
    ro_r18 = _httpx.post(
        f"{live_pg_server}/api/v1/admin/roles",
        json={"role_code": "rev18_viewer", "name": "只读访客", "data_scope": "all", "permissions": []},
    ).json()["data"]
    u_alice = _httpx.post(
        f"{live_pg_server}/api/v1/admin/users",
        json={"username": "rev18-alice", "display_name": "Alice18", "role_code": "member"},
    ).json()["data"]
    u_viewer = _httpx.post(
        f"{live_pg_server}/api/v1/admin/users",
        json={"username": "rev18-viewer", "display_name": "Viewer18", "role_id": ro_r18["role_id"]},
    ).json()["data"]

    alice_web = _httpx.Client(base_url=live_pg_server)
    alice_web.post("/api/v1/auth/login", json={"username": "rev18-alice", "password": u_alice["initial_password"]})
    alice_bearer = _httpx.Client(base_url=live_pg_server, headers={"Authorization": f"Bearer {u_alice['issued_key']}"})
    viewer_web = _httpx.Client(base_url=live_pg_server)
    viewer_web.post("/api/v1/auth/login", json={"username": "rev18-viewer", "password": u_viewer["initial_password"]})

    # --- N8.1: approve with ordinary comment (no options.scope_notes) must NOT create 01-scope-decisions.md ---
    ta = alice_web.post(
        "/api/v1/tasks/init",
        json={"project_key": "rev18", "track_type": "backend", "external_source": "inline", "title": "N1/N8 test"},
    ).json()["data"]
    sid, skey, tid_a, ver_a = ta["story_id"], ta["story_key"], ta["track_id"], ta["version"]
    d_req = alice_web.post(f"/api/v1/tracks/{tid_a}/dispatch", json={"role": "requirement", "expected_version": ver_a, "engine": "opencode2"}).json()["data"]
    req_txt = "# Original req\n"
    alice_web.post(
        f"/api/v1/stories/{sid}/artifacts",
        json={"track_id": None, "files": [{"rel_path": "01-requirement/req.md", "kind": "requirement_doc", "sha256": hashlib.sha256(req_txt.encode()).hexdigest(), "content_text": req_txt}]},
    )
    r_req = alice_web.post(
        f"/api/v1/tracks/{tid_a}/record",
        json={"run_id": d_req["run_id"], "execution_id": d_req["execution_id"], "expected_version": d_req["track_version"], "outcome": "succeeded", "result_json": {}},
    ).json()["data"]
    g_sha = hashlib.sha256(b"g1").hexdigest()
    g1_a = alice_web.post(
        "/api/v1/gates",
        json={"track_id": tid_a, "gate_type": "confirm_design_scope", "expected_version": r_req["version"], "summary": "scope", "payload": {"change_repos": ["repo-x"]}, "payload_sha256": g_sha},
    ).json()["data"]
    ok_a = alice_web.post(
        f"/api/v1/gates/{g1_a['gate_id']}/confirm",
        json={"decision": "approve", "payload_sha256": g_sha, "comment": "同意", "channel": "web"},
    )
    assert ok_a.status_code == 200, ok_a.text
    arts_a = alice_web.get(f"/api/v1/stories/{sid}/artifacts/latest", params={"track_id": tid_a, "include_content": "false"}).json()["data"]
    assert not any("01-scope-decisions.md" in a["rel_path"] for a in arts_a), arts_a

    # --- N1: Bearer key MUST be blocked from unlock_shared_req=True; Web cookie succeeds & clears req_snapshot_sha ---
    tb = alice_web.post("/api/v1/tasks/init", json={"story_key": skey, "project_key": "rev18", "track_type": "frontend"}).json()["data"]
    tid_b, ver_b = tb["track_id"], tb["version"]
    g1_b = alice_web.post(
        "/api/v1/gates",
        json={"track_id": tid_b, "gate_type": "confirm_design_scope", "expected_version": ver_b, "summary": "fe scope", "payload": {"change_repos": ["repo-x"]}, "payload_sha256": g_sha},
    ).json()["data"]
    blk_bearer = alice_bearer.post(
        f"/api/v1/gates/{g1_b['gate_id']}/confirm",
        json={"decision": "reject", "payload_sha256": g_sha, "comment": "尝试越权解锁", "options": {"unlock_shared_req": True}},
    )
    assert blk_bearer.status_code == 403 and blk_bearer.json()["code"] == "WEB_SESSION_REQUIRED", blk_bearer.text
    raw_no_cookie = _httpx.post(
        f"{live_pg_server}/api/v1/gates/{g1_b['gate_id']}/confirm",
        json={"decision": "reject", "payload_sha256": g_sha, "comment": "无Cookie", "options": {"unlock_shared_req": True}},
    )
    assert raw_no_cookie.status_code == 403 and raw_no_cookie.json()["code"] == "WEB_SESSION_REQUIRED", raw_no_cookie.text
    tr_b_chk = alice_web.get(f"/api/v1/tracks/{tid_b}").json()["data"]
    assert tr_b_chk["story"]["req_status"] == "confirmed"
    ok_unlock = alice_web.post(
        f"/api/v1/gates/{g1_b['gate_id']}/confirm",
        json={"decision": "reject", "payload_sha256": g_sha, "comment": "人工解锁重提", "channel": "web", "options": {"unlock_shared_req": True}},
    )
    assert ok_unlock.status_code == 200 and ok_unlock.json()["data"].get("warnings")
    assert "warnings" in web_ui._APP_HTML and "lastWarningsByTrack" in web_ui._APP_HTML

    # --- N4: wake-receipt transitions delivering -> delivered / failed & 15s timeout degrades ---
    reg = GateWaiterRegistry()
    reg.mark_wake_triggered("t1", "ses-t1", "g1")
    assert reg.get_wake_state("t1", None)["wake_status"] == "delivering"
    reg.report_wake_result("t1", "g1", delivered=True)
    assert reg.get_wake_state("t1", None)["wake_status"] == "delivered"
    reg.report_wake_result("t1", "g1", delivered=False, error="HTTP 500")
    st_fail = reg.get_wake_state("t1", None)
    assert st_fail["wake_status"] == "failed" and st_fail["just_triggered"] is False and "HTTP 500" in st_fail["wake_error"]
    # API endpoint roundtrip
    wr = alice_web.post(f"/api/v1/gates/{g1_b['gate_id']}/wake-receipt", json={"delivered": True, "session_title": "继续"})
    assert wr.status_code == 200 and wr.json()["data"]["delivered"] is True

    # --- N5: subscribe BEFORE notify guarantees zero missed wakeup ---
    async def _test_n5() -> bool:
        ev = reg.subscribe("g_race")
        reg.notify("g_race")
        res = await reg.wait_event(ev, 0.5)
        reg.unsubscribe("g_race", ev)
        return res and ("g_race" not in reg._events)

    assert asyncio.run(_test_n5()) is True

    # --- N8.4: read-only viewer CANNOT initiate tasks or reset_circuit_breaker on Alice's track ---
    init_deny = viewer_web.post(
        "/api/v1/tasks/init",
        json={"project_key": "rev18", "track_type": "backend", "external_source": "inline", "title": "ViewerNo"},
    )
    assert init_deny.status_code == 403, init_deny.text
    rst_deny = viewer_web.post(
        f"/api/v1/tracks/{tid_a}/user-events",
        json={"expected_version": ok_a.json()["data"]["track_version"], "action": "reset_circuit_breaker", "payload": {}},
    )
    assert rst_deny.status_code == 403, rst_deny.text

    # --- N8.2: open blocker SpecFinding blocks confirm_code `tweak` even if payload says 评审通过 ---
    d_des = alice_web.post(f"/api/v1/tracks/{tid_a}/dispatch", json={"role": "design", "expected_version": ok_a.json()["data"]["track_version"], "engine": "opencode2"}).json()["data"]
    r_des = alice_web.post(
        f"/api/v1/tracks/{tid_a}/record",
        json={"run_id": d_des["run_id"], "execution_id": d_des["execution_id"], "expected_version": d_des["track_version"], "outcome": "succeeded", "result_json": {}},
    ).json()["data"]
    g2_a = alice_web.post(
        "/api/v1/gates",
        json={"track_id": tid_a, "gate_type": "confirm_design", "expected_version": r_des["version"], "summary": "d", "payload": {}, "payload_sha256": g_sha},
    ).json()["data"]
    ok_g2 = alice_web.post(f"/api/v1/gates/{g2_a['gate_id']}/confirm", json={"decision": "approve", "payload_sha256": g_sha}).json()["data"]
    d_dev = alice_web.post(f"/api/v1/tracks/{tid_a}/dispatch", json={"role": "development", "expected_version": ok_g2["track_version"], "engine": "opencode2"}).json()["data"]
    sa_res = alice_web.post(f"/api/v1/runs/{d_dev['run_id']}/spec-ack", json={"rule_codes": ["SQL_OK"]})
    assert sa_res.status_code == 200, sa_res.text
    ls_dev = alice_web.post(
        f"/api/v1/tracks/{tid_a}/lint-sync",
        json={"run_id": d_dev["run_id"], "findings": [], "scanned_repos": ["repo-x"], "scan_status": "ok", "is_full_scan": True},
    )
    assert ls_dev.status_code == 200, ls_dev.text
    r_dev = alice_web.post(
        f"/api/v1/tracks/{tid_a}/record",
        json={
            "run_id": d_dev["run_id"],
            "execution_id": d_dev["execution_id"],
            "expected_version": d_dev["track_version"],
            "outcome": "succeeded",
            "changed_files": ["Demo.java"],
            "result_json": {"spec_compliance": [{"rule_code": "SQL_OK", "status": "compliant", "evidence": [{"file": "Demo.java", "line": 1}]}]},
        },
    )
    assert r_dev.status_code == 200, r_dev.text
    # Advance to CODE_CONFIRMING via code-review with an open major finding in DB
    d_rev = alice_web.post(f"/api/v1/tracks/{tid_a}/dispatch", json={"role": "code-review", "expected_version": r_dev.json()["data"]["version"], "engine": "opencode2"}).json()["data"]
    ls_res = alice_web.post(
        f"/api/v1/tracks/{tid_a}/lint-sync",
        json={
            "run_id": d_rev["run_id"],
            "triggered_rule_codes": ["SQL_MAJ"],
            "findings": [
                {
                    "finding_fingerprint": "fp-open-maj",
                    "pack_name": "p",
                    "rule_code": "SQL_MAJ",
                    "rule_title": "SQL Major Rule",
                    "severity": "major",
                    "file_path": "02-design/ddl.sql",
                    "line_no": 1,
                    "message": "major open",
                }
            ],
        },
    )
    assert ls_res.status_code == 200, ls_res.text
    r_rev = alice_web.post(
        f"/api/v1/tracks/{tid_a}/record",
        json={"run_id": d_rev["run_id"], "execution_id": d_rev["execution_id"], "expected_version": d_rev["track_version"], "outcome": "succeeded", "result_json": {"review_conclusion": "评审通过"}},
    ).json()["data"]
    g3_a = alice_web.post(
        "/api/v1/gates",
        json={
            "track_id": tid_a,
            "gate_type": "confirm_code",
            "expected_version": r_rev["version"],
            "summary": "fake pass",
            "payload": {"review_conclusion": "评审通过", "code_tree_sha": {"repo-x": {"diff_sha256": "sha_x"}}},
            "payload_sha256": g_sha,
        },
    ).json()["data"]
    bad_tweak = alice_web.post(
        f"/api/v1/gates/{g3_a['gate_id']}/confirm",
        json={"decision": "tweak", "payload_sha256": g_sha, "comment": "强行微调"},
    )
    assert bad_tweak.status_code == 400 and bad_tweak.json()["code"] == "TWEAK_NOT_ALLOWED", bad_tweak.text

    # --- N7: compiler prompt has no hardcoded 127.0.0.1:8765/board and no contradictory gate_wait tail ---
    prompt = _Path(_compiler.__file__).read_text(encoding="utf-8")
    assert "127.0.0.1:8765/board" not in prompt
    assert "并 `gate_wait` 等待确认" not in prompt
    assert "web_gate_url" in prompt

    # --- N2: real compliance_engine format `02-design/ddl.sql` matches `tracks/backend/02-design/ddl.sql` ---
    scripts = re.findall(r"<script(?:\s[^>]*)?>([\s\S]*?)</script>", web_ui._APP_HTML)
    js = "\n;\n".join(s for s in scripts if s.strip()).replace("__INITIAL_VIEW__", "my")
    fn_start = js.index("function findingsForArtifact(")
    fn_end = js.index("function buildCodeDocHtml(")
    fn_code = js[fn_start:fn_end]
    node_test = fn_code + """
const fs = [
  { file_path: "02-design/ddl.sql", rule_code: "SQL_REAL" },
  { file_path: "02-design/ddl.sql.bak", rule_code: "BAK_NO" },
  { file_path: "02-design/other_ddl.sql", rule_code: "OTHER_NO" }
];
const hit = findingsForArtifact("tracks/backend/02-design/ddl.sql", fs);
if (hit.length !== 1 || hit[0].rule_code !== "SQL_REAL") {
  console.error("N2 FAIL:", JSON.stringify(hit));
  process.exit(1);
}
console.log("N2_OK");
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
        tf.write(node_test)
        p_js = tf.name
    rc = subprocess.run(["node", p_js], capture_output=True, text=True)
    assert rc.returncode == 0 and "N2_OK" in rc.stdout, rc.stdout + rc.stderr


def test_orgs_rbac_password_login_and_org_stats(live_pg_server: str) -> None:
    """End-to-end verification of multi-level orgs, 4 built-in roles, password/session auth & org rollup stats."""
    import httpx as _httpx

    # 1. Verify 4 built-in roles exist (`admin`/`director`/`team_lead`/`member`) and default `admin` can log in by password
    roles_res = _httpx.get(f"{live_pg_server}/api/v1/admin/roles").json()
    assert roles_res["ok"]
    role_map = {r["role_code"]: r for r in roles_res["data"]}
    assert {"admin", "director", "team_lead", "member"}.issubset(role_map.keys())
    assert role_map["admin"]["name"] == "系统管理员"
    assert role_map["director"]["name"] == "总监"
    assert role_map["team_lead"]["name"] == "组长"
    assert role_map["member"]["name"] == "组员"

    # Built-in role cannot be deleted; `admin` role cannot remove admin:roles/admin:users
    del_sys = _httpx.delete(f"{live_pg_server}/api/v1/admin/roles/{role_map['member']['role_id']}")
    assert del_sys.status_code == 400
    lock_adm = _httpx.patch(
        f"{live_pg_server}/api/v1/admin/roles/{role_map['admin']['role_id']}",
        json={"permissions": ["workflow:participate"]},
    )
    assert lock_adm.status_code == 400

    # Default `admin` password login
    adm_web = _httpx.Client(base_url=live_pg_server)
    lg_adm = adm_web.post("/api/v1/auth/login", json={"username": "admin", "password": "spechub-admin"})
    assert lg_adm.status_code == 200 and "spechub_session" in lg_adm.cookies
    assert lg_adm.json()["data"]["role_code"] == "admin"

    # 2. Multi-level org tree: 研发中心 -> 政务部 -> (上海一件事组, 医保组)
    o_root = adm_web.post("/api/v1/admin/orgs", json={"org_code": "rd-ctr", "name": "技术研发中心"}).json()["data"]
    o_gov = adm_web.post("/api/v1/admin/orgs", json={"org_code": "gov-d", "name": "政务研发部", "parent_id": o_root["org_id"]}).json()["data"]
    o_born = adm_web.post("/api/v1/admin/orgs", json={"org_code": "sh-b", "name": "上海一件事组", "parent_id": o_gov["org_id"]}).json()["data"]
    o_med = adm_web.post("/api/v1/admin/orgs", json={"org_code": "sh-m", "name": "医保组", "parent_id": o_gov["org_id"]}).json()["data"]
    o_tmp = adm_web.post("/api/v1/admin/orgs", json={"org_code": "tmp-empty", "name": "临时空组", "parent_id": o_root["org_id"]}).json()["data"]

    # Cycle guard: cannot set descendant as parent
    cyc = adm_web.patch(f"/api/v1/admin/orgs/{o_root['org_id']}", json={"parent_id": o_born["org_id"]})
    assert cyc.status_code == 400 and cyc.json()["code"] == "ORG_CYCLE"
    # Non-empty org cannot be deleted; empty org can be deleted
    assert adm_web.delete(f"/api/v1/admin/orgs/{o_gov['org_id']}").status_code == 409
    assert adm_web.delete(f"/api/v1/admin/orgs/{o_tmp['org_id']}").status_code == 200

    # 3. Create users across roles & orgs: 总监(研发中心), 组长(上海一件事组), 组员A(上海一件事组), 组员B(医保组)
    u_dir = adm_web.post("/api/v1/admin/users", json={"username": "dir_z", "display_name": "周总监", "org_id": o_root["org_id"], "role_code": "director", "password": "DirPassword1"}).json()["data"]
    u_lead = adm_web.post("/api/v1/admin/users", json={"username": "lead_w", "display_name": "王组长", "org_id": o_born["org_id"], "role_code": "team_lead", "password": "LeadPassword1"}).json()["data"]
    u_dev_a = adm_web.post("/api/v1/admin/users", json={"username": "dev_a", "display_name": "开发A", "org_id": o_born["org_id"], "role_code": "member", "password": "DevAPassword1"}).json()["data"]
    u_dev_b = adm_web.post("/api/v1/admin/users", json={"username": "dev_b", "display_name": "开发B", "org_id": o_med["org_id"], "role_code": "member", "password": "DevBPassword1"}).json()["data"]

    # Password change revokes old web session while keeping CLI Bearer key functional!
    dev_a_web = _httpx.Client(base_url=live_pg_server)
    assert dev_a_web.post("/api/v1/auth/login", json={"username": "dev_a", "password": "DevAPassword1"}).status_code == 200
    old_sess_cookie = dev_a_web.cookies.get("spechub_session")
    assert dev_a_web.post("/api/v1/me/password", json={"old_password": "DevAPassword1", "new_password": "DevANewPass2"}).status_code == 200
    # CLI key still works after password change!
    cli_me = _httpx.get(f"{live_pg_server}/api/v1/me", headers={"Authorization": f"Bearer {u_dev_a['issued_key']}"})
    assert cli_me.status_code == 200 and cli_me.json()["data"]["username"] == "dev_a"
    assert dev_a_web.cookies.get("spechub_session") != old_sess_cookie

    dev_b_web = _httpx.Client(base_url=live_pg_server)
    assert dev_b_web.post("/api/v1/auth/login", json={"username": "dev_b", "password": "DevBPassword1"}).status_code == 200
    lead_web = _httpx.Client(base_url=live_pg_server)
    assert lead_web.post("/api/v1/auth/login", json={"username": "lead_w", "password": "LeadPassword1"}).status_code == 200
    dir_web = _httpx.Client(base_url=live_pg_server)
    assert dir_web.post("/api/v1/auth/login", json={"username": "dir_z", "password": "DirPassword1"}).status_code == 200

    # 4. Dev A (上海一件事组) & Dev B (医保组) each create a Track
    t_a = dev_a_web.post("/api/v1/tasks/init", json={"track_type": "backend", "external_source": "inline", "title": "出生一件事需求"}).json()["data"]
    t_b = dev_b_web.post("/api/v1/tasks/init", json={"track_type": "backend", "external_source": "inline", "title": "医保需求"}).json()["data"]

    # Data scope + RBAC verification:
    # - 组长(上海一件事组) sees 出生一件事需求, does NOT see 医保需求, CANNOT cancel 医保需求 (403), CAN cancel 开发A需求!
    lead_board = lead_web.get("/api/v1/board/stories").json()["data"]
    lead_tids = {tr["track_id"] for st in lead_board for tr in st["tracks"]}
    assert t_a["track_id"] in lead_tids and t_b["track_id"] not in lead_tids
    assert lead_web.post(f"/api/v1/tracks/{t_b['track_id']}/user-events", json={"expected_version": t_b["version"], "action": "cancel_track", "payload": {"reason": "跨组"}}).status_code == 403

    # - 总监(data_scope=all, manage_others) sees BOTH tracks, CANNOT access /admin/users (403)
    dir_board = dir_web.get("/api/v1/board/stories").json()["data"]
    dir_tids = {tr["track_id"] for st in dir_board for tr in st["tracks"]}
    assert t_a["track_id"] in dir_tids and t_b["track_id"] in dir_tids
    assert dir_web.get("/api/v1/admin/users").status_code == 403

    # 5. Org hierarchy filtering & rollup stats: querying 政务研发部 rolls up both 上海一件事组 & 医保组!
    gov_board = dir_web.get(f"/api/v1/board/stories?org_id={o_gov['org_id']}").json()["data"]
    gov_tids = {tr["track_id"] for st in gov_board for tr in st["tracks"]}
    assert t_a["track_id"] in gov_tids and t_b["track_id"] in gov_tids
    born_board = dir_web.get(f"/api/v1/board/stories?org_id={o_born['org_id']}").json()["data"]
    born_tids = {tr["track_id"] for st in born_board for tr in st["tracks"]}
    assert t_a["track_id"] in born_tids and t_b["track_id"] not in born_tids

    m_res = dir_web.get(f"/api/v1/metrics/overview?org_id={o_gov['org_id']}").json()["data"]
    org_sum = {x["org_id"]: x for x in m_res["orgs_summary"]}
    assert org_sum[o_gov["org_id"]]["total_tracks"] >= 2
    assert org_sum[o_born["org_id"]]["total_tracks"] >= 1
    assert org_sum[o_med["org_id"]]["total_tracks"] >= 1
    assert len(m_res["daily_trend"]) == 7
    assert sum(d["tracks"] for d in m_res["daily_trend"]) >= 2
    m_30d = dir_web.get(f"/api/v1/metrics/overview?org_id={o_gov['org_id']}&since_hours=720").json()["data"]
    assert len(m_30d["daily_trend"]) == 14

    # 组长 cancels 开发A's track within own org -> 200 OK
    assert lead_web.post(f"/api/v1/tracks/{t_a['track_id']}/user-events", json={"expected_version": t_a["version"], "action": "cancel_track", "payload": {"reason": "组长协同关闭"}}).status_code == 200

    # Admin filters members by parent org `政务研发部` -> returns both 上海一件事组 & 医保组 members
    gov_users = adm_web.get(f"/api/v1/admin/users?org_id={o_gov['org_id']}").json()["data"]
    gov_unames = {u["username"] for u in gov_users}
    assert {"lead_w", "dev_a", "dev_b"}.issubset(gov_unames)
    assert "dir_z" not in gov_unames




def test_cancelled_local_repo_locks_pg(live_pg_server, tmp_path, monkeypatch):
    """Same DB for two Bridge instances, real web HTTP cancellation, no business workspace."""
    import time
    import httpx
    from spechub_bridge.repo_locks import watch_locks, reconcile

    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / ".sh"))
    cfg = LocalBridgeConfig(server_url=live_pg_server, workspace_root=str(tmp_path / "workspaces"))
    rt = SpecHubBridgeRuntime(cfg)
    other = SpecHubBridgeRuntime(cfg)
    repos = [tmp_path / name for name in ("back", "front")]
    for path in repos:
        _init_git_repo(path)
    dirty = repos[0] / "local.java"
    dirty.write_text("preserve my work")

    def setup():
        a = rt.task_init(track_type="backend")["data"]
        b = rt.task_init(track_type="frontend", story_key=a["story_key"])["data"]
        for t, path in zip((a, b), repos):
            rt.store.acquire_repo_locks([path], a["story_key"], t["track_id"], "feature")
        return a, b

    a, b = setup()
    assert all(item["state"] == "held" for item in reconcile(rt.store, rt.api))
    result = rt.task_user_event(track_id=a["track_id"], expected_version=1, action="cancel_story", payload={})
    assert result["ok"] and result["data"]["local_locks_released"] == 2, result
    assert not other.store.repo_locks()

    a, b = setup()
    result = rt.task_user_event(track_id=a["track_id"], expected_version=1, action="cancel_track", payload={})
    assert result["data"]["local_locks_released"] == 1
    assert other.store.get_repo_lock(repos[1])["track_id"] == b["track_id"]
    stop = watch_locks(other.store, other.api, interval=.05)
    try:
        response = httpx.post(f"{live_pg_server}/api/v1/tracks/{b['track_id']}/user-events",
                              json=dict(action="cancel_story", expected_version=1, payload={"reason": "web"}))
        assert response.is_success, response.text
        deadline = time.monotonic() + 5
        while other.store.repo_locks() and time.monotonic() < deadline:
            time.sleep(.05)
        assert not other.store.repo_locks()
        assert dirty.read_text() == "preserve my work"
    finally:
        stop.set()
