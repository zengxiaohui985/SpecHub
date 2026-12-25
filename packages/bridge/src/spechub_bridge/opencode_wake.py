"""Background pending-gate watcher & OpenCode 2.x auto-wakeup client.

Why this exists:
Human code/design reviews routinely take 2-30+ minutes, which exceeds any synchronous
`gate_wait(timeout_s<=120)` window. This watcher lives inside the local `spechub-bridge`
process (right beside the developer's OpenCode daemon) and silently long-polls
`GET /api/v1/gates/{gate_id}?wait=55` with zero LLM token burn and zero frozen terminal UI.
When the developer clicks Approve/Tweak/Reject in the Web console (`channel == "web"`),
it injects an idempotent wakeup prompt (`POST /api/session/{id}/prompt`, `resume=true`)
so the exact OpenCode session automatically continues without manual "继续" typing.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_bridge.remote_client import ServerApiClient

logger = logging.getLogger(__name__)

_GATE_LABELS: dict[str, str] = {
    "confirm_design_scope": "确认点① · 需求与范围确认",
    "confirm_design": "确认点② · 技术方案确认",
    "confirm_code": "确认点③ · 代码评审确认",
    "git_authorize": "确认点④ · 提交与交付确认",
}

_DECISION_LABELS: dict[str, str] = {
    "approve": "确认通过",
    "tweak": "轻量微调",
    "reject": "退回修改",
}

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_URL_CACHE: dict[str, Any] = {"url": None, "ts": 0.0}
_URL_CACHE_LOCK = threading.Lock()


def _is_loopback_http(url: str) -> bool:
    try:
        p = urlparse(url)
        return p.scheme in ("http", "https") and (p.hostname or "").lower() in _LOOPBACK_HOSTS
    except ValueError:
        return False


def _find_opencode_bin() -> str | None:
    hit = shutil.which("opencode")
    if hit:
        return hit
    for cand in (
        Path("/opt/homebrew/bin/opencode"),
        Path("/usr/local/bin/opencode"),
        Path.home() / ".local" / "bin" / "opencode",
    ):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _run_opencode_cli_api(
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    timeout: float = 8.0,
) -> tuple[bool, int, Any, str]:
    """Invoke the documented `opencode api` CLI (automatically handles local daemon auth)."""
    oc_bin = _find_opencode_bin()
    if not oc_bin:
        return False, 0, None, "opencode binary not found"
    cmd = [oc_bin, "api", method.upper(), path]
    if json_body is not None:
        cmd.extend(["--data", json.dumps(json_body, ensure_ascii=False)])
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, 0, None, f"{type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        err = ((proc.stderr or "") + " " + (proc.stdout or "")).strip()[:240]
        return False, proc.returncode, None, err or f"exit {proc.returncode}"
    raw = (proc.stdout or "").strip()
    if not raw:
        return True, 200, {}, "CLI OK"
    try:
        return True, 200, json.loads(raw), "CLI OK"
    except ValueError:
        return False, 0, None, f"non-JSON output: {raw[:200]}"


def discover_opencode_url(configured_url: str = "", *, cache_ttl_s: float = 30.0) -> str | None:
    """Resolve the running OpenCode 2.x local HttpApi URL (`opencode service status`)."""
    explicit = (configured_url or os.environ.get("OPENCODE_SERVER_URL") or "").strip().rstrip("/")
    if explicit:
        if explicit.startswith(("http://", "https://")):
            return explicit
        return None

    oc_bin = _find_opencode_bin()
    if not oc_bin:
        return None

    now = time.monotonic()
    with _URL_CACHE_LOCK:
        if now - float(_URL_CACHE["ts"]) < cache_ttl_s:
            return _URL_CACHE["url"]

    found: str | None = None
    try:
        proc = subprocess.run(
            [oc_bin, "service", "status"],
            capture_output=True,
            text=True,
            timeout=2.5,
            check=False,
        )
        raw = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        m = re.search(r"https?://[^\s'\"<>]+", raw)
        if m:
            candidate = m.group(0).rstrip("/")
            if _is_loopback_http(candidate):
                found = candidate
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("opencode service status discovery skipped: %s", exc)

    with _URL_CACHE_LOCK:
        _URL_CACHE["url"] = found
        _URL_CACHE["ts"] = now
    return found


def _opencode_get_json(opencode_url: str, path: str, *, timeout: float = 4.0) -> dict[str, Any] | None:
    base = opencode_url.rstrip("/")
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            r = client.get(f"{base}{path}")
        if r.status_code == 200:
            body = r.json()
            return body if isinstance(body, dict) else None
        if r.status_code == 401 and _is_loopback_http(base):
            ok, _, body, detail = _run_opencode_cli_api("GET", path, timeout=max(timeout, 5.0))
            if ok and isinstance(body, dict):
                return body
            logger.warning("opencode api fallback GET %s failed: %s", path, detail)
            return None
        return None
    except Exception as exc:  # noqa: BLE001
        if _is_loopback_http(base):
            ok, _, body, _ = _run_opencode_cli_api("GET", path, timeout=max(timeout, 5.0))
            if ok and isinstance(body, dict):
                return body
        logger.warning("Failed to GET %s%s: %s", base, path, exc)
        return None


def resolve_opencode_session(
    opencode_url: str,
    *,
    story_key: str,
    preferred_session_id: str | None = None,
    exclude_session_ids: set[str] | None = None,
) -> tuple[str, str] | None:
    """Pick the best live top-level OpenCode session `(session_id, title)` for a Story."""
    pref = (preferred_session_id or os.environ.get("OPENCODE_SESSION_ID") or "").strip()
    excluded = {s for s in (exclude_session_ids or set()) if s}
    if pref:
        body = _opencode_get_json(opencode_url, f"/api/session/{pref}")
        if body:
            data = body.get("data") or {}
            sid = str(data.get("id") or pref)
            return sid, str(data.get("title") or sid)

    body = _opencode_get_json(opencode_url, "/api/session")
    items = (body or {}).get("data") or []
    if not isinstance(items, list):
        return None

    top_level = [s for s in items if isinstance(s, dict) and s.get("id") and not s.get("parentID")]

    def _updated_ts(s: dict[str, Any]) -> int:
        t = s.get("time") or {}
        try:
            return int(t.get("updated") or t.get("created") or 0)
        except (TypeError, ValueError):
            return 0

    top_level.sort(key=_updated_ts, reverse=True)
    key_lc = (story_key or "").strip().lower()

    # Pass 1: title explicitly mentions story_key AND agent == spechub
    if key_lc:
        for s in top_level:
            if key_lc in str(s.get("title") or "").lower() and str(s.get("agent") or "") == "spechub":
                return str(s["id"]), str(s.get("title") or s["id"])
        # Pass 2: title mentions story_key (even if tab accidentally switched to Build)
        for s in top_level:
            if key_lc in str(s.get("title") or "").lower():
                return str(s["id"]), str(s.get("title") or s["id"])

    # Pass 3: newest `spechub` session not bound to another Track
    for s in top_level:
        sid = str(s["id"])
        if str(s.get("agent") or "") == "spechub" and sid not in excluded:
            return sid, str(s.get("title") or sid)
    return None


def format_web_gate_wake_message(story_key: str, track_id: str, gate_data: dict[str, Any]) -> str:
    gate_id = str(gate_data.get("gate_id") or "")
    gate_type = str(gate_data.get("gate_type") or "")
    decision = str(gate_data.get("decision") or "")
    comment = str(gate_data.get("comment") or "").strip() or "（无补充意见）"
    payload = gate_data.get("payload") or {}
    confirmed_opts = payload.get("confirmed_options") if isinstance(payload, dict) else None

    lines = [
        f"[SpecHub 网页确认已拍板] 开发者已在网页端完成「{_GATE_LABELS.get(gate_type, gate_type)}」，"
        f"请立即调用 task_inspect(track_id=\"{track_id}\") 拉取最新状态与 gate 意见并自动继续执行下一步（不要重复向开发者询问该确认点）。",
        f"- 需求：{story_key}",
        f"- 门禁：{gate_type}（{gate_id}）",
        f"- 决定：{_DECISION_LABELS.get(decision, decision)}（{decision}）",
        f"- 意见：{comment}",
    ]
    if isinstance(confirmed_opts, dict) and confirmed_opts:
        if confirmed_opts.get("scope_notes"):
            lines.append(f"- 范围补充口径：{confirmed_opts['scope_notes']}")
        if confirmed_opts.get("unlock_shared_req"):
            lines.append("- 已解锁共享 req.md（请按要求重提需求）")
    return "\n".join(lines)


def wake_opencode_session(opencode_url: str, session_id: str, gate_id: str, text: str) -> tuple[bool, str]:
    """Send an idempotent `session.prompt` with `resume=true` into the target OpenCode session."""
    base = opencode_url.rstrip("/")
    msg_id = f"msg_spechub_gate_{gate_id.replace('-', '')}"
    body = {
        "id": msg_id,
        "text": text,
        "resume": True,
        "delivery": "queue",
    }
    path = f"/api/session/{session_id}/prompt"
    try:
        with httpx.Client(timeout=8.0, trust_env=False) as client:
            r = client.post(f"{base}{path}", json=body)
        if 200 <= r.status_code < 300:
            return True, f"HTTP {r.status_code}"
        if r.status_code == 401 and _is_loopback_http(base):
            ok, _, _, detail = _run_opencode_cli_api("POST", path, json_body=body, timeout=12.0)
            return ok, f"opencode api: {detail}"
        return False, f"HTTP {r.status_code}: {r.text[:200]}"
    except Exception as exc:  # noqa: BLE001
        if _is_loopback_http(base):
            ok, _, _, detail = _run_opencode_cli_api("POST", path, json_body=body, timeout=12.0)
            if ok:
                return True, f"opencode api: {detail}"
        return False, f"{type(exc).__name__}: {exc}"


class GateWakeWatcher:
    """Manages daemon threads watching pending gates and waking OpenCode on web confirmation."""

    def __init__(self, store: LocalBridgeStore, api: ServerApiClient) -> None:
        self.store = store
        self.api = api
        self._lock = threading.Lock()
        self._stops: dict[str, threading.Event] = {}

    def start_watching(
        self,
        *,
        gate_id: str,
        track_id: str,
        story_key: str,
        gate_type: str,
        engine: str,
        session_id: str,
        session_title: str,
        opencode_url: str,
        persist: bool = True,
    ) -> None:
        if persist:
            old_ids = self.store.supersede_track_watches(track_id, gate_id)
            for oid in old_ids:
                self._signal_stop(oid)
            self.store.upsert_gate_watch(
                gate_id=gate_id,
                track_id=track_id,
                story_key=story_key,
                gate_type=gate_type,
                engine=engine,
                session_id=session_id,
                session_title=session_title,
                opencode_url=opencode_url,
            )

        with self._lock:
            existing = self._stops.get(gate_id)
            if existing is not None and not existing.is_set():
                return
            stop_ev = threading.Event()
            self._stops[gate_id] = stop_ev

        t = threading.Thread(
            target=self._watch_loop,
            args=(gate_id, track_id, story_key, gate_type, engine, session_id, session_title, opencode_url, stop_ev),
            name=f"spechub-gate-wake-{gate_id[:8]}",
            daemon=True,
        )
        t.start()

    def _signal_stop(self, gate_id: str) -> None:
        with self._lock:
            ev = self._stops.pop(gate_id, None)
        if ev is not None:
            ev.set()

    def stop_gate_watch(self, gate_id: str, status: str = "done") -> None:
        self._signal_stop(gate_id)
        try:
            self.store.update_gate_watch_status(gate_id, status)
        except Exception:  # noqa: BLE001
            pass

    def resume_persisted_watches(self) -> int:
        rows = self.store.list_active_gate_watches(max_age_hours=24)
        count = 0
        for row in rows:
            self.start_watching(
                gate_id=row["gate_id"],
                track_id=row["track_id"],
                story_key=row["story_key"],
                gate_type=row["gate_type"],
                engine=row["engine"],
                session_id=row["session_id"],
                session_title=row["session_title"],
                opencode_url=row["opencode_url"],
                persist=False,
            )
            count += 1
        return count

    def _deliver_wake(
        self,
        *,
        watch_gate_id: str,
        track_id: str,
        story_key: str,
        session_id: str,
        opencode_url: str,
        gate_data: dict[str, Any],
        stop_ev: threading.Event,
    ) -> None:
        decided_gate_id = str(gate_data.get("gate_id") or watch_gate_id)
        text = format_web_gate_wake_message(story_key, track_id, gate_data)
        last_err = ""
        for attempt in range(5):
            if stop_ev.is_set():
                return
            ok, detail = wake_opencode_session(opencode_url, session_id, decided_gate_id, text)
            if ok:
                self.store.update_gate_watch_status(watch_gate_id, "woken")
                logger.info("Auto-woke OpenCode session %s for gate %s (%s)", session_id, decided_gate_id, detail)
                return
            last_err = detail
            logger.warning("Auto-wake attempt %d failed for gate %s: %s", attempt + 1, decided_gate_id, detail)
            # If the user restarted OpenCode on a new port, refresh discovery on retries
            refreshed = discover_opencode_url("", cache_ttl_s=0.0)
            if refreshed:
                opencode_url = refreshed
            if stop_ev.wait(min(2.0 * (attempt + 1), 10.0)):
                return
        self.store.update_gate_watch_status(watch_gate_id, "failed", last_error=last_err)

    def _watch_loop(
        self,
        initial_gate_id: str,
        track_id: str,
        story_key: str,
        gate_type: str,
        engine: str,
        session_id: str,
        session_title: str,
        opencode_url: str,
        stop_ev: threading.Event,
    ) -> None:
        cur_gate_id = initial_gate_id
        deadline = time.monotonic() + 24 * 3600
        backoff_s = 3.0
        try:
            while not stop_ev.is_set() and time.monotonic() < deadline:
                try:
                    data = self.api.request(
                        "GET",
                        f"/api/v1/gates/{cur_gate_id}",
                        params={
                            "wait": 55,
                            "watcher_session": session_id,
                            "watcher_title": session_title[:120],
                        },
                        timeout=65.0,
                    )
                    backoff_s = 3.0
                except BridgeError as exc:
                    if exc.code in ("NOT_FOUND", "UNAUTHORIZED", "ROLE_FORBIDDEN", "HTTP_401", "HTTP_403", "HTTP_404"):
                        self.store.update_gate_watch_status(cur_gate_id, "failed", last_error=f"{exc.code}: {exc.message}")
                        return
                    if stop_ev.wait(backoff_s):
                        return
                    backoff_s = min(backoff_s * 1.5, 15.0)
                    continue
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Gate watcher error for %s: %s", cur_gate_id, exc)
                    if stop_ev.wait(backoff_s):
                        return
                    backoff_s = min(backoff_s * 1.5, 15.0)
                    continue

                status = str(data.get("status") or "")
                channel = str(data.get("channel") or "")
                if status == "pending":
                    continue

                if status in ("approved", "rejected", "tweak"):
                    if channel == "web":
                        self._deliver_wake(
                            watch_gate_id=cur_gate_id,
                            track_id=track_id,
                            story_key=story_key,
                            session_id=session_id,
                            opencode_url=opencode_url,
                            gate_data=data,
                            stop_ev=stop_ev,
                        )
                    else:
                        self.store.update_gate_watch_status(cur_gate_id, "done")
                    return

                if status == "expired":
                    latest = data.get("latest_gate")
                    if isinstance(latest, dict):
                        new_gid = str(latest.get("gate_id") or "")
                        new_status = str(latest.get("status") or "")
                        new_channel = str(latest.get("channel") or "")
                        if new_gid and new_gid != cur_gate_id and new_status == "pending":
                            # Seamless handoff after `update-scope` replaced Gate ①
                            self.store.update_gate_watch_status(cur_gate_id, "superseded")
                            cur_gate_id = new_gid
                            self.store.upsert_gate_watch(
                                gate_id=cur_gate_id,
                                track_id=track_id,
                                story_key=story_key,
                                gate_type=str(latest.get("gate_type") or gate_type),
                                engine=engine,
                                session_id=session_id,
                                session_title=session_title,
                                opencode_url=opencode_url,
                            )
                            with self._lock:
                                self._stops[cur_gate_id] = stop_ev
                            continue
                        if (
                            new_gid
                            and new_gid != cur_gate_id
                            and new_status in ("approved", "rejected", "tweak")
                            and new_channel == "web"
                        ):
                            self._deliver_wake(
                                watch_gate_id=cur_gate_id,
                                track_id=track_id,
                                story_key=story_key,
                                session_id=session_id,
                                opencode_url=opencode_url,
                                gate_data=latest,
                                stop_ev=stop_ev,
                            )
                            return
                    self.store.update_gate_watch_status(cur_gate_id, "expired")
                    return

                self.store.update_gate_watch_status(cur_gate_id, "done")
                return
        finally:
            with self._lock:
                if self._stops.get(initial_gate_id) is stop_ev:
                    self._stops.pop(initial_gate_id, None)
                if self._stops.get(cur_gate_id) is stop_ev:
                    self._stops.pop(cur_gate_id, None)
