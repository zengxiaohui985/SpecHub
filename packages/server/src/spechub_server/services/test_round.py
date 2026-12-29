"""Separate the scheduled round from future policy changes and past results."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from spechub_server.models import Event


async def latest_schedule(db: AsyncSession, track_id: UUID) -> Event | None:
    source = Event.payload["trigger_source"].as_string()
    return await db.scalar(
        select(Event).where(
            Event.track_id == track_id,
            Event.event_type == "test_analysis_decided",
            func.coalesce(source, "") != "manual_override",
        ).order_by(Event.seq.desc()).limit(1)
    )


def round_status(scheduled: datetime | None, depth: str | None, started: datetime | None,
                 status: str | None, needs_human: bool) -> str:
    if scheduled and (not started or started < scheduled):
        return "skipped" if depth == "skip" else "pending"
    if needs_human:
        return "need_human"
    return {"in_flight": "running", "succeeded": "completed", "failed": "failed"}.get(status, "not_run")
