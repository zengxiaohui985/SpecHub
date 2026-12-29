"""Regression tests for SH-20261225-03 post-mortem toolchain hardening (O1-O10 minus plugin & timing split)."""

from __future__ import annotations

import asyncio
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
from pg_isolation import isolated_pg_server

from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.diff_filter import parse_unified_diff_hunks
from spechub_bridge.executors.git_exec import (
    _filter_unified_diff,
    _is_noise_path,
    build_review_snapshot,
    commit_and_push_repos,
    inspect_repos_root,
    prepare_clean_branches,
)
from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_bridge.opencode_wake import (
    BRIDGE_CODE_VERSION,
    GateWakeWatcher,
    _dir_matches,
    _is_opencode_session_busy,
    resolve_opencode_session_detailed,
)
from spechub_bridge.remote_client import ServerApiClient
from spechub_bridge.server import WORKER_TOOL_ROLES, SpecHubBridgeRuntime, create_mcp_server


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


def test_server_o4_o5_o6_o8_o9_o10_and_receipt_backfill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with isolated_pg_server("hc_o4", port=18767, test_analysis_default_policy="off", auth_mode="off", log_level="warning") as (base, _db_url):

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
            # Ack spec + sync full lint first so server allows development record
            client.request("POST", f"/api/v1/runs/{d3['run_id']}/spec-ack", json_body={"spec_bundle_id": "b1", "rule_codes": []}, is_write=True)
            client.request(
                "POST",
                f"/api/v1/tracks/{tid}/lint-sync",
                json_body={"run_id": d3["run_id"], "findings": [], "scanned_repos": ["repo-a"], "scan_status": "ok", "is_full_scan": True},
                is_write=True,
            )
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
            assert c4["auto_wake_active"] is False

            # P0-2: Repeat `defer` is idempotent (version unchanged, auto_wake_active=False)
            c4_again = client.request(
                "POST",
                f"/api/v1/gates/{g4['gate_id']}/confirm",
                json_body={"decision": "defer", "payload_sha256": _sha(p4), "comment": "晚点提交", "channel": "web"},
                is_write=True,
            )
            assert c4_again["status"] == "deferred"
            assert c4_again["track_version"] == c4["track_version"]
            assert c4_again["auto_wake_active"] is False

            # P0-2: Overwriting a deferred gate with `approve` MUST return 409 GATE_ALREADY_DECIDED!
            with pytest.raises(BridgeError) as ei_def:
                client.request(
                    "POST",
                    f"/api/v1/gates/{g4['gate_id']}/confirm",
                    json_body={"decision": "approve", "payload_sha256": _sha(p4), "channel": "web"},
                    is_write=True,
                )
            assert ei_def.value.code == "GATE_ALREADY_DECIDED"

            # P1-3: Board exposes `last_deferred_gate` and `reopen-commit-gate` restores a pending Gate④
            board = client.request("GET", "/api/v1/board/stories")
            tr_card = next(tr for st in board for tr in st["tracks"] if tr["track_id"] == tid)
            assert tr_card["pending_gate"] is None
            assert tr_card["last_deferred_gate"]["gate_id"] == g4["gate_id"]
            assert tr_card["last_deferred_gate"]["comment"] == "晚点提交"

            reopened = client.request("POST", f"/api/v1/tracks/{tid}/reopen-commit-gate", is_write=True)
            assert reopened["gate_type"] == "git_authorize"
            assert reopened["status"] == "pending"
            assert reopened["gate_id"] != g4["gate_id"]

            # P2-4: `GET /tracks/{tid}` now populates `last_completed_run`
            insp_now = client.request("GET", f"/api/v1/tracks/{tid}")
            assert insp_now["last_completed_run"] is not None
            assert insp_now["last_completed_run"]["role"] == "delivery"
        finally:
            oc_srv.shutdown()


def test_review_21_p0_p1_p2_hardening_regressions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Covers P0-1, P1-1, P1-2, P1-4, P1-6, P2-1, P2-2, P2-3, P2-5, P2-6, P2-7 from report 21."""
    # --- P2-1: `_is_noise_path` directory boundary & `_filter_unified_diff` quoted/space paths ---
    assert _is_noise_path("tmp_service/Foo.java", ["tmp"]) is False
    assert _is_noise_path("tmp/scratch.txt", ["tmp"]) is True
    assert _is_noise_path("sub/custom-gen/a.txt", ["custom-gen/"]) is True
    raw_diff = (
        'diff --git "a/custom-gen/设计 文档.md" "b/custom-gen/设计 文档.md"\n'
        "--- a/custom-gen/设计 文档.md\n"
        "+++ b/custom-gen/设计 文档.md\n"
        "@@ -0,0 +1 @@\n+noise\n"
        "diff --git a/src/App.java b/src/App.java\n"
        "--- a/src/App.java\n"
        "+++ b/src/App.java\n"
        "@@ -1,1 +1,2 @@\n class App {}\n+// ok\n"
        "@@ -10,0 +11,3 @@\n+int x = 1;\n+int y = 2;\n+int z = 3;\n"
    )
    filtered = _filter_unified_diff(raw_diff, ["custom-gen/"])
    assert "设计 文档.md" not in filtered
    assert "src/App.java" in filtered

    # --- P2-7: `parse_unified_diff_hunks` counts real hunks separately from added lines (excludes untouched context!) ---
    scope = parse_unified_diff_hunks(filtered)
    assert scope.hunk_count == 2
    assert scope.added_lines_by_file["src/App.java"] == {2, 11, 12, 13}

    # --- P0-1 & P1-1: extra_noise_patterns end-to-end commit & contaminated branch detection ---
    repo = tmp_path / "svc-repo"
    _init_temp_repo(repo)
    store = LocalBridgeStore(tmp_path / "local.db")

    # Contaminate a branch created from story_73461 (ahead of master)
    _git(repo, "checkout", "-b", "story_73461")
    (repo / "Unrelated73461.java").write_text("class Unrelated73461 {}\n", encoding="utf-8")
    _git(repo, "add", "Unrelated73461.java")
    _git(repo, "commit", "-m", "73461 feature")
    _git(repo, "checkout", "-b", "story/78155-contaminated")

    # First-time binding while ALREADY on contaminated branch -> BRANCH_BASE_CONTAMINATED
    with pytest.raises(BridgeError) as ei_c1:
        prepare_clean_branches(
            change_repos=["svc-repo"],
            code_roots=[str(tmp_path)],
            branch_name="story/78155-contaminated",
            base_ref="master",
            story_key="SH-C1",
            track_id="tr-c1",
            existing_target_branch=None,
            store=store,
        )
    assert ei_c1.value.code == "BRANCH_BASE_CONTAMINATED"

    # First-time binding via `checkout` from master to contaminated branch -> BRANCH_BASE_CONTAMINATED
    _git(repo, "checkout", "master")
    with pytest.raises(BridgeError) as ei_c2:
        prepare_clean_branches(
            change_repos=["svc-repo"],
            code_roots=[str(tmp_path)],
            branch_name="story/78155-contaminated",
            base_ref="master",
            story_key="SH-C1",
            track_id="tr-c1",
            existing_target_branch=None,
            store=store,
        )
    assert ei_c2.value.code == "BRANCH_BASE_CONTAMINATED"

    # Clean branch + un-gitignored noise files must NOT break hash check or get committed
    prepare_clean_branches(
        change_repos=["svc-repo"],
        code_roots=[str(tmp_path)],
        branch_name="story/clean-noise-test",
        base_ref="master",
        story_key="SH-N1",
        track_id="tr-n1",
        existing_target_branch=None,
        store=store,
        extra_noise=["custom-gen/", "tmp"],
    )
    (repo / "custom-gen").mkdir()
    (repo / "custom-gen" / "a.txt").write_text("noise", encoding="utf-8")
    (repo / ".flattened-pom.xml").write_text("<project><dirty/></project>\n", encoding="utf-8")
    (repo / "tmp").mkdir()
    (repo / "tmp" / "scratch.log").write_text("noise2", encoding="utf-8")
    (repo / "tmp_service").mkdir()
    (repo / "tmp_service" / "Real.java").write_text("class Real {}\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "App.java").write_text("class App2 {}\n", encoding="utf-8")

    snap = build_review_snapshot(repos=["svc-repo"], code_roots=[str(tmp_path)], extra_noise=["custom-gen/", "tmp"])
    commit_and_push_repos(
        change_repos=["svc-repo"],
        code_roots=[str(tmp_path)],
        expected_branch="story/clean-noise-test",
        approved_code_tree_sha=snap["code_tree_sha"],
        commit_message="feat: real code only",
        track_id="tr-n1",
        store=store,
        push_remote=False,
        extra_noise=["custom-gen/", "tmp"],
    )
    committed_files = set(_git(repo, "show", "--name-only", "--pretty=format:", "HEAD").splitlines())
    assert committed_files == {"src/App.java", "tmp_service/Real.java"}

    # --- P1-4: `_dir_matches` fail-closed when expected_dirs is set and session lacks directory ---
    assert _dir_matches({"id": "ses_no_dir"}, {"/tmp/project"}) is False
    assert _dir_matches({"id": "ses_no_dir"}, set()) is True

    # --- P1-6: receipt_watches persistence & session busy guard ---
    store.upsert_receipt_watch(
        execution_id="exec_p1",
        track_id="tr-1",
        run_id="run-1",
        story_key="SH-P1",
        role="development",
        receipt_path=str(tmp_path / "exec_p1.json"),
        session_id="ses_1",
        opencode_url="http://127.0.0.1:49374",
    )
    assert [r["execution_id"] for r in store.list_active_receipt_watches()] == ["exec_p1"]
    store.update_receipt_watch_status("exec_p1", "done")
    assert store.list_active_receipt_watches() == []
    assert _is_opencode_session_busy({"status": "running"}, grace_s=45.0) is True
    assert _is_opencode_session_busy({"status": "idle", "time": {"updated": int(time.time() * 1000)}}, grace_s=45.0) is True
    assert _is_opencode_session_busy({"status": "idle", "time": {"updated": int((time.time() - 120) * 1000)}}, grace_s=45.0) is False

    # --- P2-6: Concurrent `claim_gate_watch` CAS allows EXACTLY ONE winner ---
    store.upsert_gate_watch(
        gate_id="g_race",
        track_id="tr-race",
        story_key="SH-RACE",
        gate_type="confirm_code",
        engine="opencode2",
        session_id="ses_r",
        session_title="SH-RACE",
        opencode_url="http://127.0.0.1:49374",
        owner_instance_id="dead_proc",
    )
    with store._connect() as conn:
        conn.execute("UPDATE gate_watches SET updated_at = '2020-01-01T00:00:00+00:00' WHERE gate_id = 'g_race'")

    n_workers = 6
    barrier = threading.Barrier(n_workers)
    winners: list[str] = []
    win_lock = threading.Lock()

    def _contend(idx: int) -> None:
        barrier.wait()
        if store.claim_gate_watch("g_race", f"proc_{idx}", stale_after_s=60):
            with win_lock:
                winners.append(f"proc_{idx}")

    threads = [threading.Thread(target=_contend, args=(i,)) for i in range(n_workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(winners) == 1

    # --- P1-2: MCP tool schemas (`gate_confirm.defer`, `git_prepare_branch.allow_rename`) & O1 guard without explicit sid ---
    rt = SpecHubBridgeRuntime(LocalBridgeConfig(server_url="http://127.0.0.1:18799", local_state_db=str(tmp_path / "mcp.db")))
    mcp = create_mcp_server(rt)
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    gc_props = tools["gate_confirm"].input_schema["properties"]
    assert "defer" in gc_props["decision"]["enum"]
    gp_props = tools["git_prepare_branch"].input_schema["properties"]
    assert "allow_rename" in gp_props

    # O1 guard MUST reject a bound `build` session even when caller omits `orchestrator_session_id`
    class _BuildOCHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps({"data": {"id": "ses_build_bad", "agent": "build", "title": "Oops Build"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    oc_srv = ThreadingHTTPServer(("127.0.0.1", 0), _BuildOCHandler)
    threading.Thread(target=oc_srv.serve_forever, daemon=True).start()
    try:
        rt_disk = SpecHubBridgeRuntime(
            LocalBridgeConfig(
                server_url="http://127.0.0.1:18799",
                local_state_db=str(tmp_path / "o1.db"),
                opencode_server_url=f"http://127.0.0.1:{oc_srv.server_address[1]}",
            )
        )
        rt_disk._cfg_from_disk = True
        rt_disk.store.bind_track_session("tr-o1", "ses_build_bad", "Oops Build")
        with pytest.raises(BridgeError) as ei_o1:
            rt_disk._check_and_bind_orchestrator_session("tr-o1", None, enforce_agent=True)
        assert ei_o1.value.code == "ORCHESTRATOR_AGENT_MISMATCH"
    finally:
        oc_srv.shutdown()

    # --- Server-side P1-2 (CODE_TREE_MISSING), P2-2 (scope_gaps path + need_human), P2-3 (OUTCOME_MISMATCH), P2-5 (tweak fail-closed) ---
    with isolated_pg_server("hc_r21", port=18768, test_analysis_default_policy="off", auth_mode="off", log_level="warning") as (base, _db_url):

        def _sha2(obj: dict[str, Any]) -> str:
            return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

        cli = ServerApiClient(LocalBridgeConfig(server_url=base), LocalBridgeStore(tmp_path / "srv2.db"))
        init = cli.request("POST", "/api/v1/tasks/init", json_body={"title": "P2回归", "track_type": "backend"}, is_write=True)
        tid, ver = init["track_id"], init["version"]

        d1 = cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "requirement", "expected_version": ver, "engine": "opencode2"}, is_write=True)
        # P2-3: top-level outcome != result_json.outcome -> OUTCOME_MISMATCH
        with pytest.raises(BridgeError) as ei_om:
            cli.request(
                "POST",
                f"/api/v1/tracks/{tid}/record",
                json_body={"run_id": d1["run_id"], "execution_id": d1["execution_id"], "expected_version": d1["track_version"], "outcome": "succeeded", "result_json": {"outcome": "need_human"}},
                is_write=True,
            )
        assert ei_om.value.code == "OUTCOME_MISMATCH"

        r1 = cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d1["run_id"], "execution_id": d1["execution_id"], "expected_version": d1["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}}, is_write=True)
        p1 = {"change_repos": ["repo-a"]}
        g1 = cli.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "confirm_design_scope", "expected_version": r1["version"], "summary": "s", "payload": p1, "payload_sha256": _sha2(p1)}, is_write=True)
        c1 = cli.request("POST", f"/api/v1/gates/{g1['gate_id']}/confirm", json_body={"decision": "approve", "payload_sha256": _sha2(p1), "channel": "web"}, is_write=True)

        # Design run 1 (succeeded with module-a/OrderService.java), then a need_human round with empty planned_files
        d2a = cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "design", "expected_version": c1["track_version"], "engine": "opencode2"}, is_write=True)
        r2a = cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d2a["run_id"], "execution_id": d2a["execution_id"], "expected_version": d2a["track_version"], "outcome": "need_human", "result_json": {"outcome": "need_human", "questions": ["Q1"]}}, is_write=True)
        d2b = cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "design", "expected_version": r2a["version"], "engine": "opencode2"}, is_write=True)
        r2b = cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d2b["run_id"], "execution_id": d2b["execution_id"], "expected_version": d2b["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded", "planned_files": ["module-a/OrderService.java"]}}, is_write=True)
        p2 = {}
        g2 = cli.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "confirm_design", "expected_version": r2b["version"], "summary": "d", "payload": p2, "payload_sha256": _sha2(p2)}, is_write=True)
        c2 = cli.request("POST", f"/api/v1/gates/{g2['gate_id']}/confirm", json_body={"decision": "approve", "payload_sha256": _sha2(p2), "channel": "web"}, is_write=True)

        d3 = cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "development", "expected_version": c2["track_version"], "engine": "opencode2"}, is_write=True)
        cli.request("POST", f"/api/v1/runs/{d3['run_id']}/spec-ack", json_body={"spec_bundle_id": "b1", "rule_codes": []}, is_write=True)
        cli.request(
            "POST",
            f"/api/v1/tracks/{tid}/lint-sync",
            json_body={"run_id": d3["run_id"], "findings": [], "scanned_repos": ["repo-a"], "scan_status": "ok", "is_full_scan": True},
            is_write=True,
        )
        r3 = cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d3["run_id"], "execution_id": d3["execution_id"], "expected_version": d3["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}}, is_write=True)

        # Code review succeeds WITHOUT verdict -> P2-5 fail-closed MUST deny tweak even if payload claims 评审通过!
        d4 = cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "code-review", "expected_version": r3["version"], "engine": "opencode2"}, is_write=True)
        r4 = cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d4["run_id"], "execution_id": d4["execution_id"], "expected_version": d4["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}}, is_write=True)

        # P1-2 (O4): confirm_code without code_tree_sha MUST fail with CODE_TREE_MISSING
        p3_bad = {"review_conclusion": "评审通过"}
        with pytest.raises(BridgeError) as ei_ctm:
            cli.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "confirm_code", "expected_version": r4["version"], "summary": "no sha", "payload": p3_bad, "payload_sha256": _sha2(p3_bad)}, is_write=True)
        assert ei_ctm.value.code == "CODE_TREE_MISSING"

        # P2-2: changed module-b/OrderService.java MUST NOT satisfy planned module-a/OrderService.java
        p3_ok = {
            "review_conclusion": "评审通过",
            "code_tree_sha": {"repo-a": {"diff_sha256": "abc123"}},
            "changed_files": ["repo-a/module-b/OrderService.java"],
        }
        g3 = cli.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "confirm_code", "expected_version": r4["version"], "summary": "c3", "payload": p3_ok, "payload_sha256": _sha2(p3_ok)}, is_write=True)
        g3_info = cli.request("GET", f"/api/v1/gates/{g3['gate_id']}")
        assert g3_info["payload"]["scope_gaps"] == ["module-a/OrderService.java"]
        assert g3_info["payload"]["tweak_allowed"] is False

        with pytest.raises(BridgeError) as ei_fc:
            cli.request("POST", f"/api/v1/gates/{g3['gate_id']}/confirm", json_body={"decision": "tweak", "payload_sha256": _sha2(p3_ok), "comment": "try fail-closed", "channel": "web"}, is_write=True)
        assert ei_fc.value.code == "TWEAK_NOT_ALLOWED"



def test_codex_review_batch1_p0_and_p1_fixes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Covers Batch 1 from 6f97bec review: P0-1..P0-5 + 6 high-frequency P1 fixes."""
    # 1. DiffScope MUST exclude untouched unified-3 context lines & pure deletions
    ctx_diff = (
        "diff --git a/Order.java b/Order.java\n"
        "--- a/Order.java\n"
        "+++ b/Order.java\n"
        "@@ -1,5 +1,5 @@\n"
        " line1\n"
        " SECRET_HISTORICAL_LINE2\n"
        "-old_line3\n"
        "+new_line3\n"
        " line4\n"
        " line5\n"
        "diff --git a/DeletedOnly.java b/DeletedOnly.java\n"
        "--- a/DeletedOnly.java\n"
        "+++ b/DeletedOnly.java\n"
        "@@ -1,3 +1,2 @@\n"
        " keep1\n"
        "-removed2\n"
        " keep3\n"
    )
    sc = parse_unified_diff_hunks(ctx_diff)
    assert sc.added_lines_by_file["Order.java"] == {3}
    assert sc.includes("Order.java", 2) is False
    assert sc.includes("Order.java", 3) is True
    assert sc.added_lines_by_file["DeletedOnly.java"] == set()
    assert sc.includes("DeletedOnly.java", 1) is False

    # 2. P0-5: Concurrent `acquire_repo_locks` allows EXACTLY ONE winner & invalid base_ref leaves NO lock
    repo = tmp_path / "order-svc"
    _init_temp_repo(repo)
    store = LocalBridgeStore(tmp_path / "locks.db")

    with pytest.raises(BridgeError) as ei_inv:
        prepare_clean_branches(
            change_repos=["order-svc"],
            code_roots=[str(tmp_path)],
            branch_name="feat/invalid-base",
            base_ref="nonexistent-ref-xyz",
            story_key="SH-L0",
            track_id="tr-l0",
            existing_target_branch=None,
            store=store,
        )
    assert ei_inv.value.code == "INVALID_BASE_REF"
    assert store.get_repo_lock(repo) is None

    barrier = threading.Barrier(4)
    lock_winners: list[str] = []
    lock_denied: list[str] = []
    mu = threading.Lock()

    def _race_lock(idx: int) -> None:
        barrier.wait()
        try:
            store.acquire_repo_locks([repo], f"SH-R{idx}", f"tr-r{idx}", f"feat/b{idx}")
            with mu:
                lock_winners.append(f"tr-r{idx}")
        except BridgeError as exc:
            assert exc.code == "LOCAL_REPO_LOCKED"
            with mu:
                lock_denied.append(f"tr-r{idx}")

    threads = [threading.Thread(target=_race_lock, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(lock_winners) == 1 and len(lock_denied) == 3
    winner_tid = lock_winners[0]
    row_lock = store.get_repo_lock(repo)
    assert row_lock is not None and row_lock["track_id"] == winner_tid
    assert row_lock["branch_name"] == f"feat/b{winner_tid[-1]}"
    store.release_track_locks(winner_tid)

    # 3. P0-3 & P1 commit-retry: Pre-staged noise MUST block commit (preserving index); untracked retry MUST succeed!
    prepare_clean_branches(
        change_repos=["order-svc"],
        code_roots=[str(tmp_path)],
        branch_name="feat/staged-check",
        base_ref="master",
        story_key="SH-STG",
        track_id="tr-stg",
        existing_target_branch=None,
        store=store,
    )
    (repo / "Order.java").write_text("class Order {}\n", encoding="utf-8")
    snap = build_review_snapshot(repos=["order-svc"], code_roots=[str(tmp_path)])
    # User/tool pre-stages a noise file AFTER snapshot
    (repo / "target").mkdir()
    (repo / "target" / "auto.txt").write_text("build noise\n", encoding="utf-8")
    _git(repo, "add", "-f", "target/auto.txt")
    with pytest.raises(BridgeError) as ei_stg:
        commit_and_push_repos(
            change_repos=["order-svc"],
            code_roots=[str(tmp_path)],
            expected_branch="feat/staged-check",
            approved_code_tree_sha=snap["code_tree_sha"],
            commit_message="feat: order",
            track_id="tr-stg",
            store=store,
            push_remote=False,
        )
    assert ei_stg.value.code == "UNEXPECTED_STAGED_FILES"
    # Verify user's staged file was preserved untouched
    assert "target/auto.txt" in _git(repo, "diff", "--cached", "--name-only")

    # Unstage noise -> commit succeeds -> retry with SAME approved_code_tree_sha (simulating push-retry) ALSO succeeds!
    _git(repo, "reset", "HEAD", "--", "target/auto.txt")
    c_res1 = commit_and_push_repos(
        change_repos=["order-svc"],
        code_roots=[str(tmp_path)],
        expected_branch="feat/staged-check",
        approved_code_tree_sha=snap["code_tree_sha"],
        commit_message="feat: order",
        track_id="tr-stg",
        store=store,
        push_remote=False,
    )
    assert "Order.java" in _git(repo, "show", "--name-only", "--pretty=format:", "HEAD")
    assert "target/auto.txt" not in _git(repo, "show", "--name-only", "--pretty=format:", "HEAD")
    c_res2 = commit_and_push_repos(
        change_repos=["order-svc"],
        code_roots=[str(tmp_path)],
        expected_branch="feat/staged-check",
        approved_code_tree_sha=snap["code_tree_sha"],
        commit_message="feat: order",
        track_id="tr-stg",
        store=store,
        push_remote=False,
    )
    assert c_res2["pushed_repos"][0]["commit_sha"] == c_res1["pushed_repos"][0]["commit_sha"]

    # 4. ServerApiClient.base_url dynamically follows hot-reloaded cfg.server_url
    cfg_hot = LocalBridgeConfig(server_url="http://127.0.0.1:9001/")
    api_hot = ServerApiClient(cfg_hot, store)
    assert api_hot.base_url == "http://127.0.0.1:9001"
    api_hot.cfg = LocalBridgeConfig(server_url="http://127.0.0.1:9002/")
    assert api_hot.base_url == "http://127.0.0.1:9002"

    # 5. Server-side P0-1, P0-2, P0-4, defer-after-approve, cancel+reset_breaker, HTTP outcome enum, O3 dynamic path & strict receipt
    with isolated_pg_server("hc_cb1", port=18769, test_analysis_default_policy="off", auth_mode="off", log_level="warning") as (base, _db_url):

        def _sha3(obj: dict[str, Any]) -> str:
            return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

        bstore = LocalBridgeStore(tmp_path / "srv3.db")
        cli = ServerApiClient(LocalBridgeConfig(server_url=base), bstore)
        init = cli.request("POST", "/api/v1/tasks/init", json_body={"title": "第一批回归", "track_type": "backend"}, is_write=True)
        tid, skey, ver = init["track_id"], init["story_key"], init["version"]

        # HTTP outcome="success" MUST be rejected by Pydantic Literal (422)
        d1 = cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "requirement", "expected_version": ver, "engine": "opencode2"}, is_write=True)
        bad_http = httpx.post(
            f"{base}/api/v1/tracks/{tid}/record",
            json={"run_id": d1["run_id"], "execution_id": d1["execution_id"], "expected_version": d1["track_version"], "outcome": "success", "result_json": {}},
        )
        assert bad_http.status_code == 422

        # P0-2: Two concurrent identical `record` calls MUST increment version ONCE and produce ONE `stage_changed` event!
        r_barrier = threading.Barrier(2)
        r_results: list[dict[str, Any]] = []
        r_lock = threading.Lock()

        def _race_record() -> None:
            r_barrier.wait()
            resp = httpx.post(
                f"{base}/api/v1/tracks/{tid}/record",
                json={
                    "run_id": d1["run_id"],
                    "execution_id": d1["execution_id"],
                    "expected_version": d1["track_version"],
                    "outcome": "succeeded",
                    "result_json": {"outcome": "succeeded", "summary": "req ok"},
                },
                timeout=10.0,
            )
            with r_lock:
                r_results.append({"status": resp.status_code, "body": resp.json()})

        rt1 = threading.Thread(target=_race_record)
        rt2 = threading.Thread(target=_race_record)
        rt1.start()
        rt2.start()
        rt1.join()
        rt2.join()
        assert all(r["status"] == 200 for r in r_results), r_results
        assert {r["body"]["data"]["version"] for r in r_results} == {d1["track_version"] + 1}
        tr_ev = cli.request("GET", f"/api/v1/tracks/{tid}/trace")
        stage_evs = [e for e in tr_ev["timeline"] if e["kind"] == "event" and e["title"] == "stage_changed"]
        assert len(stage_evs) == 1

        # Conflicting replay on same execution_id -> 409 EXECUTION_CONSUMED
        conflict_r = httpx.post(
            f"{base}/api/v1/tracks/{tid}/record",
            json={
                "run_id": d1["run_id"],
                "execution_id": d1["execution_id"],
                "expected_version": d1["track_version"],
                "outcome": "succeeded",
                "result_json": {"outcome": "succeeded", "summary": "DIFFERENT"},
            },
        )
        assert conflict_r.status_code == 409 and conflict_r.json()["code"] == "EXECUTION_CONSUMED"

        # Scope with 2 repos (repo-a, repo-b) -> Design -> Development
        ver_cur = d1["track_version"] + 1
        p1 = {"change_repos": ["repo-a", "repo-b"]}
        g1 = cli.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "confirm_design_scope", "expected_version": ver_cur, "summary": "s", "payload": p1, "payload_sha256": _sha3(p1)}, is_write=True)
        c1 = cli.request("POST", f"/api/v1/gates/{g1['gate_id']}/confirm", json_body={"decision": "approve", "payload_sha256": _sha3(p1), "channel": "web"}, is_write=True)
        d2 = cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "design", "expected_version": c1["track_version"], "engine": "opencode2"}, is_write=True)
        r2 = cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d2["run_id"], "execution_id": d2["execution_id"], "expected_version": d2["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}}, is_write=True)
        p2 = {}
        g2 = cli.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "confirm_design", "expected_version": r2["version"], "summary": "d", "payload": p2, "payload_sha256": _sha3(p2)}, is_write=True)
        c2 = cli.request("POST", f"/api/v1/gates/{g2['gate_id']}/confirm", json_body={"decision": "approve", "payload_sha256": _sha3(p2), "channel": "web"}, is_write=True)

        # P0-4: No lint -> LINT_NOT_RUN; partial scan of repo-b MUST NOT close repo-a blocker & MUST fail LINT_SCAN_INCOMPLETE!
        d3 = cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "development", "expected_version": c2["track_version"], "engine": "opencode2"}, is_write=True)
        cli.request("POST", f"/api/v1/runs/{d3['run_id']}/spec-ack", json_body={"spec_bundle_id": "b1", "rule_codes": []}, is_write=True)
        with pytest.raises(BridgeError) as ei_nolint:
            cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d3["run_id"], "execution_id": d3["execution_id"], "expected_version": d3["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}}, is_write=True)
        assert ei_nolint.value.code == "LINT_NOT_RUN"

        # Full scan A+B reports blocker in repo-a
        s_ab = cli.request(
            "POST",
            f"/api/v1/tracks/{tid}/lint-sync",
            json_body={
                "run_id": d3["run_id"],
                "scanned_repos": ["repo-a", "repo-b"],
                "scan_status": "ok",
                "is_full_scan": True,
                "findings": [
                    {
                        "finding_fingerprint": "fp-repo-a-blk",
                        "pack_name": "java",
                        "rule_code": "BLK_A",
                        "rule_title": "Blocker A",
                        "severity": "blocker",
                        "file_path": "repo-a/Foo.java",
                        "line_no": 10,
                        "message": "bad",
                    }
                ],
            },
            is_write=True,
        )
        assert s_ab["active_blocker_count"] == 1

        # Partial scan of repo-b ONLY -> repo-a blocker MUST remain open (count == 1)!
        s_b = cli.request(
            "POST",
            f"/api/v1/tracks/{tid}/lint-sync",
            json_body={"run_id": d3["run_id"], "scanned_repos": ["repo-b"], "scan_status": "ok", "is_full_scan": False, "findings": []},
            is_write=True,
        )
        assert s_b["active_blocker_count"] == 1
        with pytest.raises(BridgeError) as ei_part:
            cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d3["run_id"], "execution_id": d3["execution_id"], "expected_version": d3["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}}, is_write=True)
        assert ei_part.value.code == "LINT_SCAN_INCOMPLETE"

        # Plugin missing MUST fail with LINT_PLUGIN_MISSING
        cli.request("POST", f"/api/v1/tracks/{tid}/lint-sync", json_body={"run_id": d3["run_id"], "scanned_repos": ["repo-a", "repo-b"], "scan_status": "plugin_missing", "is_full_scan": True, "findings": []}, is_write=True)
        with pytest.raises(BridgeError) as ei_pm:
            cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d3["run_id"], "execution_id": d3["execution_id"], "expected_version": d3["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}}, is_write=True)
        assert ei_pm.value.code == "LINT_PLUGIN_MISSING"

        # Full clean scan A+B closes repo-a blocker & allows record!
        s_clean = cli.request("POST", f"/api/v1/tracks/{tid}/lint-sync", json_body={"run_id": d3["run_id"], "scanned_repos": ["repo-a", "repo-b"], "scan_status": "ok", "is_full_scan": True, "findings": []}, is_write=True)
        assert s_clean["active_blocker_count"] == 0
        r3 = cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d3["run_id"], "execution_id": d3["execution_id"], "expected_version": d3["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}}, is_write=True)

        # Code review -> Gate③ approve -> Delivery -> COMMIT_CONFIRMING
        d4 = cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "code-review", "expected_version": r3["version"], "engine": "opencode2"}, is_write=True)
        r4 = cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d4["run_id"], "execution_id": d4["execution_id"], "expected_version": d4["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded", "review_conclusion": "评审通过"}}, is_write=True)
        p3 = {"code_tree_sha": {"repo-a": {"diff_sha256": "sa"}, "repo-b": {"diff_sha256": "sb"}}}
        g3 = cli.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "confirm_code", "expected_version": r4["version"], "summary": "c3", "payload": p3, "payload_sha256": _sha3(p3)}, is_write=True)
        c3 = cli.request("POST", f"/api/v1/gates/{g3['gate_id']}/confirm", json_body={"decision": "approve", "payload_sha256": _sha3(p3), "channel": "web"}, is_write=True)
        d5 = cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "delivery", "expected_version": c3["track_version"], "engine": "opencode2"}, is_write=True)
        r5 = cli.request("POST", f"/api/v1/tracks/{tid}/record", json_body={"run_id": d5["run_id"], "execution_id": d5["execution_id"], "expected_version": d5["track_version"], "outcome": "succeeded", "result_json": {"outcome": "succeeded"}}, is_write=True)
        assert r5["next_stage"] == "COMMIT_CONFIRMING"

        # P0-1: Dispatching `delivery` in COMMIT_CONFIRMING MUST be blocked!
        with pytest.raises(BridgeError):
            cli.request("POST", f"/api/v1/tracks/{tid}/dispatch", json_body={"role": "delivery", "expected_version": r5["version"], "engine": "opencode2"}, is_write=True)

        # Gate④ defer -> reopen -> approve -> board MUST NOT show stale `last_deferred_gate` & reopen MUST fail NOT_DEFERRED!
        p4 = {"code_tree_sha": {"repo-a": {"diff_sha256": "sa"}, "repo-b": {"diff_sha256": "sb"}}}
        g4a = cli.request("POST", "/api/v1/gates", json_body={"track_id": tid, "gate_type": "git_authorize", "expected_version": r5["version"], "summary": "g4", "payload": p4, "payload_sha256": _sha3(p4)}, is_write=True)
        c4a = cli.request("POST", f"/api/v1/gates/{g4a['gate_id']}/confirm", json_body={"decision": "defer", "payload_sha256": _sha3(p4), "comment": "稍后", "channel": "web"}, is_write=True)
        re4 = cli.request("POST", f"/api/v1/tracks/{tid}/reopen-commit-gate", is_write=True)
        c4b = cli.request("POST", f"/api/v1/gates/{re4['gate_id']}/confirm", json_body={"decision": "approve", "payload_sha256": re4["payload_sha256"], "channel": "web"}, is_write=True)

        board = cli.request("GET", "/api/v1/board/stories")
        card = next(tr for st in board for tr in st["tracks"] if tr["track_id"] == tid)
        assert card["last_deferred_gate"] is None
        with pytest.raises(BridgeError) as ei_nd:
            cli.request("POST", f"/api/v1/tracks/{tid}/reopen-commit-gate", is_write=True)
        assert ei_nd.value.code == "NOT_DEFERRED"

        # `task_inspect` includes `latest_gate`
        insp = cli.request("GET", f"/api/v1/tracks/{tid}")
        assert insp["latest_gate"]["gate_id"] == re4["gate_id"]
        assert insp["latest_gate"]["status"] == "approved"

        # P0-1: `complete_delivery` WITHOUT delivery receipt MUST fail DELIVERY_RECEIPT_MISSING
        with pytest.raises(BridgeError) as ei_nr:
            cli.request("POST", f"/api/v1/tracks/{tid}/user-events", json_body={"expected_version": c4b["track_version"], "action": "complete_delivery", "payload": {"gate_id": re4["gate_id"]}}, is_write=True)
        assert ei_nr.value.code == "DELIVERY_RECEIPT_MISSING"

        # Attach commit-only receipt for both repos -> `complete_delivery` succeeds WITHOUT requiring MR!
        cli.request(
            "POST",
            f"/api/v1/gates/{re4['gate_id']}/delivery-receipt",
            json_body={
                "commit_only": True,
                "repos": [
                    {"repo": "repo-a", "commit_sha": "aaa111", "pushed": False},
                    {"repo": "repo-b", "commit_sha": "bbb222", "pushed": False},
                ],
            },
            is_write=True,
        )
        done = cli.request("POST", f"/api/v1/tracks/{tid}/user-events", json_body={"expected_version": c4b["track_version"], "action": "complete_delivery", "payload": {"gate_id": re4["gate_id"]}}, is_write=True)
        assert done["current_stage"] == "COMPLETED" and done["status"] == "completed"

        # Cancelled Story + reset_circuit_breaker MUST be blocked (STORY_CANCELLED)
        init2 = cli.request("POST", "/api/v1/tasks/init", json_body={"title": "作废测试", "track_type": "backend"}, is_write=True)
        tid2, ver2 = init2["track_id"], init2["version"]
        can2 = cli.request("POST", f"/api/v1/tracks/{tid2}/user-events", json_body={"expected_version": ver2, "action": "cancel_story", "payload": {"reason": "取消"}}, is_write=True)
        with pytest.raises(BridgeError) as ei_can:
            cli.request("POST", f"/api/v1/tracks/{tid2}/user-events", json_body={"expected_version": can2["version"], "action": "reset_circuit_breaker", "payload": {}}, is_write=True)
        assert ei_can.value.code == "STORY_CANCELLED"

        # O3 dynamic workspace rename + empty JSON rejection + ok=False NOT marked backfilled
        init3 = cli.request("POST", "/api/v1/tasks/init", json_body={"title": "回执动态测试", "track_type": "backend"}, is_write=True)
        tid3, skey3, ver3 = init3["track_id"], init3["story_key"], init3["version"]
        ws_root = tmp_path / "ws_o3"
        ws_old = bstore.ensure_workspace_dir(ws_root, skey3, "backend")
        d_o3 = cli.request("POST", f"/api/v1/tracks/{tid3}/dispatch", json_body={"role": "requirement", "expected_version": ver3, "engine": "opencode2"}, is_write=True)
        rel_o3 = f"tracks/backend/.receipts/{d_o3['execution_id']}.json"
        # Rename `.pending-*` to final titled dir AFTER dispatch!
        ws_new = bstore.ensure_workspace_dir(ws_root, skey3, "backend", final_title="真实标题")
        assert ws_new != ws_old
        rcpt_new = ws_new / rel_o3
        rcpt_new.parent.mkdir(parents=True, exist_ok=True)
        # First write empty JSON `{}` -> watcher MUST NOT treat as succeeded!
        rcpt_new.write_text("{}", encoding="utf-8")
        cb_calls: list[dict[str, Any]] = []

        def _fail_then_ok_cb(**kw: Any) -> dict[str, Any]:
            cb_calls.append(kw)
            return {"ok": False, "code": "TEMPORARY_REJECT"}

        watcher3 = GateWakeWatcher(bstore, cli)
        watcher3.start_receipt_backfill(
            track_id=tid3,
            run_id=d_o3["run_id"],
            execution_id=d_o3["execution_id"],
            story_key=skey3,
            role="requirement",
            receipt_path=ws_old / rel_o3,
            receipt_rel_path=rel_o3,
            session_id="",
            opencode_url="",
            record_callback=_fail_then_ok_cb,
            grace_s=0.0,
            poll_interval_s=0.05,
        )
        def watch_state():
            active = cli.request("GET", f"/api/v1/tracks/{tid3}")["active_run"]
            return (active.get("receipt_status") or {}).get("state")

        for _ in range(40):
            if watch_state() == "invalid":
                break
            time.sleep(0.05)
        assert watch_state() == "invalid"
        assert cb_calls == []  # Empty `{}` was ignored!
        # Now write valid outcome -> callback returns ok=False 3 times -> status becomes `failed`, NEVER `backfilled`!
        rcpt_new.write_text(json.dumps({"outcome": "succeeded", "summary": "real"}), encoding="utf-8")
        for _ in range(40):
            if len(cb_calls) >= 3:
                break
            time.sleep(0.05)
        assert len(cb_calls) == 3
        for _ in range(40):
            if watch_state() == "record_failed":
                break
            time.sleep(0.05)
        assert watch_state() == "record_failed"
        with bstore._connect() as conn:
            rw = conn.execute("SELECT status FROM receipt_watches WHERE execution_id = ?", (d_o3["execution_id"],)).fetchone()
            assert rw is not None and rw["status"] == "failed"


def test_bound_rename_preserves_dirty_files_and_requires_unique_branch(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    sha = _init_temp_repo(repo)
    store = LocalBridgeStore(tmp_path / "bridge.db")
    _git(repo, "checkout", "-b", "legacy")
    new = "story_123_申请"
    args = dict(change_repos=["repo"], code_roots=[str(tmp_path)], branch_name=new, base_ref=None,
                story_key="SH-123", track_id="t", existing_target_branch="legacy", store=store,
                git_bases={"repo": sha}, allow_rename=True)
    with pytest.raises(BridgeError) as missing:
        prepare_clean_branches(**args)
    assert missing.value.code == "BRANCH_MISMATCH"
    store.acquire_repo_locks([repo], "SH-123", "t", "legacy")
    (repo / "App.java").write_text("changed")
    (repo / "new.xml").write_text("new")
    _git(repo, "branch", new)
    with pytest.raises(BridgeError) as conflict:
        prepare_clean_branches(**args)
    assert conflict.value.code == "BRANCH_NAME_CONFLICT"
    assert store.get_repo_lock(repo)["branch_name"] == "legacy"
    _git(repo, "branch", "-m", new, "other")
    for _ in range(2):  # retry if the server response was lost after the rename
        result = prepare_clean_branches(**args)
        assert result["repos"][0]["base_commit"] == sha == _git(repo, "rev-parse", "HEAD")
        assert _git(repo, "branch", "--show-current") == new == store.get_repo_lock(repo)["branch_name"]
        assert (repo / "App.java").read_text() == "changed"
        assert (repo / "new.xml").read_text() == "new"


def test_legacy_binding_recovers_original_base_not_head(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    sha = _init_temp_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    _git(repo, "commit", "--allow-empty", "-m", "ahead")
    result = prepare_clean_branches(change_repos=["repo"], code_roots=[str(tmp_path)], branch_name="feature",
        base_ref=sha, story_key="SH-123", track_id="t", existing_target_branch="feature",
        store=LocalBridgeStore(tmp_path / "bridge.db"))
    assert result["repos"][0]["base_commit"] == sha
    later = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "master")
    for bases, code in [({}, "GIT_BASE_MISSING"), ({"repo": later}, "BRANCH_BASE_MISMATCH")]:
        with pytest.raises(BridgeError) as exc:
            build_review_snapshot(repos=["repo"], code_roots=[str(tmp_path)], git_bases=bases)
        assert exc.value.code == code
