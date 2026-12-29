"""Knowledge is explicit and scoped. Only registered evidence can supplement changed-file checks."""
import re
from sqlalchemy import select, or_

from spechub_content.quality import evidence_path, evidence_id
from spechub_server.models import ProjectCapability
from spechub_server.services.state_machine import DomainError


def allowed_scopes(user, story):
    scopes = []
    if story.project_id and user.has_perm("admin:projects"):
        scopes.extend(["repo", "project"])
    if user.role_code == "admin":
        scopes.append("company")
    return scopes


def register(db, story, track, report, row, user):
    spec = row.get("knowledge")
    if not spec:
        return
    if not isinstance(spec, dict) or spec.get("scope") not in allowed_scopes(user, story):
        raise DomainError("ROLE_FORBIDDEN", "共享项目依据需要平台配置权限，公司级需要系统管理员", status_code=403)
    if row["action"] not in ("covered", "valid", "false_positive"):
        raise DomainError("QUALITY_INVALID", "只有核实过的公共能力或项目规则可以共享")
    keys = ("rule_code", "condition", "basis", "file", "sha256")
    if any(not isinstance(spec.get(k), str) or not 1 <= len(spec[k].strip()) <= 400 for k in keys):
        raise DomainError("QUALITY_INVALID", "请填写规则、适用条件、依据、证据路径及文件 SHA256")
    clean = {k: spec[k].strip() for k in keys}
    for key in ("environment", "capability", "symbol"):
        if spec.get(key):
            if not isinstance(spec[key], str) or not re.fullmatch(r"[A-Za-z0-9_.$-]{1,96}", spec[key]):
                raise DomainError("QUALITY_INVALID", "环境、能力或符号标识格式不合法")
            clean[key] = spec[key]
    repo, scope = spec.get("repo"), spec["scope"]
    if (repo not in (track.change_repos or []) or not evidence_path(clean["file"])
            or not re.fullmatch(r"[a-f0-9]{64}", clean["sha256"])
            or type(spec.get("line")) is not int or spec["line"] < 1):
        raise DomainError("QUALITY_INVALID", "工程、相对路径、行号或文件 SHA256 无效")
    db.add(ProjectCapability(project_id=None if scope == "company" else story.project_id,
        scope=scope, repo=repo, gate_id=report.gate_id, issue_id=row["id"], approved_by=user.id,
        evidence=dict(clean, line=spec["line"], kind=row["action"])))


async def applicable(db, story, track):
    stmt = select(ProjectCapability).where(ProjectCapability.revoked_at.is_(None),
        or_(ProjectCapability.scope == "company", ProjectCapability.project_id == story.project_id)
    ).order_by(ProjectCapability.created_at.desc())
    entries = []
    for entry in await db.scalars(stmt):
        if entry.scope != "company" and (not story.project_id or story.project_id != entry.project_id):
            continue
        if entry.scope == "repo" and entry.repo not in (track.change_repos or []):
            continue
        entries.append(dict(entry.evidence, id=str(entry.id), scope=entry.scope,
                            repo=entry.repo if entry.scope == "repo" else None))
    return entries


def verified_paths(items, registered, probes, environment=""):
    paths = set()
    for item in items:
        rule = item.get("rule_code")
        for ref in item.get("evidence") or []:
            if not isinstance(ref, dict) or not isinstance(ref.get("file"), str):
                continue
            repo = ref.get("repo") or item.get("repo") or ""
            path, line = ref["file"], ref.get("line")
            proof = probes.get(evidence_id(repo, path, line, ref.get("symbol", item.get("symbol"))), {})
            if proof.get("status") != "located":
                continue
            for spec in registered:
                if spec.get("environment") and spec["environment"] != environment:
                    continue
                if spec.get("symbol") and spec["symbol"] != ref.get("symbol", item.get("symbol")):
                    continue
                if (rule == spec["rule_code"] and spec["file"] == proof.get("path") and spec["line"] == line
                        and spec["sha256"] == proof.get("sha256") and spec["repo"] in (None, proof.get("repo"))
                        and ref.get("capability_id") == spec["id"]):
                    paths.add((rule, path, line, spec["id"]))
    return paths


def candidates(output, probes, repos, environment):
    """Same-track leads only. Do not copy prose, snippets, or approval fields."""
    result = {}
    for field in ("capability_evidence", "implementation", "spec_compliance", "open_findings"):
        entries = output.get(field)
        if not isinstance(entries, list):
            continue
        for item in entries:
            if not isinstance(item, dict):
                continue
            refs = item.get("evidence") or [item]
            if not isinstance(refs, list):
                continue
            for ref in refs:
                if not isinstance(ref, dict):
                    continue
                file, line = ref.get("file"), ref.get("line")
                repo = ref.get("repo") or item.get("repo") or ""
                symbol = ref.get("symbol", item.get("symbol"))
                if not evidence_path(file) or type(line) is not int:
                    continue
                proof = probes.get(evidence_id(repo, file, line, symbol), {})
                repo, path = proof.get("repo"), proof.get("path")
                if (repo not in repos or not evidence_path(path) or proof.get("status") != "located"
                        or line != proof.get("line") or not re.fullmatch("[a-f0-9]{64}", str(proof.get("sha256")))):
                    continue
                capability = ref.get("capability")
                if capability not in ("log_encryption", "file_io", "template", "announcement"):
                    capability = next((kind for kind, pattern in (
                        ("log_encryption", "logback|logencrypt"), ("file_io", "upload|download|filestorage"),
                        ("template", "printtemplate|templateprint"), ("announcement", "announcement|notice")
                    ) if re.search(pattern, path, re.I)), None)
                env = ref.get("environment", environment)
                if not capability or env != environment:
                    continue
                entry = dict(repo=repo, file=path, line=line, capability=capability, environment=env,
                             sha256=proof["sha256"], local="candidate")
                if isinstance(symbol, str) and re.fullmatch(r"[a-zA-Z_$][\w.$]{0,95}", symbol):
                    entry["symbol"] = symbol
                result[repo, path, line, capability] = entry
                if len(result) == 12:
                    return list(result.values())
    return list(result.values())


async def recent_candidates(db, track, environment):
    from spechub_server.models import Run
    result = {}
    scopes = await db.scalars(select(Run.input_scope).where(
        Run.track_id == track.id, Run.status == "succeeded", Run.role.in_(("design", "development", "code-review"))
    ).order_by(Run.started_at.desc()).limit(8))
    for scope in scopes:
        for row in (scope or {}).get("_capability_candidates", []):
            if row["repo"] in (track.change_repos or []) and row["environment"] == environment:
                result.setdefault((row["repo"], row["file"], row["capability"]), row)
    return list(result.values())[:6]
