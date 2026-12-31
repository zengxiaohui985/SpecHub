"""Materialize server references under the current workspace, without credentials."""
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from spechub_bridge.executors.git_exec import _parse_diff_git_b_path, _run_git, build_review_snapshot, resolve_repo_path
from spechub_bridge.local_store import BridgeError
from spechub_bridge.quality import applicable_local
from spechub_content.receipts import ReceiptError, parse_receipt


def in_workspace(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("workspace boundary")
    return path


def write_json(target, obj):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, mode="w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(f.name, target)


def delivery_index(handoff, code_roots, extra_noise):
    """Provide paths and line references only. Do not copy diff lines or config values."""
    workspace = handoff["workspace"]
    snapshot = build_review_snapshot(git_bases=workspace.get("git_bases"), repos=workspace["allowed_repos"] or [], code_roots=code_roots,
                                     extra_noise=extra_noise, include_actions=True, include_untracked_texts=True)
    approved = workspace.get("start_snapshot")
    return dict(execution_id=handoff["execution_id"], approved=handoff["delivery"],
                contract_version=handoff["contract_version"], sources=handoff["sources"],
                aggregate_code_sha256=snapshot["aggregate_code_sha256"],
                matches_approval=approved == snapshot["code_tree_sha"],
                branches=workspace["branches"], files=delivery_files(snapshot))


def delivery_files(snapshot):
    def mark(item, line, number):
        for tag, markers in (("config", ("@Value", "@ConfigurationProperties", "System.getenv", "process.env.", "import.meta.env.")),
                             ("api", ("@RequestMapping", "@GetMapping", "@PostMapping", "@PutMapping", "@DeleteMapping", "@PatchMapping"))):
            for marker in markers:
                if marker in line:
                    if tag not in item["tags"]:
                        item["tags"].append(tag)
                    item.setdefault("markers", {}).setdefault(marker, []).append(number)

    files = []
    for repo in snapshot["snapshots"]:
        entries = {}
        untracked = set(repo["untracked_files"])
        for path in repo["changed_files"]:
            tags = []
            if path.lower().endswith((".yml", ".yaml", ".properties")) or Path(path).name.startswith(".env"):
                tags.append("config")
            if re.search(r"(controller|router|routes|dto|/api/)", path, re.I):
                tags.append("api")
            entries[path] = dict(repo=repo["repo"], path=path, untracked=path in untracked, tags=tags,
                                 action=repo["file_actions"][path])
            for number, line in enumerate(repo["untracked_texts"].get(path, "").splitlines(), 1):
                mark(entries[path], line, number)
        item = None
        line_no = None
        for line in repo["diff_text"].splitlines():
            if line.startswith("diff --git "):
                item = entries.get(_parse_diff_git_b_path(line))
                line_no = None
            elif line.startswith("@@ "):
                match = re.match(r"@@ -[0-9,]+ \+(\d+)", line)
                line_no = int(match[1]) if match else None
            elif line_no is not None and line.startswith(("+", " ")):
                if item and line.startswith("+"):
                    mark(item, line, line_no)
                line_no += 1
        files.extend(entries.values())
    return files


def knowledge_paths(root, repos):
    if not root:
        return []
    base = Path(root).expanduser().resolve()
    paths = ["INDEX.md", "components/INDEX.md", "experiences/README.md"]
    for repo in repos:
        if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", repo):
            paths.extend(f"projects/{repo}/{name}.md" for name in ("INDEX", "README"))
    return [p for p in paths if (base / p).resolve().is_relative_to(base) and (base / p).is_file()][:8]


def materialize(data, root, code_roots, extra_noise=None, knowledge_root=""):
    handoff = data.pop("handoff", None)
    if not handoff:
        return
    try:
        contract = handoff.get("specialist") or {}
        environment = contract.get("environment", "")
        if contract.get("knowledge") and handoff["role"] in ("design", "development", "requirement"):
            handoff["knowledge_paths"] = knowledge_paths(knowledge_root, handoff["workspace"]["allowed_repos"] or [])
        if "capability_candidates" in handoff:
            handoff["capability_candidates"] = applicable_local(
                handoff["capability_candidates"], code_roots, handoff["workspace"]["allowed_repos"] or [],
                environment, include_stale=True)
        if "capabilities" in handoff:
            handoff["capabilities"] = applicable_local(handoff["capabilities"], code_roots,
                                                      handoff["workspace"]["allowed_repos"] or [],
                                                      environment, include_stale=contract.get("knowledge", False))
            if contract.get("knowledge"):
                tags = (handoff.get("work") or {}).get("risk_tags", [])
                handoff["capabilities"].sort(key=lambda row: (
                    row["local"] != "verified", row.get("capability") not in tags))
                handoff["capabilities"] = handoff["capabilities"][:8]
        for ref in handoff["artifacts"]:
            file = in_workspace(root, ref["path"])
            ref["local"] = "missing"
            if file.is_file():
                ref["local"] = "verified" if hashlib.sha256(file.read_bytes()).hexdigest() == ref["sha256"] else "stale"
        for source in handoff.get("sources", {}).values():
            source["receipt_available"] = in_workspace(root, source["receipt"]).is_file()
        workspace = handoff["workspace"]
        checks = workspace["branches"] = {}
        for repo in workspace["allowed_repos"] or []:
            try:
                path, _ = resolve_repo_path(repo, code_roots)
                raw = _run_git(path, ["branch", "--show-current"])
                if not isinstance(raw, str):
                    raise BridgeError("GIT_OUTPUT_MISSING", "无法读取本地分支")
                branch = raw.strip()
                checks[repo] = {"actual": branch, "matches": bool(branch and branch == workspace["branch"])}
            except (BridgeError, OSError) as exc:
                checks[repo] = {"actual": None, "matches": False,
                                "error": getattr(exc, "code", "GIT_READ_FAILED")}
        rel = f"tracks/{handoff['track_key']}/context/{handoff['execution_id']}/handoff.json"
        target = in_workspace(root, rel)
        if handoff.get("role") == "delivery" and handoff.get("delivery"):
            try:
                index = delivery_index(handoff, code_roots, extra_noise)
                index_rel = str(Path(rel).with_name("delivery-context.json"))
                write_json(in_workspace(root, index_rel), index)
                handoff["delivery_context"] = dict(path=index_rel, matches_approval=index["matches_approval"])
            except (BridgeError, OSError, ValueError, RuntimeError):
                handoff["delivery_context"] = {"warning": "当前交付索引不可用，须重新核对授权和完整快照。"}
        write_json(target, handoff)
        data.update(handoff_rel_path=rel, handoff_status="ready")
    except (ValueError, OSError, RuntimeError, BridgeError):
        # Dispatch is already committed. Return the same references, never dispatch twice.
        data.update(handoff_status="inline", handoff=handoff,
                    handoff_warning="交接文件不可用，请使用随附索引并复核原始引用，禁止重派。")


def receipt(root, track_key, active, run_id, execution_id, outcome=None, *, track_id=None):
    if active.get("run_id") != run_id or active.get("execution_id") != execution_id:
        raise BridgeError("RECEIPT_MISMATCH", "仅可按当前在途执行读取回执。")
    try:
        file = in_workspace(root, f"tracks/{track_key}/.receipts/{execution_id}.json")
        obj = parse_receipt(file.read_text(encoding="utf-8"), execution_id=execution_id,
                            run_id=run_id, role=active["role"], track_id=track_id)
    except ReceiptError as exc:
        raise BridgeError(exc.code, str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise BridgeError("RECEIPT_UNAVAILABLE", "本轮回执不存在或无效，请核对后重试。") from exc
    if outcome is not None and obj["outcome"] != outcome:
        raise BridgeError("RECEIPT_MISMATCH", "回执与本轮执行或 outcome 不一致。")
    return obj
