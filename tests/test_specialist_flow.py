"""Real Bridge/HTTP/PG and disposable Git only. No model or existing task."""
import json
import socket
import subprocess

import pytest
from pathlib import Path

from pg_isolation import isolated_pg_server
from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.local_store import BridgeError
from spechub_bridge.server import SpecHubBridgeRuntime
from test_test_analysis import _init_git_repo, TONGBAN_PACK_DIR


@pytest.mark.parametrize("nested", [False, True])
def test_specialist_round(tmp_path, monkeypatch, nested):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SPECHUB_CLIENT", "opencode1")
    repo = (tmp_path / "shanghai" if nested else tmp_path) / "sample"
    _init_git_repo(repo)
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()
    git("checkout", "-q", "-b", "story_base")
    (repo / "old.xml").write_text("<mapper>$" + "{old}</mapper>")
    git("add", "old.xml")
    git("commit", "-q", "-m", "fixture business baseline")
    start = git("rev-parse", "HEAD")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with isolated_pg_server("specialist", port=port, test_analysis_default_policy="always" if nested else "off") as (url, _):
        cfg = LocalBridgeConfig(server_url=url, code_roots=[str(tmp_path)], pack_paths=[str(TONGBAN_PACK_DIR)])
        rt = SpecHubBridgeRuntime(cfg)

        def ok(r):
            assert r["ok"], (r.get("code"), r.get("message"), r.get("details"))
            return r["data"]

        project = None
        if nested:
            project = "nested-project"
            _init_git_repo(tmp_path / "other" / "sample")
            # A local filesystem origin keeps this test isolated from remote Git servers.
            remote = (tmp_path / "upstream.git").resolve()
            subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
            subprocess.run(["git", "remote", "add", "origin", remote.as_uri()], cwd=repo, check=True)
            rt.api.request("POST", "/api/v1/projects", json_body={
                "project_key": project, "name": "nested", "repos_registry": [
                    dict(name="sample", git_url=remote.as_uri())]}, is_write=True)
        track = ok(rt.task_init(project_key=project, title="隔离示例", track_type="backend", stack_profile="java-backend"))
        tid = track["track_id"]
        if nested:
            scoped = ok(rt.repo_root(track_id=tid, repo_names=["sample"]))
            assert scoped["resolved_repos"]["sample"]["path"] == str(repo.resolve())
            unscoped = ok(rt.repo_root(repo_names=["sample"]))
            assert unscoped["resolved_repos"]["sample"]["error"] == "REPO_AMBIGUOUS"

        def dispatch(role, ver):
            return ok(rt.task_dispatch(track_id=tid, role=role, expected_version=ver, engine="opencode1"))

        def args(d):
            return dict(track_id=tid, run_id=d["run_id"], execution_id=d["execution_id"],
                        expected_version=d["track_version"], outcome="succeeded", engine="opencode1")

        def submit(d, **fields):
            body = dict(execution_id=d["execution_id"], outcome="succeeded", **fields)
            return rt.artifact_commit(run_token=d["run_token"], files=[dict(
                rel_path=d["receipt_rel_path"], kind="handoff_json", content=json.dumps(body))])

        def approve(result, gate_type):
            gate = ok(rt.gate_request(track_id=tid, gate_type=gate_type, expected_version=result["version"],
                summary="fixture", payload=dict(change_repos=["sample"])))
            return ok(rt.gate_confirm(gate_id=gate["gate_id"], decision="approve",
                payload_sha256=gate["payload_sha256"]))["track_version"]

        req = dispatch("requirement", track["version"])
        assert req["work_brief"]["method"] == "requirement.initial"
        ok(rt.artifact_commit(run_token=req["run_token"], files=[dict(
            rel_path="01-requirement/req.md", kind="requirement_doc", content="独立审核")]))
        rec = ok(rt.task_record(**args(req), result_json=dict(change_repos=["sample"])))
        des = dispatch("design", approve(rec, "confirm_design_scope"))
        assert submit(des, quality_checks=[])["code"] == "RECEIPT_INCOMPLETE"
        ok(submit(des, capability_evidence=[dict(repo="sample", file="src/BornService.java", line=1,
                  symbol="BornService", capability="file_io")], change_kind="new", must_preserve=["原流程不变"], quality_checks=[
            dict(check_id="repeat", repo="sample", subject="申请", scenario="重复审核", expected="拒绝")]))
        ver = approve(ok(rt.task_record(**args(des))), "confirm_design")
        bad = rt.task_dispatch(track_id=tid, role="development", expected_version=ver,
                               scope=dict(base_ref="no-such-ref"), engine="opencode1")
        assert bad["code"] == "INVALID_BASE_REF", bad
        repeated = rt.task_dispatch(track_id=tid, role="development", expected_version=ver,
                                    scope=dict(base_ref="no-such-ref"), engine="opencode1")
        assert repeated["details"]["blocker_id"] == bad["details"]["blocker_id"]
        if not nested:
            repo.rename(tmp_path / "renamed")
            missing = rt.task_dispatch(track_id=tid, role="development", expected_version=ver, engine="opencode1")
            assert missing["code"] == "REPO_NOT_FOUND" and missing["details"]["blocker_id"] != bad["details"]["blocker_id"]
            (tmp_path / "renamed").rename(repo)
        state = ok(rt.task_inspect(track_id=tid))
        assert state["track"]["version"] == ver and not state.get("active_run")
        assert not rt.store.get_repo_lock(repo)
        dev = dispatch("development", ver)
        assert dev["specialist_enabled"] and not dev["local_tools"]["knowledge_read"]
        assert dev["work_brief"]["method"] == "development.new"
        handoff = json.loads(Path(dev["workspace_dir"], dev["handoff_rel_path"]).read_text())
        assert handoff["work"]["must_preserve"] == ["原流程不变"] and not handoff["work"]["quality_gap"]
        assert handoff["capability_candidates"][0]["local"] == "candidate"
        assert not handoff["capabilities"]
        token = dev["run_token"]
        branch = dict(run_token=token, branch_name="story_pilot")
        assert rt.git_prepare_branch(**branch, ack_spec_bundle_id=dev["spec_bundle_id"])["code"] == "SPEC_NOT_LOADED"
        first = ok(rt.spec_get_rules(run_token=token))
        planned = handoff["workspace"]["planned_branch"]
        assert planned.endswith("_隔离示例") and dev["planned_branch"] == planned
        assert ok(rt.git_prepare_branch(run_token=token, base_ref="story_base"))["target_branch"] == planned
        assert ok(rt.task_inspect(track_id=tid))["track"]["git_bases"] == {"sample": start}
        git("branch", "-f", "story_base", "main")  # The moving name is no longer authoritative.
        assert ok(rt.git_prepare_branch(run_token=token))["repos"][0]["base_commit"] == start
        java = repo / "src/BornService.java"
        java.write_text(java.read_text().replace("// old", "// updated"))
        dest = Path(dev["workspace_dir"], dev["receipt_rel_path"])
        bad = submit(dev)
        assert bad["code"] == "RECEIPT_INCOMPLETE" and not dest.exists()
        fields = {e["field"] for e in bad["details"]["errors"]}
        assert {"spec_get_rules", "spec_lint_files", "spec_compliance", "implementation"} <= fields
        assert submit(dev)["code"] == "RECEIPT_STALLED"
        second = ok(rt.spec_get_rules(run_token=token))
        assert second["rule_count"] > first["rule_count"]
        # A stale finding must survive a rejected scan, then be resolved by a valid full scan.
        sync_path = f"/api/v1/tracks/{tid}/lint-sync"
        tree = ok(rt.git_review_snapshot(run_token=token))["code_tree_sha"]
        old = dict(finding_fingerprint="a" * 64, pack_name="fixture", rule_code="HISTORIC", rule_title="old",
                   severity="blocker", file_path="sample/old.xml", line_no=1, message="historic")
        sync = dict(run_id=dev["run_id"], scanned_repos=["sample"], findings=[old], code_tree_sha=tree)
        rt.api.request("POST", sync_path, json_body=sync, is_write=True)
        wrong = {"sample": dict(tree["sample"], base_commit=git("rev-parse", "main"))}
        with pytest.raises(BridgeError) as exc:
            rt.api.request("POST", sync_path, json_body=dict(sync, findings=[], code_tree_sha=wrong), is_write=True)
        assert exc.value.code == "GIT_BASE_MISMATCH"
        git("branch", "-m", "other_branch")
        assert rt.spec_lint_files(run_token=token)["code"] == "BRANCH_MISMATCH"
        git("branch", "-m", planned)
        assert ok(rt.task_inspect(track_id=tid))["open_lint_blockers"] == 1
        scan = ok(rt.spec_lint_files(run_token=token))
        assert ok(rt.task_inspect(track_id=tid))["open_lint_blockers"] == 0
        assert not scan["reselect_required"]
        snapshot = ok(rt.git_review_snapshot(run_token=token))
        assert snapshot["snapshots"][0]["changed_files"] == ["src/BornService.java"]
        assert snapshot["code_tree_sha"]["sample"]["base_commit"] == start
        ref = dict(repo="sample", file="src/BornService.java", line=3)
        completed = dict(implementation=[dict(ref, expected="拒绝", observed="仅脚本样本", verification="unverified")],
            spec_compliance=[dict(rule_code=code, status="compliant", evidence=[ref]) for code in scan["loaded_rule_codes"]])
        ok(submit(dev, **completed))
        assert dest.exists()
        assert rt.task_record(**args(dev), result_json=completed)["code"] == "RECEIPT_REQUIRED"
        original = dest.read_text()
        dest.write_text(json.dumps(dict(json.loads(original), summary="rewrite")))
        assert rt.task_record(**args(dev))["code"] == "RECEIPT_MISMATCH"
        dest.write_text(original)
        before = java.read_text()
        java.write_text(before + "// drift\n")
        assert rt.task_record(**args(dev))["code"] == "DEVELOPMENT_SNAPSHOT_STALE"
        java.write_text(before)
        git("branch", "-m", "wrong_branch")
        assert rt.task_record(**args(dev))["code"] == "BRANCH_MISMATCH"
        git("branch", "-m", planned)
        assert not rt.git_prepare_branch(run_token=token, base_ref="main")["ok"]
        assert rt.task_record(**args(dev))["code"] == "BRANCH_PREPARE_FAILED"
        ok(rt.git_prepare_branch(run_token=token))
        final = ok(rt.task_record(**args(dev)))
        assert final["next_stage"] == "REVIEW_RUNNING"
        review = dispatch("code-review", final["version"])
        review_ctx = json.loads(Path(review["workspace_dir"], review["handoff_rel_path"]).read_text())
        assert "capability_candidates" not in review_ctx and not review_ctx["sources"]
        ok(rt.spec_get_rules(run_token=review["run_token"]))
        report = ok(rt.review_report_render(run_token=review["run_token"], report_type="code", report=dict(
            requirement_id="fixture", repository_name="sample", issues=[])))
        assert report["review_conclusion"] == "评审通过"
        result = dict(open_findings=[], code_tree_sha=json.loads(original)["code_tree_sha"],
                      report_paths=[report["report_rel_path"]])
        assert submit(review, **result, review_conclusion="评审不通过")["code"] == "RECEIPT_INCOMPLETE"
        ok(submit(review, **result, review_conclusion=report["review_conclusion"]))
        confirmed = ok(rt.task_record(**args(review)))
        if nested:
            assert confirmed["next_stage"] == "TEST_ANALYSIS_RUNNING"
            test = dispatch("test-analysis", confirmed["version"])
            assert test["work_brief"]["method"] == "test-analysis.initial"
            token = test["run_token"]
            plan = dict(points=[dict(id="P", rule="重复审核", basis="设计")],
                        cases=[dict(module="审核", category="状态流转", priority="P0", preconditions=[],
                                    input={}, steps=["重复提交"], point_ids=["P"], title="重提", expected="拒绝", check_id="repeat")])
            incomplete = dict(plan, cases=[dict(plan["cases"][0], steps=[])])
            rejected = rt.test_plan_save(run_token=token, plan=incomplete)
            assert rejected["code"] == "INVALID_TEST_PLAN"
            saved = ok(rt.test_plan_save(run_token=token, plan=plan))
            assert saved["case_ids"] == ["BE-001"]
            ok(rt.git_review_snapshot(run_token=token))
            codes = ok(rt.spec_get_rules(run_token=token))["required_rule_codes"]
            ok(rt.test_finalize(run_token=token, result=dict(
                case_results=[dict(id="BE-001", status="UNVERIFIED", inferred="需要验证并发行为")],
                rules=[dict(rule_code=code, case_ids=["BE-001"]) for code in codes])))
            confirmed = ok(rt.task_record(**args(test)))
        assert confirmed["next_stage"] == "CODE_CONFIRMING"
        git("branch", "-m", "wrong_branch")
        assert rt.gate_request(track_id=tid, gate_type="confirm_code", expected_version=confirmed["version"],
                               summary="mismatch", payload={})["code"] == "BRANCH_MISMATCH"
        git("branch", "-m", planned)
        gate = ok(rt.gate_request(track_id=tid, gate_type="confirm_code", expected_version=confirmed["version"],
            summary="fixture", payload=dict(review_conclusion="评审通过", code_tree_sha=result["code_tree_sha"])))
        version = ok(rt.gate_confirm(gate_id=gate["gate_id"], decision="approve",
                                    payload_sha256=gate["payload_sha256"]))["track_version"]
        delivery = dispatch("delivery", version)
        assert delivery["work_brief"]["method"] == "delivery.initial"
        handoff = json.loads(Path(delivery["workspace_dir"], delivery["handoff_rel_path"]).read_text())
        assert handoff["delivery_context"]["matches_approval"]
        ok(submit(delivery, summary="仅供隔离验收"))
        version = ok(rt.task_record(**args(delivery)))["version"]
        assert rt.gate_request(track_id=tid, gate_type="git_authorize", expected_version=version, summary="old",
                               payload=dict(local_branch="stale"))["code"] == "BRANCH_MISMATCH"
        auth = ok(rt.gate_request(track_id=tid, gate_type="git_authorize", expected_version=version, summary="test",
                                payload=dict(repos=["sample"], target_branch=planned)))
        ok(rt.gate_confirm(gate_id=auth["gate_id"], decision="defer", payload_sha256=auth["payload_sha256"]))
        assert ok(rt.task_inspect(track_id=tid))["next_action"]["type"] == "deferred"
