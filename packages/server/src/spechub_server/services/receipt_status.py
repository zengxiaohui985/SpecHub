"""Status for active executions only. No worker payloads leave this service."""
from sqlalchemy import func, select

from spechub_content.receipts import ReceiptError, parse_receipt
from spechub_server.models import Artifact, Run, ToolCall, Track


async def receipt_states(db, track_ids):
    if not track_ids:
        return {}
    # Only the current execution's newest replica counts, including legacy receipts.
    path = "tracks/" + Track.track_key + "/.receipts/" + Run.execution_id + ".json"
    latest = select(Artifact.id).where(
        Artifact.track_id == Run.track_id, Artifact.rel_path == path,
    ).order_by(Artifact.version.desc(), Artifact.created_at.desc(), Artifact.id.desc()).limit(1).correlate(Run, Track)
    rows = (await db.execute(
        select(Run.id, Run.track_id, Run.execution_id, Run.role, Artifact.content_text, Artifact.created_at)
        .join(Track, Track.id == Run.track_id)
        .outerjoin(Artifact, Artifact.id == latest.scalar_subquery())
        .where(Run.track_id.in_(track_ids), Run.status == "in_flight")
    )).all()
    if not rows:
        return {}
    # Rejected submissions have no replica. Show the audit error until a newer
    # valid receipt is submitted, without allowing an earlier Run to affect this one.
    errors = select(
        ToolCall.run_id, ToolCall.track_id, ToolCall.error_code, ToolCall.created_at,
        func.row_number().over(partition_by=ToolCall.run_id, order_by=ToolCall.id.desc()).label("pos"),
    ).where(
        ToolCall.run_id.in_([r.id for r in rows]), ToolCall.tool_name.in_(("artifact_commit", "receipt_watch")),
        ToolCall.status == "error", ToolCall.error_code.startswith("RECEIPT_", autoescape=True),
    ).subquery()
    issues = {(r.run_id, r.track_id): r for r in await db.execute(select(errors).where(errors.c.pos == 1))}
    result = {}
    for rid, tid, eid, role, content, created in rows:
        issue = issues.get((rid, tid))
        if issue and (not created or issue.created_at >= created):
            state = "record_failed" if issue.error_code == "RECEIPT_RECORD_FAILED" else "invalid"
            result[tid] = dict(state=state, code=issue.error_code, since=issue.created_at.isoformat())
        elif content is not None:
            try:
                parse_receipt(content, execution_id=eid, run_id=str(rid), track_id=str(tid), role=role)
            except ReceiptError as exc:
                result[tid] = dict(state="invalid", code=exc.code, since=created.isoformat())
            else:
                result[tid] = dict(state="pending", since=created.isoformat())
    return result
