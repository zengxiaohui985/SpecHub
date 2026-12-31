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
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_bridge.remote_client import ServerApiClient
from spechub_content.receipts import ReceiptError, parse_receipt

logger = logging.getLogger(__name__)

BRIDGE_CODE_VERSION = "2026-12-31.1"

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
    "defer": "暂缓提交",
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


def _norm_dir(raw: str | Path | None) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    try:
        return str(Path(s).expanduser().resolve())
    except OSError:
        return s.rstrip("/")


def get_opencode_session_info(opencode_url: str, session_id: str) -> dict[str, Any] | None:
    """Read metadata for a single OpenCode session (used for O1 agent guard and O3 idle detection)."""
    sid = (session_id or "").strip()
    if not sid or not opencode_url:
        return None
    body = _opencode_get_json(opencode_url, f"/api/session/{sid}", timeout=3.0)
    data = (body or {}).get("data")
    return data if isinstance(data, dict) else None


def _dir_matches(s: dict[str, Any], norm_expected: set[str]) -> bool:
    if not norm_expected:
        return True
    sdir = _norm_dir(s.get("directory") or (s.get("location") or {}).get("directory"))
    if not sdir:
        return False  # Fail-closed when expected_dirs is specified so unrelated sessions are never cross-bound
    return sdir in norm_expected


def _is_opencode_session_busy(info: dict[str, Any] | None, *, grace_s: float) -> bool:
    """Return True if OpenCode session metadata indicates the orchestrator is still active/running."""
    if not isinstance(info, dict):
        return False
    status = str(info.get("status") or info.get("state") or "").strip().lower()
    if status in ("running", "busy", "in_progress", "streaming", "pending"):
        return True
    t = info.get("time")
    if isinstance(t, dict):
        raw_upd = t.get("updated")
        try:
            upd_val = float(raw_upd) if raw_upd is not None else 0.0
        except (TypeError, ValueError):
            upd_val = 0.0
        if upd_val > 0:
            upd_s = upd_val / 1000.0 if upd_val > 1e12 else upd_val
            age = time.time() - upd_s
            if 0.0 <= age < grace_s:
                return True
    return False


def resolve_opencode_session_detailed(
    opencode_url: str,
    *,
    story_key: str,
    preferred_session_id: str | None = None,
    exclude_session_ids: set[str] | None = None,
    expected_dirs: list[str] | set[str] | None = None,
) -> tuple[str, str, bool] | None:
    """Resolve `(session_id, title, verified_for_billing)` without ever guessing unrelated sessions (N3)."""
    pref = (preferred_session_id or os.environ.get("OPENCODE_SESSION_ID") or "").strip()
    if pref:
        body = _opencode_get_json(opencode_url, f"/api/session/{pref}")
        if body:
            data = body.get("data") or {}
            sid = str(data.get("id") or pref)
            return sid, str(data.get("title") or sid), True

    body = _opencode_get_json(opencode_url, "/api/session")
    items = (body or {}).get("data") or []
    if not isinstance(items, list):
        return None

    norm_expected = {_norm_dir(d) for d in (expected_dirs or []) if _norm_dir(d)}
    excluded = {s for s in (exclude_session_ids or set()) if s}
    top_level = [
        s
        for s in items
        if isinstance(s, dict) and s.get("id") and not s.get("parentID") and str(s["id"]) not in excluded
    ]

    def _updated_ts(s: dict[str, Any]) -> int:
        t = s.get("time") or {}
        try:
            return int(t.get("updated") or t.get("created") or 0)
        except (TypeError, ValueError):
            return 0

    def _dir_ok(s: dict[str, Any]) -> bool:
        return _dir_matches(s, norm_expected)

    top_level.sort(key=_updated_ts, reverse=True)
    key_lc = (story_key or "").strip().lower()
    if not key_lc:
        return None

    # Pass 1 (verified): title explicitly mentions story_key AND agent == spechub AND directory matches
    for s in top_level:
        if _dir_ok(s) and key_lc in str(s.get("title") or "").lower() and str(s.get("agent") or "") == "spechub":
            return str(s["id"]), str(s.get("title") or s["id"]), True

    # Pass 2 (wake-only, NOT trusted for billing): title explicitly mentions story_key AND directory matches
    for s in top_level:
        if _dir_ok(s) and key_lc in str(s.get("title") or "").lower():
            return str(s["id"]), str(s.get("title") or s["id"]), False

    # Pass 3 intentionally removed (N3): never guess newest unrelated `spechub` session.
    return None


def resolve_opencode_session(
    opencode_url: str,
    *,
    story_key: str,
    preferred_session_id: str | None = None,
    exclude_session_ids: set[str] | None = None,
    expected_dirs: list[str] | set[str] | None = None,
) -> tuple[str, str] | None:
    """Backward-compatible wrapper returning `(session_id, title)` or `None`."""
    res = resolve_opencode_session_detailed(
        opencode_url,
        story_key=story_key,
        preferred_session_id=preferred_session_id,
        exclude_session_ids=exclude_session_ids,
        expected_dirs=expected_dirs,
    )
    return (res[0], res[1]) if res else None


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
        if confirmed_opts.get("choice_index") and confirmed_opts.get("choice_label"):
            lines.append(f"- 选项 {confirmed_opts['choice_index']} · {confirmed_opts['choice_label']}")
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

    def __init__(self, store: LocalBridgeStore, api: ServerApiClient, *, instance_id: str | None = None) -> None:
        self.store = store
        self.api = api
        self.instance_id = instance_id or uuid.uuid4().hex[:16]
        self._lock = threading.Lock()
        self._stops: dict[str, threading.Event] = {}
        self._receipt_stops: dict[str, threading.Event] = {}

    def stop_receipt_watch(self, execution_id: str) -> None:
        with self._lock:
            ev = self._receipt_stops.pop(execution_id, None)
        if ev is not None:
            ev.set()
        try:
            self.store.update_receipt_watch_status(execution_id, "done")
        except Exception:  # noqa: BLE001
            pass

    def resume_persisted_receipt_watches(self, record_callback: Any, *, grace_s: float = 45.0) -> int:
        rows = self.store.list_active_receipt_watches(max_age_hours=24)
        count = 0
        for row in rows:
            self.start_receipt_backfill(
                track_id=str(row["track_id"]),
                run_id=str(row["run_id"]),
                execution_id=str(row["execution_id"]),
                story_key=str(row["story_key"]),
                role=str(row["role"]),
                receipt_path=Path(str(row["receipt_path"])),
                session_id=str(row.get("session_id") or ""),
                opencode_url=str(row.get("opencode_url") or ""),
                record_callback=record_callback,
                grace_s=grace_s,
                persist=False,
            )
            count += 1
        return count

    def start_receipt_backfill(
        self,
        *,
        track_id: str,
        run_id: str,
        execution_id: str,
        story_key: str,
        role: str,
        receipt_path: Path,
        session_id: str,
        opencode_url: str,
        record_callback: Any,
        receipt_rel_path: str | None = None,
        grace_s: float = 45.0,
        poll_interval_s: float = 10.0,
        max_wait_s: float = 4 * 3600,
        persist: bool = True,
    ) -> None:
        """Watch `.receipts/<execution_id>.json`; if orchestrator crashed after subagent finished, backfill `task_record` and wake."""
        if not execution_id or not receipt_path:
            return
        # Derive stable relative path (e.g. `tracks/<k>/.receipts/<exec>.json`) so `.pending-*` renames never break watch!
        rel_str = (receipt_rel_path or "").strip().lstrip("/")
        if not rel_str:
            norm_p = str(receipt_path).replace("\\", "/")
            idx_tr = norm_p.find("/tracks/")
            if idx_tr >= 0:
                rel_str = norm_p[idx_tr + 1 :]

        def _resolve_receipt_path() -> Path:
            if rel_str and story_key:
                try:
                    ws = self.store.find_workspace_dir(story_key)
                    if ws is not None:
                        cand = ws / rel_str
                        if cand.is_file():
                            return cand
                except Exception:  # noqa: BLE001
                    pass
            return receipt_path

        if persist:
            try:
                self.store.upsert_receipt_watch(
                    execution_id=execution_id,
                    track_id=track_id,
                    run_id=run_id,
                    story_key=story_key,
                    role=role,
                    receipt_path=str(receipt_path),
                    session_id=session_id or "",
                    opencode_url=opencode_url or "",
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to persist receipt watch %s: %s", execution_id, exc)
        with self._lock:
            if execution_id in self._receipt_stops and not self._receipt_stops[execution_id].is_set():
                return
            stop_ev = threading.Event()
            self._receipt_stops[execution_id] = stop_ev

        def alert(code: str) -> None:
            # Report only identifiers and a bounded error code. Never log a receipt.
            logger.warning("Receipt watch %s: %s", execution_id, code)
            self.api.record_audit_best_effort(
                track_id=track_id, run_id=run_id, role=role, tool_name="receipt_watch",
                status="error", error_code=code, duration_ms=0,
            )

        def _loop() -> None:
            deadline = time.monotonic() + max_wait_s
            consecutive_failures = 0
            last_stamp = None
            rejected_stamp = None
            try:
                while not stop_ev.is_set() and time.monotonic() < deadline:
                    if stop_ev.wait(poll_interval_s):
                        return
                    cur_path = _resolve_receipt_path()
                    try:
                        stat = cur_path.stat()
                    except OSError:
                        continue
                    stamp = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
                    if time.time() - stat.st_mtime < grace_s or stamp == rejected_stamp:
                        continue
                    if stamp != last_stamp:
                        last_stamp = stamp
                        consecutive_failures = 0

                    try:
                        tr_info = self.api.request("GET", f"/api/v1/tracks/{track_id}", timeout=5.0)
                    except Exception:  # noqa: BLE001
                        continue
                    active = tr_info.get("active_run")
                    if (not active or active.get("execution_id") != execution_id
                            or active.get("run_id") != run_id or active.get("role") != role):
                        self.stop_receipt_watch(execution_id)
                        return
                    try:
                        parsed = parse_receipt(cur_path.read_text(encoding="utf-8"), execution_id=execution_id,
                                               run_id=run_id, role=role, track_id=track_id)
                    except (ReceiptError, UnicodeError) as exc:
                        alert(exc.code if isinstance(exc, ReceiptError) else "RECEIPT_INVALID")
                        rejected_stamp = stamp
                        continue
                    except OSError:
                        continue
                    # Let the orchestrator finish first, even if a worker already wrote its file.
                    if session_id and opencode_url:
                        sess_info = get_opencode_session_info(opencode_url, session_id)
                        if _is_opencode_session_busy(sess_info, grace_s=grace_s):
                            continue
                    if stop_ev.is_set():
                        return
                    outcome = parsed["outcome"]
                    expected_ver = int((tr_info.get("track") or {}).get("version") or 0)
                    try:
                        res = record_callback(
                            track_id=track_id,
                            run_id=run_id,
                            execution_id=execution_id,
                            expected_version=expected_ver,
                            outcome=outcome,
                            result_json=parsed,
                        )
                    except Exception:  # noqa: BLE001
                        res = None
                    if not (isinstance(res, dict) and res.get("ok")):
                        err_code = str(res.get("code") or "") if isinstance(res, dict) else ""
                        if err_code == "EXECUTION_CONSUMED":
                            self.stop_receipt_watch(execution_id)
                            return
                        # Generated test artifacts can arrive just after the receipt.
                        max_fails = 12 if err_code == "TEST_ARTIFACTS_MISSING" else 3
                        consecutive_failures += 1
                        if consecutive_failures >= max_fails:
                            alert("RECEIPT_RECORD_FAILED")
                            self.store.update_receipt_watch_status(execution_id, "failed")
                            return
                        continue
                    if (res.get("data") or {}).get("idempotent_replay"):
                        self.stop_receipt_watch(execution_id)
                        return
                    try:
                        self.store.update_receipt_watch_status(execution_id, "backfilled")
                    except Exception:  # noqa: BLE001
                        pass

                    if session_id and opencode_url:
                        msg_text = (
                            f"[SpecHub 自动补记回执] 子角色 `{role}` 已完成并落盘回执 `{execution_id}`，"
                            f"检测到主控未及时记账，Bridge 已自动补调 `task_record(outcome={outcome})`。"
                            f"请立即调用 `task_inspect(track_id=\"{track_id}\")` 查看最新阶段并继续推进 {story_key}。"
                        )
                        last_detail = ""
                        for attempt, backoff in enumerate((0.0, 2.0, 5.0)):
                            if backoff > 0 and stop_ev.wait(backoff):
                                return
                            ok, detail = wake_opencode_session(opencode_url, session_id, f"rcpt_{execution_id}", msg_text)
                            if ok:
                                last_detail = ""
                                break
                            last_detail = detail
                            logger.warning(
                                "Receipt backfill wake attempt %d failed for %s: %s",
                                attempt + 1,
                                execution_id,
                                detail,
                            )
                        if last_detail:
                            logger.warning(
                                "Receipt backfill wake exhausted retries for %s: %s",
                                execution_id,
                                last_detail,
                            )
                    return
            finally:
                with self._lock:
                    if self._receipt_stops.get(execution_id) is stop_ev:
                        self._receipt_stops.pop(execution_id, None)

        threading.Thread(
            target=_loop,
            name=f"spechub-rcpt-backfill-{execution_id[:12]}",
            daemon=True,
        ).start()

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
                owner_instance_id=self.instance_id,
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

    def resume_persisted_watches(self, *, stale_after_s: int = 120) -> int:
        rows = self.store.list_active_gate_watches(max_age_hours=24, stale_after_s=stale_after_s)
        count = 0
        for row in rows:
            if not self.store.claim_gate_watch(row["gate_id"], self.instance_id, stale_after_s=stale_after_s):
                continue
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

    def _report_wake_receipt(self, gate_id: str, *, delivered: bool, error: str = "", session_title: str = "") -> None:
        try:
            self.api.request(
                "POST",
                f"/api/v1/gates/{gate_id}/wake-receipt",
                json_body={"delivered": delivered, "error": error or None, "session_title": session_title or None},
                timeout=5.0,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Wake receipt report skipped for %s: %s", gate_id, exc)

    def _deliver_wake(
        self,
        *,
        watch_gate_id: str,
        track_id: str,
        story_key: str,
        session_id: str,
        session_title: str = "",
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
                self._report_wake_receipt(decided_gate_id, delivered=True, session_title=session_title)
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
        self._report_wake_receipt(decided_gate_id, delivered=False, error=last_err, session_title=session_title)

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
                # Cross-process guard + heartbeat (N6): exit cleanly if superseded or claimed elsewhere.
                if not self.store.touch_gate_watch(cur_gate_id, self.instance_id):
                    return
                try:
                    data = self.api.request(
                        "GET",
                        f"/api/v1/gates/{cur_gate_id}",
                        params={
                            "wait": 55,
                            "watcher_session": session_id,
                            "watcher_title": session_title[:120],
                            "watcher_ver": BRIDGE_CODE_VERSION,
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

                if status == "deferred":
                    self.store.update_gate_watch_status(cur_gate_id, "done")
                    return

                if status in ("approved", "rejected", "tweak"):
                    if channel == "web":
                        self._deliver_wake(
                            watch_gate_id=cur_gate_id,
                            track_id=track_id,
                            story_key=story_key,
                            session_id=session_id,
                            session_title=session_title,
                            opencode_url=opencode_url,
                            gate_data=data,
                            stop_ev=stop_ev,
                        )
                    else:
                        self.store.update_gate_watch_status(cur_gate_id, "done")
                    return

                if status == "expired":
                    if data.get("expired_reason") == "manual_rerun" and data.get("next_stage") == "TEST_ANALYSIS_RUNNING":
                        if not self.store.touch_gate_watch(cur_gate_id, self.instance_id):
                            return
                        rerun_dec = data.get("rerun_decision") or {}
                        depth = str(rerun_dec.get("depth") or "full")
                        reason = str(rerun_dec.get("reason") or "看板发起重跑测试分析")
                        wake_text = (
                            f"[SpecHub 看板已发起重跑测试分析] 需求={story_key} track_id={track_id}\n"
                            f"原因：{reason}（深度：{depth}）。\n"
                            "请立即：① 调用 `task_inspect(track_id=...)` 对齐最新 version；"
                            "② 在 `TEST_ANALYSIS_RUNNING` 阶段调用 `task_dispatch(role=\"test-analysis\")` 派发全新独立上下文的 `spechub-test-analysis`；"
                            "③ 完成后记账并重新发起确认点③（`confirm_code`）。"
                        )
                        last_err = ""
                        for attempt in range(5):
                            if stop_ev.is_set():
                                return
                            ok, detail = wake_opencode_session(opencode_url, session_id, f"rerun-{cur_gate_id}", wake_text)
                            if ok:
                                self.store.update_gate_watch_status(cur_gate_id, "woken")
                                self._report_wake_receipt(cur_gate_id, delivered=True, session_title=session_title)
                                logger.info("Auto-woke OpenCode session %s for test-analysis rerun on %s (%s)", session_id, track_id, detail)
                                return
                            last_err = detail
                            refreshed = discover_opencode_url("", cache_ttl_s=0.0)
                            if refreshed:
                                opencode_url = refreshed
                            if stop_ev.wait(min(2.0 * (attempt + 1), 10.0)):
                                return
                        self.store.update_gate_watch_status(cur_gate_id, "failed", last_error=last_err)
                        self._report_wake_receipt(cur_gate_id, delivered=False, error=last_err, session_title=session_title)
                        return
                    latest = data.get("latest_gate")
                    if isinstance(latest, dict):
                        new_gid = str(latest.get("gate_id") or "")
                        new_status = str(latest.get("status") or "")
                        new_channel = str(latest.get("channel") or "")
                        if new_gid and new_gid != cur_gate_id and new_status == "pending":
                            # Only hand off if this instance still owns `cur_gate_id` (N6).
                            if not self.store.touch_gate_watch(cur_gate_id, self.instance_id):
                                return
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
                                owner_instance_id=self.instance_id,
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
                            if not self.store.touch_gate_watch(cur_gate_id, self.instance_id):
                                return
                            self._deliver_wake(
                                watch_gate_id=cur_gate_id,
                                track_id=track_id,
                                story_key=story_key,
                                session_id=session_id,
                                session_title=session_title,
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
