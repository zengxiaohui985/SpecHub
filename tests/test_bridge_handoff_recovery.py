"""Dispatch and state reads must survive optional checkout metadata failures."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path

import pytest

from spechub_bridge import handoff, opencode1, server
from spechub_bridge.config import LocalBridgeConfig


@pytest.mark.parametrize("fault", ["missing_output", "unexpected_error"])
def test_committed_run_survives_local_failure(tmp_path, monkeypatch, fault):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    monkeypatch.setenv("SPECHUB_CLIENT", "opencode1")
    rt = server.SpecHubBridgeRuntime(LocalBridgeConfig(workspace_root=str(tmp_path / "ws")))
    audits, dispatches = [], []
    monkeypatch.setattr(rt.api, "record_audit_best_effort", lambda **kw: audits.append(kw))
    monkeypatch.setattr(rt, "_check_and_bind_orchestrator_session", lambda *a, **kw: ("", ""))
    context = dict(track_key="backend", execution_id="e", role="development", artifacts=[],
                   workspace=dict(allowed_repos=["sample"], branch=None))
    active = dict(run_id="r", execution_id="e", engine="opencode1", role="development", handoff=context)
    state = dict(story=dict(story_key="demo", title="handoff"), track=dict(track_key="backend", stack_profile="demo",
                 change_repos=["sample"], version=21, git_protocol=1), next_action=dict(type="wait_run"), active_run=active)

    def request(method, path, **kwargs):
        if method == "GET":
            if not dispatches:
                return dict(deepcopy(state), active_run=None, track=dict(state["track"], version=20))
            return deepcopy(state)
        assert method == "POST" and path.endswith("/dispatch")
        dispatches.append(path)
        return dict(run_token="test-only", run_id="r", execution_id="e", track_version=21, handoff=deepcopy(context))

    monkeypatch.setattr(rt.api, "request", request)
    monkeypatch.setattr(rt.pack_mgr, "bind", lambda *args: rt.pack_mgr)
    monkeypatch.setattr(server, "resolve_repo_path", lambda *a: (tmp_path, ""))
    monkeypatch.setattr(server, "prepare_clean_branches", lambda **kw: {"preview": kw["preview"]})
    monkeypatch.setattr(handoff, "resolve_repo_path", lambda *a: (tmp_path, ""))
    monkeypatch.setattr(handoff, "_run_git", lambda *a: None)
    if fault == "unexpected_error":
        def crash(data, *args):
            data.pop("handoff")
            raise AttributeError("injected")
        monkeypatch.setattr(server, "materialize", crash)
    result = rt.task_dispatch(role="development", track_id="t", expected_version=20, engine="opencode1")
    assert result["ok"] and result["data"]["run_token"] == "test-only"
    data = result["data"]
    if fault == "missing_output":
        index = json.loads((Path(data["workspace_dir"]) / data["handoff_rel_path"]).read_text())
        assert index["workspace"]["branches"]["sample"] == dict(
            actual=None, matches=False, error="GIT_OUTPUT_MISSING")
    else:
        assert data["handoff_status"] == "inline"
        assert data["handoff"]["workspace"].pop("planned_branch") == "story_demo_handoff"
        assert data["handoff"].pop("git_preflight") == {"preview": True}
        assert data["handoff"].pop("local_tools")["knowledge_read"] is False
        assert data["handoff"] == context
    repeated = rt.task_dispatch(role="development", track_id="t", expected_version=21, engine="opencode1")
    assert repeated["code"] == "TRACK_ALREADY_IN_FLIGHT" and repeated["details"]["execution_id"] == "e"
    mcp = server.create_mcp_server(rt)
    for tool, options in [("task_inspect", {"level": level}) for level in ("summary", "detail", "full")] + [
        ("workflow_next", {})]:
        reply = asyncio.run(mcp.call_tool(tool, {"track_id": "t", **options}))
        blocks = reply.content
        body = json.loads(blocks[0].text)
        assert body["ok"] and body["data"]["active_run"]["execution_id"] == "e"
        assert body["data"]["bridge_code_version"] == server.BRIDGE_CODE_VERSION
        assert body["data"]["next_action"]["type"] == "wait_run"
        assert "test-only" not in str(body)
    assert len(dispatches) == 1 and "test-only" not in str(audits)


def test_opencode_windows_uses_isolated_interpreter(monkeypatch):
    monkeypatch.setattr(opencode1.sys, "platform", "win32")
    assert opencode1._bridge_command()[1:] == ["-I", "-X", "utf8", "-m", "spechub_bridge"]
