"""Tie the design reader, implementation text and approval to one successful Run."""
from sqlalchemy import func, select

from spechub_content import design
from spechub_content.design_report import render
from spechub_content.requirements import source_hash
from spechub_server.models import Artifact, Run
from spechub_server.services.handoff import _note
from spechub_server.services.state_machine import DomainError


def stale():
    return DomainError("DESIGN_STALE", "设计与当前需求或记录的版本不一致，请核对最新方案后重新确认。", status_code=409)


async def document_sha(db, track, obj):
    path = f"tracks/{track.track_key}/{design.MD}"
    doc = await db.scalar(select(Artifact).where(
        Artifact.track_id == track.id, Artifact.rel_path == path
    ).order_by(Artifact.version.desc()).limit(1))
    if not doc or doc.content_text != design.markdown(obj) or doc.sha256 != source_hash(doc.content_text):
        raise stale()
    return doc.sha256


async def publish(db, story, track, run, obj, user_id):
    await document_sha(db, track, obj)
    html = render(obj, title=story.title, story_key=story.story_key, track=track.track_key,
                  execution_id=run.execution_id)
    path = f"tracks/{track.track_key}/{design.REPORT}"
    version = await db.scalar(select(func.max(Artifact.version)).where(
        Artifact.track_id == track.id, Artifact.rel_path == path))
    db.add(Artifact(story_id=story.id, track_id=track.id, kind="design_report", rel_path=path,
                    version=(version or 0) + 1, sha256=source_hash(html), content_text=html, uploaded_by=user_id))


async def preview(db, story, track):
    run = await db.scalar(select(Run).where(Run.track_id == track.id, Run.role == "design")
                          .order_by(Run.started_at.desc()).limit(1))
    if not run:
        return None
    handoff = (run.input_scope or {}).get("_handoff")
    if not design.enabled(handoff):
        return None
    obj = run.output_json or {}
    if (run.status != "succeeded" or obj.get("outcome") != "succeeded"
            or handoff["req_snapshot_sha"] != story.req_snapshot_sha):
        raise stale()
    plan = obj["design"]
    return dict(execution_id=run.execution_id, md_sha=await document_sha(db, track, obj),
                summary=_note(plan["summary"]), decision_count=len(plan["decisions"]),
                file_count=len(obj["planned_files"]), check_count=len(obj["quality_checks"]),
                gaps=[_note(gap) for gap in plan["gaps"]], preserve=[_note(x) for x in obj["must_preserve"]])
