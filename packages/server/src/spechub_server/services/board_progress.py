"""Small per-track facts for the board. No report bodies or full Run scopes."""
from sqlalchemy import func, select

from spechub_server.models import Event, Run, Story
from spechub_server.services.test_round import round_status


async def board_progress(db, story_ids):
    if not story_ids:
        return {}
    events = await db.execute(
        select(Event.track_id, Event.event_type, Event.created_at,
               Event.payload["initial_stage"].as_string(), Event.payload["trigger_source"].as_string(),
               Event.payload["depth"].as_string(), Event.payload["reason"].as_string(),
               Event.payload["skip_code"].as_string(), Event.payload["run_id"].as_string())
        .where(Event.story_id.in_(story_ids), Event.event_type.in_((
            "track_initialized", "test_analysis_decided", "run_paused_need_human"
        )))
        .order_by(Event.id)
    )
    facts, decisions, paused = {}, {}, set()
    for tid, kind, at, initial, source, depth, reason, code, run_id in events:
        row = facts.setdefault(tid, {})
        if kind == "track_initialized":
            row["shared_requirement"] = initial == "SCOPE_CONFIRMING"
        elif kind == "run_paused_need_human":
            paused.add(run_id)
        elif source != "manual_override":
            decisions[tid] = (at, depth)
            if source in ("review_completed", "tweak_completed"):
                row["review_reused"] = source == "tweak_completed"
            row["test"] = round_status(at, depth, None, None, False)
            if depth == "skip" and (code == "no_mismatch" or (
                source != "manual_skip" and reason == "本轮无待复测项，历史未决项交人工测试"
            )):
                row["test"] = "no_retest"

    ordering = (Run.started_at.desc(), Run.id.desc())
    latest = select(
        Run.track_id, Run.id, Run.started_at, Run.status, Run.input_scope["mode"].as_string().label("mode"),
        Run.output_json["test_conclusion"].as_string().label("conclusion"),
        Run.output_json["outcome"].as_string().label("outcome"),
        func.row_number().over(partition_by=Run.track_id, order_by=ordering).label("position"),
    ).where(Run.story_id.in_(story_ids), Run.role == "test-analysis").subquery()
    for tid, rid, at, status, mode, conclusion, outcome, _ in await db.execute(select(latest).where(latest.c.position == 1)):
        scheduled, depth = decisions.get(tid, (None, None))
        state = round_status(scheduled, depth, at, status, outcome == "need_human" or str(rid) in paused)
        if state in ("pending", "skipped", "not_run"):
            continue
        row = facts.setdefault(tid, {})
        row["test_mode"] = mode
        row["test"] = "in_flight" if state == "running" else state
        if state == "completed":
            row["test_conclusion"] = conclusion

    # A skip, pause or new dispatch does not erase the previous verified ledger.
    # Only project its totals, never the case list or another requirement's suite.
    progress = Run.input_scope["_suite"]["progress"]
    ledger = select(
        Run.track_id, Run.execution_id, progress.label("progress"),
        func.row_number().over(partition_by=Run.track_id, order_by=ordering).label("position"),
    ).join(Story, Story.id == Run.story_id).where(
        Run.story_id.in_(story_ids), Run.role == "test-analysis", Run.status == "succeeded",
        progress["total"].as_integer().is_not(None),
        Run.input_scope["_test"]["req_snapshot_sha"].as_string().is_not_distinct_from(Story.req_snapshot_sha),
    ).subquery()
    for tid, eid, summary, _ in await db.execute(select(ledger).where(ledger.c.position == 1)):
        facts.setdefault(tid, {}).update(test_progress=summary, progress_execution_id=eid)
    return facts
