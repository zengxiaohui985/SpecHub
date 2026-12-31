"""Pin role methods and validation to a specific Run. Older clients and in-flight runs retain their contract."""
from sqlalchemy import select

from spechub_content import delivery, design as design_v2, development, development_report, review
from spechub_content.requirements import source_hash
from spechub_content.receipts import parse_receipt, ReceiptError, specialist_errors
from spechub_content.specialists import select_work
from spechub_content.requirements import work_plan
from spechub_server.services.requirement_analysis import enabled
from spechub_server.models import Artifact, Run, SpecFinding
from spechub_server.services.handoff import _note
from spechub_server.services import project_capabilities, review_cycle
from spechub_server.services.state_machine import DomainError


async def prepare(db, story, track, handoff, contract, repeated):
    # Legacy clients still receive a work method but cannot supply signed-off
    # rule manifests or specialist receipts. Never rewrite an existing Run.
    if contract:
        if contract.rules and (not contract.manifest or set(contract.manifest.profiles) != set(track.change_repos or ["@default"])):
            raise DomainError("PROFILE_CONFLICT", "规范清单应覆盖且仅覆盖当前授权仓库。")
        handoff["specialist"] = contract.model_dump(exclude_none=True)
    design = {}
    test_contract = handoff["role"] == "test-analysis" and handoff.get("design_execution_id")
    if handoff["role"] == "development" or review.enabled(handoff) or test_contract:
        run = await db.scalar(select(Run).where(
            Run.track_id == track.id, Run.role == "design", Run.status == "succeeded"
        ).order_by(Run.started_at.desc()).limit(1))
        if run:
            prior = (run.input_scope or {}).get("_handoff", {})
            approved = any(d["gate"] == "confirm_design" and d["decision"] == "approve"
                           for d in handoff["decisions"])
            output = run.output_json or {}
            if (approved and output.get("outcome") != "need_human"
                    and prior.get("req_snapshot_sha") == story.req_snapshot_sha):
                design = output
    if test_contract:
        from spechub_server.services import design_review
        if not design or run.execution_id != test_contract:
            raise design_review.stale()
        # Only approved interface terms. Never expose implementation notes to the independent tester.
        contracts = ((design.get("design") or {}).get("detail") or {}).get("contracts", [])
        handoff["approved_contracts"] = [
            {key: [_note(v) for v in value] if isinstance(value, list) else _note(value)
             for key, value in row.items() if key in ("name", "request", "response", "errors", "compatibility")}
            for row in contracts]
    plan_review = await review_cycle.prepare(db, track, handoff, design)
    work = select_work(handoff, design, repeated=repeated)
    if delivery.enabled(handoff):
        approved = (handoff.get("delivery") or {}).get("approved_gate_id")
        if not approved:
            raise DomainError("DELIVERY_STALE", "未找到确认点③批准记录。")
        handoff["delivery"] = dict(approved_gate_id=approved, title=story.title)
        handoff["sources"].pop("code-review", None)
        work["delivery_plan"] = delivery.work_plan()
    if design_v2.enabled(handoff):
        work["design_plan"] = design_v2.work_plan(handoff)
    if handoff.get("design_execution_id") and (handoff["role"] == "development" or review.enabled(handoff)):
        from spechub_server.services import design_review
        if not design or run.execution_id != handoff["design_execution_id"] or not design_v2.enabled(prior):
            raise design_review.stale()
        sha = await design_review.document_sha(db, track, design)
        plan = design["design"]
        work["design_brief"] = dict(
            execution_id=run.execution_id, md_sha=sha,
            decisions=[dict(id=d["id"], choice=_note(d["choice"]), rule_ids=d.get("rule_ids", []),
                            check_ids=d["check_ids"])
                       for d in plan["decisions"]],
            steps=[dict(action=_note(s["action"]), verify=_note(s["verify"])) for s in plan["steps"]],
            gaps=[_note(v) for v in plan["gaps"]])
        if plan.get("detail"):
            work["design_brief"]["features"] = [
                dict(feature_id=f"{run.execution_id}/F{i:03}", name=_note(f["name"]),
                     decision_ids=f["decision_ids"])
                for i, f in enumerate(plan["detail"]["features"], 1)]
    if plan_review:
        review_cycle.attach(work, plan_review)
    if development.enabled(handoff):
        work["development_plan"] = development.work_plan(handoff, design, track.track_type)
    if "must_preserve" in work:
        work["must_preserve"] = [_note(v) for v in work["must_preserve"]]
    if enabled(handoff):
        work["analysis_plan"] = work_plan()
    handoff["work"] = work


async def worker_context(db, run, story=None, track=None):
    handoff = (run.input_scope or {}).get("_handoff") or {}
    cfg = handoff.get("specialist")
    if not cfg:
        return {}
    data = {"specialist": cfg, "work": handoff.get("work", {}),
            "quality_checks": handoff.get("quality_checks", {}),
            "rule_selection": (run.input_scope or {}).get("_rule_selection")}
    if delivery.enabled(handoff):
        data["delivery_title"] = handoff["delivery"]["title"]
    if review.enabled(handoff):
        detail = run.usage_detail or {}
        data.update(lint_required=detail.get("_lint_required", True), lint_scan=detail.get("_lint_scan"))
    if run.role == "development" and cfg["preflight"]:
        if story is not None and track is not None:
            data["capabilities"] = [row for row in await project_capabilities.applicable(db, story, track)
                                    if not row.get("environment") or row["environment"] == cfg["environment"]]
        detail = run.usage_detail or {}
        data.update(lint_required=detail.get("_lint_required", True), lint_scan=detail.get("_lint_scan"))
        findings = (await db.scalars(select(SpecFinding).where(SpecFinding.track_id == run.track_id))).all()
        data["exempted"] = [f.rule_code for f in findings if f.status == "exempted"]
        data["open_codes"] = [f.rule_code for f in findings if f.status == "open"]
        data["blockers"] = [f.rule_code for f in findings if f.status == "open" and f.severity == "blocker"]
    return data


async def check_record(db, track, run, req, handoff):
    cfg = (handoff or {}).get("specialist") or {}
    if not cfg.get("preflight") or req.outcome != "succeeded":
        return
    if run.role not in ("development", "design", "code-review") and not enabled(handoff) and not delivery.enabled(handoff):
        return
    path = f"tracks/{track.track_key}/.receipts/{run.execution_id}.json"
    saved = await db.scalar(select(Artifact.content_text).where(
        Artifact.track_id == track.id, Artifact.rel_path == path
    ).order_by(Artifact.version.desc()).limit(1))
    if not saved:
        raise DomainError("RECEIPT_UNAVAILABLE", "等待原角色回执同步，禁止代填。", status_code=409)
    try:
        original = parse_receipt(saved, execution_id=run.execution_id, run_id=str(run.id),
                                 track_id=str(track.id), role=run.role)
    except ReceiptError as exc:
        raise DomainError(exc.code, str(exc)) from exc
    if (original.get("execution_id") != run.execution_id or original != req.result_json
            or original["outcome"] != req.outcome):
        raise DomainError("RECEIPT_MISMATCH", "记账与原角色回执不一致，请核实本轮回执和快照。")
    if delivery.enabled(handoff):
        if original.get("code_tree_sha") != track.code_tree_sha or track.code_tree_sha != handoff["workspace"]["start_snapshot"]:
            raise DomainError("DELIVERY_STALE", "交付代码与确认点③不一致。")
        errors = delivery.validate(original, track.change_repos or [], set(req.file_index))
        if errors:
            raise DomainError("RECEIPT_INCOMPLETE", "请补正交付回执。", {"errors": errors})
        return
    ctx = await worker_context(db, run)
    if run.role == "development" and cfg.get("rules"):
        selection = ctx.get("rule_selection") or {}
        triggered = (ctx.get("lint_scan") or {}).get("triggered_codes") or []
        if (not selection or selection.get("code_tree_sha") != original.get("code_tree_sha")
                or not set(triggered) <= set(selection.get("rule_codes", []))):
            raise DomainError("SPEC_SELECTION_STALE", "请在当前快照重新领取适用规则。")
    errors = specialist_errors(original, run.role, review_v2=review.enabled(handoff), repos=track.change_repos or [], loaded=run.loaded_rule_codes or [],
        catalog=ctx["quality_checks"], exempted=ctx.get("exempted", []), open_codes=ctx.get("open_codes", []),
        changed=set(req.file_index), probes=req.evidence_probes)
    if review.enabled(handoff):
        if original.get("code_tree_sha") != track.code_tree_sha:
            raise DomainError("REVIEW_SNAPSHOT_STALE", "评审与开发代码快照不符。")
        plan = ctx["work"]["review_plan"]
        proofs = {k: v for k, v in req.evidence_probes.items() if v.get("repo") != "@design"}
        proofs.update(await review_cycle.sql_probes(db, track, original, plan))
        req.evidence_probes = proofs
        errors.extend(review.validate(original, plan, ctx["quality_checks"], set(req.file_index), proofs))
        errors.extend(review.check_tools(ctx, run.spec_ack_at is not None, track.code_tree_sha))
    if development.enabled(handoff):
        errors.extend(development.validate(original, ctx["work"], ctx["quality_checks"], set(req.file_index)))
    if design_v2.enabled(handoff):
        errors.extend(design_v2.validate(original, track.change_repos or [], track.reference_repos or [],
            req.evidence_probes, work=ctx["work"]["design_plan"]))
        if not errors and original.get("design_evidence_sha") != design_v2.fingerprint(original, req.evidence_probes):
            raise DomainError("DESIGN_EVIDENCE_STALE", "源码依据已变化，请原角色重新核对再提交。", status_code=409)
    if errors:
        raise DomainError("RECEIPT_INCOMPLETE", "请由原角色补正回执。", {"errors": errors})
    return set(ctx.get("exempted", [])) & set(run.loaded_rule_codes or [])


def publish_development(db, story, track, run, req, handoff, detail, user_id, exempted):
    path = f"tracks/{track.track_key}/{development.DIRECTORY}{run.execution_id}/{development.REPORT}"
    sections = development.sections(req.result_json, handoff, req.repo_branches, detail.get("_lint_scan"), exempted or ())
    html = development_report.render(title=story.title, story_key=story.story_key, track=track.track_key,
                                     execution_id=run.execution_id, sections=sections)
    db.add(Artifact(story_id=story.id, track_id=track.id, kind="development_report", rel_path=path,
                    version=1, sha256=source_hash(html), content_text=html, uploaded_by=user_id))
