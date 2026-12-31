"""Bounded local checks. Never transmit source text."""
import hashlib
import re

from spechub_bridge.executors.git_exec import resolve_repo_path
from spechub_bridge.local_store import BridgeError
from spechub_content.quality import evidence_id, evidence_path


def probe(repo, path, line, symbol, roots, allowed, *, exact=False):
    if repo not in allowed or not evidence_path(repo) or "/" in repo or not evidence_path(path):
        return "unknown", None
    try:
        root = resolve_repo_path(repo, roots)[0].resolve()
        file = (root / path).resolve()
        if not file.is_relative_to(root) or not file.is_file() or file.stat().st_size > 2_000_000:
            return "unavailable", None
        raw = file.read_bytes()
        lines = raw.decode("utf-8").splitlines()
    except (OSError, UnicodeError, RuntimeError, ValueError, BridgeError):
        return "unavailable", None
    fingerprint = hashlib.sha256(raw).hexdigest()
    match = re.fullmatch(r"(\d{1,8})(?:[-–](\d{1,8}))?", str(line))
    if not match or not 1 <= int(match[1]) <= int(match[2] or match[1]) <= len(lines):
        return "unverified_line", fingerprint
    if exact:
        lines = lines[int(match[1])-1:int(match[1])]
    if symbol and not any(str(symbol) in text for text in lines):
        return "unverified_symbol", fingerprint
    return "located", fingerprint


def design_probes(obj, roots, allowed):
    from spechub_content.design import refs
    results = {}
    for key, ref in refs(obj):
        if key not in results and len(results) < 300:
            status, sha = probe(ref.repo, ref.file, ref.line, ref.symbol, roots, allowed, exact=True)
            results[key] = dict(status=status, sha256=sha, repo=ref.repo, path=ref.file, line=ref.line)
    return results


def check_evidence(data, roots, allowed):
    results = {}
    for field in ("implementation", "spec_compliance", "open_findings", "sql_open_findings", "quality_verifications", "capability_evidence"):
        rows = data.get(field)
        if not isinstance(rows, list):
            continue
        for item in rows:
            if not isinstance(item, dict):
                continue
            refs = item.get("evidence") or [item]
            if not isinstance(refs, list):
                continue
            for e in refs:
                if not isinstance(e, dict) or not isinstance(e.get("file"), str):
                    continue
                file = e["file"]
                repo = e.get("repo") or item.get("repo") or ""
                path = file
                if file.partition("/")[0] in allowed:
                    prefix, _, path = file.partition("/")
                    if repo and repo != prefix:
                        continue
                    repo = prefix
                elif not repo and len(allowed) == 1:
                    repo = allowed[0]
                line = e.get("line", e.get("lines"))
                symbol = e.get("symbol", item.get("symbol"))
                key = evidence_id(e.get("repo") or item.get("repo") or "", file, line, symbol)
                if key not in results and len(results) < 300:
                    status, sha = probe(repo, path, line, symbol, roots, allowed)
                    results[key] = dict(status=status, sha256=sha, repo=repo, path=path, line=line)
    return results


def delta_index(snapshot):
    """Index existing diff sections and untracked text. Unknown files always require review."""
    result = {}
    for repo in snapshot["snapshots"]:
        sections = re.split(r"(?m)(?=^diff --git )", repo["diff_text"])
        tracked = {}
        for section in sections:
            match = re.match(r"diff --git a/\S+ b/(\S+)\n", section)
            if match:
                tracked[match[1]] = section
        for file in repo["changed_files"]:
            text = repo.get("untracked_texts", {}).get(file, tracked.get(file))
            result[repo["repo"] + "/" + file] = hashlib.sha256(text.encode()).hexdigest() if text is not None else None
    return result


def java_layout_index(snapshot, roots):
    """Only prove simple indentation, blank line and standalone // edits. No code leaves Bridge."""
    result = {}
    for row in snapshot["snapshots"]:
        root = resolve_repo_path(row["repo"], roots)[0].resolve()
        for name in row["changed_files"]:
            if not name.endswith(".java"):
                continue
            try:
                src = root / name
                if src.is_symlink() or not src.resolve().is_relative_to(root) or src.stat().st_size > 2_000_000:
                    continue
                text = src.read_text(encoding="utf-8")
                if '"""' in text or "\\u" in text or "\x00" in text:
                    continue
                lines = []
                for line in text.split("\n"):
                    line = line.strip(" \t")
                    if not line or (line.startswith("//") and "/*" not in line and "*/" not in line):
                        continue
                    lines.append(line)
                if lines:
                    material = [src.stat().st_mode, *lines]
                    result[row["repo"] + "/" + name] = hashlib.sha256(repr(material).encode()).hexdigest()
            except (OSError, UnicodeError, RuntimeError):
                continue
    return result


def applicable_local(specs, roots, repos, environment="", *, include_stale=False):
    result = []
    for spec in specs:
        for repo in repos:
            if spec["repo"] not in (None, repo):
                continue
            if spec.get("environment") and environment != spec["environment"]:
                continue
            status, sha = probe(repo, spec["file"], spec["line"], spec.get("symbol"), roots, repos)
            if (status, sha) == ("located", spec["sha256"]):
                result.append(dict(spec, repo=repo, local="candidate" if spec.get("local") == "candidate" else "verified"))
            elif include_stale:
                result.append(dict(repo=repo, file=spec["file"], line=spec["line"], local="recheck"))
    return result
