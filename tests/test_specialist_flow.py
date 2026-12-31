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


@pytest.mark.parametrize("nested", [False, True, "cycle"])
def test_specialist_round(tmp_path, monkeypatch, nested):
    cycle = nested == "cycle"
    nested = nested is True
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
        assert req["work_brief"]["preflight"]
        source = "暂停期内禁止申报，历史补正不受影响。"
        focus = ok(rt.requirement_fetch(run_token=req["run_token"], source_type="inline",
                                       inline_content=source))["analysis_focus"]
        assert set(focus) == {"state", "time", "preserve"}
        assert submit(req)["code"] == "RECEIPT_INCOMPLETE"
        analysis = dict(goal="暂停申报", issues=[dict(kind="question", question="结束日是否包含？", impact="影响当天申报")],
                        rules=[dict(id="R1", kind="rule", text="暂停申报", quote="禁止申报"),
                               dict(id="R2", kind="preserve", text="允许补正", quote="历史补正不受影响")],
                        scenarios=[dict(rule_id="R1", when="暂停期提交", expected="拒绝", basis="explicit", topics=["time"]),
                                   dict(rule_id="R2", when="补正", expected="原流程", basis="explicit", topics=["state", "preserve"])])
        original = dict(outcome="succeeded", execution_id=req["execution_id"], change_repos=["sample"], analysis=analysis)
        ok(rt.artifact_commit(run_token=req["run_token"], files=[
            dict(rel_path=req["receipt_rel_path"], kind="handoff_json", content=json.dumps(original)),
            dict(rel_path="01-requirement/req.md", kind="requirement_doc", content=source)]))
        assert rt.task_record(**args(req), result_json=original)["code"] == "RECEIPT_REQUIRED"
        rec = ok(rt.task_record(**args(req)))
        sid = ok(rt.task_inspect(track_id=tid))["story"]["story_id"]
        documents = rt.api.request("GET", f"/api/v1/stories/{sid}/artifacts/latest")
        report, = [item for item in documents if item["kind"] == "requirement_analysis"]
        assert "历史补正不受影响" in report["content_text"]
        assert next(item["content_text"] for item in documents if item["rel_path"] == "01-requirement/req.md") == source
        des = dispatch("design", approve(rec, "confirm_design_scope"))
        context = json.loads(Path(des["workspace_dir"], des["handoff_rel_path"]).read_text())
        assert context["requirement_analysis"]["rules"][1]["kind"] == "preserve"
        assert context["requirement_analysis"]["issues"][0]["kind"] == "question"
        assert "quote" not in context["requirement_analysis"]["rules"][0]
        assert submit(des, quality_checks=[])["code"] == "RECEIPT_INCOMPLETE"
        assert context["work"]["design_plan"]["requires_preserve"]
        ref = dict(repo="sample", file="src/BornService.java", line=1, symbol="submit")
        plan = dict(summary="在提交前判断重复审核", reuse=["复用原提交校验"], gaps=["待核对并发"],
            flows=[dict(entry="提交", chain="submit", impact="审核", evidence=[ref])],
            decisions=[dict(id="D1", choice="提交前判断", reason="防重复",
                alternatives=["事后检查太迟"], counterexample="并发到达", response="条件更新", rule_ids=["R1", "R2"], check_ids=["repeat"])],
            steps=[dict(action="加条件", verify="提交两次")], safeguards=[])
        fields = dict(design=plan, risk_tags=[], planned_files=["sample/src/BornService.java"],
            change_kind="new", must_preserve=["原流程不变"],
            quality_checks=[dict(check_id="repeat", repo="sample", subject="申请", scenario="重复审核", expected="拒绝")])
        assert submit(des, **fields)["code"] == "RECEIPT_INCOMPLETE"
        plan["detail"] = dict(scope="提交入口", clarifications=[], architecture="审核时做条件更新",
            features=[dict(name="审核", entry="submit", current="直接写入", logic=["按状态更新"],
                           failures=["重复审核拒绝"], decision_ids=["D1"],
                           specifics={"Z并发与兼容": ["只更新一次"], "A校验": ["核实条件"]})],
            contracts=[], data=["复用现有状态字段"], operations=["应用回退"],
            files=[dict(path="sample/src/BornService.java", action="修改", purpose="审核前校验")])
        invalid = submit(des, **fields)
        assert invalid["code"] == "RECEIPT_INCOMPLETE" and "submit" in str(invalid["details"])
        ref["line"] = 2
        ok(submit(des, **fields, capability_evidence=[dict(repo="sample", file="src/BornService.java", line=1,
                  symbol="BornService", capability="file_io")]))
        ver = approve(ok(rt.task_record(**args(des))), "confirm_design")
        docs = rt.api.request("GET", f"/api/v1/stories/{sid}/artifacts/latest")
        for kind in ("design_doc", "design_report"):
            doc, = [item for item in docs if item["kind"] == kind]
            text = doc["content_text"]
            assert text.index("功能详细设计") < text.index("计划改动文件")
            assert text.count("并发到达") == 1
            assert text.index("Z并发与兼容") < text.index("A校验")
            assert "并发到达" in doc["content_text"] and "只更新一次" in doc["content_text"]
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
        assert handoff["work"]["design_brief"]["features"][0]["name"] == "审核"
        assert handoff["work"]["design_brief"]["execution_id"] == des["execution_id"]
        assert not any(x["path"].endswith("design.html") for x in handoff["artifacts"])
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
        assert submit(dev, **completed)["code"] == "RECEIPT_INCOMPLETE"
        completed["implementation"][0].update(feature="审核", before="未检查", change="增加检查", check_ids=["repeat"])
        completed["development"] = dict(differences=[], contracts=[], compatibility=["保留原流程"],
                                        pending=[], build="未编译 <fixture>", fixes=[])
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
        docs = rt.api.request("GET", f"/api/v1/stories/{sid}/artifacts/latest")
        record, = [item for item in docs if item["kind"] == "development_report"]
        assert dev["execution_id"] in record["rel_path"]
        text = record["content_text"]
        assert "未编译 &lt;fixture&gt;" in text and "未验证" in text and "仅脚本样本" in text
        assert "src/BornService.java" in text and "增加检查" in text and "重复审核" in text
        assert "计划外改动" not in text and "待核对" not in text
        review = dispatch("code-review", final["version"])
        review_ctx = json.loads(Path(review["workspace_dir"], review["handoff_rel_path"]).read_text())
        assert "仅脚本样本" not in str(review_ctx) and "development.html" not in str(review_ctx)
        assert "capability_candidates" not in review_ctx and not review_ctx["sources"]
        ok(rt.spec_get_rules(run_token=review["run_token"]))
        plan_review = review_ctx["work"]["review_plan"]
        assert plan_review["features"] == ["审核"] and plan_review["mode"] == "full"
        ok(rt.spec_lint_files(run_token=review["run_token"]))
        result = dict(open_findings=[], sql_open_findings=[], code_tree_sha=json.loads(original)["code_tree_sha"],
            review=dict(differences=["核对计划"], impact_analysis=["原流程不变"], historical=[], exemptions=[],
                excluded_findings=[], verification_gaps=[], sql_checks=[], investigations=[], recheck_results=[],
                feature_reviews=[dict(feature="审核", files=["sample/src/BornService.java"], basis="设计",
                                      chain="审核入口", paths="重复提交", result="拒绝")],
                technical_checks=[dict(subject="幂等", evidence="状态检查", result="拒绝<script>")]))
        assert submit(review, **result, review_conclusion="评审不通过")["code"] == "RECEIPT_INCOMPLETE"
        if cycle:
            issue = dict(id="CR-1", feature="审核", severity="Major", title="重复审核",
                         trigger="连续审核", expected="拒绝", observed="可写入", chain="入口到写入",
                         impact="重复更新", basis="原设计", countercheck="核对上游", premise="缺少约束",
                         suggestion="校验状态", acceptance="只写一次", evidence=[ref])
            result["open_findings"] = [issue]
            for n in range(3):
                ok(submit(review, **result))
                back = ok(rt.task_record(**args(review)))
                if n < 2:
                    assert back["next_stage"] == "DEVELOPMENT_RUNNING"
                    repair = dispatch("development", back["version"])
                    request = json.loads(Path(repair["workspace_dir"], repair["handoff_rel_path"]).read_text())
                    assert request["fixes"][0]["id"] == "CR-1"
                    tok = repair["run_token"]
                    ok(rt.spec_get_rules(run_token=tok))
                    ok(rt.git_prepare_branch(run_token=tok))
                    java.write_text(java.read_text() + f"// change {n}\n")
                    ok(rt.spec_get_rules(run_token=tok))
                    ok(rt.spec_lint_files(run_token=tok))
                    completed["development"]["fixes"] = [dict(id="CR-1", reason="缺少约束",
                        action="增加判断", verification="检查入口", premise="缺少约束")]
                    ok(submit(repair, **completed))
                    back = ok(rt.task_record(**args(repair)))
                assert back["next_stage"] == "REVIEW_RUNNING"
                review = dispatch("code-review", back["version"])
                ok(rt.spec_get_rules(run_token=review["run_token"]))
                ok(rt.spec_lint_files(run_token=review["run_token"]))
                result.pop("code_tree_sha", None)
                result["review"]["recheck_results"] = [dict(id="CR-1", status="open", evidence="仍可重复写入")]
            assert review["work_brief"]["method"] == "code-review.premise_review"
            assert submit(review, **result)["code"] == "RECEIPT_INCOMPLETE"
            result["review"]["investigations"] = [dict(id="CR-1", premise="缺少约束",
                prediction="两次均写入", distribution="第二次均拒绝", observation="更新条件排除旧状态",
                decision="false_positive", basis="数据库更新条件")]
            result["review"]["recheck_results"] = [dict(id="CR-1", status="excluded", evidence="条件更新")]
            result["open_findings"] = []
            ok(submit(review, **result))
            assert ok(rt.task_record(**args(review)))["next_stage"] == "CODE_CONFIRMING"
            return
        ok(submit(review, **result))
        confirmed = ok(rt.task_record(**args(review)))
        report_path = plan_review["directory"] + "review.html"
        report_doc, = [item for item in rt.api.request("GET", f"/api/v1/stories/{sid}/artifacts/latest")
                       if item["rel_path"] == report_path]
        assert "拒绝&lt;script&gt;" in report_doc["content_text"]
        if nested:
            assert confirmed["next_stage"] == "TEST_ANALYSIS_RUNNING"
            test = dispatch("test-analysis", confirmed["version"])
            assert test["work_brief"]["method"] == "test-analysis.initial"
            token = test["run_token"]
            test_input = json.loads(Path(test["workspace_dir"], test["handoff_rel_path"]).read_text())
            assert test_input["test"]["case_template"] == 3
            assert "状态迁移" in {s["method"] for s in test_input["test_strategy"]}
            assert "requirement_analysis" in test_input
            assert test_input["approved_contracts"] == []
            plan = dict(points=[dict(id="P", rule="重复审核", basis="设计")],
                        cases=[dict(module="审核", category="状态流转", priority="P0", preconditions=[],
                                    method="状态迁移", expectations=[dict(id="A1", kind="result", expected="拒绝"),
                                    dict(id="A2", kind="forbidden", expected="不能重复更新")],
                                    input={}, steps=["重复提交"], point_ids=["P"], title="重提", expected="拒绝", check_id="repeat")])
            incomplete = dict(plan, cases=[dict(plan["cases"][0], steps=[])])
            rejected = rt.test_plan_save(run_token=token, plan=incomplete)
            assert rejected["code"] == "INVALID_TEST_PLAN"
            saved = ok(rt.test_plan_save(run_token=token, plan=plan))
            assert saved["case_ids"] == ["BE-001"]
            ok(rt.git_review_snapshot(run_token=token))
            codes = ok(rt.spec_get_rules(run_token=token))["required_rule_codes"]
            ok(rt.test_finalize(run_token=token, result=dict(
                case_results=[dict(id="BE-001", status="UNVERIFIED", inferred="需要验证并发行为", retest="模拟并发请求",
                    assertion_results=[dict(id=k, status="UNVERIFIED", inferred="缺并发环境") for k in ("A1", "A2")])],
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
        assert handoff["specialist"]["delivery_template"] == 2
        assert "quality" not in handoff["delivery"]
        assert not submit(delivery, summary="缺少清单")["ok"]
        ok(submit(delivery, delivery=dict(repos={"sample": dict(change="审核前校验", commit_message="feat: 审核")},
                                          apis=[], configs=[], mr_description="审核")))
        doc = Path(delivery["workspace_dir"], "tracks", handoff["track_key"], "04-delivery", delivery["execution_id"], "delivery.html")
        assert "feat: 审核" in doc.read_text()
        version = ok(rt.task_record(**args(delivery)))["version"]
        assert rt.gate_request(track_id=tid, gate_type="git_authorize", expected_version=version, summary="old",
                               payload=dict(local_branch="stale"))["code"] == "BRANCH_MISMATCH"
        auth = ok(rt.gate_request(track_id=tid, gate_type="git_authorize", expected_version=version, summary="test",
                                payload=dict(repos=["sample"], target_branch=planned, commit_only=True)))
        plan = ok(rt.task_inspect(track_id=tid))["pending_gate"]["payload"]["delivery_plan"]
        assert plan == auth["delivery_plan"] and plan["commit_only"]
        assert plan["repos"]["sample"]["commit_message"] == "feat: 审核"
        assert "src/BornService.java" in plan["repos"]["sample"]["files"]
        ok(rt.gate_confirm(gate_id=auth["gate_id"], decision="defer", payload_sha256=auth["payload_sha256"]))
        assert ok(rt.task_inspect(track_id=tid))["next_action"]["type"] == "deferred"
        assert not rt.git_commit_push(track_id=tid, gate_id=auth["gate_id"], commit_message="ignored", push_remote=False)["ok"]
        again = rt.api.request("POST", f"/api/v1/tracks/{tid}/reopen-commit-gate", json_body={}, is_write=True)
        assert again["payload"]["delivery_plan"] == plan
        approved = ok(rt.gate_confirm(gate_id=again["gate_id"], decision="approve",
                                      payload_sha256=again["payload_sha256"]))
        complete = dict(track_id=tid, expected_version=approved["track_version"], action="complete_delivery")
        assert rt.task_user_event(**complete, payload=dict(gate_id=again["gate_id"],
            execution_receipt=dict(repos=[dict(repo="sample", commit_sha="old")])))["code"] == "DELIVERY_RECEIPT_MISSING"
        assert rt.git_commit_push(track_id=tid, gate_id=again["gate_id"], push_remote=True)["code"] == "DELIVERY_SCOPE_MISMATCH"
        ok(rt.git_commit_push(track_id=tid, gate_id=again["gate_id"], push_remote=False))
        head = git("rev-parse", "HEAD")
        ok(rt.git_commit_push(track_id=tid, gate_id=again["gate_id"], push_remote=False))
        assert git("rev-parse", "HEAD") == head
        assert rt.task_user_event(**complete, payload=dict(gate_id=again["gate_id"],
            execution_receipt=dict(repos=[])))["code"] == "DELIVERY_STALE"
        assert ok(rt.task_user_event(**complete, payload=dict(gate_id=again["gate_id"])))["status"] == "completed"
        assert git("log", "-1", "--pretty=%s") == "feat: 审核"


def test_development_focus_and_rework():
    from spechub_content import development

    plan = development.work_plan({"fixes": [{"id": "T1"}]}, {}, "frontend")
    assert "异步竞态" in "".join(plan["steps"])
    work = {"development_plan": plan, "method": "development.fix",
            "design_brief": {"features": [{"name": "首轮功能"}]}}
    obj = dict(implementation=[dict(feature="回显", before="无", change="补齐状态", repo="web",
                                    check_ids=["C1"])], file_actions={"web/a": "修改"},
               development=dict(differences=[], contracts=[], compatibility=[], pending=[], build="未执行", fixes=[]))
    def fields():
        return {e["field"] for e in development.validate(obj, work, {"C1": {"repo": "web"}}, {"web/a"})}
    assert fields() == {"development.fixes"}
    obj["development"]["fixes"] = [dict(id="T1", reason="状态丢失", action="保留状态", verification="静态核对")]
    assert not fields()
    plan["planned_files"] = ["web/b"]
    assert fields() == {"development.differences"}
    obj["development"]["differences"] = ["同一组件实际位于 a"]
    obj["implementation"][0]["check_ids"] = ["C9"]
    assert fields() == {"implementation.0.check_ids"}
