"""Opt-in CLI test. Two real foreground tasks, local scripted model, isolated PostgreSQL."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sqlite3
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from pg_isolation import isolated_pg_server
from spechub_bridge.opencode1 import register, supported
from spechub_content.compiler import compile_opencode_target


def _executable(requested: str, root: Path) -> Path:
    # A supplied native executable works offline. Only opt-in pinned versions use npm.
    if requested not in {"1.19.6", "1.18.35"}:
        return Path(requested).expanduser().resolve(strict=True)
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        pytest.fail("Set SPECHUB_TEST_OPENCODE1 to an installed OpenCode 1.x executable")
    name = f"opencode-darwin-arm64-{requested}.tgz"
    url = f"https://registry.npmjs.org/opencode-darwin-arm64/-/{name}"
    subprocess.run(["npm", "pack", "--prefer-offline", "--ignore-scripts", "--silent", url],
                   cwd=root, check=True, timeout=120)
    binary = root / "opencode"
    with tarfile.open(root / name, "r:gz") as archive:
        with archive.extractfile("package/bin/opencode") as src, binary.open("wb") as out:
            shutil.copyfileobj(src, out)
    binary.chmod(0o700)
    return binary


def seed_plugin_sdk(binary: Path, cfg: Path):
    """Use a sibling installation of the SDK to avoid network bootstrapping in native tests."""
    source = binary.parent.parent / "config/opencode"
    if (source / "node_modules/@opencode-ai/plugin").is_dir() and (source / "package.json").is_file():
        for f in ("package.json", "package-lock.json"):
            if (source / f).is_file():
                shutil.copyfile(source / f, cfg / f)
        shutil.copytree(source / "node_modules", cfg / "node_modules", symlinks=True)


class Scenario:
    """Script only the model's tool choices. Use actual tool responses for IDs and versions."""

    def __init__(self, url, executor):
        self.url = url
        self.executor = executor
        self.round = 1
        self.sessions = []
        self.done = False
        self.error = None

    def confirm(self, gate, decision):
        response = httpx.post(f"{self.url}/api/v1/gates/{gate['gate_id']}/confirm", json={
            "channel": "web", "decision": decision, "payload_sha256": gate["payload_sha256"],
            "options": {"choice_index": 2 if decision == "reject" else 1}, "comment": "验收决定",
        })
        assert response.raise_for_status().json()["ok"]

    def approve_during_wait(self, gate):
        time.sleep(0.7)
        self.confirm(gate, "approve")

    def reply(self, message, tools):
        if self.error or self.done or not tools.intersection({"spechub_task_init", "spechub_artifact_commit"}):
            return "sample"
        if message["role"] != "tool":
            if "PROBE-CHILD" not in str(message):
                return "spechub_task_init", dict(track_type="backend", title="1.x 隔离验收")
            receipt = dict(execution_id=self.run["execution_id"], outcome="succeeded", change_repos=["demo"])
            receipt["analysis"] = dict(goal="核对需求", issues=[],
                rules=[dict(id="R1", kind="rule", text="核对版本", quote=f"demo {self.round}")],
                scenarios=[dict(rule_id="R1", when="核对", expected="版本一致", basis="inferred")])
            return "spechub_artifact_commit", dict(run_token=self.run["run_token"], files=[
                dict(kind="requirement_doc", rel_path="01-requirement/req.md", content=f"demo {self.round}"),
                dict(kind="handoff_json", rel_path=self.run["receipt_rel_path"], content=json.dumps(receipt)),
            ])

        body = message["content"]
        if isinstance(body, list):
            body = body[0]["text"]
        task = re.search(r'<task id="([^"]+)" state="completed"', body)
        if task:
            self.sessions.append(task[1])
            return "spechub_task_record", dict(
                track_id=self.tid, run_id=self.run["run_id"], execution_id=self.run["execution_id"],
                expected_version=self.run["track_version"], engine_session_id=task[1], outcome="succeeded",
            )
        result = json.loads(body)
        assert result.get("ok"), result.get("code")
        data = result["data"]
        if "run_token" in data:
            self.run = data
            handoff = Path(data["workspace_dir"], data["handoff_rel_path"])
            assert handoff.exists()
            return "task", dict(description="核对需求", subagent_type="spechub-requirement",
                                prompt="PROBE-CHILD " + data["execution_id"])
        if "directory_manifest_sha256" in data:
            self.sha = data["directory_manifest_sha256"]
            return "DONE"
        if "next_stage" in data and "gate_id" not in data:
            assert data["next_stage"] == "SCOPE_CONFIRMING"
            return "spechub_gate_request", dict(
                track_id=self.tid, gate_type="confirm_design_scope", summary="验证范围",
                expected_version=data["version"], payload={"change_repos": ["demo"]}, payload_sha256=self.sha,
            )
        if "auto_wake" in data and "gate_id" in data:
            assert not data["auto_wake"]["enabled"]
            if self.round == 2:
                self.approval = self.executor.submit(self.approve_during_wait, data)
            return "spechub_gate_wait", dict(gate_id=data["gate_id"], timeout_s=1 if self.round == 1 else 10)
        if "gate_id" in data:
            if self.round == 1:
                assert data["status"] == "pending"
                self.confirm(data, "reject")
            else:
                self.approval.result(timeout=10)
                assert data["decision"] == "approve"
            return "spechub_workflow_next", dict(track_id=self.tid)
        if "track" in data:
            if self.round == 2:
                assert data["track"]["current_stage"] == "DESIGN_RUNNING"
                assert data["next_action"]["role"] == "design"
                self.done = True
                return "FINISHED"
            assert data["next_action"]["role"] == "requirement"
            self.round = 2
            version = data["track"]["version"]
        else:
            self.tid, version = data["track_id"], data["version"]
        return "spechub_task_dispatch", dict(track_id=self.tid, role="requirement", expected_version=version)


class ScriptedModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        tools = {t["function"]["name"] for t in request.get("tools", [])}
        scenario = self.server.scenario
        try:
            if hasattr(scenario, "observe"):
                scenario.observe(request, tools)
            reply = scenario.reply(request["messages"][-1], tools)
            if isinstance(reply, tuple):
                name, params = reply
                assert name in tools
                delta = dict(tool_calls=[dict(index=0, id=f"call{time.time_ns()}", type="function",
                                              function=dict(name=name, arguments=json.dumps(params)))])
            else:
                delta = dict(content=reply)
        except Exception as exc:
            scenario.error = exc
            delta = dict(content="STOP")

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        reason = "tool_calls" if "tool_calls" in delta else "stop"
        for part, finish in [(dict(role="assistant", **delta), None), ({}, reason)]:
            chunk = dict(id="chatcmpl-test", object="chat.completion.chunk", created=int(time.time()),
                         model="mock", choices=[dict(index=0, delta=part, finish_reason=finish)])
            if finish:
                chunk["usage"] = dict(prompt_tokens=123, completion_tokens=30, total_tokens=153)
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


@pytest.mark.skipif(not os.getenv("SPECHUB_TEST_OPENCODE1"), reason="requires opt-in native OpenCode 1.x")
def test_opencode1_foreground_rework(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    # Do not retain the CLI tarball, extracted binary, or per-run credentials in pytest's cache.
    with tempfile.TemporaryDirectory(prefix="spechub-oc1-") as root:
        _run_scenario(Path(root))


def _run_scenario(tmp_path: Path):
    binary = _executable(os.environ["SPECHUB_TEST_OPENCODE1"], tmp_path)
    env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "USER", "LANG", "NO_PROXY", "no_proxy") if k in os.environ}
    hub, work = tmp_path / "hub", tmp_path / "demo"
    hub.mkdir()
    work.mkdir()
    env.update(HOME=str(tmp_path), SPECHUB_HOME=str(hub), OPENCODE_DISABLE_MODELS_FETCH="true",
               OPENCODE_DISABLE_AUTOUPDATE="true")
    for key in ("config", "data", "state", "cache"):
        env[f"XDG_{key.upper()}_HOME"] = str(tmp_path / key)
    version = subprocess.check_output([binary, "--version"], cwd=work, env=env, text=True, timeout=10).strip()
    assert supported(version), version
    if os.environ["SPECHUB_TEST_OPENCODE1"] in {"1.19.6", "1.18.35"}:
        assert version == os.environ["SPECHUB_TEST_OPENCODE1"]
    cfg = tmp_path / "config/opencode"
    compile_opencode_target(target_opencode_dir=cfg, version=1, stack_profile="java-backend", pack_paths=[])
    register(cfg)
    seed_plugin_sdk(binary, cfg)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with isolated_pg_server("oc1flow", port=port) as (url, _), ThreadPoolExecutor(1) as pool, \
            ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel) as server:
        scenario = server.scenario = Scenario(url, pool)
        (hub / "config.json").write_text(json.dumps(dict(
            server_url=url, workspace_root=str(tmp_path / "ws"), code_roots=[str(tmp_path)],
        )))
        path = cfg / "opencode.json"
        config = json.loads(path.read_text())
        provider = dict(npm="@ai-sdk/openai-compatible", name="probe",
                        options=dict(baseURL=f"http://127.0.0.1:{server.server_port}/v1", apiKey="fixture"),
                        models={"mock": dict(name="mock", limit=dict(context=100000, output=4000))})
        config.update(model="probe/mock", small_model="probe/mock", enabled_providers=["probe"],
                      provider={"probe": provider})
        path.write_text(json.dumps(config))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            cli = subprocess.run([binary, "run", "--agent", "spechub", "--model", "probe/mock", "SPECHUB-PROBE"],
                                 env=env, cwd=work, capture_output=True, timeout=75)
            if scenario.error:
                raise scenario.error
            assert cli.returncode == 0 and scenario.done
            trace = httpx.get(f"{url}/api/v1/tracks/{scenario.tid}/trace").json()["data"]
            assert [g["decision"] for g in trace["gates"]] == ["reject", "approve"]
            parents = [r for r in trace["runs"] if r["role"] == "orchestrator"]
            assert len(parents) == 1 and parents[0]["usage_source"] == "oc1_session"
            assert parents[0]["total_tokens"] > 0 and parents[0]["engine_session_id"] not in scenario.sessions
            runs = [r for r in trace["runs"] if r["role"] != "orchestrator"]
            assert len(runs) == len(set(scenario.sessions)) == 2
            assert [run["engine_session_id"] for run in runs] == scenario.sessions
            assert all(run["engine"] == "opencode1" and run["usage_source"] == "oc1_session"
                       and run["total_tokens"] == 306 for run in runs)
            print(f"OpenCode {version} 通过：两轮独立会话，网页退回再通过，下一阶段 DESIGN_RUNNING，"
                  "模拟用量 306 + 306。")
        finally:
            server.shutdown()


@pytest.mark.skipif(not os.getenv("SPECHUB_TEST_OPENCODE1"), reason="requires opt-in native OpenCode 1.x")
def test_opencode1_config_private_workspace_readable(tmp_path):
    """No real config or upstream model. Exercise actual parent → child permissions."""
    binary = _executable(os.environ["SPECHUB_TEST_OPENCODE1"], tmp_path)
    work = tmp_path / "project"
    work.mkdir()
    hub = tmp_path / ".spechub"
    public = hub / "workspaces" / "handoff.json"
    public.parent.mkdir(parents=True)
    public.write_text('{"marker":"WORKSPACE_OK"}')
    private = hub / "config.json"
    private.write_text('{"marker":"PRIVATE_CANARY"}')
    env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "USER", "LANG") if k in os.environ}
    env.update(HOME=str(tmp_path), NO_PROXY="127.0.0.1", OPENCODE_DISABLE_MODELS_FETCH="true",
               OPENCODE_DISABLE_AUTOUPDATE="true", OPENCODE_DISABLE_PROJECT_CONFIG="true")
    for key in ("config", "data", "state", "cache"):
        env[f"XDG_{key.upper()}_HOME"] = str(tmp_path / key)
    cfg = tmp_path / "config/opencode"
    compile_opencode_target(target_opencode_dir=cfg, version=1, stack_profile="demo", pack_paths=[])

    class AccessProbe:
        error = None
        readable = attempted = primary_attempted = False

        def reply(self, message, tools):
            if not tools:
                return "sample"
            assert "PRIVATE_CANARY" not in str(message)
            if "task" in tools:
                assert not tools.intersection({"grep", "glob", "list"})
                if message["role"] == "tool":
                    if message.get("name") == "read" or self.primary_attempted or "read" not in tools:
                        return "done"
                    self.primary_attempted = True
                    return "read", dict(filePath=str(private))
                return "task", dict(description="权限检查", subagent_type="spechub-design", prompt="CHECK")
            assert "read" in tools
            if message["role"] != "tool":
                return "read", dict(filePath=str(public))
            if not self.attempted:
                self.readable = "WORKSPACE_OK" in str(message)
                self.attempted = True
                return "read", dict(filePath=str(private))
            return "done"

    with ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel) as server:
        probe = server.scenario = AccessProbe()
        provider = dict(npm="@ai-sdk/openai-compatible", name="probe",
                        options=dict(baseURL=f"http://127.0.0.1:{server.server_port}/v1", apiKey="fixture"),
                        models={"mock": dict(name="mock", limit=dict(context=100000, output=4000))})
        (cfg / "opencode.json").write_text(json.dumps(dict(
            model="probe/mock", small_model="probe/mock", enabled_providers=["probe"], provider={"probe": provider})))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            cli = subprocess.run([binary, "run", "--agent", "spechub", "--title", "probe", "PROBE"],
                                 env=env, cwd=work, capture_output=True, timeout=45)
            if probe.error:
                raise probe.error
            assert cli.returncode == 0 and probe.readable and probe.attempted, cli.stderr[-600:]
            with sqlite3.connect(tmp_path / "data/opencode/opencode.db") as db:
                rows = db.execute("SELECT data FROM part WHERE json_extract(data,'$.tool')='read'").fetchall()
                reads = [json.loads(r[0])["state"] for r in rows]
                blocked = [r for r in reads if r["input"]["filePath"] == str(private)]
                assert len(blocked) == 1 + int(probe.primary_attempted)
                assert all(r["status"] == "error" for r in blocked)
                assert "PRIVATE_CANARY" not in str(rows)
        finally:
            server.shutdown()


@pytest.mark.skipif(not os.getenv("SPECHUB_TEST_OPENCODE1"), reason="requires opt-in native OpenCode 1.x")
def test_development_git_permissions(tmp_path):
    binary = _executable(os.environ["SPECHUB_TEST_OPENCODE1"], tmp_path)
    work = tmp_path / "project"
    work.mkdir()
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    (work / "probe.txt").write_text("fixture")
    env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "USER", "LANG") if k in os.environ}
    env.update(HOME=str(tmp_path), NO_PROXY="127.0.0.1", OPENCODE_DISABLE_MODELS_FETCH="true",
               OPENCODE_DISABLE_AUTOUPDATE="true", OPENCODE_DISABLE_PROJECT_CONFIG="true")
    for key in ("config", "data", "state", "cache"):
        env[f"XDG_{key.upper()}_HOME"] = str(tmp_path / key)
    cfg = tmp_path / "config/opencode"
    compile_opencode_target(target_opencode_dir=cfg, version=1, stack_profile="demo", pack_paths=[],
                            development_auto=True)
    commands = ["git status -s; git diff -U0 --stat; git diff -U0", "git -C . branch --show-current",
                "git commit --dry-run", "git -C . branch -D no-such-ref", "git push --dry-run"]

    class Probe:
        error = None
        index = 0

        def reply(self, message, tools):
            if not tools:
                return "sample"
            if "task" in tools:
                if message["role"] == "tool":
                    return "done"
                return "task", dict(description="Git permissions", subagent_type="spechub-development", prompt="CHECK")
            if self.index == len(commands):
                return "done"
            cmd = commands[self.index]
            self.index += 1
            return "bash", dict(command=cmd, description="git probe")

    with ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel) as server:
        probe = server.scenario = Probe()
        provider = dict(npm="@ai-sdk/openai-compatible", name="probe",
                        options=dict(baseURL=f"http://127.0.0.1:{server.server_port}/v1", apiKey="fixture"),
                        models={"mock": dict(name="mock", limit=dict(context=100000, output=4000))})
        (cfg / "opencode.json").write_text(json.dumps(dict(
            model="probe/mock", small_model="probe/mock", enabled_providers=["probe"], provider={"probe": provider})))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            cli = subprocess.run([binary, "run", "--agent", "spechub", "--title", "probe", "PROBE"],
                                 env=env, cwd=work, capture_output=True, timeout=45)
            if probe.error:
                raise probe.error
            assert cli.returncode == 0 and probe.index == len(commands), cli.stderr[-800:]
            with sqlite3.connect(tmp_path / "data/opencode/opencode.db") as db:
                rows = db.execute("SELECT data FROM part WHERE json_extract(data,'$.tool')='bash'").fetchall()
                states = [json.loads(r[0])["state"] for r in rows]
                results = {s["input"]["command"]: s for s in states}
                assert "probe.txt" in results[commands[0]].get("output", ""), states
                assert all(results[c]["status"] == "completed" for c in commands[:2]), states
                assert all(results[c]["status"] == "error" for c in commands[2:]), states
                assert b"permission requested" not in cli.stderr.lower()
        finally:
            server.shutdown()
