"""In-memory long-polling notification & auto-wake heartbeat registry for `gate_wait`.

Guarantee: callers ONLY invoke `notify(gate_id)` AFTER the database transaction commits.
Subscribe BEFORE releasing the DB transaction so notifications are never lost (N5).
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any

_WATCHER_TTL_S = 95.0
_WAKE_DELIVERING_TIMEOUT_S = 15.0
_WAKE_BANNER_TTL_S = 45.0
_WAKE_FAILED_TTL_S = 300.0
_PRUNE_AFTER_S = 7200.0


class GateWaiterRegistry:
    def __init__(self) -> None:
        self._events: dict[str, tuple[asyncio.Event, int]] = {}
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
        entry = self._events.get(gate_id)
        if entry is not None:
            entry[0].set()

    def subscribe(self, gate_id: str) -> asyncio.Event:
        """Synchronously register a waiter BEFORE awaiting `db.rollback()`."""
        entry = self._events.get(gate_id)
        if entry is None:
            ev = asyncio.Event()
            self._events[gate_id] = (ev, 1)
            return ev
        ev, cnt = entry
        self._events[gate_id] = (ev, cnt + 1)
        return ev

    def unsubscribe(self, gate_id: str, ev: asyncio.Event) -> None:
        entry = self._events.get(gate_id)
        if entry is None or entry[0] is not ev:
            return
        _, cnt = entry
        if cnt <= 1:
            self._events.pop(gate_id, None)
        else:
            self._events[gate_id] = (ev, cnt - 1)

    async def wait_event(self, ev: asyncio.Event, timeout_s: float) -> bool:
        if ev.is_set():
            return True
        try:
            await asyncio.wait_for(ev.wait(), timeout=min(max(timeout_s, 0.0), 120.0))
            return True
        except TimeoutError:
            return False

    async def wait_for_decision(self, gate_id: str, timeout_s: float) -> bool:
        ev = self.subscribe(gate_id)
        try:
            return await self.wait_event(ev, timeout_s)
        finally:
            self.unsubscribe(gate_id, ev)

    def record_watcher(
        self,
        gate_id: str,
        track_id: str,
        session_id: str,
        session_title: str = "",
        bridge_version: str = "",
    ) -> None:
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
            "bridge_version": (bridge_version or "").strip()[:40],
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
        """Initial state is `delivering` (NOT `delivered`) until Bridge reports delivery receipt (N4)."""
        now = time.monotonic()
        self._track_wakes[track_id] = {
            "ts": now,
            "state": "delivering",
            "error": "",
            "session_title": (session_title or "").strip()[:120],
            "gate_id": gate_id,
            "triggered_at": datetime.now(timezone.utc).isoformat(),
        }

    def report_wake_result(
        self,
        track_id: str,
        gate_id: str,
        *,
        delivered: bool,
        error: str = "",
        session_title: str = "",
    ) -> None:
        now = time.monotonic()
        prev = self._track_wakes.get(track_id) or {}
        if prev.get("gate_id") and prev["gate_id"] != gate_id and prev.get("state") == "delivering":
            # Stale receipt from an older gate — ignore so it cannot clobber a newer wake state.
            return
        self._track_wakes[track_id] = {
            "ts": now,
            "state": "delivered" if delivered else "failed",
            "error": ("" if delivered else str(error or "投递失败")[:300]),
            "session_title": (session_title or prev.get("session_title") or "").strip()[:120],
            "gate_id": gate_id,
            "triggered_at": prev.get("triggered_at") or datetime.now(timezone.utc).isoformat(),
        }

    def get_wake_state(self, track_id: str, pending_gate_id: str | None) -> dict[str, Any]:
        watcher = self.get_watcher_for_gate(pending_gate_id)
        wake = self._track_wakes.get(track_id)
        wake_status = "idle"
        wake_error = ""
        just_triggered = False
        wake_title = ""
        triggered_at = None

        if wake:
            elapsed = time.monotonic() - float(wake.get("ts") or 0)
            st = str(wake.get("state") or "delivering")
            if st == "delivering":
                if elapsed <= _WAKE_DELIVERING_TIMEOUT_S:
                    wake_status = "delivering"
                    just_triggered = True
                else:
                    wake_status = "failed"
                    wake_error = "15 秒内未收到终端唤醒回执，请检查 OpenCode 是否在线或手动复制指令续跑。"
            elif st == "delivered":
                if elapsed <= _WAKE_BANNER_TTL_S:
                    wake_status = "delivered"
                    just_triggered = True
            elif st == "failed":
                if elapsed <= _WAKE_FAILED_TTL_S:
                    wake_status = "failed"
                    wake_error = str(wake.get("error") or "唤醒指令投递失败")
            if wake_status != "idle":
                wake_title = str(wake.get("session_title") or "")
                triggered_at = wake.get("triggered_at")

        return {
            "active": watcher is not None,
            "session_title": str(watcher.get("session_title") or "") if watcher else wake_title,
            "bridge_version": str(watcher.get("bridge_version") or "") if watcher else "",
            "just_triggered": just_triggered,
            "wake_status": wake_status,
            "wake_error": wake_error,
            "triggered_at": triggered_at,
        }


gate_waiter = GateWaiterRegistry()
