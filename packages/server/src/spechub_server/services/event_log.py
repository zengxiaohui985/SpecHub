"""Transactional append-only event stream helper."""

from __future__ import annotations

import uuid
from typing import Any
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from spechub_server.models import Event, Story


async def append_event(
    db: AsyncSession,
    *,
    story_id: uuid.UUID,
    track_id: uuid.UUID | None,
    event_type: str,
    actor: str,
    payload: dict[str, Any] | None = None,
) -> Event:
    # Serialize per-Story event sequence allocation to prevent concurrent max(seq)+1 races
    await db.execute(select(Story.id).where(Story.id == story_id).with_for_update())
    max_seq = (
        await db.execute(select(func.coalesce(func.max(Event.seq), 0)).where(Event.story_id == story_id))
    ).scalar_one()
    ev = Event(
        story_id=story_id,
        track_id=track_id,
        seq=int(max_seq) + 1,
        event_type=event_type,
        actor=actor,
        payload=payload or {},
    )
    db.add(ev)
    return ev
