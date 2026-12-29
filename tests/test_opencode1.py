"""Isolated checks for OpenCode >=1.18,<2. No user config, model, or database required."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest
import yaml

from spechub_bridge import cli, opencode1
from spechub_bridge.adapters.usage_builtin import OpenCode1UsageCollector
from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.server import SpecHubBridgeRuntime, create_mcp_server
from spechub_content.compiler import UNIVERSAL_ROLE_META, _v1_permissions, compile_opencode_target


def _agent(target, name="spechub"):
    md = (target / "agents" / f"{name}.md").read_text(encoding="utf-8")
    _, header, text = md.split("---", 2)
    return yaml.safe_load(header), text


def test_profiles_and_isolation(tmp_path):
    pack = tmp_path / "pack"
    (pack / "skills/report").mkdir(parents=True)
    (pack / "skills/report/SKILL.md").write_text("---\nname: real-report\n---\n", encoding="utf-8")
    (pack / "profile.yaml").write_text("profiles:\n  demo:\n    roles:\n      development:\n        deny: [report]\n")
    for version in (2, 1, 2):
        target = tmp_path / str(version)
        result = compile_opencode_target(target_opencode_dir=target, version=version,
                                         stack_profile="demo", pack_paths=[str(pack)])
        assert len(result["generated_agents"]) == 7
        primary, prompt = _agent(target)
        if version == 2:
            assert "permissions" in primary and "permission" not in primary
            assert "<background-result>" in prompt and "opencode1" not in prompt
            continue
        assert "opencode2" not in prompt and "sessionID" not in prompt and "<background-result>" not in prompt
        assert all(s in prompt for s in ["opencode1", "task_id", "subagent_type", "track_version", "gate_wait"])
        assert "禁止传 task_id" in prompt and "不要用 question 阻塞网页确认" in prompt
        assert "workflow_next(track_id)" in prompt and "省略消耗行" in prompt
        assert primary["permission"]["question"] == "allow"
        assert primary["permission"]["task"]["*"] == "allow"
        for key, meta in UNIVERSAL_ROLE_META.items():
            header, body = _agent(target, meta["agent_name"])
            assert "permissions" not in header and "AGENTS.md" in body
            perms = header["permission"]
            assert perms["edit"]["*"] == ("allow" if key == "development" else "deny")
            assert perms["bash"]["*"] == ("ask" if key == "development" else "deny")
            if key != "orchestrator":
                assert perms["task"]["*"] == "deny"
                assert perms["spechub_gate_confirm"] == perms["spechub_task_record"] == "deny"
            if key == "development":
                assert perms["skill"]["real-report"] == "deny"


def test_v1_permission_precedence():
    perms = _v1_permissions([
        {"action": "shell", "resource": "git push *", "effect": "ask"},
        {"action": "shell", "resource": "*", "effect": "allow"},
        {"action": "question", "resource": "*", "effect": "deny"},
        {"action": "question", "resource": "*", "effect": "allow"},
    ])
    assert list(perms["bash"]) == ["*", "git push *"]
    assert perms["question"] == "deny"


def test_sync_cli_and_backup(tmp_path, monkeypatch):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / "hub"))
    monkeypatch.delenv("SPECHUB_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(opencode1, "detect_version", lambda: "1.19.6")
    target = tmp_path / "opencode"
    target.mkdir()
    cfg = target / "opencode.json"
    old = '{"other":true,"mcp":{"example":{"enabled":false}}}'
    cfg.write_text(old)
    monkeypatch.setattr(sys, "argv", ["spechub", "sync", "--client", "opencode1"])
    for _ in range(2):
        with pytest.raises(SystemExit) as result:
            cli.main()
        assert result.value.code == 0
    assert [b.read_text() for b in target.glob("*.bak-*")] == [old]
    obj = json.loads(cfg.read_text())
    assert obj["other"] and obj["mcp"]["example"] == {"enabled": False}
    assert obj["mcp"]["spechub"]["timeout"] == 180000
    assert opencode1.diagnose(target, "1.18.35")["ok"]
    assert not opencode1.diagnose(target, "2.6.7")["ok"]
    obj["mcp"]["spechub"]["timeout"] = 30000
    cfg.write_text(json.dumps(obj))
    assert not opencode1.diagnose(target, "1.19.6")["ok"]


def test_doctor_requires_all_v1_agents(tmp_path):
    opencode1.register(tmp_path)
    missing = opencode1.diagnose(tmp_path, "1.19.6")
    assert not missing["ok"] and missing["mcp_config_ok"]
    assert len(missing["agent_errors"]) == 7
    compile_opencode_target(target_opencode_dir=tmp_path, stack_profile="demo", pack_paths=[], version=1)
    assert opencode1.diagnose(tmp_path, "1.19.6")["ok"]
    agents = tmp_path / "agents"
    (agents / "spechub-test-analysis.md").unlink()
    (agents / "spechub.md").write_text("---\nmode: primary\npermissions: []\n---\nbody")
    (agents / "spechub-design.md").write_text("---\nbroken: [\n---\nbody")
    invalid = opencode1.diagnose(tmp_path, "1.19.6")
    assert not invalid["ok"]
    assert set(invalid["agent_errors"]) == {"spechub-test-analysis", "spechub", "spechub-design"}


@pytest.mark.parametrize("host,trust_env", [
    ("localhost", False), ("127.0.0.1", False), ("[::1]", False),
    ("team.example.org", True), ("localhost.example.org", True),
])
def test_bridge_proxy_policy(host, trust_env, tmp_path, monkeypatch):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    api = SpecHubBridgeRuntime(LocalBridgeConfig(server_url=f"http://{host}:8765")).api
    with api._client(5) as client:
        assert client.trust_env is trust_env


def test_doctor_does_not_post_pending_artifacts(monkeypatch, tmp_path):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    monkeypatch.delenv("SPECHUB_CONFIG", raising=False)
    calls = []

    def request(self, method, path, **kwargs):
        calls.append((method, path, kwargs.get("flush_outbox", True)))
        return {}

    monkeypatch.setattr(cli.ServerApiClient, "request", request)
    monkeypatch.setattr(sys, "argv", ["spechub", "doctor"])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 0
    assert calls == [("GET", "/api/v1/health", False), ("GET", "/api/v1/me", False)]


@pytest.mark.parametrize("name,content", [
    ("opencode.jsonc", "// existing comments"),
    ("opencode.json", '{"mcp":{"servers":{}}}'),
    ("opencode.json", '{"mcp":{"spechub":{"type":"remote"}}}'),
    ("opencode.json", "{"),
])
def test_reject_unsafe_merge(tmp_path, name, content):
    (tmp_path / name).write_text(content)
    with pytest.raises(ValueError):
        opencode1.register(tmp_path)
    assert (tmp_path / name).read_text() == content
    assert len(list(tmp_path.iterdir())) == 1


def test_v1_usage_db_and_fallback(tmp_path, monkeypatch):
    db = tmp_path / "dir #1/oc.db"
    db.parent.mkdir()
    monkeypatch.setenv("OPENCODE_DB", str(db))
    collector = OpenCode1UsageCollector()
    assert collector.collect("x")["usage_source"] == "unavailable"
    assert not db.exists()
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE session (id, agent, model, tokens_input, tokens_output, "
                     "tokens_reasoning, tokens_cache_read, tokens_cache_write, time_updated)")
        conn.execute("CREATE TABLE session_v2 (id)")
        conn.execute("INSERT INTO session VALUES ('a','spechub-design',?,10,20,3,4,5,1)",
                     (json.dumps({"id":"example","providerID":"local"}),))
        conn.execute("INSERT INTO session VALUES ('b','spechub-design',NULL,0,0,0,0,0,2)")
        conn.execute("CREATE TABLE message (session_id,data)")
        conn.execute("INSERT INTO message VALUES ('b',?)", (json.dumps({
            "role":"assistant","modelID":"m","providerID":"p","tokens":{"input":2,"output":6,"cache":{"write":1}}
        }),))
    usage = collector.collect("a", role="design")
    assert usage["model_name"] == "local/example" and usage["total_tokens"] == 42
    assert usage["output_tokens"] == 23 and usage["cached_tokens"] == 9
    assert collector.collect("a", role="development")["usage_source"] == "unavailable"
    latest = collector.collect(None, role="design")
    assert latest["_resolved_session_id"] == "b" and latest["total_tokens"] == 9
    assert latest["model_name"] == "p/m" and latest["usage_source"] == usage["usage_source"]
    assert collector.verified_parent("a", "design") is None
    with sqlite3.connect(db) as conn:
        conn.execute("ALTER TABLE session ADD COLUMN parent_id")
        conn.execute("INSERT INTO session(id,agent) VALUES ('parent','spechub')")
        conn.execute("UPDATE session SET parent_id='parent' WHERE id='a'")
    assert collector.verified_parent("a", "design") == "parent"
    assert collector.verified_parent("b", "design") is None
    assert collector.verified_parent("a", "development") is None


@pytest.mark.parametrize("client", ["opencode1", "opencode2"])
def test_engine_schemas(tmp_path, monkeypatch, client):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    monkeypatch.setenv("SPECHUB_CLIENT", client)
    tools = asyncio.run(create_mcp_server(SpecHubBridgeRuntime(LocalBridgeConfig())).list_tools())
    for name in ("task_dispatch", "task_record"):
        schema = next(t for t in tools if t.name == name).input_schema["properties"]["engine"]
        assert set(schema["enum"]) == {"opencode1", "opencode2", "codex"}
        assert schema["default"] == client


def test_no_v2_binding_for_v1(monkeypatch, tmp_path):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / "hub"))
    monkeypatch.delenv("SPECHUB_CONFIG", raising=False)
    monkeypatch.setenv("SPECHUB_CLIENT", "opencode1")
    db = tmp_path / "isolated.db"
    monkeypatch.setenv("OPENCODE_DB", str(db))
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE session (id, agent)")
        conn.executemany("INSERT INTO session VALUES (?,?)", [("main","spechub"),("child","spechub-design")])
    rt = SpecHubBridgeRuntime()
    from spechub_bridge.local_store import BridgeError
    assert rt._check_and_bind_orchestrator_session("track", "main", enforce_agent=True)[0] == "main"
    with pytest.raises(BridgeError):
        rt._check_and_bind_orchestrator_session("track", "child", enforce_agent=True)
    assert rt.store.get_track_session("track") is None


def test_v2_target_blocked_on_v1_path(tmp_path, monkeypatch):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / "hub"))
    monkeypatch.delenv("SPECHUB_CONFIG", raising=False)
    monkeypatch.setattr(opencode1, "detect_version", lambda: "1.19.6")
    target = tmp_path / "forbidden"
    monkeypatch.setattr(sys, "argv", ["spechub", "sync", "--client", "opencode", "--opencode-dir", str(target)])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and not target.exists()


@pytest.mark.parametrize("version", [1, 2])
def test_agent_config_privacy(tmp_path, version):
    path = tmp_path / "personal.json"
    compile_opencode_target(target_opencode_dir=tmp_path, stack_profile="demo", pack_paths=[],
                            version=version, config_path=path)
    for meta in UNIVERSAL_ROLE_META.values():
        header, text = _agent(tmp_path, meta["agent_name"])
        assert "凭据由 Bridge 管理" in text
        rules = header["permission"] if version == 1 else _v1_permissions(header["permissions"])
        for key in ("read", "edit", "bash"):
            for pattern in ("*.spechub/config.json*", "*.spechub/backups/*", f"*{path.resolve().as_posix()}*"):
                assert rules[key][pattern] == "deny"


def test_file_requirement_protects_config(tmp_path, monkeypatch):
    from spechub_bridge.adapters.requirement_builtin import FileRequirementAdapter
    from spechub_bridge.local_store import BridgeError

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / "hub"))
    custom = tmp_path / "personal.json"
    monkeypatch.setenv("SPECHUB_CONFIG", str(custom))
    dst = tmp_path / "output"
    adapter = FileRequirementAdapter()
    for path in (custom, tmp_path / ".spechub/config.json", tmp_path / "hub/config.json",
                 tmp_path / "hub/backups/old.json", tmp_path / ".spechub/config.json.bak"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("private")
        with pytest.raises(BridgeError, match="个人配置"):
            adapter.fetch(source_ref=str(path), inline_content=None, target_dir=dst)
    link = tmp_path / "notes.md"
    link.symlink_to(custom)
    with pytest.raises(BridgeError, match="个人配置"):
        adapter.fetch(source_ref=str(link), inline_content=None, target_dir=dst)
    assert not dst.exists()
    public = tmp_path / "hub/workspaces/config.json"
    public.parent.mkdir()
    public.write_text("public")
    adapter.fetch(source_ref=str(public), inline_content=None, target_dir=dst)
    assert (dst / "source-config.json").read_text() == "public"
