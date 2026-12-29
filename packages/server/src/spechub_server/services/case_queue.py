"""Select by Track and confirmed requirement only. Rework never resets a suite."""
import hashlib
import json
import uuid

from sqlalchemy import select

from spechub_content.case_suite import merge_round
from spechub_server.models import Artifact, Run
from spechub_server.services.quality_issue import previous, effective_plan, exclusions
from spechub_server.services.state_machine import DomainError


async def _legacy_suite(db, run, meta):
    # Import one verified historical execution, never join IDs from different plans.
    docs = []
    for name in ("test-plan.json", "test-result.json"):
        art = await db.get(Artifact, uuid.UUID(meta["artifact_ids"][name]))
        if (not art or art.track_id != run.track_id or art.sha256 != meta["artifact_shas"][name]
                or hashlib.sha256(art.content_text.encode()).hexdigest() != art.sha256):
            raise ValueError("历史报告缺失")
        docs.append(json.loads(art.content_text))
    plan, result = docs
    if result["execution_id"] != run.execution_id:
        raise ValueError("历史执行不匹配")
    return merge_round(dict(mode="initial", suite_version=run.execution_id, plan=plan), plan, result)


async def select_round(db, story, track, execution_id):
    stmt = select(Run).where(Run.track_id == track.id, Run.role == "test-analysis").order_by(Run.started_at.desc())
    stream = await db.stream_scalars(stmt.execution_options(yield_per=4))
    try:
        async for run in stream:
            scope = run.input_scope or {}
            frozen = scope.get("_test")
            if frozen and frozen["req_snapshot_sha"] != story.req_snapshot_sha:
                continue
            suite = scope.get("_suite")
            if not suite and frozen and frozen.get("plan"):
                # Retry exactly the same frozen selection, even across engines.
                return dict(frozen, _deferred_cases=scope.get("_deferred_cases")) if scope.get("_deferred_cases") else frozen
            if not suite and not frozen and run.status == "succeeded":
                meta = (run.usage_detail or {}).get("_verified_test_summary")
                if not meta or (meta.get("baseline") or {}).get("req_snapshot_sha") != story.req_snapshot_sha:
                    continue
                try:
                    suite = await _legacy_suite(db, run, meta)
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    raise DomainError("TEST_LEGACY_INVALID", "历史基线不能安全复用，请核实最近一份已验证报告。") from exc
            if suite:
                excluded = exclusions(await previous(db, story, track), suite)
                plan = effective_plan(suite["next_plan"], excluded)
                deferred = None
                if excluded:
                    held = effective_plan(suite["next_plan"], {c["id"] for c in plan["cases"]})
                    deferred = dict(plan=held, locations={k:v for k,v in suite["locations"].items() if k in excluded},
                                    rule_refs={k:v for k,v in suite.get("rule_refs", {}).items() if k in excluded})
                return dict(mode="retest", _deferred_cases=deferred, suite_version=suite["progress"]["suite_version"],
                            req_snapshot_sha=story.req_snapshot_sha, plan=plan, history=suite["rows"],
                            locations={k: v for k, v in suite["locations"].items() if k not in excluded},
                            rule_refs={k: v for k, v in suite.get("rule_refs", {}).items() if k not in excluded},
                            selected_case_ids=[c["id"] for c in plan["cases"]])
    finally:
        await stream.close()
    return dict(mode="initial", suite_version=execution_id, req_snapshot_sha=story.req_snapshot_sha,
                selected_case_ids=[], plan=None)


def empty_queue(scope):
    return scope["mode"] == "retest" and not scope["selected_case_ids"]


def ensure_pending(scope):
    if empty_queue(scope):
        raise DomainError("TEST_QUEUE_EMPTY", "本轮无待复测项，保留历史结论和人工测试清单。", status_code=409)
