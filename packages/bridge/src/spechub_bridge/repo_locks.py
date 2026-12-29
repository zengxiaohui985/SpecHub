"""Reconcile local directory ownership with authoritative Track state, never by age."""
from __future__ import annotations

import hashlib
import logging
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable
from uuid import UUID

from spechub_bridge.executors.git_exec import _run_git
from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_bridge.remote_client import ServerApiClient

log = logging.getLogger(__name__)


@contextmanager
def track_operation(store: LocalBridgeStore, track_id: str):
    """Serialize checkout/commit/release across Bridge processes. OS unlocks on exit."""
    guards = store.db_path.parent / "lock-guards"
    guards.mkdir(exist_ok=True)
    with (guards / hashlib.sha256(track_id.encode()).hexdigest()).open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BridgeError("LOCK_BUSY", "原任务正在执行 Git 或解锁操作，请稍后重试。", retryable=True) from exc
        yield


def owner_state(api: ServerApiClient, rows: list[dict[str, str]]) -> str:
    track_id = rows[0]["track_id"]
    try:
        if str(UUID(track_id)) != track_id:
            return "identity_mismatch"
    except ValueError:
        return "identity_mismatch"
    try:
        data = api.request("GET", f"/api/v1/tracks/{track_id}", params={"lock_state_only": "true"},
                           timeout=4.0, flush_outbox=False)
    except BridgeError as exc:
        if exc.code == "NOT_FOUND":
            return "missing"
        raise
    track, story = data["track"], data["story"]
    if track["track_id"] != track_id or any(row["story_key"] != story["story_key"] for row in rows):
        return "identity_mismatch"
    if data["active_run"] is not False and data["active_run"] is not None:
        return "running"
    if track["status"] in ("completed", "cancelled"):
        # Older servers return a complete inspection, including the last non-orchestrator run.
        if "cancelled_writer" not in data and "last_completed_run" not in data:
            return "unknown"
        last = data.get("last_completed_run") or {}
        if (data.get("cancelled_writer") or
                (last.get("role") == "development" and last.get("status") == "cancelled")):
            return "verify_writer_stopped"
        return track["status"]
    gate = data.get("latest_gate") or {}
    if (track["status"] == "active" and track["current_stage"] == "COMMIT_CONFIRMING"
            and gate.get("gate_type") == "git_authorize" and gate.get("status") == "deferred"
            and gate.get("decision") == "defer" and not data.get("pending_gate")
            and all(row["branch_name"] == track.get("target_branch") for row in rows)):
        return "deferred"
    return "held"


def reconcile(store: LocalBridgeStore, api: ServerApiClient, *, release: bool = True,
              track_ids: set[str] | None = None, paths: set[str] | None = None) -> list[dict[str, Any]]:
    groups: dict[str, list] = {}
    for row in store.repo_locks():
        if track_ids is None or row["track_id"] in track_ids:
            groups.setdefault(row["track_id"], []).append(row)
    results = []
    for tid, rows in groups.items():
        if paths is not None and not any(r["repo_path"] in paths for r in rows):
            continue
        item = dict(track_id=tid, story_key=rows[0]["story_key"], released=0, locks=rows)
        try:
            state = owner_state(api, rows)
            item["state"] = state
            if release and state in ("completed", "cancelled"):
                with track_operation(store, tid):
                    item["released"] = store.release_snapshot(rows)
                log.info("Released %s locks for %s (%s)", item["released"], tid, state)
        except BridgeError as exc:
            item.update(state="unverified", error=exc.code)
        except Exception:
            log.exception("Cannot verify locks for %s, retaining ownership", tid)
            item.update(state="unverified", error="LOCK_CHECK_FAILED")
        results.append(item)
    return results


def watch_locks(store: LocalBridgeStore, api: ServerApiClient, interval: float = 30) -> threading.Event:
    stop = threading.Event()

    def poll():
        while not stop.is_set():
            try:
                reconcile(store, api)
            except Exception:
                log.exception("Local lock reconciliation failed, will retry")
            stop.wait(interval)

    threading.Thread(target=poll, daemon=True, name="spechub-lock-watch").start()
    return stop


def release_confirmed(store: LocalBridgeStore, api: ServerApiClient, item: dict[str, Any], *,
                      stash: bool = False, notify: Callable[[str], None] = print) -> int:
    """Interactive CLI only. Never register this function as a worker/MCP tool."""
    rows, tid = item["locks"], item["track_id"]
    with track_operation(store, tid):
        if store.repo_locks(tid) != rows:
            raise BridgeError("LOCK_CHANGED", "锁记录已变化，请重新核实。")
        state = owner_state(api, rows)
        if state != item["state"] or state not in ("completed", "cancelled", "verify_writer_stopped",
                                                   "missing", "deferred"):
            raise BridgeError("LOCK_NOT_RELEASABLE", "任务状态已变化或仍在执行，保留原锁。")
        if stash and state != "deferred":
            raise BridgeError("STASH_FORBIDDEN", "仅暂缓提交的任务支持显式暂存。")
        if state == "deferred":
            roots = [Path(r).expanduser().resolve() for r in api.cfg.code_roots]
            dirty = []
            for row in rows:
                path = Path(row["repo_path"])
                if (path.resolve() != path or not any(path.is_relative_to(root) for root in roots)
                        or Path(_run_git(path, ["rev-parse", "--show-toplevel"]).strip()).resolve() != path
                        or _run_git(path, ["branch", "--show-current"]).strip() != row["branch_name"]):
                    raise BridgeError("BRANCH_MISMATCH", f"目录或分支不匹配，保留原锁：{path}")
                if _run_git(path, ["status", "--porcelain", "-uall"]):
                    dirty.append(path)
            if dirty and not stash:
                raise BridgeError("DIRTY_WORKING_TREE", "工作区有改动。请先自行保管，或明确使用 --stash 暂存。")
            for path in dirty:
                _run_git(path, ["stash", "push", "--include-untracked", "-m", f"SpecHub {tid} deferred"])
                commit = _run_git(path, ["rev-parse", "refs/stash"]).strip()
                notify(f"{path}  stash {commit}")
                if _run_git(path, ["status", "--porcelain", "-uall"]):
                    raise BridgeError("DIRTY_WORKING_TREE", "暂存后仍有改动，所有锁保留，请核实。")
            if owner_state(api, rows) != state:
                raise BridgeError("LOCK_CHANGED", "暂缓状态已变化，请核实已暂存的改动。")
        return store.release_snapshot(rows)
