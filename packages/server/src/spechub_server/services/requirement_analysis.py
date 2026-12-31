"""Pin a track's human-readable report and design input to the same requirement."""
from sqlalchemy import func, select

from spechub_content.requirements import Analysis, REPORT_PATH, REQ_PATH, source_hash, validate_analysis
from spechub_content.requirement_report import render
from spechub_server.models import Artifact, Run
from spechub_server.services.handoff import _note
from spechub_server.services.state_machine import DomainError


def enabled(handoff):
    return (handoff or {}).get("role") == "requirement" and (
        (handoff.get("specialist") or {}).get("requirement_template") == 2)


def source_query(track):
    return select(Artifact).where(Artifact.story_id == track.story_id, Artifact.track_id.is_(None),
                                  Artifact.rel_path == REQ_PATH).order_by(Artifact.version.desc()).limit(1)


async def publish(db, story, track, run, obj, user_id):
    source = await db.scalar(source_query(track))
    if not source or source.sha256 != obj.get("requirement_sha"):
        raise DomainError("REQUIREMENT_STALE", "需求原文与分析不一致，请核对最新原文后由原角色重新提交。", status_code=409)
    errors = validate_analysis(obj.get("analysis"), source.content_text)
    if errors:
        raise DomainError("RECEIPT_INCOMPLETE", "请补正需求分析。", {"errors": errors})
    html = render(obj["analysis"], title=story.title, story_key=story.story_key, track=track.track_key,
                  source=source.content_text, execution_id=run.execution_id)
    path = f"tracks/{track.track_key}/{REPORT_PATH}"
    version = await db.scalar(select(func.max(Artifact.version)).where(
        Artifact.track_id == track.id, Artifact.rel_path == path))
    db.add(Artifact(story_id=story.id, track_id=track.id, kind="requirement_analysis",
                    rel_path=path, version=(version or 0) + 1, sha256=source_hash(html),
                    content_text=html, uploaded_by=user_id))


async def preview(db, track):
    # A V1 rerun or clarification cannot revive an older V2 analysis.
    run = await db.scalar(select(Run).where(Run.track_id == track.id, Run.role == "requirement",
                          Run.status == "succeeded").order_by(Run.started_at.desc()).limit(1))
    if not run or not enabled((run.input_scope or {}).get("_handoff")):
        return None
    obj = run.output_json or {}
    if obj.get("outcome") != "succeeded":
        return None
    data = Analysis.model_validate(obj["analysis"])
    return dict(execution_id=run.execution_id, source_sha=obj["requirement_sha"],
                goal=_note(data.goal), rules=len(data.rules), scenarios=len(data.scenarios),
                preserve=[_note(row.text) for row in data.rules if row.kind == "preserve"],
                issues=[dict(kind=row.kind, question=_note(row.question), impact=_note(row.impact))
                        for row in data.issues])


async def ensure_current(db, track, review):
    if review:
        source = await db.scalar(source_query(track))
        if not source or review["source_sha"] != source.sha256:
            raise DomainError("REQUIREMENT_STALE", "原文已更新，不能批准旧分析。请退回重提后核对。", status_code=409)


async def for_design(db, track, review):
    await ensure_current(db, track, review)
    run = await db.scalar(select(Run).where(Run.track_id == track.id, Run.role == "requirement",
                          Run.execution_id == review["execution_id"], Run.status == "succeeded"))
    if not run or (run.output_json or {}).get("requirement_sha") != review["source_sha"]:
        raise DomainError("REQUIREMENT_STALE", "无法定位范围确认对应的需求分析。", status_code=409)
    data = Analysis.model_validate(run.output_json["analysis"])
    return dict(execution_id=run.execution_id, source_sha=review["source_sha"],
                goal=review["goal"], issues=review["issues"],
                rules=[dict(id=row.id, kind=row.kind, text=_note(row.text)) for row in data.rules],
                scenarios=[dict(rule_id=row.rule_id, when=_note(row.when), expected=_note(row.expected),
                                basis=row.basis) for row in data.scenarios])
