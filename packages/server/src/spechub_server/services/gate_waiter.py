"""In-memory long-polling notification registry for `gate_wait`.

Guarantee: callers ONLY invoke `notify(gate_id)` AFTER the database transaction commits.
"""

from __future__ import annotations

import asyncio


class GateWaiterRegistry:
    def __init__(self) -> None:
        self._events: dict[str, asyncio.Event] = {}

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


gate_waiter = GateWaiterRegistry()
