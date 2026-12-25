"""In-memory long-polling notification & auto-wake heartbeat registry for `gate_wait`.

Guarantee: callers ONLY invoke `notify(gate_id)` AFTER the database transaction commits.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any

_WATCHER_TTL_S = 95.0
_WAKE_BANNER_TTL_S = 45.0
_PRUNE_AFTER_S = 7200.0


class GateWaiterRegistry:
    def __init__(self) -> None:
        self._events: dict[str, asyncio.Event] = {}
        self._watchers: dict[str, dict[str, Any]] = {}
        self._track_wakes: dict[str, dict[str, Any]] = {}

    def _prune(self, now: float) -> None:
        stale_g = [gid for gid, info in self._watchers.items() if now - float(info.get("ts") or 0) > _PRUNE_AFTER_S]
        for gid in stale_g:
            self._watchers.pop(gid, None)
        stale_t = [tid for tid, info in self._track_wakes.items() if now - float(info.get("ts") or 0) > _PRUNE_AFTER_S]
        for tid in stale_t:
            self._track_wakes.pop(tid, None)

    def notify(self, gate_id: str) -> None:
        ev = self._events.get(gate_id)
        if ev is not None:
            ev.set()

    async def wait_for_decision(self, gate_id: str, timeout_s: float) -> bool:
        ev = self._events.setdefault(gate_id, asyncio.Event())
        if ev.is_set():
            return True
        try:
            await asyncio.wait_for(ev.wait(), timeout=min(max(timeout_s, 0.0), 120.0))
            return True
        except TimeoutError:
            return False
        finally:
            if ev.is_set():
                self._events.pop(gate_id, None)

    def record_watcher(self, gate_id: str, track_id: str, session_id: str, session_title: str = "") -> None:
        sid = (session_id or "").strip()
        if not sid or not gate_id:
            return
        now = time.monotonic()
        if len(self._watchers) > 200:
            self._prune(now)
        self._watchers[gate_id] = {
            "track_id": track_id,
            "session_id": sid,
            "session_title": (session_title or sid).strip()[:120],
            "ts": now,
        }

    def transfer_watcher(self, old_gate_id: str, new_gate_id: str) -> None:
        info = self._watchers.get(old_gate_id)
        if info is not None:
            self._watchers[new_gate_id] = {**info, "ts": time.monotonic()}

    def get_watcher_for_gate(self, gate_id: str | None) -> dict[str, Any] | None:
        if not gate_id:
            return None
        info = self._watchers.get(gate_id)
        if not info:
            return None
        if time.monotonic() - float(info.get("ts") or 0) > _WATCHER_TTL_S:
            return None
        return info

    def mark_wake_triggered(self, track_id: str, session_title: str, gate_id: str) -> None:
        now = time.monotonic()
        self._track_wakes[track_id] = {
            "ts": now,
            "session_title": (session_title or "").strip()[:120],
            "gate_id": gate_id,
            "triggered_at": datetime.now(timezone.utc).isoformat(),
        }

    def get_wake_state(self, track_id: str, pending_gate_id: str | None) -> dict[str, Any]:
        watcher = self.get_watcher_for_gate(pending_gate_id)
        wake = self._track_wakes.get(track_id)
        just_triggered = False
        wake_title = ""
        triggered_at = None
        if wake and (time.monotonic() - float(wake.get("ts") or 0)) <= _WAKE_BANNER_TTL_S:
            just_triggered = True
            wake_title = str(wake.get("session_title") or "")
            triggered_at = wake.get("triggered_at")
        return {
            "active": watcher is not None,
            "session_title": str(watcher.get("session_title") or "") if watcher else wake_title,
            "just_triggered": just_triggered,
            "triggered_at": triggered_at,
        }


gate_waiter = GateWaiterRegistry()
