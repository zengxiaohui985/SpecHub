"""Regression tests for SH-20261225-03 post-mortem toolchain hardening (O1-O10 minus plugin & timing split)."""

from __future__ import annotations

import asyncio
import getpass
import hashlib
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from sqlalchemy.ext.asyncio import create_async_engine

from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.executors.git_exec import (
    build_review_snapshot,
    inspect_repos_root,
    prepare_clean_branches,
)
from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_bridge.opencode_wake import (
    BRIDGE_CODE_VERSION,
    GateWakeWatcher,
    resolve_opencode_session_detailed,
)
from spechub_bridge.remote_client import ServerApiClient
from spechub_bridge.server import WORKER_TOOL_ROLES
from spechub_server.config import settings
from spechub_server.models import Base

PG_TEST_URL = f"postgresql+asyncpg://{getpass.getuser()}@127.0.0.1:5432/spechub_test"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=str(cwd), text=True).strip()


def _init_temp_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "master")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "App.java").write_text("class App { int a = 1; }\n", encoding="utf-8")
    (repo / ".flattened-pom.xml").write_text("<project/>\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init master")
    return _git(repo, "rev-parse", "HEAD")


def test_git_noise_filtering_base_default_lock_safety_and_mismatch(tmp_path: Path) -> None:
    repo = tmp_path / "demo-repo"
    master_sha = _init_temp_repo(repo)
    store = LocalBridgeStore(tmp_path / "bridge.db")

    # Create a side story branch ahead of master (simulates story_73461 contamination!)
    _git(repo, "checkout", "-b", "story_73461")
    (repo / "Other.java").write_text("class Other {}\n", encoding="utf-8")
    _git(repo, "add", "Other.java")
    _git(repo, "commit", "-m", "73461 commit")

    # Add noise changes (.flattened-pom.xml modified + .workbuddy untracked)
    (repo / ".flattened-pom.xml").write_text("<project><v>2</v></project>\n", encoding="utf-8")
    (repo / ".workbuddy").mkdir()
    (repo / ".workbuddy" / "state.json").write_text("{}", encoding="utf-8")

    # `repo_root` must report clean=True despite noise, and warn ahead_of_base=1!
    info = inspect_repos_root([str(tmp_path)], str(tmp_path / "ws"), store, repo_names=["demo-repo"])
    rinfo = info["resolved_repos"]["demo-repo"]
    assert rinfo["clean"] is True
    assert rinfo["default_base"] == "master"
    assert rinfo["ahead_of_base"] == 1
    assert "base_warning" in rinfo

    # `build_review_snapshot` must filter tracked `.flattened-pom.xml` and `.workbuddy/`
    snap = build_review_snapshot(repos=["demo-repo"], code_roots=[str(tmp_path)])
    s0 = snap["snapshots"][0]
    assert ".flattened-pom.xml" not in s0["diff_text"]
    assert ".flattened-pom.xml" not in s0["changed_files"]
    assert not any(".workbuddy" in x for x in s0["untracked_files"])

    # Real dirty file -> DIRTY_WORKING_TREE MUST NOT acquire or overwrite local lock!
    (repo / "App.java").write_text("class App { int a = 999; }\n", encoding="utf-8")
    with pytest.raises(BridgeError) as ei:
        prepare_clean_branches(
            change_repos=["demo-repo"],
            code_roots=[str(tmp_path)],
            branch_name="feat/bad-dirty",
            base_ref=None,
            story_key="SH-T1",
            track_id="tr-1",
            existing_target_branch=None,
            store=store,
        )
    assert ei.value.code == "DIRTY_WORKING_TREE"
    assert store.get_repo_lock(repo) is None

    # Clean App.java and create a new branch WITHOUT passing `base_ref`:
    # MUST branch from `master`, NOT from `story_73461` HEAD!
    _git(repo, "checkout", "--", "App.java")
    res = prepare_clean_branches(
        change_repos=["demo-repo"],
        code_roots=[str(tmp_path)],
        branch_name="story/78155",
        base_ref=None,
        story_key="SH-T1",
        track_id="tr-1",
        existing_target_branch=None,
        store=store,
    )
    assert res["repos"][0]["base_commit"] == master_sha
    assert res["repos"][0]["base_ref"] == "master"
    assert store.get_repo_lock(repo)["branch_name"] == "story/78155"

    # Renaming a bound branch is blocked (does NOT clobber lock branch_name!)
    with pytest.raises(BridgeError) as ei2:
        prepare_clean_branches(
            change_repos=["demo-repo"],
            code_roots=[str(tmp_path)],
            branch_name="feat/random-new-name",
            base_ref=None,
            story_key="SH-T1",
            track_id="tr-1",
            existing_target_branch="story/78155",
            store=store,
        )
    assert ei2.value.code == "BRANCH_NAME_MISMATCH"
    assert store.get_repo_lock(repo)["branch_name"] == "story/78155"

    # Reusing branch with mismatched explicit `base_ref=story_73461` raises BRANCH_BASE_MISMATCH
    with pytest.raises(BridgeError) as ei3:
        prepare_clean_branches(
            change_repos=["demo-repo"],
            code_roots=[str(tmp_path)],
            branch_name="story/78155",
            base_ref="story_73461",
            story_key="SH-T1",
            track_id="tr-1",
            existing_target_branch="story/78155",
            store=store,
        )
    assert ei3.value.code == "BRANCH_BASE_MISMATCH"

    # `development` now has read-only access to `git_review_snapshot`
    assert "development" in WORKER_TOOL_ROLES["git_review_snapshot"]

    # `track_sessions` persistence
    store.bind_track_session("tr-1", "ses_123", "继续 SH-T1")
    assert store.get_track_session("tr-1")["session_id"] == "ses_123"
    assert "ses_123" in store.list_bound_session_ids(exclude_track_id="tr-2")
    assert "ses_123" not in store.list_bound_session_ids(exclude_track_id="tr-1")
    assert BRIDGE_CODE_VERSION


def test_location_directory_matching_in_session_resolver() -> None:
    class H(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps(
                {
                    "data": [
                        {
                            "id": "ses_wrong_dir",
                            "agent": "spechub",
                            "title": "继续 SH-55",
                            "location": {"directory": "/tmp/unrelated"},
                            "time": {"updated": 900},
                        },
                        {
                            "id": "ses_right_dir",
                            "agent": "spechub",
                            "title": "继续 SH-55",
                            "location": {"directory": "/tmp/myproj"},
                            "time": {"updated": 500},
                        },
                    ]
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        got = resolve_opencode_session_detailed(url, story_key="SH-55", expected_dirs=["/tmp/myproj"])
        assert got == ("ses_right_dir", "继续 SH-55", True)
    finally:
        srv.shutdown()


def test_server_o4_o5_o6_o8_o9_o10_and_receipt_backfill(tmp_path: Path) -> None:
    settings.database_url = PG_TEST_URL
    settings.auth_mode = "off"

    async def _reset_pg() -> None:
        eng = create_async_engine(PG_TEST_URL)
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        await eng.dispose()

    asyncio.run(_reset_pg())

    from spechub_server.main import create_app

    app = create_app()
    cfg = uvicorn.Config(app, host="127.0.0.1", port=18767, log_level="warning")
    api_srv = uvicorn.Server(cfg)
    th = threading.Thread(target=api_srv.run, daemon=True)
    th.start()
    base = "http://127.0.0.1:18767"
    for _ in range(40):
        try:
            if httpx.get(f"{base}/api/v1/health", timeout=1.0).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    prompts: list[tuple[str, dict[str, Any]]] = []

    class OCHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            ln = int(self.headers.get("Content-Length", "0"))
            prompts.append((self.path, json.loads(self.rfile.read(ln).decode())))
            raw = b'{"data":{"id":"ok"}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    oc_srv = ThreadingHTTPServer(("127.0.0.1", 0), OCHandler)
    threading.Thread(target=oc_srv.serve_forever, daemon=True).start()
    oc_url = f"http://127.0.0.1:{oc_srv.server_address[1]}"

    def _sha(obj: dict[str, Any]) -> str:
        return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    try:
        store = LocalBridgeStore(tmp_path / "b.db")
        client = ServerApiClient(LocalBridgeConfig(server_url=base, opencode_server_url=oc_url), store)
        watcher = GateWakeWatcher(store, client)

        init = client.request("POST", "/api/v1/tasks/init", json_body={"title": "加固测试", "track_type": "backend"}, is_write=True)
        tid = init["track_id"]
        skey = init["story_key"]
        ver = init["version"]

        # O4: PATCH /git-meta must reject direct `code_tree_sha` modification
        with pytest.raises(BridgeError) as ei:
            client.request(
                "PATCH",
                f"/api/v1/tracks/{tid}/git-meta",
                json_body={"code_tree_sha": {"repo": {"diff_sha256": "deadbeef"}}},
                is_write=True,
            )
        assert ei.value.code == "FIELD_READONLY"

        # Requirement -> Scope confirm
        d1 = client.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "requirement", "expected_version": ver, "engine": "opencode2"}, is_write=True)
        # O9: non-canonical result_json.outcome == "success" must be rejected!
        with pytest.raises(BridgeError) as ei_out:
            client.request(
                "POST",
                f"/api/v1/tracks/{tid}/record",
                json_body={"run_id": d1["run_id"], "execution_id": d1["execution_id"], "expected_version": d1["track_version"], "outcome": "succeeded", "result_json": {"outcome": "success"}},
                is_write=True,
            )
        assert ei_out.value.code == "INVALID_OUTCOME"

        r1 = client.request(
            "POST",
            f"/api/v1/tracks/{tid}/record",
            json_body={"run_id": d1["run_id"], "execution_id": d1["execution_id"], "expected_version": d1["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}},
            is_write=True,
        )
        p1 = {"change_repos": ["repo-a"]}
        g1 = client.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "confirm_design_scope", "expected_version": r1["version"], "summary": "scope", "payload": p1, "payload_sha256": _sha(p1)}, is_write=True)
        c1 = client.request("POST", f"/api/v1/gates/{g1['gate_id']}/confirm", json_body={"decision": "approve", "payload_sha256": _sha(p1), "channel": "web"}, is_write=True)

        # Design records planned_files=['App.java', 'Missing.java']; Gate② saves reference_repos
        d2 = client.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "design", "expected_version": c1["track_version"], "engine": "opencode2"}, is_write=True)
        r2 = client.request(
            "POST",
            f"/api/v1/tracks/{tid}/record",
            json_body={"run_id": d2["run_id"], "execution_id": d2["execution_id"], "expected_version": d2["track_version"], "outcome": "succeeded", "result_json": {"planned_files": ["App.java", "Missing.java"]}},
            is_write=True,
        )
        p2 = {"reference_repos": ["repo-ref"]}
        g2 = client.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "confirm_design", "expected_version": r2["version"], "summary": "design", "payload": p2, "payload_sha256": _sha(p2)}, is_write=True)
        c2 = client.request("POST", f"/api/v1/gates/{g2['gate_id']}/confirm", json_body={"decision": "approve", "payload_sha256": _sha(p2), "channel": "web"}, is_write=True)
        tr_after_g2 = client.request("GET", f"/api/v1/tracks/{tid}")
        assert tr_after_g2["track"]["reference_repos"] == ["repo-ref"]

        # Dev run: test O3 receipt auto-backfill watcher!
        d3 = client.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "development", "expected_version": c2["track_version"], "engine": "opencode2"}, is_write=True)
        # Ack spec first so server allows development record
        client.request("POST", f"/api/v1/runs/{d3['run_id']}/spec-ack", json_body={"spec_bundle_id": "b1", "rule_codes": []}, is_write=True)
        rcpt_file = tmp_path / f"{d3['execution_id']}.json"
        rcpt_file.write_text(json.dumps({"outcome": "succeeded", "summary": "auto backfilled"}), encoding="utf-8")

        def _rec_cb(**kwargs: Any) -> dict[str, Any]:
            data = client.request(
                "POST",
                f"/api/v1/tracks/{kwargs['track_id']}/record",
                json_body={
                    "run_id": kwargs["run_id"],
                    "execution_id": kwargs["execution_id"],
                    "expected_version": kwargs["expected_version"],
                    "outcome": kwargs["outcome"],
                    "result_json": kwargs["result_json"],
                },
                is_write=True,
            )
            return {"ok": True, "data": data}

        watcher.start_receipt_backfill(
            track_id=tid,
            run_id=d3["run_id"],
            execution_id=d3["execution_id"],
            story_key=skey,
            role="development",
            receipt_path=rcpt_file,
            session_id="ses_orch_recover",
            opencode_url=oc_url,
            record_callback=_rec_cb,
            grace_s=0.0,
            poll_interval_s=0.1,
        )
        backfilled = False
        for _ in range(40):
            tr_now = client.request("GET", f"/api/v1/tracks/{tid}")
            if tr_now["track"]["current_stage"] == "REVIEW_RUNNING" and prompts:
                backfilled = True
                break
            time.sleep(0.1)
        assert backfilled is True
        assert prompts[0][0] == "/api/session/ses_orch_recover/prompt"
        assert "自动补记回执" in prompts[0][1]["text"]

        # Code review rejects (`评审不通过`) with diff hash = 'oldsha'
        tr_rev = client.request("GET", f"/api/v1/tracks/{tid}")
        d4 = client.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "code-review", "expected_version": tr_rev["track"]["version"], "engine": "opencode2"}, is_write=True)
        r4 = client.request(
            "POST",
            f"/api/v1/tracks/{tid}/record",
            json_body={
                "run_id": d4["run_id"],
                "execution_id": d4["execution_id"],
                "expected_version": d4["track_version"],
                "outcome": "succeeded",
                "result_json": {
                    "review_conclusion": "评审不通过",
                    "code_tree_sha": {"repo-a": {"diff_sha256": "oldsha"}},
                },
            },
            is_write=True,
        )

        # Gate③ lies saying `review_verdict='approved'` with newer diff hash 'newsha' & missing 'Missing.java':
        # Server MUST inject `is_review_stale=True`, `scope_gaps=['Missing.java']`, AND reject `tweak`!
        p3 = {
            "review_verdict": "approved",
            "code_tree_sha": {"repo-a": {"diff_sha256": "newsha"}},
            "changed_files": ["repo-a/App.java"],
        }
        g3 = client.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "confirm_code", "expected_version": r4["version"], "summary": "code", "payload": p3, "payload_sha256": _sha(p3)}, is_write=True)
        g3_info = client.request("GET", f"/api/v1/gates/{g3['gate_id']}")
        assert g3_info["payload"]["is_review_stale"] is True
        assert g3_info["payload"]["scope_gaps"] == ["Missing.java"]
        with pytest.raises(BridgeError) as ei_tw:
            client.request(
                "POST",
                f"/api/v1/gates/{g3['gate_id']}/confirm",
                json_body={"decision": "tweak", "payload_sha256": _sha(p3), "comment": "try tweak", "channel": "web"},
                is_write=True,
            )
        assert ei_tw.value.code == "TWEAK_NOT_ALLOWED"

        # Approve Gate③ -> delivery -> Gate④ `defer` stays in COMMIT_CONFIRMING!
        c3 = client.request("POST", f"/api/v1/gates/{g3['gate_id']}/confirm", json_body={"decision": "approve", "payload_sha256": _sha(p3), "channel": "web"}, is_write=True)
        d5 = client.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "delivery", "expected_version": c3["track_version"], "engine": "opencode2"}, is_write=True)
        r5 = client.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d5["run_id"], "execution_id": d5["execution_id"], "expected_version": d5["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}}, is_write=True)
        p4 = {"code_tree_sha": {"repo-a": {"diff_sha256": "newsha"}}}
        g4 = client.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "git_authorize", "expected_version": r5["version"], "summary": "commit", "payload": p4, "payload_sha256": _sha(p4)}, is_write=True)
        c4 = client.request("POST", f"/api/v1/gates/{g4['gate_id']}/confirm", json_body={"decision": "defer", "payload_sha256": _sha(p4), "comment": "晚点提交", "channel": "web"}, is_write=True)
        assert c4["status"] == "deferred"
        assert c4["next_stage"] == "COMMIT_CONFIRMING"
    finally:
        oc_srv.shutdown()
        api_srv.should_exit = True
        th.join(timeout=3.0)
