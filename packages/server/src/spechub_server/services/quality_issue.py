"""Track-scoped snapshots and explicit human decisions. All writes share the gate lock."""
import json
import uuid
from sqlalchemy import select

from spechub_content.case_suite import digest
from spechub_content.quality import design_checks
from spechub_server.models import Artifact, Gate, QualityReport, Run
from spechub_server.services.quality_aggregator import aggregate, ACTIONS, CLOSED
from spechub_server.services.state_machine import DomainError


def baseline(story, track):
    return digest([story.req_snapshot_sha, track.design_snapshot_sha, story.api_contract_version,
                   sorted(track.change_repos or []), track.target_branch])


async def previous(db, story, track):
    return await db.scalar(select(QualityReport).join(Gate).where(
        QualityReport.track_id == track.id, QualityReport.baseline == baseline(story, track),
        Gate.status.in_(("approved", "rejected", "tweak"))
    ).order_by(QualityReport.created_at.desc()).limit(1))


async def catalog_for(db, story, track):
    run = await db.scalar(select(Run).where(
        Run.track_id == track.id, Run.role == "design", Run.status == "succeeded"
    ).order_by(Run.started_at.desc()).limit(1))
    if not run or (run.output_json or {}).get("outcome") == "need_human":
        return {}
    frozen = (run.input_scope or {}).get("_handoff") or {}
    if frozen.get("req_snapshot_sha") != story.req_snapshot_sha:
        return {}
    return design_checks(run.output_json or {}, track.change_repos or [])


def overview(data, decisions):
    items = data["issues"]
    failures = data.get("failures", {})
    held = excluded_ids(data, decisions, failures)
    return dict(retest=len(failures.keys() - held), total=len(items),
                pending=sum(decisions.get(i["id"], {}).get("action") not in CLOSED
                                             for i in items),
                conflicts=sum(i["conflict"] for i in items if not i.get("historical")), gaps=len(data["gaps"]),
                review=data["review"], test=data["test_status"], counts=data["totals"],
                stale=data["stale"], sha256=digest(data))


async def capture(db, story, track, gate, fp):
    payload = gate.payload
    summary = payload["test_analysis_summary"]
    catalog = await catalog_for(db, story, track)
    inputs, probes, stale = {}, {}, []
    tweak = {}
    for role in ("development", "code-review"):
        run = await db.scalar(select(Run).where(
            Run.track_id == track.id, Run.role == role, Run.status == "succeeded"
        ).order_by(Run.started_at.desc()).limit(1))
        output = dict(run.output_json or {}) if run else {}
        handoff = ((run.input_scope or {}).get("_handoff") or {}) if run else {}
        if (not run or output.get("outcome") == "need_human" or not fp(output.get("code_tree_sha"))
                or fp(output.get("code_tree_sha")) != fp(payload["code_tree_sha"])
                or handoff.get("req_snapshot_sha") != story.req_snapshot_sha
                or handoff.get("design_snapshot_sha") != track.design_snapshot_sha
                or handoff.get("contract_version") != story.api_contract_version):
            stale.append(role)
        if role == "development" and run and role not in stale:
            tweak = (run.input_scope or {}).get("_tweak_review") or {}
        inputs[role] = dict(output, execution_id=run.execution_id if run else "")
        probes[role] = (run.input_scope or {}).get("_probes", {}) if run else {}
    test = {}
    # Only the result verified in this transaction may supply current observations.
    if summary.get("step2_verified") and summary["status"] == "completed":
        run = await db.scalar(select(Run).where(Run.track_id == track.id,
                                                Run.execution_id == summary["execution_id"]))
        meta = (run.usage_detail or {}).get("_verified_test_summary") or {}
        aid = (meta.get("artifact_ids") or {}).get("test-result.json")
        if aid:
            art = await db.get(Artifact, uuid.UUID(aid))
            if (art and art.track_id == track.id and art.sha256 == meta["artifact_shas"]["test-result.json"]):
                test = json.loads(art.content_text)
        if not test or summary.get("is_stale"):
            stale.append("test-analysis")
    data = aggregate(inputs["development"], inputs["code-review"], test, catalog, stale=stale, probes=probes)
    data.update(test_status=summary["status"], code=digest(fp(payload["code_tree_sha"])),
                totals=(summary.get("progress") or {}).get("counts") or data["counts"],
                suite=(summary.get("progress") or {}).get("suite_version"), test_id=test.get("execution_id"),
                scope_gaps=payload.get("scope_gaps", []), repos=track.change_repos,
                rules_status=summary.get("rules_check_status"), test_error=summary.get("last_error"))
    if test.get("schema_version") == "3.0" and "test-analysis" not in stale:
        data["test_followup"] = {k: test[k] for k in ("manual_verifications", "premise_reviews", "excluded_checks")}
    data["files"] = len(payload.get("changed_files") or [])
    if tweak.get("mode") in ("full", "incremental"):
        data["manual_verification"] = {"files": tweak.get("files") or [], "scope": tweak["mode"]}
    data["failures"] = {c["id"]: test.get("execution_id") for c in test.get("cases", [])
                        if c.get("status") == "MISMATCH"}
    for row in test.get("ledger", []):
        if row["status"] == "MISMATCH":
            data["failures"][row["id"]] = row["execution_id"]
    data["candidates"] = [ref for name, role in probes.items() if name not in stale for ref in role.values()
                          if ref.get("status") == "located" and ref.get("sha256") and str(ref.get("line")).isdigit()]
    prior = await previous(db, story, track)
    decisions = {}
    if prior and prior.snapshot["code"] == data["code"] and any(
            d["action"] == "fix" and d["gate_id"] == str(prior.gate_id) for d in prior.decisions.values()):
        data["no_change"] = True
    if prior:
        if not test and data["suite"] and prior.snapshot["suite"] == data["suite"]:
            data["failures"] = prior.snapshot.get("failures", {})
        reconcile(data, decisions, prior)
    db.add(QualityReport(gate_id=gate.id, track_id=track.id, baseline=baseline(story, track),
                         snapshot=data, summary=overview(data, decisions), decisions=decisions))


def reconcile(data, decisions, prior):
    current = {item["id"]: item for item in data["issues"]}
    for old in prior.snapshot["issues"]:
        key = old["id"]
        action = prior.decisions.get(key)
        if key not in current:
            # Absence in a later report is not proof of resolution.
            history = dict(old, historical=True)
            if action and action["action"] == "fix":
                history["previous"] = action
                history["rounds"] = old.get("rounds", 0) + int(not old.get("historical"))
            data["issues"].append(history)
            if action:
                decisions[key] = action
            continue
        now = current[key]
        if action:
            now["previous"] = action
            if action["action"] == "fix":
                now["rounds"] = old.get("rounds", 0) + 1
            if prior.snapshot["code"] == data["code"] and old["fingerprint"] == now["fingerprint"]:
                now["unchanged"] = True
                if action["action"] not in ("fix", "revise"):
                    decisions[key] = action


def decide(report, rows, decision, actor, note):
    if not isinstance(rows, list):
        raise DomainError("QUALITY_INVALID", "问题处置必须是数组")
    known = {i["id"]: i for i in report.snapshot["issues"]}
    decisions = dict(report.decisions)
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise DomainError("QUALITY_INVALID", "问题处置格式错误")
        key, action = row.get("id"), row.get("action")
        if (not isinstance(key, str) or key not in known or key in seen
                or not isinstance(action, str) or action not in ACTIONS):
            raise DomainError("QUALITY_INVALID", "问题或操作无效，请刷新当前报告")
        seen.add(key)
        reason = row.get("reason") or note or ""
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 1500:
            raise DomainError("QUALITY_REASON_REQUIRED", "请提供处理依据或统一确认意见（不超过 1500 字）")
        issue = known[key]
        if action == "revise" and (decision != "reject" or issue.get("historical") or not issue.get("revisions")
                                   or any(r.get("action") != "revise" for r in rows if isinstance(r, dict))):
            raise DomainError("QUALITY_REVISION_INVALID", "请单独确认当前用例修订，不能同时退回开发")
        if action == "fix":
            if decision != "reject" or issue.get("historical"):
                raise DomainError("QUALITY_FIX_INVALID", "请针对本轮问题选择退回开发")
            if (issue.get("unchanged") or report.snapshot.get("no_change") or issue.get("rounds", 0) >= 2) and row.get("retry") is not True:
                raise DomainError("QUALITY_REPEAT", "证据未变或已连续整改两轮，请人工复核并明确确认再次派发")
        decisions[key] = dict(action=action, reason=reason.strip(), actor=actor, gate_id=str(report.gate_id))
    report.decisions = decisions
    report.summary = overview(report.snapshot, decisions)


def exclusions(report, suite):
    """Only explicit dispositions for all findings of the same case observation count."""
    if not report or report.snapshot["suite"] != suite["progress"]["suite_version"]:
        return set()
    failures = {row["id"]: row["execution_id"] for row in suite["rows"] if row["status"] == "MISMATCH"}
    return excluded_ids(report.snapshot, report.decisions, failures)


def excluded_ids(snapshot, decisions, failures):
    accepted, pending = set(), set()
    for issue in snapshot["issues"]:
        decision = decisions.get(issue["id"], {}).get("action")
        for source in issue["sources"]:
            if source["role"] != "test-analysis" or source["verdict"] != "MISMATCH":
                continue
            for key in source["case_ids"]:
                if key not in failures or failures[key] != source["execution_id"]:
                    continue
                target = accepted if not source["stale"] and decision in (
                    "covered", "valid", "false_positive", "manual", "accepted") else pending
                target.add(key)
    return accepted - pending


def effective_plan(plan, excluded):
    if not excluded:
        return plan
    cases = [c for c in plan["cases"] if c["id"] not in excluded]
    point_ids = {p for c in cases for p in c["point_ids"]}
    return {**plan, "cases": cases, "points": [p for p in plan["points"] if p["id"] in point_ids]}


def classify_tweak(review, current, index, layouts):
    """Compare to the last independently reviewed version, not the previous tweak."""
    old = (review.output_json or {}).get("code_tree_sha") if review else None
    if (not isinstance(old, dict) or not isinstance(current, dict) or not old or set(old) != set(current)
            or any(not isinstance(info, dict) or not info.get("base_commit") or not info.get("diff_sha256")
                   for tree in (old, current) for info in tree.values())):
        return "full", []
    if old == current:
        return "unchanged", []
    scope = review.input_scope or {}
    left, before = scope.get("_file_index"), scope.get("_layout_index") or {}
    if (not isinstance(left, dict) or not isinstance(index, dict) or not left or not index
            or not isinstance(before, dict) or not isinstance(layouts, dict)
            or any(old[k]["base_commit"] != current[k]["base_commit"] for k in old)
            or any(not value for table in (left, index) for value in table.values())):
        return "full", []
    delta = sorted(f for f in set(left) | set(index) if not left.get(f) or left.get(f) != index.get(f))
    if not delta:
        return "full", []
    for f in delta:
        if f.endswith((".md", ".rst")):
            continue
        if f.endswith(".java") and before.get(f) and before[f] == layouts.get(f):
            continue
        return "incremental", delta
    return "presentation", delta


async def tweak_scope(db, track, req):
    review = await db.scalar(select(Run).where(
        Run.track_id == track.id, Run.role == "code-review", Run.status == "succeeded",
        Run.output_json["outcome"].as_string().is_distinct_from("need_human")
    ).order_by(Run.started_at.desc()).limit(1))
    return classify_tweak(review, (req.result_json or {}).get("code_tree_sha"), req.file_index, req.layout_index)


async def review_delta(db, track):
    runs = await db.scalars(select(Run).where(Run.track_id == track.id, Run.role == "development",
        Run.status == "succeeded", Run.input_scope["_file_index"].is_not(None))
        .order_by(Run.started_at.desc()).limit(2))
    pair = list(runs)
    if len(pair) != 2:
        return None
    current, old = pair
    left, right = old.input_scope.get("_file_index"), current.input_scope.get("_file_index")
    if not left or not right:
        return None
    snapshots = [(r.output_json or {}).get("code_tree_sha") or {} for r in pair]
    if snapshots[0] != track.code_tree_sha or any(
            snapshots[0].get(repo, {}).get("base_commit") != snapshots[1].get(repo, {}).get("base_commit")
            for repo in track.change_repos or []):
        return None
    return sorted(f for f in set(left) | set(right) if not left.get(f) or left.get(f) != right.get(f))


def restore_deferred(suite, held):
    if not held:
        return
    plan = suite["next_plan"]
    plan["cases"].extend(held["plan"]["cases"])
    points = {p["id"] for p in plan["points"]}
    plan["points"].extend(p for p in held["plan"]["points"] if p["id"] not in points)
    for field in ("locations", "rule_refs"):
        suite[field].update(held[field])
