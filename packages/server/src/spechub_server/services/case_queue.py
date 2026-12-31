"""Keep ordinary rework incremental. Reconcile approved check changes before freezing a retest."""
from copy import deepcopy
import hashlib
import json
import uuid

from sqlalchemy import select

from spechub_content.case_suite import merge_round
from spechub_server.models import Artifact, Run
from spechub_server.services.quality_issue import previous, effective_plan, exclusions, catalog_for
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


def revised_plan(report, suite):
    """Apply only human-selected textual changes to the exact observed failure."""
    if not report or report.snapshot.get("suite") != suite["progress"]["suite_version"]:
        return {}
    selected = {}
    for item in report.snapshot["issues"]:
        decision = report.decisions.get(item["id"], {})
        if decision.get("gate_id") == str(report.gate_id) and decision["action"] == "revise":
            selected.update(item["revisions"])
    return selected


def apply_revisions(plan, revisions, history):
    plan = deepcopy(plan)
    prior = {r["id"]: r for r in history}
    for case in plan["cases"]:
        key = case["id"]
        changes = revisions[key]
        if {k: item["after"] for k, item in changes.items()} != prior[key].get("revision"):
            raise DomainError("QUALITY_STALE", "请重新确认修订依据")
        for item in case["expectations"]:
            if item["id"] in changes:
                change = changes[item["id"]]
                if change["before"] != item["expected"]:
                    raise DomainError("QUALITY_STALE", "原预期已变更")
                item["expected"] = change["after"]
                if item["kind"] == "result":
                    case["expected"] = item["expected"]
                    # A new business expectation cannot attest to an unchanged design check.
                    case.pop("check_id", None)
    return plan


async def targeted_fixes(db, track, since):
    runs = await db.scalars(select(Run).where(
        Run.track_id == track.id, Run.role == "development", Run.status == "succeeded",
        Run.started_at > since))
    ids = set()
    for dev in runs:
        if (dev.output_json or {}).get("outcome") == "need_human":
            continue
        for fix in ((dev.input_scope or {}).get("_handoff") or {}).get("fixes", []):
            for target in fix["targets"]:
                # Legacy automatic reviews carried a premise but no case mapping.
                review = target.get("origin") == "review" or (
                    "origin" not in target and {"premise", "trigger", "suggestion"} <= target.keys())
                cases = target.get("cases", [] if review else None)
                if not isinstance(cases, list) or any(not isinstance(k, str) or not k for k in cases):
                    raise DomainError("INVALID_FIX_TARGET", "整改目标缺少有效用例映射，请核对整改记录。",
                                      {"fix_id": fix.get("id")}, status_code=409)
                ids.update(cases)
    return sorted(ids)


def design_delta(old, current):
    """Ignore display order and design-only edits. Compare full accepted check coordinates."""
    return dict(changed=sorted(k for k in current if old.get(k) != current[k]),
                removed=sorted(old.keys() - current.keys()))


def bind_checks(suite, scope, cases):
    # Keep this index on the server, separate from the immutable report ledger.
    links = dict(scope.get("_case_checks", {}))
    for case in cases:
        links.pop(case["id"], None)
        if case.get("check_id"):
            links[case["id"]] = case["check_id"]
    suite["case_checks"] = links


def combine_supplement(scope, supplement):
    """Validate only the new checks, then append the frozen, unaffected failures."""
    from spechub_content.testing import check_plan
    delta = scope["design_delta"]
    check_plan(supplement, delta["changed"])
    if any(c.get("check_id") not in delta["changed"] for c in supplement["cases"]):
        raise ValueError("变更补测只允许关联本轮新增或修改的验收项")
    # Give the supplement its own namespace. Old plan IDs and evidence must never be reused.
    plan = deepcopy(supplement)
    suffix = "-" + scope["suite_version"]
    for point in plan["points"]:
        point["id"] += suffix
    for case in plan["cases"]:
        case["id"] += suffix
        case["point_ids"] = [key + suffix for key in case["point_ids"]]
    if {c["id"] for c in plan["cases"]}.intersection(row["id"] for row in scope["history"]):
        raise ValueError("补测编号与历史记录冲突")
    for key in ("cases", "points"):
        plan[key].extend(scope["retained_plan"][key])
    check_plan(plan)
    return plan


def plan_response(scope, compact=False):
    # Only report rendering needs the cumulative ledger. Older clients still get a full response.
    data = {k: v for k, v in scope.items() if not k.startswith("_") and k != "retained_plan"}
    if compact:
        targeted = set(data.get("targeted", []))
        data["history"] = [dict(id=row["id"], failures={a: True for a, attempts in row.get("failures", {}).items() if attempts})
                           for row in scope.get("history", []) if row["id"] in targeted]
    return data


async def select_round(db, story, track, execution_id, catalog=None):
    stmt = select(Run).where(Run.track_id == track.id, Run.role == "test-analysis").order_by(Run.started_at.desc())
    stream = await db.stream_scalars(stmt.execution_options(yield_per=4))
    try:
        async for run in stream:
            scope = run.input_scope or {}
            frozen = scope.get("_test")
            if frozen and frozen["req_snapshot_sha"] != story.req_snapshot_sha:
                continue
            suite = scope.get("_suite")
            prior = scope.get("_handoff") or {}
            changed_baseline = (
                ("design_snapshot_sha" in prior and prior["design_snapshot_sha"] != track.design_snapshot_sha)
                or ("contract_version" in prior and prior["contract_version"] != story.api_contract_version))
            if not suite and frozen and frozen.get("plan") and changed_baseline:
                # A failed attempt must not supersede the last completed suite on redesign.
                continue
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
                delta = None
                links = dict(suite.get("case_checks", {}))
                if frozen and frozen.get("plan"):
                    for case in frozen["plan"]["cases"]:
                        if case.get("check_id"):
                            links.setdefault(case["id"], case["check_id"])
                for case in suite["next_plan"]["cases"]:
                    if case.get("check_id"):
                        links[case["id"]] = case["check_id"]
                retired = set()
                if changed_baseline and suite["next_plan"].get("schema_version") == "3.0":
                    if catalog is None:
                        catalog = await catalog_for(db, story, track)
                    delta = design_delta(prior.get("quality_checks", {}), catalog)
                    affected = set(delta["changed"] + delta["removed"])
                    retired = {key for key, cid in links.items() if cid in affected or cid not in catalog}
                    if not affected and not retired:
                        delta = None
                report = await previous(db, story, track)
                excluded = exclusions(report, suite)
                revisions = revised_plan(report, suite)
                if revisions:
                    excluded = {c["id"] for c in suite["next_plan"]["cases"]} - revisions.keys()
                inactive = excluded | retired
                active = effective_plan(suite["next_plan"], retired)
                plan = effective_plan(active, excluded)
                deferred = None
                if excluded:
                    held = effective_plan(active, {c["id"] for c in plan["cases"]})
                    deferred = dict(plan=held, locations={k:v for k,v in suite["locations"].items() if k in excluded},
                                    rule_refs={k:v for k,v in suite.get("rule_refs", {}).items() if k in excluded})
                version = suite["progress"]["suite_version"]
                extra = {}
                if plan.get("schema_version") == "3.0":
                    targets = await targeted_fixes(db, track, run.started_at)
                    extra = dict(case_template=3, targeted=sorted(set(targets) - inactive))
                    if revisions:
                        plan = apply_revisions(plan, revisions, suite["rows"])
                        extra.update(revisions=revisions, targeted=[])
                        version = "revision_" + str(report.gate_id)
                mode = "retest"
                if delta:
                    extra["design_delta"] = delta
                    version = execution_id
                    if delta["changed"]:
                        mode = "supplement"
                        extra["retained_plan"] = plan
                        plan = None
                selected = [c["id"] for c in (plan or {}).get("cases", [])]
                return dict(mode=mode, _deferred_cases=deferred, suite_version=version, **extra,
                            _case_checks={k: v for k, v in links.items() if k not in retired},
                            req_snapshot_sha=story.req_snapshot_sha, plan=plan,
                            history=[r for r in suite["rows"] if r["id"] not in retired],
                            locations={k: v for k, v in suite["locations"].items() if k not in inactive},
                            rule_refs={k: v for k, v in suite.get("rule_refs", {}).items() if k not in inactive},
                            selected_case_ids=selected)
    finally:
        await stream.close()
    return dict(mode="initial", suite_version=execution_id, req_snapshot_sha=story.req_snapshot_sha,
                selected_case_ids=[], plan=None)


def empty_queue(scope):
    return scope["mode"] == "retest" and not scope["selected_case_ids"]


def ensure_pending(scope):
    if empty_queue(scope):
        raise DomainError("TEST_QUEUE_EMPTY", "本轮无待复测项，保留历史结论和人工测试清单。", status_code=409)
