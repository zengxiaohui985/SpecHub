"""Checks for role compilation, retrieval and immutable static test histories."""
import asyncio
import json
from pathlib import Path

import pytest

from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.executors.code_search_exec import snapshot_view
from spechub_bridge.executors.test_report_exec import normalize_plan
from spechub_bridge.handoff import materialize, receipt
from spechub_bridge.local_store import BridgeError
from spechub_bridge.server import SpecHubBridgeRuntime, create_mcp_server
from spechub_content.case_suite import expand, merge_round
from spechub_content.compiler import compile_codex_target, compile_opencode_target


def test_compiled_new_round(tmp_path):
    for version in (1, 2, 3):
        root = tmp_path / str(version)
        if version == 3:
            compile_codex_target(target_codex_dir=root, stack_profile="demo", pack_paths=[])
            def read(name):
                return (root / "skills" / name / "SKILL.md").read_text()
        else:
            compile_opencode_target(target_opencode_dir=root, version=version, stack_profile="demo", pack_paths=[])
            def read(name):
                return (root / "agents" / f"{name}.md").read_text()
        main = read("spechub")
        assert "全新子会话" in main and "resume_engine_session_id" not in main
        assert "handoff_rel_path" in main and "brief=true" in main
        if version == 1:
            assert "禁止传 task_id" in main
        if version == 2:
            assert "禁止传 `sessionID`" in main
        if version == 3:
            assert 'engine="codex"' in main and 'engine="opencode2"' not in main
        for role in ("requirement", "design", "development", "code-review", "test-analysis", "delivery"):
            assert "回执 JSON 必填 execution_id 和 outcome" in read("spechub-" + role)
        worker = read("spechub-test-analysis")
        for text in ("case_results", "resume_plan", "selected_case_ids", "handoff.json", "next_offset"):
            assert text in worker


def test_snapshot_pages_mcp(tmp_path, monkeypatch):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    rt = SpecHubBridgeRuntime(LocalBridgeConfig())
    audits = []
    monkeypatch.setattr(rt.api, "record_audit_best_effort", lambda **kw: audits.append(kw))
    ctx = dict(role="code-review", run_id="r", track_id="t", change_repos=["a", "b"])
    monkeypatch.setattr(rt.api, "request", lambda *args, **kwargs: ctx)
    first = "diff --git a/One Controller.java b/One Controller.java\n" + "+提交\n" * 2000
    other = "diff --git a/Other.java b/Other.java\n+hidden\n"
    entries = [dict(repo=r, changed_files=["One Controller.java", "Other.java", "NewController.java"],
                    untracked_files=["NewController.java"], diff_text=first+other, branch="story") for r in ("a", "b")]
    snap = dict(code_tree_sha={"a": {}, "b": {}}, aggregate_code_sha256="sha", snapshots=entries)
    monkeypatch.setattr("spechub_bridge.server.build_review_snapshot", lambda **kwargs: snap)
    mcp = create_mcp_server(rt)

    def call(**params):
        res = asyncio.run(mcp.call_tool("git_review_snapshot", dict(run_token="test", **params)))
        return json.loads(res.content[0].text)

    assert call(view="full")["data"] == snap
    assert call()["data"]["view"] == "files"
    assert call(view="summary")["data"]["repos"][0]["changed"] == 3
    page = call(view="files", suffix="Controller.java", limit=3)["data"]
    assert page["remaining"] == 1 and page["total"] == 4 and "snapshots" not in page
    last = call(view="files", suffix="Controller.java", offset=page["next_offset"], expected_sha="sha")["data"]
    assert last["files"] == [dict(repo="b", path="NewController.java", untracked=True)]
    args = dict(view="diff", path="One Controller.java")
    assert call(**args)["code"] == "INVALID_DIFF_PATH"
    page = call(**args, repo="a", limit=100)["data"]
    end = call(**args, repo="a", offset=page["next_offset"], expected_sha="sha")["data"]
    assert page["diff_text"] + end["diff_text"] == first
    assert call(view="diff", repo="b", path="NewController.java")["data"]["untracked"]
    assert call(view="files", offset=3, expected_sha="old")["code"] == "SNAPSHOT_CHANGED"
    assert call(view="summary", repos=["other"])["code"] == "REPO_FORBIDDEN"
    assert len(audits) == 11 and audits[-1]["role"] == "code-review"
    assert snapshot_view(snap) is snap


def test_handoff_recovery_and_receipt_boundary(tmp_path):
    index = dict(track_key="be", execution_id="e", artifacts=[dict(path="absent", sha256="x")],
                 workspace=dict(allowed_repos=[]))
    data = dict(handoff=index, run_token="secret")
    materialize(data, tmp_path, [])
    target = tmp_path / data["handoff_rel_path"]
    assert "secret" not in target.read_text() and index["artifacts"][0]["local"] == "missing"
    target.unlink()
    materialize(dict(handoff=index), tmp_path, [])
    assert target.is_file()
    other = dict(handoff=dict(index, artifacts=[dict(path="../outside")]))
    materialize(other, tmp_path, [])
    assert other["handoff_status"] == "inline"
    with pytest.raises(BridgeError, match="在途"):
        receipt(tmp_path, "be", dict(run_id="r", execution_id="other"), "r", "e", "succeeded")


def test_human_items_not_retested_and_extra_fields_rejected():
    statuses = ["NEEDS_CONFIRMATION", "UNVERIFIED", "NOT_APPLICABLE", "MISMATCH"]
    plan = normalize_plan(dict(points=[dict(id="p", rule="提交", basis="需求")],
                               cases=[dict(id=str(i), title="事项", point_ids=["p"], expected="处理")
                                      for i in range(len(statuses))]))
    updates = [dict(id=str(i), inferred="待核实", status=status) for i, status in enumerate(statuses)]
    updates[-1]["evidence"] = [dict(repo="repo", file="X", lines=["2"])]
    result = expand(plan, dict(case_results=updates, execution_id="first", findings=[dict(case_ids=["3"])],
                               baseline=dict(code_tree_sha={})), False)
    suite = merge_round(dict(mode="initial", suite_version="one", plan=plan), plan, result)
    sub = suite["next_plan"]
    assert [c["id"] for c in sub["cases"]] == ["3"]
    task = dict(mode="retest", suite_version="one", plan=sub, history=suite["rows"], selected_case_ids=["3"])
    update = dict(updates[-1], status="MATCH")
    good = expand(sub, dict(case_results=[update], execution_id="second", baseline=dict(code_tree_sha={})), True)
    final = merge_round(task, sub, good)
    assert final["next_plan"]["cases"] == []
    assert final["progress"]["counts"]["MATCH"] == 1 and final["rows"][:3] == suite["rows"][:3]
    for invalid in (dict(good, cases=good["cases"]*2), dict(good, cases=result["cases"]),
                    dict(good, cases=[dict(good["cases"][0], expected="不同")]),
                    dict(good, cases=[dict(good["cases"][0], evidence=[])])):
        with pytest.raises(ValueError):
            merge_round(task, sub, invalid)


@pytest.mark.asyncio
async def test_select_round_track_and_requirement_boundary():
    from types import SimpleNamespace
    from uuid import uuid4
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from spechub_server.models import Run
    from spechub_server.services.case_queue import select_round

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Run.__table__.create)
    story = SimpleNamespace(req_snapshot_sha="v1")
    track = SimpleNamespace(id=uuid4())
    async with async_sessionmaker(engine)() as db:
        db.add(Run(id=uuid4(), track_id=track.id, story_id=uuid4(), role="test-analysis", engine="codex",
                   status="failed", execution_id="e0", run_token_hash="irrelevant",
                   input_scope={"_test": dict(req_snapshot_sha="v1", suite_version="e0", mode="initial",
                                              plan={"cases": [{"id": "x"}]}, selected_case_ids=[])}))
        await db.commit()
        assert (await select_round(db, story, track, "e1"))["suite_version"] == "e0"
        assert (await select_round(db, story, SimpleNamespace(id=uuid4()), "e2"))["suite_version"] == "e2"
        story.req_snapshot_sha = "v2"
        assert (await select_round(db, story, track, "e3"))["suite_version"] == "e3"
    await engine.dispose()


def test_incremental_and_full_reports_agree(tmp_path):
    from spechub_bridge.executors.test_report_exec import render_test_analysis_report, save_test_plan

    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "repo" / "test.java").write_text("submit();\n")
    plan = normalize_plan(dict(points=[dict(id="p", rule="提交", basis="需求")],
                               cases=[dict(id="C1", title="场景", point_ids=["p"], expected="受理")]))
    save_test_plan(plan, tmp_path)
    change = dict(id="C1", inferred="已处理", status="MATCH", evidence=[dict(repo="repo", file="test.java", lines=["1"])])
    outputs = []
    for payload in (dict(points=plan["points"], cases=[{**plan["cases"][0], **change}]), dict(case_results=[change])):
        render_test_analysis_report(result=payload, output_dir=tmp_path, story_key="SH", track_key="backend",
                                    execution_id="one", depth="light", code_tree_sha={}, code_roots=[str(tmp_path)],
                                    test_scope=dict(mode="initial", suite_version="one", plan=plan))
        doc = json.loads((tmp_path / "test-result.json").read_text())
        doc.pop("generated_at")
        outputs.append(doc)
    assert outputs[0] == outputs[1]
