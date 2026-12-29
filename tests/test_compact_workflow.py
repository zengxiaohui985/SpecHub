import asyncio
import json

from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.server import SpecHubBridgeRuntime, create_mcp_server
from spechub_server.services.state_machine import next_action


def test_actions():
    def action(**params):
        return next_action("DEVELOPMENT_RUNNING", "active", **params)["type"]
    assert action() == "dispatch"
    assert action(pending=True) == "wait_gate"
    assert action(active=True) == "wait_run"
    assert action(contract_drift=True) == "check_contract"
    assert action(outcome="failed") == "inspect_failure"
    assert action(outcome="need_human") == "clarify"
    assert next_action("REVIEW_RUNNING", "blocked")["type"] == "resolve_block"
    assert next_action("CODE_CONFIRMING", "active") == dict(type="request_gate", gate_type="confirm_code")
    assert next_action("COMMIT_CONFIRMING", "active", gate="git_authorize", decision="approve")["type"] == "check_delivery_receipt"
    assert next_action("COMMIT_CONFIRMING", "active", gate="git_authorize", decision="defer")["type"] == "deferred"


def test_mcp_projection(tmp_path, monkeypatch):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    rt = SpecHubBridgeRuntime(LocalBridgeConfig())
    mcp = create_mcp_server(rt)
    data = dict(track=dict(version=123, code_tree_sha={"repo": "large"*300}),
                active_run=dict(run_id="r", role="code-review", execution_id="e",
                                local_receipt_ready=True, local_receipt_outcome="succeeded"),
                last_completed_run=dict(output_json={"unused": "x"*10000}, summary="ok"),
                next_action=dict(type="wait_run"))
    monkeypatch.setattr(rt, "task_inspect", lambda **k: dict(ok=True, data=data))
    monkeypatch.setattr(rt, "spec_get_rules", lambda **k: dict(ok=True, data=dict(
        rules_sha256="hash", rules=[dict(rule_code="rule", content="rule body")])))

    def call(name, **params):
        result = asyncio.run(mcp.call_tool(name, params))
        return json.loads(result.content[0].text)["data"]

    slim = call("workflow_next", track_id="t")
    full = call("task_inspect", track_id="t", level="full")
    assert full == data and len(json.dumps(slim)) < len(json.dumps(full))/10
    assert slim["next_action"] == dict(type="record", outcome="succeeded")
    data["active_run"]["local_receipt_error"] = "RECEIPT_INVALID"
    assert call("workflow_next", track_id="t")["next_action"]["type"] == "check_receipt"
    assert call("spec_get_rules", run_token="worker", known_rules_sha256="old")["rules"]
    assert call("spec_get_rules", run_token="other", known_rules_sha256="hash")["rules"]
    unchanged = call("spec_get_rules", run_token="worker", known_rules_sha256="hash")
    assert unchanged["rule_codes"] == ["rule"] and "rules" not in unchanged


def test_retest_hints_are_path_scoped():
    from spechub_bridge.executors.code_search_exec import retest_focus
    repo = dict(repo="r", changed_files=["A.java"], untracked_files=[],
                diff_text="diff --git a/A.java b/A.java\n@@ -4,2 +8,3 @@ x\n+foo\n")
    locations = {"A": [dict(repo="r", file="A.java", lines=["10"])],
                 "B": [dict(repo="other", file="A.java", lines=["11"])]}
    result = retest_focus({"snapshots": [repo]}, locations)
    assert result["A"][0]["diff_hunks"] == [{"start": 8, "count": 3}]
    assert result["B"][0]["current"] == "locate_again" and not result["B"][0]["diff_hunks"]
