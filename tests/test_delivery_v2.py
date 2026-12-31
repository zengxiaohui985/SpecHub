"""Only local, temporary repositories. Never contact a remote."""
import subprocess

import pytest

from spechub_bridge.executors.git_exec import build_review_snapshot, commit_and_push_repos
from spechub_bridge.handoff import delivery_files
from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_bridge.quality import delta_index
from spechub_content import delivery


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def test_delivery_scope_and_retry(tmp_path):
    names = ["billing", "orders"]
    paths = [tmp_path / name for name in names]
    rows = {}
    for repo in paths:
        repo.mkdir()
        git(repo, "init", "-b", "main")
        git(repo, "config", "user.email", "test@example.com")
        git(repo, "config", "user.name", "Test")
        git(repo, "commit", "--allow-empty", "-m", "init")
        git(repo, "switch", "-c", "story_123")
        (repo / "测试 [a].java").write_text('String key = System.getenv("PAYMENT_TOKEN");')
        (repo / "测试 a.java").write_text("unrelated")
        rows[repo.name] = dict(commit_message="feat: " + repo.name, change="修改读取方式",
                               excluded={"测试 a.java": "与需求无关"})
    roots = [str(tmp_path)]
    snap = build_review_snapshot(repos=names, code_roots=roots, include_untracked_texts=True, include_actions=True)
    obj = dict(execution_id="exec_example", delivery_files=delivery_files(snap),
               delivery=dict(repos=rows, mr_description="调整配置", apis=[], configs=[]))
    changed = set(delta_index(snap))
    assert len(delivery.validate(obj, names, changed)) == 2
    for name in names:
        obj["delivery"]["configs"].append(dict(source=name + "/测试 [a].java", change="新增", key="PAYMENT_TOKEN",
            purpose="授权", required=True, default="invalid", environment="test", missing="不可用"))
    assert all("敏感" in err["reason"] for err in delivery.validate(obj, names, changed))
    for c in obj["delivery"]["configs"]:
        c["default"] = "外部注入"
    assert delivery.validate(obj, names, changed) == []
    plans = delivery.authorization(obj)["repos"]
    args = dict(change_repos=names, code_roots=roots, expected_branch="story_123",
                approved_code_tree_sha=snap["code_tree_sha"], plans=plans, commit_message="错误信息",
                track_id="track", store=LocalBridgeStore(tmp_path / "bridge.db"), push_remote=False)
    plans["orders"]["files"].append("other.txt")
    with pytest.raises(BridgeError, match="确认清单"):
        commit_and_push_repos(**args)
    assert git(paths[0], "log", "-1", "--pretty=%s") == "init"
    plans["orders"]["files"].pop()
    first = commit_and_push_repos(**args)
    assert first == commit_and_push_repos(**args)
    for repo in paths:
        assert git(repo, "log", "-1", "--pretty=%s") == "feat: " + repo.name
        assert git(repo, "-c", "core.quotepath=false", "ls-files") == "测试 [a].java"
        assert (repo / "测试 a.java").read_text() == "unrelated"


def test_delivery_contract_and_report():
    api = dict(source="app/Controller.java", change="新增", method="POST", path="/apply", name="申报",
               body_fields=[], response_fields=[dict(name="code", type="int", required=True, desc="状态")],
               validation="校验当前用户", errors="403", request_example="{}", response_example='{"code":0}', difference="无")
    obj = dict(execution_id="exec_test", delivery_files=[dict(repo="app", path="Controller.java", tags=["api"])],
        delivery=dict(repos={"app": dict(commit_message="feat: 申报", change="新增")}, mr_description="<script>",
                      apis=[api], configs=[], target_group="demo", api_preview_hash=delivery.preview_hash("demo","published",[api])))
    assert not delivery.validate(obj, ["app"], {api["source"]})
    docs = delivery.documents(obj, "SH-1", "backend", "feature", "申报")
    assert "POST /apply" in docs["delivery.html"] and "&lt;script&gt;" in docs["delivery.html"]
    assert "本次无新增或修改配置" in docs["delivery.html"] and "api_final.json" in docs
    obj["delivery_files"][0]["tags"].append("config")
    assert delivery.validate(obj, ["app"], {api["source"]})[0]["field"] == api["source"]
    obj["delivery"]["unchanged"] = {api["source"]: "复用旧配置"}
    assert not delivery.validate(obj, ["app"], {api["source"]})
    api["path"] = "/another"
    assert delivery.validate(obj, ["app"], {api["source"]})[0]["field"] == "api_preview_hash"
