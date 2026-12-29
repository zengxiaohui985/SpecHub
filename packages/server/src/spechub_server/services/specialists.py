"""Pin role methods and validation to a specific Run. Older clients and in-flight runs retain their contract."""
from sqlalchemy import select

from spechub_content.receipts import parse_receipt, ReceiptError, specialist_errors
from spechub_content.specialists import select_work
from spechub_server.models import Artifact, Run, SpecFinding
from spechub_server.services.handoff import _note
from spechub_server.services import project_capabilities
from spechub_server.services.state_machine import DomainError


async def prepare(db, story, track, handoff, contract, repeated):
    # Legacy clients still receive a work method but cannot supply signed-off
    # rule manifests or specialist receipts. Never rewrite an existing Run.
    if contract:
        if contract.rules and (not contract.manifest or set(contract.manifest.profiles) != set(track.change_repos or ["@default"])):
            raise DomainError("PROFILE_CONFLICT", "规范清单应覆盖且仅覆盖当前授权仓库。")
        handoff["specialist"] = contract.model_dump(exclude_none=True)
    design = {}
    if handoff["role"] == "development":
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
    work = select_work(handoff, design, repeated=repeated)
    if "must_preserve" in work:
        work["must_preserve"] = [_note(v) for v in work["must_preserve"]]
    handoff["work"] = work


async def worker_context(db, run, story=None, track=None):
    handoff = (run.input_scope or {}).get("_handoff") or {}
    cfg = handoff.get("specialist")
    if not cfg:
        return {}
    data = {"specialist": cfg, "work": handoff.get("work", {}),
            "quality_checks": handoff.get("quality_checks", {}),
            "rule_selection": (run.input_scope or {}).get("_rule_selection")}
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
    if not cfg.get("preflight") or req.outcome != "succeeded" or run.role not in ("development", "design", "code-review"):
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
    ctx = await worker_context(db, run)
    if run.role == "development" and cfg.get("rules"):
        selection = ctx.get("rule_selection") or {}
        triggered = (ctx.get("lint_scan") or {}).get("triggered_codes") or []
        if (not selection or selection.get("code_tree_sha") != original.get("code_tree_sha")
                or not set(triggered) <= set(selection.get("rule_codes", []))):
            raise DomainError("SPEC_SELECTION_STALE", "请在当前快照重新领取适用规则。")
    errors = specialist_errors(original, run.role, repos=track.change_repos or [], loaded=run.loaded_rule_codes or [],
        catalog=ctx["quality_checks"], exempted=ctx.get("exempted", []), open_codes=ctx.get("open_codes", []),
        changed=set(req.file_index), probes=req.evidence_probes)
    if errors:
        raise DomainError("RECEIPT_INCOMPLETE", "请由原角色补正回执。", {"errors": errors})
