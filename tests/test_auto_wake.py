"""Regression tests for Web-confirm -> OpenCode 2.x auto-wakeup watcher."""

from __future__ import annotations

import asyncio
import getpass
import hashlib
import json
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
from spechub_bridge.local_store import LocalBridgeStore
from spechub_bridge.opencode_wake import (
    GateWakeWatcher,
    resolve_opencode_session,
    resolve_opencode_session_detailed,
    wake_opencode_session,
)
from spechub_bridge.remote_client import ServerApiClient
from spechub_server.config import settings
from spechub_server.models import Base

PG_TEST_URL = f"postgresql+asyncpg://{getpass.getuser()}@127.0.0.1:5432/spechub_test"


class _MockOpenCodeState:
    def __init__(self) -> None:
        self.sessions: list[dict[str, Any]] = []
        self.prompts: list[tuple[str, dict[str, Any]]] = []
        self.lock = threading.Lock()


def _start_mock_opencode(state: _MockOpenCodeState) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/session":
                self._send_json(200, {"data": state.sessions})
                return
            if self.path.startswith("/api/session/"):
                sid = self.path.split("/api/session/", 1)[1].split("?", 1)[0]
                for s in state.sessions:
                    if s["id"] == sid:
                        self._send_json(200, {"data": s})
                        return
                self._send_json(404, {"error": "not found"})
                return
            self._send_json(404, {"error": "unknown"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path.startswith("/api/session/") and self.path.endswith("/prompt"):
                sid = self.path[len("/api/session/") : -len("/prompt")]
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                with state.lock:
                    state.prompts.append((sid, payload))
                self._send_json(200, {"data": {"id": payload.get("id")}})
                return
            self._send_json(404, {"error": "unknown"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}"


def test_local_store_gate_watches_and_session_resolution(tmp_path: Path) -> None:
    store = LocalBridgeStore(tmp_path / "local.db")
    store.upsert_gate_watch(
        gate_id="g1",
        track_id="t1",
        story_key="SH-100",
        gate_type="confirm_code",
        engine="opencode2",
        session_id="ses_a",
        session_title="继续 SH-100",
        opencode_url="http://127.0.0.1:49999",
    )
    old = store.supersede_track_watches("t1", "g2")
    assert old == ["g1"]
    store.upsert_gate_watch(
        gate_id="g2",
        track_id="t1",
        story_key="SH-100",
        gate_type="git_authorize",
        engine="opencode2",
        session_id="ses_a",
        session_title="继续 SH-100",
        opencode_url="http://127.0.0.1:49999",
    )
    active = store.list_active_gate_watches()
    assert [r["gate_id"] for r in active] == ["g2"]
    # N6: cross-process ownership & heartbeat protection
    store.upsert_gate_watch(
        gate_id="g_live",
        track_id="t_live",
        story_key="SH-LIVE",
        gate_type="confirm_code",
        engine="opencode2",
        session_id="ses_live",
        session_title="SH-LIVE",
        opencode_url="http://127.0.0.1:49999",
        owner_instance_id="proc_a",
    )
    assert store.list_active_gate_watches(stale_after_s=120) == [r for r in active if r["gate_id"] != "g_live"]
    assert store.claim_gate_watch("g_live", "proc_b", stale_after_s=120) is False
    assert store.touch_gate_watch("g_live", "proc_b") is False
    assert store.touch_gate_watch("g_live", "proc_a") is True
    store.update_gate_watch_status("g_live", "superseded")
    assert store.touch_gate_watch("g_live", "proc_a") is False
    store.update_gate_watch_status("g2", "woken")
    assert store.list_active_gate_watches() == []

    # OpenCode session priority tests (N3: NO Pass 3 guessing + directory guard + billing verification flag)
    oc = _MockOpenCodeState()
    oc.sessions = [
        {"id": "ses_sub", "parentID": "ses_build", "agent": "spechub-development", "title": "SH-100 sub", "time": {"updated": 999}},
        {"id": "ses_other", "agent": "spechub", "title": "其他需求", "directory": "/ws/other", "time": {"updated": 500}},
        {"id": "ses_build", "agent": "build", "title": "继续 SH-100", "directory": "/ws/sh100", "time": {"updated": 400}},
        {"id": "ses_main", "agent": "spechub", "title": "继续 SH-100", "directory": "/ws/sh100", "time": {"updated": 300}},
    ]
    srv, url = _start_mock_opencode(oc)
    try:
        # Prefers title matching story_key AND agent == 'spechub' AND directory match -> verified_for_billing=True
        assert resolve_opencode_session_detailed(url, story_key="SH-100", expected_dirs=["/ws/sh100"]) == ("ses_main", "继续 SH-100", True)
        # Wrong directory must NOT match even with matching title
        assert resolve_opencode_session_detailed(url, story_key="SH-100", expected_dirs=["/ws/different"]) is None
        # Falls back to title match on build tab -> verified_for_billing=False (wake only, NOT billing!)
        oc.sessions = [s for s in oc.sessions if s["id"] != "ses_main"]
        assert resolve_opencode_session_detailed(url, story_key="SH-100", expected_dirs=["/ws/sh100"]) == ("ses_build", "继续 SH-100", False)
        # N3: Non-matching story_key MUST return None (never guess newest unrelated spechub session!)
        assert resolve_opencode_session(url, story_key="SH-999") is None

        ok, _ = wake_opencode_session(url, "ses_build", "1111-2222-3333", "hello wake")
        assert ok is True
        assert oc.prompts[0][0] == "ses_build"
        assert oc.prompts[0][1]["id"] == "msg_spechub_gate_111122223333"
        assert oc.prompts[0][1]["resume"] is True
        assert oc.prompts[0][1]["delivery"] == "queue"
    finally:
        srv.shutdown()


def test_gate_watcher_web_wake_terminal_silence_and_scope_handoff(tmp_path: Path) -> None:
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
    cfg = uvicorn.Config(app, host="127.0.0.1", port=18766, log_level="warning")
    api_srv = uvicorn.Server(cfg)
    th = threading.Thread(target=api_srv.run, daemon=True)
    th.start()
    base = "http://127.0.0.1:18766"
    for _ in range(40):
        try:
            if httpx.get(f"{base}/api/v1/health", timeout=1.0).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)

    oc = _MockOpenCodeState()
    oc.sessions = [{"id": "ses_wake", "agent": "spechub", "title": "继续 WAKE-1", "time": {"updated": 100}}]
    oc_srv, oc_url = _start_mock_opencode(oc)

    try:
        store = LocalBridgeStore(tmp_path / "bridge.db")
        bcfg = LocalBridgeConfig(server_url=base, opencode_server_url=oc_url)
        client = ServerApiClient(bcfg, store)
        watcher = GateWakeWatcher(store, client)

        # Create story/track in REQUIREMENT_RUNNING
        init = client.request(
            "POST",
            "/api/v1/tasks/init",
            json_body={
                "title": "自动唤醒回归测试",
                "track_type": "backend",
                "external_source": "inline",
            },
            is_write=True,
        )
        tid = init["track_id"]
        skey = init["story_key"]
        ver = init["version"]
        oc.sessions = [{"id": "ses_wake", "agent": "spechub", "title": f"继续 {skey}", "time": {"updated": 100}}]
        disp = client.request(
            "POST",
            f"/api/v1/tracks/{tid}/dispatch",
            json_body={"role": "requirement", "expected_version": ver, "engine": "opencode2"},
            is_write=True,
        )
        rec = client.request(
            "POST",
            f"/api/v1/tracks/{tid}/record",
            json_body={
                "run_id": disp["run_id"],
                "execution_id": disp["execution_id"],
                "expected_version": disp["track_version"],
                "outcome": "succeeded",
                "result_json": {"summary": "done"},
            },
            is_write=True,
        )
        p1 = {"change_repos": ["repo-a"], "summary": "初始范围"}
        sha1 = hashlib.sha256(json.dumps(p1, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        g1 = client.request(
            "POST",
            "/api/v1/gates",
            json_body={
                "track_id": tid,
                "gate_type": "confirm_design_scope",
                "expected_version": rec["version"],
                "summary": "请确认范围",
                "payload": p1,
                "payload_sha256": sha1,
            },
            is_write=True,
        )
        gid1 = g1["gate_id"]
        watcher.start_watching(
            gate_id=gid1,
            track_id=tid,
            story_key=skey,
            gate_type="confirm_design_scope",
            engine="opencode2",
            session_id="ses_wake",
            session_title=f"继续 {skey}",
            opencode_url=oc_url,
        )

        # Wait until server registers watcher heartbeat
        active_seen = False
        for _ in range(30):
            board = client.request("GET", "/api/v1/board/stories")
            tr_row = board[0]["tracks"][0]
            if tr_row.get("auto_wake", {}).get("active"):
                active_seen = True
                assert tr_row["auto_wake"]["session_title"] == f"继续 {skey}"
                break
            time.sleep(0.1)
        assert active_seen is True

        # Trigger `update-scope` handoff followed immediately by web confirm on the NEW gate!
        upd = client.request(
            "POST",
            f"/api/v1/gates/{gid1}/update-scope",
            json_body={"change_repos": ["repo-b"]},
            is_write=True,
        )
        gid2 = upd["gate_id"]
        conf = client.request(
            "POST",
            f"/api/v1/gates/{gid2}/confirm",
            json_body={
                "decision": "approve",
                "payload_sha256": upd["payload_sha256"],
                "comment": "同意改成 repo-b",
                "channel": "web",
                "options": {"scope_notes": "只改 repo-b"},
            },
            is_write=True,
        )
        assert conf["auto_wake_active"] is True
        assert conf["auto_wake_session_title"] == f"继续 {skey}"
        assert conf["channel"] == "web"

        # Board reports `just_triggered`
        board_after = client.request("GET", "/api/v1/board/stories")
        assert board_after[0]["tracks"][0]["auto_wake"]["just_triggered"] is True

        # Watcher wakes OpenCode with gid2 + comment!
        woke = False
        for _ in range(40):
            with oc.lock:
                if oc.prompts:
                    woke = True
                    break
            time.sleep(0.1)
        assert woke is True
        assert len(oc.prompts) == 1
        sid, body = oc.prompts[0]
        assert sid == "ses_wake"
        assert body["id"] == f"msg_spechub_gate_{gid2.replace('-', '')}"
        assert body["resume"] is True
        assert "同意改成 repo-b" in body["text"]
        assert "只改 repo-b" in body["text"]

        # Now verify terminal confirmation does NOT fire a duplicate wakeup prompt
        disp2 = client.request(
            "POST",
            f"/api/v1/tracks/{tid}/dispatch",
            json_body={"role": "design", "expected_version": conf["track_version"], "engine": "opencode2"},
            is_write=True,
        )
        rec2 = client.request(
            "POST",
            f"/api/v1/tracks/{tid}/record",
            json_body={
                "run_id": disp2["run_id"],
                "execution_id": disp2["execution_id"],
                "expected_version": disp2["track_version"],
                "outcome": "succeeded",
                "result_json": {"summary": "design done"},
            },
            is_write=True,
        )
        p2 = {"summary": "设计确认"}
        sha2 = hashlib.sha256(json.dumps(p2, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        g3 = client.request(
            "POST",
            "/api/v1/gates",
            json_body={
                "track_id": tid,
                "gate_type": "confirm_design",
                "expected_version": rec2["version"],
                "summary": "设计确认",
                "payload": p2,
                "payload_sha256": sha2,
            },
            is_write=True,
        )
        gid3 = g3["gate_id"]
        watcher.start_watching(
            gate_id=gid3,
            track_id=tid,
            story_key=skey,
            gate_type="confirm_design",
            engine="opencode2",
            session_id="ses_wake",
            session_title=f"继续 {skey}",
            opencode_url=oc_url,
        )
        time.sleep(0.3)
        client.request(
            "POST",
            f"/api/v1/gates/{gid3}/confirm",
            json_body={
                "decision": "approve",
                "payload_sha256": sha2,
                "comment": "终端通过",
                "channel": "terminal",
            },
            is_write=True,
        )
        time.sleep(0.5)
        with oc.lock:
            assert len(oc.prompts) == 1  # No duplicate wakeup on terminal confirmation!
    finally:
        oc_srv.shutdown()
        api_srv.should_exit = True
        th.join(timeout=3.0)
