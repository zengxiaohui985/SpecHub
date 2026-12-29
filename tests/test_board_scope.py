"""Visibility, history and live alerts must be independent of unrelated recent traffic."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pg_isolation import _create_ephemeral_db, _drop_ephemeral_db
from spechub_server.api.routes import board_stories, metrics_overview, track_trace
from spechub_server.services.state_machine import DomainError
from spechub_server.models import Run, Story, ToolCall, Track, User


def test_board_scope_pg():
    asyncio.run(check_scope())


async def check_scope():
    name, url = await _create_ephemeral_db("board_scope")
    engine = create_async_engine(url)
    try:
        async with AsyncSession(engine) as db:
            old = datetime.now(timezone.utc) - timedelta(days=10)
            owner = User(id=uuid4(), username="owner", display_name="owner", key_hash="a"*64, key_prefix="aaa")
            db.add(owner)
            await db.flush()
            stories = [Story(id=uuid4(), story_key=f"S-{i}", title="sample") for i in range(304)]
            for s in stories[:3]:
                s.created_at = s.updated_at = old
            db.add_all(stories)
            await db.flush()
            tracks = [
                Track(id=uuid4(), story_id=s.id, track_key="backend", track_type="backend",
                      owner_id=owner.id if i<3 else None, current_stage="TEST_ANALYSIS_RUNNING" if i<2 else "COMPLETED",
                      status="active" if i==0 else "blocked" if i==1 else "completed",
                      created_at=s.created_at, updated_at=s.updated_at)
                for i, s in enumerate(stories)
            ]
            db.add_all(tracks)
            await db.flush()
            db.add(Run(story_id=stories[0].id, track_id=tracks[0].id, engine="opencode",
                       role="test-analysis", execution_id="old", run_token_hash="b"*64, started_at=old))
            for i, model in enumerate(("z-older", "a-newer", "  ", None)):
                db.add(Run(story_id=stories[2].id, track_id=tracks[2].id, engine="opencode",
                           role="development" if i < 3 else "orchestrator", execution_id=f"model-{i}",
                           run_token_hash=str(i)*64, started_at=old + timedelta(hours=i),
                           status="succeeded", output_json={"summary": "开发记录"}, model_name=model, total_tokens=i+1, duration_ms=10))
            await db.flush()
            trace = await track_trace(str(tracks[2].id), owner, db)
            assert trace["data"]["runs"][0]["result"]["summary"] == "开发记录"
            with pytest.raises(DomainError) as error:
                await track_trace(str(tracks[-1].id), owner, db)
            assert error.value.code == "NOT_FOUND"
            scoped = await board_stories(None, owner, db)
            assert not scoped["history_limited"]
            assert {s["story_key"] for s in scoped["data"]} == {"S-0","S-1","S-2"}
            item = next(s for s in scoped["data"] if s["story_key"] == "S-2")["tracks"][0]
            assert item["last_model"] == "a-newer"
            assert item["total_tokens"] == 10 and item["ai_duration_ms"] == 30
            admin = SimpleNamespace(id=uuid4(), role_code="admin", data_scope="all")
            full = await board_stories(None, admin, db)
            assert full["history_limited"] and len(full["data"]) == 302
            assert {"S-0","S-1"} <= {s["story_key"] for s in full["data"]}
            call = dict(tool_name="read", role="test-analysis", status="ok", duration_ms=1)
            await db.execute(insert(ToolCall), [
                dict(call, track_id=tracks[0].id, created_at=old),
                *[dict(call, track_id=tracks[-1].id, created_at=datetime.now(timezone.utc)) for _ in range(5001)],
            ])
            sample = (await metrics_overview(None, False, None, owner, db))["data"]
            assert sample["total_tokens"] == 10
            assert sample["total_tool_calls"] == 1 and not sample["tool_calls_limited"]
            metrics = (await metrics_overview(1, False, None, owner, db))["data"]
            assert metrics["total_tokens"] == 0
            assert metrics["total_tracks"] == metrics["total_tool_calls"] == 0
            assert 1 <= len(metrics["daily_trend"]) <= 2
            assert [r["execution_id"] for r in metrics["stuck_runs"]] == ["old"]
            assert [b["track_id"] for b in metrics["blocked_items"]] == [str(tracks[1].id)]
            other = (await metrics_overview(1, False, str(uuid4()), owner, db))["data"]
            assert not other["stuck_runs"] and not other["blocked_items"]
    finally:
        await engine.dispose()
        await _drop_ephemeral_db(name)
