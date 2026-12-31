"""Local Git executor (`repo_root`, `git_prepare_branch`, `git_review_snapshot`, `git_commit_push`).

Preserves battle-tested timeout process-group isolation and generated-noise filtering.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import shlex
from pathlib import Path
from typing import Any

from spechub_bridge.executors import repo_discovery
from spechub_bridge.executors.git_process import GitCommandFailed, run_git as _run_git
from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_content.repo_identity import display_remote, origin_id

_PROTECTED_BRANCHES = {"master", "main", "prod", "production", "release"}
_GENERATED_NOISE_PREFIXES = (
    "target/",
    "build/",
    ".gradle/",
    ".idea/",
    "node_modules/",
    "dist/",
    "__pycache__/",
    ".workbuddy/",
    ".workbuddy-ai/",
)
_GENERATED_NOISE_BASENAMES = (".flattened-pom.xml",)


def development_branch(story: dict[str, Any]) -> str:
    """Derive a portable branch from the registered story, never model text."""
    key = str(story.get("story_key") or "").removeprefix("SH-")
    ref = str(story.get("external_ref") or "").strip()
    number = ref if story.get("external_source") == "zentao" and re.fullmatch(r"[0-9]+", ref) else key
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", number):
        raise BridgeError("INVALID_STORY_KEY", "需求编号无效，无法生成开发分支。")
    title = str(story.get("title") or "").strip()
    title = re.sub(rf"^(?:SH-|story_|#)?{re.escape(number)}(?:[\s_：:-]+|$)", "", title, flags=re.I)
    title = re.sub(r"[^\w.\-【】（）、，]+|\.{2,}", "-", title).strip("._-")
    prefix = f"story_{number}_"
    # Track.target_branch is 128 characters. Leave room for ref lock suffixes on disk.
    title = title[:128 - len(prefix)].encode("utf-8")[:220 - len(prefix)].decode("utf-8", "ignore")
    title = title.rstrip("._-")
    if not title or title == f"需求-{number}":
        raise BridgeError("STORY_TITLE_REQUIRED", "请补全需求标题后再建分支，禁止用临时简称代替。")
    name = prefix + title
    return name[:-5] + "-lock" if name.lower().endswith(".lock") else name


def _strip_dot_slash(raw: str) -> str:
    norm = raw.strip().strip('"').replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _is_noise_path(rel: str, extra_patterns: list[str] | None = None) -> bool:
    norm = _strip_dot_slash(rel)
    if not norm:
        return False
    parts = norm.split("/")
    base = parts[-1]
    if base in _GENERATED_NOISE_BASENAMES:
        return True
    for p in _GENERATED_NOISE_PREFIXES:
        seg = p.rstrip("/")
        if norm == seg or norm.startswith(p) or seg in parts[:-1]:
            return True
    for ep in extra_patterns or ():
        clean = _strip_dot_slash(ep)
        if not clean:
            continue
        if clean.endswith("/"):
            seg = clean.rstrip("/")
            if norm == seg or norm.startswith(clean) or seg in parts[:-1]:
                return True
            continue
        if (
            base == clean
            or norm == clean
            or norm.startswith(clean + "/")
            or fnmatch.fnmatch(norm, clean)
            or fnmatch.fnmatch(base, clean)
        ):
            return True
    return False


def _parse_diff_git_b_path(line: str) -> str:
    """Extract target `b/<path>` from a `diff --git ...` header (handles spaces & quoted paths)."""
    rest = line[len("diff --git ") :].strip()
    if not rest:
        return ""
    if '"' in rest:
        try:
            toks = shlex.split(rest)
            if len(toks) >= 2 and toks[-1].startswith("b/"):
                return toks[-1][2:]
        except ValueError:
            pass
    if " b/" in rest:
        _, b_part = rest.rsplit(" b/", 1)
        return b_part.strip().strip('"')
    tokens = rest.split()
    return tokens[-1][2:] if len(tokens) >= 2 and tokens[-1].startswith("b/") else ""


def _filter_unified_diff(diff_text: str, extra_patterns: list[str] | None = None) -> str:
    """Drop `diff --git` sections whose target path matches `_is_noise_path`."""
    if not diff_text:
        return ""
    out: list[str] = []
    skip = False
    for line in diff_text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            b_path = _parse_diff_git_b_path(line)
            skip = bool(b_path and _is_noise_path(b_path, extra_patterns))
        if not skip:
            out.append(line)
    return "".join(out)


def _default_base_ref(repo_dir: Path) -> str | None:
    for cand in ("origin/master", "origin/main", "master", "main"):
        try:
            _run_git(repo_dir, ["rev-parse", "--verify", "--quiet", cand])
            return cand
        except GitCommandFailed:
            continue
    return None


def _ahead_behind(repo_dir: Path, base_ref: str) -> tuple[int, int]:
    try:
        out = _run_git(repo_dir, ["rev-list", "--left-right", "--count", f"{base_ref}...HEAD"]).strip()
        parts = out.split()
        if len(parts) == 2:
            return int(parts[1]), int(parts[0])  # (ahead, behind)
    except (GitCommandFailed, ValueError):
        pass
    return 0, 0


def _porcelain_dirty_lines(repo_dir: Path, extra_patterns: list[str] | None = None) -> list[str]:
    out: list[str] = []
    for ln in _run_git(repo_dir, ["--no-optional-locks", "status", "--porcelain", "-uall"]).splitlines():
        if len(ln) < 4:
            continue
        path_part = ln[3:].strip()
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1].strip()
        if not _is_noise_path(path_part, extra_patterns):
            out.append(ln)
    return out


def _validate_branch_base(
    repo_dir: Path,
    repo_name: str,
    branch_ref: str,
    expected_base: str,
    *,
    allow_ahead: bool,
) -> None:
    """Verify `branch_ref` is cleanly anchored on `expected_base` (catches both stale & contaminated feature bases)."""
    try:
        base_sha = _run_git(repo_dir, ["rev-parse", "--verify", expected_base]).strip()
        mb_sha = _run_git(repo_dir, ["merge-base", branch_ref, expected_base]).strip()
    except GitCommandFailed:
        raise BridgeError(
            "INVALID_BASE_REF",
            f"指定的基线引用 '{expected_base}' 在仓库 {repo_name} 中不存在。",
        ) from None
    if mb_sha != base_sha:
        raise BridgeError(
            "BRANCH_BASE_MISMATCH",
            f"仓库 {repo_name} 分支 {branch_ref} 的基线 ({mb_sha[:8]}) 与指定基线 {expected_base} ({base_sha[:8]}) 不一致，"
            "拒绝静默忽略 base_ref。请先由人工处理基线差异后再继续（严禁自动 reset --hard）。",
            details={"repo": repo_name, "branch": branch_ref, "merge_base": mb_sha, "expected_base": base_sha},
        )
    if not allow_ahead:
        ahead_raw = _run_git(repo_dir, ["rev-list", "--count", f"{base_sha}..{branch_ref}"]).strip()
        ahead_cnt = int(ahead_raw) if ahead_raw.isdigit() else 0
        if ahead_cnt > 0:
            extra_commits = [
                ln.strip()
                for ln in _run_git(repo_dir, ["log", "--oneline", "-n", "5", f"{base_sha}..{branch_ref}"]).splitlines()
                if ln.strip()
            ]
            raise BridgeError(
                "BRANCH_BASE_CONTAMINATED",
                f"仓库 {repo_name} 首次绑定分支 {branch_ref} 时检测到领先基线 {expected_base} ({base_sha[:8]}) {ahead_cnt} 个提交，"
                f"疑似从其他特性分支切出并带入无关提交（{'; '.join(extra_commits[:3])}）。请从干净基线重新切分支或由人工确认。",
                details={
                    "repo": repo_name,
                    "branch": branch_ref,
                    "expected_base": expected_base,
                    "base_sha": base_sha,
                    "ahead_commits": ahead_cnt,
                    "extra_commits": extra_commits,
                },
            )


def resolve_repo_path(
    repo_name: str,
    code_roots: list[str],
    expected_git_url: str | None = None,
) -> tuple[Path, str]:
    return _select_repo(repo_name, repo_discovery.discover(code_roots), expected_git_url)


def _select_repo(name: str, index: repo_discovery.RepoIndex, expected_git_url: str | None = None) -> tuple[Path, str]:
    paths = repo_discovery.candidates(name, index)
    if not paths:
        raise BridgeError("REPO_NOT_FOUND", f"在已配置的代码根目录及子目录中未找到 Git 仓库 '{name}'。"
                          "请核实仓库目录名和 code_roots。")
    expected = (origin_id(expected_git_url) if expected_git_url
                else (repo_discovery.project_origins.get() or {}).get(name))
    matches = []
    for path in paths:
        try:
            remote = _run_git(path, ["remote", "get-url", "origin"]).strip()
        except GitCommandFailed:
            # Local evidence lookup does not require a configured remote.
            # A registered origin still has to match. Timeouts and decoding
            # failures propagate, and branch preparation checks remotes again.
            remote = ""
        if expected is None or (expected and origin_id(remote) == expected):
            matches.append((path, remote))
    if not matches:
        raise BridgeError("REPO_REMOTE_MISMATCH", f"仓库 {name} 没有与项目登记地址匹配的 origin。")
    if len(matches) > 1:
        # An explicit repository root is a developer's local selection among clones.
        exact = [row for row in matches if row[0] in index.roots]
        if len(exact) == 1:
            return exact[0]
        raise BridgeError("REPO_AMBIGUOUS", f"找到多个同名仓库 {name}，请核对 origin，"
                          "或在 code_roots 中明确指定其中一个仓库的完整目录。",
                          details={"candidates": [str(p) for p, _ in matches]})
    return matches[0]


def _has_origin(repo_dir: Path) -> bool:
    return "origin" in _run_git(repo_dir, ["remote"]).splitlines()


def inspect_repos_root(
    code_roots: list[str],
    workspace_root: str,
    store: LocalBridgeStore,
    repo_names: list[str] | None = None,
    repos_registry: dict[str, str] | None = None,
    extra_noise: list[str] | None = None,
) -> dict[str, Any]:
    resolved: dict[str, Any] = {}
    index = repo_discovery.discover(code_roots)
    targets = repo_names or sorted(name.name for name in index.repos)
    for name in dict.fromkeys(targets):
        try:
            path, remote = _select_repo(name, index, (repos_registry or {}).get(name))
            branch = _run_git(path, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
            head_commit = _run_git(path, ["rev-parse", "--short=8", "HEAD"]).strip()
            status_lines = _porcelain_dirty_lines(path, extra_noise)
            default_base = _default_base_ref(path)
            ahead, behind = _ahead_behind(path, default_base) if default_base else (0, 0)
            lock = store.get_repo_lock(path)
            entry: dict[str, Any] = {
                "path": str(path),
                "remote_url": display_remote(remote),
                "current_branch": branch,
                "head_commit": head_commit,
                "default_base": default_base,
                "ahead_of_base": ahead,
                "behind_base": behind,
                "clean": len(status_lines) == 0,
                "dirty_files": status_lines[:10],
                "local_locked_by": lock,
            }
            if default_base and ahead > 0 and branch not in _PROTECTED_BRANCHES:
                entry["base_warning"] = (
                    f"当前分支 {branch} 相对 {default_base} 领先 {ahead} 个提交；新起需求切分支请确认是否从 {default_base} 切出以防混入其他需求提交。"
                )
            resolved[name] = entry
        except BridgeError as exc:
            resolved[name] = {"error": exc.code, "message": exc.message, **exc.details}

    return {
        "workspace_root": str(Path(workspace_root).expanduser().resolve()),
        "code_roots": [str(Path(r).expanduser().resolve()) for r in code_roots],
        "resolved_repos": resolved,
    }


def prepare_clean_branches(
    *,
    change_repos: list[str],
    code_roots: list[str],
    branch_name: str,
    base_ref: str | None,
    story_key: str,
    track_id: str,
    existing_target_branch: str | None,
    store: LocalBridgeStore,
    extra_noise: list[str] | None = None,
    allow_rename: bool = False,
    preview: bool = False,
    git_bases: dict[str, str] | None = None,
) -> dict[str, Any]:
    branch_name = branch_name.strip()
    explicit_base = (base_ref or "").strip() or None
    if explicit_base and explicit_base.startswith("-"):
        raise BridgeError("INVALID_BASE_REF", "基线引用不能以短横线开头。")
    if not branch_name or branch_name.startswith("-") or branch_name in _PROTECTED_BRANCHES:
        raise BridgeError("INVALID_BRANCH_NAME", f"禁止直接使用保护分支作为开发分支: {branch_name}")
    if not change_repos:
        raise BridgeError("EMPTY_CHANGE_REPOS", "当前 Track 尚未确认可修改仓库范围 (change_repos)。")
    if existing_target_branch and branch_name != existing_target_branch and not allow_rename:
        raise BridgeError(
            "BRANCH_NAME_MISMATCH",
            f"当前 Track 已绑定分支 '{existing_target_branch}'，禁止擅自改用新分支名 '{branch_name}'。"
            "请复用原分支名；微调阶段若本分支已有未提交改动，无需重复调用 git_prepare_branch。",
            details={"existing_target_branch": existing_target_branch, "requested_branch": branch_name},
        )

    repo_paths = [resolve_repo_path(r, code_roots)[0] for r in change_repos]

    # 1. Perform ALL read-only validations BEFORE acquiring/updating local locks (never leak or clobber locks!)
    plan: list[dict[str, Any]] = []
    for r_name, r_path in zip(change_repos, repo_paths):
        cur_branch = _run_git(r_path, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
        pinned = _pinned_base(git_bases, r_name)
        if pinned and explicit_base and explicit_base != pinned:
            # A named ref may have moved. Never change the pinned revision.
            _validate_branch_base(r_path, r_name, explicit_base, pinned, allow_ahead=True)
        resolved_base = pinned or explicit_base or _default_base_ref(r_path)
        if allow_rename and existing_target_branch and existing_target_branch != branch_name:
            owner = store.get_repo_lock(r_path) or {}
            if (owner.get("track_id") != track_id or existing_target_branch in _PROTECTED_BRANCHES
                    or cur_branch not in {existing_target_branch, branch_name} or not pinned):
                raise BridgeError("BRANCH_MISMATCH", f"{r_name} 改名须持有原任务锁、基线并位于原分支或规范分支。")
            _validate_branch_base(r_path, r_name, "HEAD", pinned, allow_ahead=True)
            other = branch_name if cur_branch == existing_target_branch else existing_target_branch
            if _run_git(r_path, ["branch", "--list", other]).strip():
                raise BridgeError("BRANCH_NAME_CONFLICT", f"{r_name} 新旧分支同时存在，禁止覆盖。")
            if _has_origin(r_path) and _run_git(r_path, ["ls-remote", "--heads", "origin", branch_name]).strip():
                raise BridgeError("REMOTE_BRANCH_EXISTS", f"{r_name} 远端已存在目标分支，禁止覆盖。")
            plan.append(dict(repo=r_name, path=r_path, action="rename" if cur_branch != branch_name else "reuse",
                             start_pt=pinned))
            continue

        if cur_branch == branch_name and existing_target_branch == branch_name:
            if pinned or explicit_base:
                _validate_branch_base(r_path, r_name, "HEAD", resolved_base, allow_ahead=True)
            plan.append({"repo": r_name, "path": r_path, "action": "reuse", "start_pt": resolved_base})
            continue

        dirty = _porcelain_dirty_lines(r_path, extra_noise)
        if dirty:
            raise BridgeError(
                "DIRTY_WORKING_TREE",
                f"仓库 {r_name} 存在未提交的本地改动，拒绝自动切分支以防丢失代码: {dirty[:5]}",
                details={"repo": r_name, "dirty_files": dirty[:10]},
            )

        if not preview and _has_origin(r_path) and existing_target_branch != branch_name:
            ls_out = _run_git(r_path, ["ls-remote", "--heads", "origin", branch_name]).strip()
            if ls_out:
                raise BridgeError("REMOTE_BRANCH_EXISTS", f"远端仓库 {r_name} 已存在同名分支 {branch_name}，请更换分支名防撞车。")

        local_branches = [b.strip() for b in _run_git(r_path, ["branch", "--format=%(refname:short)"]).splitlines()]
        if branch_name in local_branches:
            check_base = resolved_base
            if check_base:
                _validate_branch_base(
                    r_path,
                    r_name,
                    branch_name,
                    check_base,
                    allow_ahead=(existing_target_branch == branch_name),
                )
            plan.append({"repo": r_name, "path": r_path, "action": "checkout", "start_pt": resolved_base})
        else:
            start_pt = resolved_base or "HEAD"
            if start_pt != "HEAD":
                try:
                    _run_git(r_path, ["rev-parse", "--verify", start_pt])
                except GitCommandFailed:
                    raise BridgeError(
                        "INVALID_BASE_REF",
                        f"指定的基线引用 '{start_pt}' 在仓库 {r_name} 中不存在。",
                    ) from None
            warn = None
            if not resolved_base:
                warn = f"仓库 {r_name} 未找到 origin/master、origin/main、master 或 main，已回退从 HEAD 切分支。"
            plan.append({"repo": r_name, "path": r_path, "action": "create", "start_pt": start_pt, "warning": warn})

    for item in plan:
        if item["action"] == "create" or (existing_target_branch and not git_bases and explicit_base):
            item["start_sha"] = _run_git(item["path"], ["rev-parse", "--verify",
                "--end-of-options", item["start_pt"] + "^{commit}"]).strip()
    if preview:
        return {"target_branch": branch_name, "repos": [
            dict(repo=item["repo"], action=item["action"], base=item.get("start_sha") or item["start_pt"])
            for item in plan]}
    # 2. Only acquire/update local lock once every repo passed pre-flight checks
    renaming = allow_rename and existing_target_branch and existing_target_branch != branch_name
    lock_branch = existing_target_branch if renaming else branch_name
    newly_locked = set(store.acquire_repo_locks(repo_paths, story_key, track_id, lock_branch))

    results = []
    warnings: list[str] = []
    completed_paths: set[str] = set()
    try:
        for item in plan:
            r_name = item["repo"]
            r_path = item["path"]
            action = item["action"]
            norm_path = str(r_path.resolve())
            if action != "reuse":
                if action == "rename":
                    command = ["branch", "-m", existing_target_branch, branch_name]
                elif action == "checkout":
                    command = ["checkout", branch_name]
                else:
                    command = ["checkout", "-b", branch_name, item["start_sha"]]
                try:
                    _run_git(r_path, command)
                except BridgeError as exc:
                    if exc.code in {"GIT_TIMEOUT", "GIT_OUTPUT_MISSING", "GIT_OUTPUT_DECODE_FAILED"}:
                        # Checkout may already have changed HEAD. Do not expose the
                        # worktree to another track before its owner verifies it.
                        completed_paths.add(norm_path)
                        exc.details["lock_retained"] = True
                    raise
            completed_paths.add(norm_path)
            if _run_git(r_path, ["branch", "--show-current"]).strip() != branch_name:
                raise BridgeError("BRANCH_MISMATCH", f"{r_name} 分支准备后核验失败。")
            if renaming:
                store.acquire_repo_locks([r_path], story_key, track_id, branch_name)
            base_commit = (git_bases or {}).get(r_name) or item.get("start_sha") or _run_git(
                r_path, ["rev-parse", "HEAD"]).strip()
            if item.get("warning"):
                warnings.append(item["warning"])
            results.append({"repo": r_name, "branch": branch_name, "base_commit": base_commit,
                            "reused": action == "reuse", "base_ref": item["start_pt"]})
    except Exception:
        # Release ONLY newly acquired locks for repos that did NOT complete checkout (never touch pre-existing locks or reset worktrees!)
        unmodified_new = sorted(newly_locked - completed_paths)
        if unmodified_new:
            store.release_specific_repo_locks(unmodified_new, track_id)
        raise

    res_out: dict[str, Any] = {"target_branch": branch_name, "repos": results}
    if warnings:
        res_out["warnings"] = warnings
    return res_out


_MAX_UNTRACKED_TEXT_BYTES = 256 * 1024


def _pinned_base(bases: dict[str, str] | None, repo: str) -> str | None:
    if bases is None:
        return None
    sha = bases.get(repo)
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha):
        raise BridgeError("GIT_BASE_MISSING", f"{repo} 缺少锁定的完整基线，禁止回退到默认分支。")
    return sha


def build_review_snapshot(
    *,
    repos: list[str],
    code_roots: list[str],
    base_branch_hint: str = "HEAD",
    git_bases: dict[str, str] | None = None,
    extra_noise: list[str] | None = None,
    include_untracked_texts: bool = False,
    include_actions: bool = False,
) -> dict[str, Any]:
    """Read-only snapshot + cryptographic `code_tree_sha` fingerprint (raw diff NEVER leaves local machine!)."""
    code_tree_sha: dict[str, dict[str, str]] = {}
    snapshots: list[dict[str, Any]] = []

    for r_name in repos:
        r_path, _ = resolve_repo_path(r_name, code_roots)
        branch = _run_git(r_path, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
        merge_base = _pinned_base(git_bases, r_name)
        if merge_base:
            _validate_branch_base(r_path, r_name, "HEAD", merge_base, allow_ahead=True)
        else:
            merge_base = _resolve_merge_base(r_path, base_branch_hint)

        raw_diff = _run_git(r_path, ["diff", "--unified=3", merge_base])
        diff_committed_and_work = _filter_unified_diff(raw_diff, extra_noise)
        raw_untracked = _run_git(r_path, ["ls-files", "--others", "--exclude-standard"]).splitlines()
        untracked: list[str] = []
        untracked_blobs: list[str] = []
        untracked_texts: dict[str, str] = {}
        unreadable_untracked: list[str] = []
        for raw_rel in raw_untracked:
            f_rel = raw_rel.strip().strip('"')
            if f_rel and not _is_noise_path(f_rel, extra_noise):
                untracked.append(f_rel)
                fp = r_path / f_rel
                if fp.is_file():
                    raw_bytes = fp.read_bytes()
                    untracked_blobs.append(f"UNTRACKED:{f_rel}:{hashlib.sha256(raw_bytes).hexdigest()}")
                    if include_untracked_texts:
                        if len(raw_bytes) > _MAX_UNTRACKED_TEXT_BYTES or b"\x00" in raw_bytes:
                            unreadable_untracked.append(f_rel)
                        else:
                            try:
                                untracked_texts[f_rel] = raw_bytes.decode("utf-8")
                            except UnicodeDecodeError:
                                unreadable_untracked.append(f_rel)
                elif include_untracked_texts:
                    unreadable_untracked.append(f_rel)

        changed_files = [
            f.strip()
            for f in _run_git(r_path, ["diff", "--name-only", merge_base]).splitlines()
            if f.strip() and not _is_noise_path(f.strip(), extra_noise)
        ]
        all_changed = list(dict.fromkeys([*changed_files, *untracked]))

        combined_fingerprint_material = diff_committed_and_work + "\n" + "\n".join(sorted(untracked_blobs))
        diff_sha = hashlib.sha256(combined_fingerprint_material.encode("utf-8")).hexdigest()
        code_tree_sha[r_name] = {"base_commit": merge_base, "diff_sha256": diff_sha}

        snap_entry: dict[str, Any] = {
            "repo": r_name,
            "branch": branch,
            "base_commit": merge_base,
            "changed_files": all_changed,
            "untracked_files": untracked,
            "diff_text": diff_committed_and_work,
        }
        if include_actions:
            # Ask Git for status rather than inferring a deletion from an empty diff.
            parts = iter(_run_git(r_path, ["diff", "--name-status", "-z", merge_base]).split("\0"))
            actions = {name: "新增" for name in untracked}
            for status in parts:
                if not status:
                    break
                name = next(parts, "")
                if status[0] in "RC":
                    name = next(parts, "")
                actions[name] = {"M": "修改", "A": "新增", "D": "删除", "T": "类型变更",
                                 "R": "重命名", "C": "新增"}.get(status[0], "待核对")
            snap_entry["file_actions"] = {f: actions.get(f, "待核对") for f in all_changed}
        if include_untracked_texts:
            snap_entry["untracked_texts"] = untracked_texts
            snap_entry["unreadable_untracked_files"] = unreadable_untracked
        snapshots.append(snap_entry)

    agg_sha = hashlib.sha256(
        json.dumps(code_tree_sha, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    return {
        "code_tree_sha": code_tree_sha,
        "aggregate_code_sha256": agg_sha,
        "snapshots": snapshots,
    }


def _resolve_merge_base(repo_dir: Path, hint: str) -> str:
    for candidate in (hint, "origin/master", "origin/main", "master", "main"):
        if not candidate or candidate == "HEAD":
            continue
        try:
            mb = _run_git(repo_dir, ["merge-base", "HEAD", candidate]).strip()
            if mb:
                return mb
        except GitCommandFailed:
            continue
    return _run_git(repo_dir, ["rev-parse", "HEAD"]).strip()


def _legacy_stage_paths(dirty_lines, extra_noise):
    stage_paths: list[str] = []
    for ln in dirty_lines:
        raw_p = ln[3:].strip()
        if " -> " in raw_p:
            old_p, new_p = raw_p.split(" -> ", 1)
            stage_paths.extend([_strip_dot_slash(old_p), _strip_dot_slash(new_p)])
        else:
            stage_paths.append(_strip_dot_slash(raw_p))
    return list(dict.fromkeys(p for p in stage_paths if p and not _is_noise_path(p, extra_noise)))


def _git_paths(repo, *args):
    # Avoid display quoting and pathspec interpretation for user-controlled filenames.
    return set(_run_git(repo, [*args, "-z"]).split("\0")) - {""}


def _planned_paths(repo, plan, extra_noise):
    included, excluded = set(plan["files"]), set(plan["excluded"])
    untracked = _git_paths(repo, "ls-files", "--others", "--exclude-standard")
    tracked = _git_paths(repo, "diff", "--name-only", "HEAD")
    dirty = {p for p in tracked | untracked if not _is_noise_path(p, extra_noise)} - excluded
    if not included or included & excluded or not excluded <= untracked or not dirty <= included:
        raise BridgeError("DELIVERY_SCOPE_MISMATCH", "工作区文件与授权范围不一致，保留本地文件并停止提交。")
    unstaged = _git_paths(repo, "diff", "--name-only")
    return dirty, sorted((unstaged | untracked) & dirty)


def commit_and_push_repos(
    *,
    change_repos: list[str],
    code_roots: list[str],
    expected_branch: str,
    approved_code_tree_sha: dict[str, Any],
    plans: dict[str, Any] | None = None,
    commit_message: str,
    track_id: str,
    store: LocalBridgeStore,
    push_remote: bool = True,
    git_bases: dict[str, str] | None = None,
    extra_noise: list[str] | None = None,
) -> dict[str, Any]:
    if not expected_branch or expected_branch in _PROTECTED_BRANCHES:
        raise BridgeError("PROTECTED_BRANCH_FORBIDDEN", f"严禁直接提交或推送到保护分支: {expected_branch}")
    if not approved_code_tree_sha:
        raise BridgeError("CODE_TREE_MISSING", "缺少确认点③锁定的 code_tree_sha 代码指纹，拒绝提交。")

    if plans is not None and set(plans) != set(change_repos):
        raise BridgeError("DELIVERY_SCOPE_MISMATCH", "授权工程与交付计划不一致。")
    # Phase 1: Preflight ALL repos BEFORE writing any commit or push.
    live_snap = build_review_snapshot(repos=change_repos, code_roots=code_roots, extra_noise=extra_noise, git_bases=git_bases)
    snap_by_repo = {s["repo"]: s for s in live_snap["snapshots"]}
    preflight: list[dict[str, Any]] = []

    for r_name in change_repos:
        r_path, remote_url = resolve_repo_path(r_name, code_roots)
        owner = store.get_repo_lock(r_path)
        if owner and owner["track_id"] != track_id:
            raise BridgeError("LOCAL_REPO_LOCKED", f"仓库 {r_name} 已由其他任务占用，禁止提交。")
        cur_branch = _run_git(r_path, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
        if cur_branch != expected_branch:
            raise BridgeError("BRANCH_MISMATCH", f"仓库 {r_name} 当前分支 ({cur_branch}) 与授权分支 ({expected_branch}) 不一致。")

        expected_info = approved_code_tree_sha.get(r_name) or {}
        if git_bases is not None and expected_info.get("base_commit") != _pinned_base(git_bases, r_name):
            raise BridgeError("GIT_BASE_MISMATCH", f"{r_name} 授权与锁定基线不一致。")
        expected_sha = str(expected_info.get("diff_sha256") or "")
        actual_info = live_snap["code_tree_sha"].get(r_name) or {}
        plan = plans[r_name] if plans is not None else None
        if plan is not None:
            if push_remote and not _has_origin(r_path):
                raise BridgeError("DELIVERY_INCOMPLETE", f"{r_name} 缺少 origin，无法执行已授权推送。")
            dirty_lines, to_add = _planned_paths(r_path, plan, extra_noise)
        else:
            dirty_lines = _porcelain_dirty_lines(r_path, extra_noise)
            to_add = None
        raw_staged = _git_paths(r_path, "diff", "--cached", "--name-only")
        head_sha = _run_git(r_path, ["rev-parse", "HEAD"]).strip()
        head_tree = _run_git(r_path, ["rev-parse", "HEAD^{tree}"]).strip()
        prev_rec = store.get_delivery_commit(track_id, r_name)

        already_committed = bool(
            prev_rec
            and str(prev_rec.get("branch_name") or "") == expected_branch
            and str(prev_rec.get("approved_diff_sha") or "") == expected_sha
            and str(prev_rec.get("commit_sha") or "") == head_sha
            and str(prev_rec.get("tree_sha") or "") == head_tree
            and not dirty_lines
            and not raw_staged
        )

        if not already_committed:
            if expected_sha != str(actual_info.get("diff_sha256") or ""):
                raise BridgeError(
                    "CODE_TREE_MISMATCH",
                    f"仓库 {r_name} 的当前本地代码与确认点③评审通过时的代码指纹不一致（疑似审后被偷改）！请重新核对评审后再提交。",
                    details={"repo": r_name, "approved": expected_info, "current": actual_info},
                )
            # P0-3: Block commit if index ALREADY holds pre-staged noise or files outside approved snapshot!
            approved_files = {_strip_dot_slash(f) for f in (snap_by_repo.get(r_name, {}).get("changed_files") or [])}
            if plan is not None:
                if approved_files != set(plan["files"]) | set(plan["excluded"]):
                    raise BridgeError("DELIVERY_SCOPE_MISMATCH", "确认清单与实际变更不一致。")
                approved_files = set(plan["files"])
            unexpected_staged = [
                sp for sp in raw_staged if _is_noise_path(sp, extra_noise) or sp not in approved_files
            ]
            if unexpected_staged:
                raise BridgeError(
                    "UNEXPECTED_STAGED_FILES",
                    f"仓库 {r_name} 暂存区包含审批清单之外或噪声文件，已中止提交并保留原暂存状态: {unexpected_staged[:10]}",
                    details={"repo": r_name, "unexpected_staged": unexpected_staged},
                )

        preflight.append(
            {
                "repo": r_name,
                "path": r_path,
                "remote_url": remote_url,
                "expected_sha": expected_sha,
                "dirty_lines": dirty_lines,
                "to_add": to_add,
                "message": plan["commit_message"] if plan is not None else commit_message,
                "already_committed": already_committed,
                "already_pushed": bool(already_committed and prev_rec and prev_rec.get("pushed")),
            }
        )

    # Phase 2: Execute commits & pushes with per-repo checkpointing
    pushed = []
    for item in preflight:
        r_name = item["repo"]
        r_path = item["path"]
        remote_url = item["remote_url"]
        expected_sha = item["expected_sha"]

        if not item["already_committed"]:
            dirty_lines = item["dirty_lines"]
            if dirty_lines:
                stage_paths = item["to_add"]
                if stage_paths is None:
                    stage_paths = _legacy_stage_paths(dirty_lines, extra_noise)
                for i in range(0, len(stage_paths), 100):
                    batch = stage_paths[i : i + 100]
                    _run_git(r_path, ["--literal-pathspecs", "add", "-A", "--", *batch])
                final_staged = _git_paths(r_path, "diff", "--cached", "--name-only")
                if plans is not None and final_staged != dirty_lines:
                    raise BridgeError("UNEXPECTED_STAGED_FILES", "暂存区与确认清单不符，已停止提交。")
                staged_noise = [sp for sp in final_staged if _is_noise_path(sp, extra_noise)]
                if staged_noise:
                    raise BridgeError(
                        "UNEXPECTED_STAGED_FILES",
                        f"仓库 {r_name} 暂存区检测到噪声文件，拒绝提交: {staged_noise[:10]}",
                        details={"repo": r_name, "unexpected_staged": staged_noise},
                    )
                if final_staged:
                    _run_git(r_path, ["commit", "-m", item["message"]])

        commit_sha = _run_git(r_path, ["rev-parse", "HEAD"]).strip()
        tree_sha = _run_git(r_path, ["rev-parse", "HEAD^{tree}"]).strip()
        store.record_delivery_commit(
            track_id=track_id,
            repo_name=r_name,
            branch_name=expected_branch,
            approved_diff_sha=expected_sha,
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            pushed=item["already_pushed"],
        )

        has_origin = _has_origin(r_path)
        push_required = bool(push_remote and has_origin)
        pushed_flag = bool(item["already_pushed"])
        if push_required and not pushed_flag:
            _run_git(r_path, ["push", "-u", "origin", expected_branch], timeout=60.0)
            pushed_flag = True
            store.record_delivery_commit(
                track_id=track_id,
                repo_name=r_name,
                branch_name=expected_branch,
                approved_diff_sha=expected_sha,
                commit_sha=commit_sha,
                tree_sha=tree_sha,
                pushed=True,
            )

        pushed.append(
            {
                "repo": r_name,
                "branch": expected_branch,
                "commit_sha": commit_sha,
                "tree_sha": tree_sha,
                "remote_url": remote_url,
                "push_required": push_required,
                "pushed": pushed_flag,
            }
        )

    store.release_track_locks(track_id)
    return {"pushed_repos": pushed, "local_locks_released": True}
