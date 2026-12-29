"""One foreground OpenCode 1.x gate. Only the parent plugin can send a prompt."""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from uuid import UUID

from spechub_bridge.config import load_local_config
from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_bridge.remote_client import ServerApiClient


def current_gate(data):
    """A web scope edit expires the original BEFORE the new decision is written."""
    newer = data.get("latest_gate") or {}
    if (data.get("status") == "expired" and data.get("gate_type") == "confirm_design_scope"
            and newer.get("gate_type") == data["gate_type"] and newer.get("gate_id") != data.get("gate_id")):
        return newer
    return data


def follow(api, gate, track, session, *, lifetime=86400, closed=None):
    deadline = time.monotonic() + lifetime
    failures = 0
    while time.monotonic() < deadline and not (closed and closed.is_set()):
        try:
            data = api.request("GET", f"/api/v1/gates/{gate}", params={
                "wait": 55, "watcher_session": session, "watcher_title": "OpenCode 1.x",
                "watcher_ver": "oc1-follow-1",
            }, timeout=65, flush_outbox=False)
            if data.get("gate_id") != gate or data.get("track_id", track) != track:
                return
            current = current_gate(data)
            gate = str(UUID(current["gate_id"]))
            if current["status"] == "pending":
                failures = 0
                continue
            if current["status"] not in ("approved", "rejected", "tweak") or current.get("channel") != "web":
                return
            # Covers manual takeover, cancellation and replacement by a newer gate.
            view = api.request("GET", f"/api/v1/tracks/{track}", timeout=8, flush_outbox=False)
            last = view.get("latest_gate") or {}
            if (view["track"]["track_id"] == track and view["track"]["status"] == "active"
                    and not view.get("active_run") and not view.get("pending_gate")
                    and last.get("gate_id") == gate and last.get("status") == current["status"]
                    and last.get("channel") == "web" and view["track"]["version"] == current["track_version"]):
                return gate
            return
        except BridgeError as exc:
            if not exc.retryable or failures >= 5:
                raise
            time.sleep(2 ** failures)
            failures += 1


def main():
    gate, track, session = sys.argv[1:]
    if not re.fullmatch(r"ses_[a-zA-Z0-9_-]{1,120}", session):
        raise ValueError("invalid session")
    cfg = load_local_config()
    store = LocalBridgeStore(cfg.local_db_path)
    api = ServerApiClient(cfg, store)
    # EOF also covers an abruptly closed terminal. No daemon survives to resume another session.
    closed = threading.Event()
    answers = []

    def receive():
        try:
            answers.append(os.read(0, 32).strip())
        finally:
            closed.set()

    if os.name == "posix":
        os.set_blocking(0, True)  # Bun can pass a nonblocking pipe.
    threading.Thread(target=receive, daemon=True).start()
    decided = follow(api, str(UUID(gate)), str(UUID(track)), session, closed=closed)
    if not decided or closed.is_set() or not store.reserve_v1_wake(decided, track, session):
        return
    print(decided, flush=True)
    delivered = closed.wait(60) and answers == [b"accepted"]
    store.update_gate_watch_status(decided, "woken" if delivered else "failed")
    api.request("POST", f"/api/v1/gates/{decided}/wake-receipt", timeout=5, is_write=True,
                json_body={"delivered": delivered, "session_title": "OpenCode 1.x",
                           "error": "" if delivered else "原会话已变化或未接收，请核实进度后手动继续。"},
                flush_outbox=False)


if __name__ == "__main__":
    main()
