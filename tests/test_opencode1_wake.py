"""Real MCP + OpenCode foreground host with a late, replaced web gate."""
import json
import os
import socket
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer
from uuid import uuid4

import httpx
import pytest

from pg_isolation import isolated_pg_server
from test_opencode1_cli import Scenario, ScriptedModel, _executable, seed_plugin_sdk
from spechub_bridge.opencode1 import register
from spechub_bridge.gate_follow import follow
from spechub_content.compiler import compile_opencode_target


class LateDecision(Scenario):
    gate = None
    resumed = 0
    missed = False
    reminders = 0

    def reply(self, message, tools):
        if "spechub_gate_wait" in tools:
            if message["role"] == "tool":
                text = message["content"]
                if isinstance(text, list):
                    text = text[0]["text"]
                if text.startswith("{"):
                    result = json.loads(text)
                    data = result.get("data", {})
                    if self.missed and "run_token" in data:
                        self.run = data
                        assert data["next_action"]["type"] == "start_subagent"
                        return f'subagent_type=spechub-requirement {data["execution_id"]} rt_FakeSecret'
                    if self.reminders and "track" in data and not self.resumed and not self.sessions:
                        assert data["active_run"]["execution_id"] == self.run["execution_id"]
                        return "task", dict(description="核对需求", subagent_type="spechub-requirement",
                                            prompt="PROBE-CHILD " + self.run["execution_id"])
                    if data.get("status") == "pending" and "auto_wake" not in data:
                        self.gate = data
                        return "WAITING"
                    if "track" in data and self.resumed:
                        assert data["track"]["current_stage"] == "DESIGN_RUNNING"
                        assert data["track"]["change_repos"] == ["after-edit"]
                        self.done = True
                        return "RESUMED"
            elif "未启动子代理" in str(message):
                self.reminders += 1
                assert self.reminders == 1 and self.run["execution_id"] in str(message)
                assert self.run["run_token"] not in str(message)
                return "spechub_workflow_next", dict(track_id=self.tid)
            elif "网页确认已拍板" in str(message):
                self.resumed += 1
                return "spechub_workflow_next", dict(track_id=self.tid)
        return super().reply(message, tools)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not os.getenv("SPECHUB_TEST_OPENCODE1"), reason="native OpenCode 1.x opt-in")
@pytest.mark.parametrize("missed", [False, True])
def test_native_1x_late_web_scope(tmp_path, monkeypatch, missed):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    binary = _executable(os.environ["SPECHUB_TEST_OPENCODE1"], tmp_path)
    env = {k: os.environ[k] for k in ("PATH","USER","TMPDIR","NO_PROXY","LANG") if k in os.environ}
    work = tmp_path / "project"
    work.mkdir()
    hub = tmp_path / "hub"
    hub.mkdir()
    env.update(HOME=str(tmp_path), SPECHUB_HOME=str(hub), OPENCODE_DISABLE_MODELS_FETCH="true",
               OPENCODE_DISABLE_AUTOUPDATE="true")
    for key in ("config","state","data","cache"):
        env[f"XDG_{key.upper()}_HOME"] = str(tmp_path / key)
    cfg = tmp_path / "config/opencode"
    compile_opencode_target(target_opencode_dir=cfg, version=1, stack_profile="java-backend", pack_paths=[])
    register(cfg)
    seed_plugin_sdk(binary, cfg)
    port = free_port()
    with isolated_pg_server("oc1wake", port=free_port()) as (url, _), \
            ThreadingHTTPServer(("127.0.0.1",0), ScriptedModel) as server, \
            httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30, trust_env=False) as oc:
        scenario = server.scenario = LateDecision(url, None)
        scenario.missed = missed
        (hub/"config.json").write_text(json.dumps(dict(server_url=url,workspace_root=str(tmp_path/"ws"))))
        path = cfg/"opencode.json"
        config = json.loads(path.read_text())
        provider = dict(npm="@ai-sdk/openai-compatible",name="probe",
                        options=dict(baseURL=f"http://127.0.0.1:{server.server_port}/v1",apiKey="fixture"),
                        models={"mock": dict(name="mock", limit=dict(context=100000, output=4000))})
        config.update(model="probe/mock",small_model="probe/mock",enabled_providers=["probe"],provider={"probe":provider})
        path.write_text(json.dumps(config))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        proc = subprocess.Popen([binary,"serve","--hostname","127.0.0.1","--port",str(port)],cwd=work,env=env)
        try:
            def until(check, limit=15):
                for _ in range(limit*5):
                    if scenario.error:
                        raise scenario.error
                    assert proc.poll() is None
                    try:
                        if check():
                            return
                    except httpx.ConnectError:
                        pass
                    time.sleep(.2)
                raise AssertionError(f"timeout: gate={bool(scenario.gate)} resumed={scenario.resumed}")

            def state():
                return httpx.get(url + "/api/v1/board/stories").json()["data"][0]["tracks"][0]["auto_wake"]

            until(lambda: oc.get("/global/health").is_success)
            sid = oc.post("/session",json={"title":"spec-wake"}).raise_for_status().json()["id"]
            base = f"/session/{sid}"
            oc.post(base+"/message",json=dict(agent="spechub",parts=[{"type":"text","text":"probe"}])).raise_for_status()
            until(lambda: scenario.gate and state()["active"])
            assert scenario.resumed == 0
            change = httpx.post(url + "/api/v1/gates/" + scenario.gate["gate_id"] + "/update-scope",
                                json={"change_repos":["after-edit"]}).raise_for_status().json()["data"]
            scenario.confirm(change,"approve")
            until(lambda: scenario.done and state()["wake_status"] == "delivered")
            messages = oc.get(base+"/message").json()
            users = [msg for msg in messages if msg["info"]["role"]=="user"]
            assert scenario.resumed == 1 and len(users) == 2 + int(missed) and change["gate_id"] in str(users[-1])
            assert scenario.reminders == int(missed) and len(scenario.sessions) == 1
            assert "rt_FakeSecret" not in str(messages)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            server.shutdown()


@pytest.mark.parametrize("state,channel,expected", [
    ("approved", "web", True), ("tweak", "web", True), ("rejected", "web", True),
    ("deferred", "web", False), ("approved", "terminal", False), ("expired", "web", False)
])
def test_follow_only_web_decisions(state, channel, expected):
    from unittest.mock import Mock
    gid, tid = str(uuid4()), str(uuid4())
    decision = dict(gate_id=gid, status=state, channel=channel, track_version=3)
    api = Mock()
    api.request.side_effect = [decision, dict(track=dict(track_id=tid, version=3, status="active"), latest_gate=decision)]
    assert follow(api, gid, tid, "ses_mock") == (gid if expected else None)


@pytest.mark.parametrize("conflict", ["active_run", "cancelled", "newer_gate", "advanced", "none"])
def test_follow_replaced_scope(conflict):
    from unittest.mock import Mock
    gid, tid, new = (str(uuid4()) for _ in range(3))
    kind = "confirm_design_scope"
    pending = dict(gate_id=new, gate_type=kind, status="pending")
    old = dict(gate_id=gid, status="expired", gate_type=kind, latest_gate=pending)
    approved = dict(pending, status="approved", track_version=4, channel="web")
    api = Mock()
    api.request.side_effect = [old, approved, dict(
        track=dict(track_id=tid, version=5 if conflict=="advanced" else 4,
                   status="cancelled" if conflict=="cancelled" else "active"),
        active_run=conflict=="active_run",
        latest_gate=dict(approved,gate_id=gid if conflict=="newer_gate" else new))]
    assert follow(api, gid, tid, "ses_mock") == (new if conflict=="none" else None)
    assert api.request.call_args_list[1].args[1].endswith(new)


def test_duplicate_and_resumed_watch(tmp_path):
    from spechub_bridge.local_store import LocalBridgeStore
    from concurrent.futures import ThreadPoolExecutor
    store = LocalBridgeStore(tmp_path / "local.db")
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda n: store.reserve_v1_wake("gate", "track", str(n)), range(8))) == 1
    assert store.list_active_gate_watches() == []
    store.update_gate_watch_status("gate", "woken")
    assert not store.reserve_v1_wake("gate", "track", "repeat")


def test_scope_not_branch_notes():
    from spechub_server.api.routes import _normalize_repo_list
    from spechub_server.services.state_machine import DomainError
    with pytest.raises(DomainError, match="基准分支"):
        _normalize_repo_list(["project_back，基准分支：story_75365"])
    assert _normalize_repo_list(["project_back","前端-2"]) == ["project_back","前端-2"]


def test_legacy_server_wait_tracks_replaced_gate(monkeypatch, tmp_path):
    from unittest.mock import Mock
    from spechub_bridge.server import SpecHubBridgeRuntime
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    monkeypatch.delenv("SPECHUB_CONFIG", raising=False)
    monkeypatch.setenv("SPECHUB_CLIENT", "opencode1")
    rt = SpecHubBridgeRuntime()
    old, new, tid = (str(uuid4()) for _ in range(3))
    # The previously deployed server did not include track_id in GET /gates.
    rt.api = Mock()
    rt.api.request.side_effect = [
        dict(story=dict(story_key="SH-demo"), track=dict(track_id=tid,track_key="backend"),
             pending_gate=dict(gate_id=old)),
        dict(gate_id=old, status="expired", gate_type="confirm_design_scope",
             latest_gate=dict(gate_id=new, gate_type="confirm_design_scope", status="pending"))]
    assert rt.task_inspect(track_id=tid, brief=True)["ok"]
    gate = rt.gate_wait(gate_id=old)["data"]
    assert gate["track_id"] == tid and gate["gate_id"] == new and gate["status"] == "pending"


def test_plugin_repair_and_collision(tmp_path):
    from spechub_bridge.opencode1 import diagnose
    compile_opencode_target(target_opencode_dir=tmp_path,version=1,stack_profile="java-backend",pack_paths=[])
    register(tmp_path)
    plugin = tmp_path/"plugins/spechub-wake.js"
    plugin.unlink()
    assert not diagnose(tmp_path, "1.19.6")["wake_plugin_installed"]
    assert register(tmp_path)["changed"]
    assert not register(tmp_path)["changed"]
    plugin.write_text("// personal file")
    with pytest.raises(ValueError):
        register(tmp_path)
    assert plugin.read_text() == "// personal file"
