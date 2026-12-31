"""Role-specific references frozen at dispatch. Never copy whole receipts or client prompts."""
import re
from pathlib import PurePosixPath

from sqlalchemy import or_, select

from spechub_server.models import Artifact, Gate, Run
from spechub_server.services.quality_issue import previous, review_delta


# Keep rule and feature text intact. Mask credential values, not names of business features.
_CREDENTIAL = re.compile(
    r"""(?ix)rt_[\w-]{8,}|bearer\s+[^\s,;，；]+|
    (?:password|api[_-]?key|token|secret|密码|密钥)["']?
    (?:\s*(?:[=:：]|为|是)\s*|\s+(?=[a-z0-9_./+-]))
    (?:bearer\s+[^\s,;，；]+|"[^"]*"|'[^']*'|[^\s,;，；]+)"""
)


def _note(value):
    if not isinstance(value, str):
        return ""
    return _CREDENTIAL.sub("[敏感内容已省略]", value)


def _summary(value):
    text = _note(value)
    return text if len(text) <= 400 else text[:400] + "…（已截断，详见对应回执）"


def _issues(output):
    items = output.get("open_findings") or output.get("issues")
    if not isinstance(items, list):
        return []
    fields = ("id", "issue_id", "severity", "title", "file", "symbol", "suggestion", "acceptance")
    return [{k: _note(item[k]) for k in fields if isinstance(item.get(k), str)}
            for item in items[:12] if isinstance(item, dict)]


_GOALS = {
    "requirement": "整理需求原文、范围和待确认问题",
    "design": "依据确认范围设计实现并核实契约",
    "development": "按批准的设计和返工意见修改代码，提交规范自检证据",
    "code-review": "独立核对设计、实际代码变更和适用规范",
    "test-analysis": "冻结业务预期后独立核对当前代码，按派发集合提交静态证据",
    "delivery": "依据确认后的代码快照整理交付产物",
}


async def build_handoff(db, story, track, role, execution_id):
    independent = role in ("test-analysis", "code-review")
    snapshot = {name: {key: info[key] for key in ("base_commit", "diff_sha256")
                       if isinstance(info.get(key), str) and re.fullmatch("[a-fA-F0-9]{7,64}", info[key])}
                for name, info in (track.code_tree_sha or {}).items()
                if name in (track.change_repos or []) and isinstance(info, dict)}
    data = dict(schema_version=1, goal=_GOALS[role], story_key=story.story_key, track_key=track.track_key,
                execution_id=execution_id, role=role, stage=track.current_stage,
                req_snapshot_sha=story.req_snapshot_sha, design_snapshot_sha=track.design_snapshot_sha,
                contract_version=story.api_contract_version, spec_profile=track.stack_profile, track_type=track.track_type,
                workspace=dict(allowed_repos=track.change_repos, reference_repos=track.reference_repos,
                               branch=track.target_branch, git_bases=track.git_bases, start_snapshot=snapshot),
                artifacts=[], decisions=[], sources={})
    gates = await db.scalars(select(Gate).where(
        Gate.track_id == track.id, Gate.decision.is_not(None), Gate.status != "expired"
    ).order_by(Gate.decided_at.desc()))
    approved = {}
    seen = set()
    for gate in gates:
        if gate.gate_type in seen or (independent and gate.gate_type not in ("confirm_design_scope", "confirm_design")):
            continue
        seen.add(gate.gate_type)
        if role == "delivery" and gate.gate_type == "confirm_code" and gate.decision == "approve":
            payload = gate.payload or {}
            analysis = payload.get("test_analysis_summary") or {}
            data["delivery"] = {
                "approved_gate_id": str(gate.id),
                "approved_summary": _note(gate.summary),
                "review_stale": payload.get("is_review_stale"),
                "test": {k: analysis[k] for k in (
                    "status", "depth", "conclusion", "progress", "counts", "is_stale",
                    "report_artifact_id", "cases_artifact_id", "has_evidence_gap"
                ) if k in analysis},
            }
        if gate.decision == "approve":
            approved[gate.gate_type] = gate.decided_at
            if role in ("development", "code-review", "test-analysis") and gate.gate_type == "confirm_design":
                review = (gate.payload or {}).get("design_review")
                if review:
                    data["design_execution_id"] = review["execution_id"]
            if role in ("design", "code-review", "test-analysis") and gate.gate_type == "confirm_design_scope":
                from spechub_server.services.requirement_analysis import for_design
                review = (gate.payload or {}).get("requirement_review")
                if review:
                    data["requirement_analysis"] = await for_design(db, track, review)
        options = (gate.payload or {}).get("confirmed_options") or {}
        data["decisions"].append(dict(gate_id=str(gate.id), gate=gate.gate_type, decision=gate.decision,
                                      comment=_note(gate.comment), scope_notes=_note(options.get("scope_notes")),
                                      sha256=gate.payload_sha256))
    # Only published requirement/design references, never previous reports or receipts.
    refs = await db.execute(select(Artifact.id, Artifact.rel_path, Artifact.version, Artifact.sha256,
                                   Artifact.created_at).where(
        Artifact.story_id == story.id, or_(Artifact.track_id == track.id, Artifact.track_id.is_(None)),
        or_(Artifact.rel_path.like("01-requirement/%"), Artifact.rel_path.like("tracks/%/02-design/%"))
    ).order_by(Artifact.rel_path, Artifact.version.desc()))
    paths = set()
    for ref in refs:
        path = ref.rel_path
        if path.endswith("/02-design/design.html"):
            continue
        if path in paths or ".." in PurePosixPath(path).parts or "\\" in path:
            continue
        if not path.startswith(("01-requirement/", f"tracks/{track.track_key}/02-design/")):
            continue
        if (role == "test-analysis" and "/02-design/" in path
                and path.partition("/02-design/")[2].lower() not in (
                    "api_draft.json", "contract.json", "contract.md", "contract.yaml", "contract.yml",
                    "api_contract.json", "api_contract.md",
                    "openapi.json", "openapi.yaml", "swagger.json", "swagger.yaml")):
            continue
        design = "/02-design/" in path
        approved_at = approved.get("confirm_design" if design else "confirm_design_scope")
        if design and (not approved_at or ref.created_at > approved_at):
            continue
        paths.add(path)
        data["artifacts"].append(dict(artifact_id=str(ref.id), path=path, version=ref.version, sha256=ref.sha256,
                                      confirmed_at_gate=bool(approved_at and ref.created_at <= approved_at)))
    if role in ("development", "code-review", "delivery"):
        report = await previous(db, story, track)
        if report:
            if role == "code-review":
                # Never reveal other roles' judgements to the independent reviewer.
                delta = await review_delta(db, track)
                if delta is not None:
                    data["review_delta"] = delta
            else:
                apply_quality(data, report, role)
    if role == "code-review":
        dev = await db.scalar(select(Run).where(Run.track_id == track.id, Run.role == "development",
                              Run.status == "succeeded").order_by(Run.started_at.desc()).limit(1))
        proof = (dev.input_scope or {}).get("_tweak_review") if dev else None
        if proof:
            data.pop("review_delta", None)
            if proof["mode"] == "incremental" and (dev.output_json or {}).get("code_tree_sha") == track.code_tree_sha:
                data["review_delta"] = proof["files"]
    if independent or data.get("fixes"):
        return data
    roles = {
        "development": ["development", "code-review", "test-analysis"],
        "delivery": ["development", "code-review"],
    }.get(role, [role])
    for source in roles:
        runs = await db.scalars(select(Run).where(
            Run.track_id == track.id, Run.role == source, Run.status == "succeeded"
        ).order_by(Run.started_at.desc()))
        for run in runs:
            prior = (run.input_scope or {}).get("_handoff") or {}
            if not prior or prior.get("req_snapshot_sha") != story.req_snapshot_sha:
                continue
            if role in ("development", "delivery") and prior.get("design_snapshot_sha") != track.design_snapshot_sha:
                continue
            out = run.output_json or {}
            if out.get("outcome") == "need_human" and source != role:
                continue
            questions = out.get("questions") if isinstance(out.get("questions"), list) else []
            summary = dict(execution_id=run.execution_id, summary=_summary(out.get("summary")),
                           questions=[_note(x) for x in questions[:10] if isinstance(x, str)],
                           receipt=f"tracks/{track.track_key}/.receipts/{run.execution_id}.json")
            if source == "code-review":
                summary["items"] = _issues(out)
                summary["verdict"] = _note(out.get("review_conclusion"))
                paths = out.get("report_paths")
                if isinstance(paths, dict):
                    paths = list(paths.values())
                summary["report_paths"] = [
                    path for path in paths
                    if isinstance(path, str) and path.startswith(f"tracks/{track.track_key}/03-review/")
                    and ".." not in PurePosixPath(path).parts and "\\" not in path
                ][:12] if isinstance(paths, list) else []
            if source == "test-analysis":
                summary["mismatches"] = [r["id"] for r in ((run.input_scope or {}).get("_suite") or {}).get("rows", [])
                                         if r["status"] == "MISMATCH"]
                summary["result"] = f"tracks/{track.track_key}/03-test/{run.execution_id}/test-result.json"
            data["sources"][source] = summary
            break
    return data


def apply_quality(data, report, role):
    entries = []
    for item in report.snapshot["issues"]:
        decision = report.decisions.get(item["id"], {})
        action = decision.get("action", "open")
        if role == "development" and (action != "fix" or decision.get("gate_id") != str(report.gate_id)):
            continue
        entry = dict(id=item["id"], title=_note(item["title"]), action=action,
                     historical=item.get("historical", False), reason=_note(decision.get("reason")))
        if role == "development":
            entry["targets"] = [dict(origin="quality", source=_note(src["id"]), cases=src["case_ids"],
                                     acceptance=_note(src["acceptance"] or src["suggestion"]),
                                     locations=[{k: _note(ref.get(k)) for k in ("repo", "file", "line", "symbol")}
                                                for ref in src["evidence"]])
                                for src in item["sources"]]
        entries.append(entry)
    if role == "development" and entries:
        data["fixes"] = entries
    if role == "delivery" and (data.get("delivery") or {}).get("approved_gate_id") == str(report.gate_id):
        data["delivery"]["quality"] = dict(gate_id=str(report.gate_id), summary=report.summary,
            compile_status=_note(report.snapshot.get("compile_status")), executed_count=0,
            checks_without_evidence=report.snapshot["gaps"], issues=entries)
        if report.snapshot.get("test_followup"):
            data["delivery"]["quality"]["test_followup"] = report.snapshot["test_followup"]
