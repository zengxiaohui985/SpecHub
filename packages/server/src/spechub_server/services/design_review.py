"""Tie the design reader, implementation text and approval to one successful Run."""
from html import escape
import re

from sqlalchemy import func, select

from spechub_content import design
from spechub_content.design_report import render
from spechub_content.requirements import source_hash
from spechub_server.models import Artifact, Run
from spechub_server.services.handoff import _note
from spechub_server.services.state_machine import DomainError


def stale(reason="snapshot"):
    reasons = {"missing": "未找到本轨道的 design.md", "hash": "设计文档摘要与正文不一致",
               "content": "设计文档与本轮结构化回执不一致", "snapshot": "设计与当前需求或确认版本不一致"}
    return DomainError("DESIGN_STALE", reasons[reason] + "，请核对最新方案后重新确认。",
                       details={"reason": reason}, status_code=409)


def document_view(obj, text):
    """Restore only the display order of JSON object keys, never values or list order.

    Bridge serializes receipts with sort_keys and PostgreSQL JSONB orders keys
    differently again. The uploaded Markdown retains the original section order.
    Use its headings as hints only and require an exact re-render of all bytes.
    """
    try:
        if design.markdown(obj) == text:
            return design.ordered_view(obj)
    except ValueError as exc:
        raise stale("content") from exc
    plan = obj["design"]
    detail = plan.get("detail")
    if "design_section_order" in obj or obj.get("design_layout") != 2 or not detail:
        raise stale("content")
    features = []
    lines = iter(text.split("\n"))
    for number, feature in enumerate(detail["features"], 1):
        heading = re.compile(r"### [0-9]+\." + str(number) + " " + re.escape(escape(feature["name"])))
        if not any(heading.fullmatch(line) for line in lines):
            raise stale("content")
        sections = feature["specifics"]
        remaining = {"#### " + escape(key): key for key in sections}
        ordered = {}
        while remaining:
            line = next(lines, None)
            if line is None or line.startswith(("## ", "### ")):
                raise stale("content")
            if line in remaining:
                key = remaining.pop(line)
                ordered[key] = sections[key]
        features.append(dict(feature, specifics=ordered))
    view = dict(obj, design=dict(plan, detail=dict(detail, features=features)))
    if design.markdown(view) != text:
        raise stale("content")
    return view


async def _document(db, track, obj):
    path = f"tracks/{track.track_key}/{design.MD}"
    doc = await db.scalar(select(Artifact).where(
        Artifact.track_id == track.id, Artifact.rel_path == path
    ).order_by(Artifact.version.desc()).limit(1))
    if not doc:
        raise stale("missing")
    if doc.sha256 != source_hash(doc.content_text):
        raise stale("hash")
    return doc.sha256, document_view(obj, doc.content_text)


async def document_sha(db, track, obj):
    sha, _ = await _document(db, track, obj)
    return sha


async def publish(db, story, track, run, obj, user_id):
    _, view = await _document(db, track, obj)
    html = render(view, title=story.title, story_key=story.story_key, track=track.track_key,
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
