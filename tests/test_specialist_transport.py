"""Only synthetic loopback inputs. Store assertions and counts, never request bodies."""
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from spechub_content.compiler import compile_opencode_target
from spechub_content.specialists import DUTIES
from test_opencode1_cli import ScriptedModel, _executable

ROLES = {"orchestrator": "SpecHub 研发总指挥 (Orchestrator)", **DUTIES}


def inspect_request(request, role):
    system = "\n".join(str(m["content"]) for m in request["messages"] if m["role"] == "system")
    tools = {t["function"]["name"] for t in request.get("tools", [])}
    return dict(identity=ROLES[role] in system, isolated=not any(
        text in system for r, text in ROLES.items() if r != role),
        catalog="available_skills" in system and "fixture-native" in system,
        skill="skill" in tools, handoff="PILOT-HANDOFF" in str(request["messages"]),
        limits="凭据由 Bridge 管理" in system)


def missing_roles(rows):
    return [r for r in ROLES if not rows.get(r) or not all(all(row.values()) for row in rows[r])]


def test_transmission_faults():
    for role in ROLES:
        request = dict(messages=[dict(role="system", content=ROLES[role] + " 凭据由 Bridge 管理 available_skills fixture-native"),
                                 dict(role="user", content="PILOT-HANDOFF")], tools=[dict(function=dict(name="skill"))])
        assert all(inspect_request(request, role).values())
        request["messages"][0]["content"] = "available_skills fixture-native"
        assert not inspect_request(request, role)["identity"]
        request["messages"][0]["content"] = ROLES[role]
        assert not inspect_request(request, role)["catalog"]
        assert role in missing_roles({})  # dispatch without a child request


@pytest.mark.skipif(not os.getenv("SPECHUB_TEST_OPENCODE1"), reason="native OpenCode 1.x opt-in")
def test_native_seven():
    with tempfile.TemporaryDirectory(prefix="spec-transport-") as tmp:
        run_probe(Path(tmp))


def run_probe(root):
    binary = _executable(os.environ["SPECHUB_TEST_OPENCODE1"], root)
    work, cfg = root / "project", root / "config/opencode"
    work.mkdir()
    env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "USER", "LANG") if k in os.environ}
    env.update(HOME=str(root), NO_PROXY="127.0.0.1", OPENCODE_DISABLE_MODELS_FETCH="true",
               OPENCODE_DISABLE_AUTOUPDATE="true", OPENCODE_DISABLE_PROJECT_CONFIG="true")
    for key in ("config", "data", "state", "cache"):
        env[f"XDG_{key.upper()}_HOME"] = str(root / key)
    pack = root / "pack"
    (pack / "skills/demo").mkdir(parents=True)
    (pack / "skills/demo/SKILL.md").write_text("---\nname: fixture-native\ndescription: local fixture\n---\nRULE-FIXTURE")
    (pack / "profile.yaml").write_text(json.dumps(dict(profiles=dict(demo=dict(roles={
        r: dict(required=["demo"]) for r in DUTIES})))))
    compile_opencode_target(target_opencode_dir=cfg, version=1, stack_profile="demo", pack_paths=[str(pack)])
    script = os.environ.get("SPECHUB_TEST_CONVERTER")
    rows, converted = {}, {}

    class Probe:
        error = None
        child = None
        children = iter(DUTIES)

        def observe(self, request, tools):
            if not tools:
                return
            role = "orchestrator" if "task" in tools else self.child
            check = inspect_request(request, role)
            if role != "orchestrator" and request["messages"][-1]["role"] == "tool":
                check["body"] = "RULE-FIXTURE" in str(request["messages"][-1])
            rows.setdefault(role, []).append(check)
            if script:
                proc = subprocess.run(["node", "--experimental-strip-types", script, os.getenv("SPECHUB_TEST_ADAPTER", "")], input=json.dumps(request),
                    cwd=work, text=True, capture_output=True, timeout=10, env=env)
                if proc.returncode:
                    raise ValueError("CONVERTER_FAILED")
                result = json.loads(proc.stdout)
                if "serialized" in result:
                    assert len(result["serialized"]) == 2
                    for text in result["serialized"]:
                        fields = inspect_request(dict(messages=[dict(role="system", content=text)]), role)
                        fields["skill"] = '"name":"skill"' in text
                        if "body" in check:
                            fields["body"] = "RULE-FIXTURE" in text
                        converted.setdefault(role, []).append(fields)
                else:
                    converted.setdefault(role, []).append(inspect_request(result, role))

        def reply(self, message, tools):
            if not tools or self.error:
                return "sample"
            if "task" in tools:
                self.child = next(self.children, None)
                if self.child:
                    return "task", dict(description="传递检查", subagent_type="spechub-" + self.child,
                                        prompt="PILOT-HANDOFF " + self.child)
                return "done"
            if message["role"] != "tool":
                return "skill", dict(name="fixture-native")
            return "done"

    with ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel) as server:
        probe = server.scenario = Probe()
        provider = dict(npm="@ai-sdk/openai-compatible", name="probe",
                        options=dict(baseURL=f"http://127.0.0.1:{server.server_port}/v1", apiKey="fixture"),
                        models={"mock": dict(name="mock", limit=dict(context=100000, output=4000))})
        (cfg / "opencode.json").write_text(json.dumps(dict(
            model="probe/mock", small_model="probe/mock", enabled_providers=["probe"], provider={"probe": provider})))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            def invoke(*extra):
                cli = subprocess.run([binary, "run", "--agent", "spechub", *extra, "PILOT-HANDOFF"],
                                     env=env, cwd=work, capture_output=True, timeout=90)
                if probe.error:
                    raise probe.error
                assert cli.returncode == 0
            invoke("--title", "probe")
            with sqlite3.connect(root / "data/opencode/opencode.db") as db:
                sid, = db.execute("SELECT id FROM session WHERE parent_id IS NULL AND title='probe'").fetchone()
                assert db.execute("SELECT count(*) FROM session WHERE parent_id=?", (sid,)).fetchone()[0] == 6
            before = len(rows.get("orchestrator", []))
            invoke("--session", sid)
            assert len(rows["orchestrator"]) > before
            print("host", {r: len(v) for r, v in rows.items()}, "conversion",
                  missing_roles(converted) if script else "unknown")
            for role in DUTIES:
                assert len(rows.get(role, [])) >= 2 and rows[role][-1].get("body"), role
            assert not missing_roles(rows), {r: rows.get(r) for r in missing_roles(rows)}
            if script:
                assert not missing_roles(converted), {r: converted[r][0] for r in missing_roles(converted)}
        finally:
            server.shutdown()
