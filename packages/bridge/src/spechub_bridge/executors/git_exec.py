"""Local Git executor (`repo_root`, `git_prepare_branch`, `git_review_snapshot`, `git_commit_push`).

Preserves battle-tested timeout process-group isolation and generated-noise filtering.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
from pathlib import Path
from typing import Any

from spechub_bridge.local_store import BridgeError, LocalBridgeStore

_PROTECTED_BRANCHES = {"master", "main", "prod", "production", "release"}
_GENERATED_NOISE_PREFIXES = (
    "target/",
    "build/",
    ".gradle/",
    ".idea/",
    "node_modules/",
    "dist/",
    "__pycache__/",
)


def _run_git(repo_dir: Path, args: list[str], timeout: float = 30.0) -> str:
    proc = subprocess.Popen(
        ["git", *args],
        cwd=str(repo_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.communicate()
        raise BridgeError("GIT_TIMEOUT", f"Git 命令超时 ({' '.join(args)}) 已强杀子进程树。") from None

    if proc.returncode != 0:
        raise BridgeError(
            "GIT_COMMAND_FAILED",
            f"在仓库 {repo_dir.name} 执行 git {' '.join(args)} 失败: {(err or out).strip()[:300]}",
        )
    return out


def _is_noise_path(rel: str) -> bool:
    norm = rel.replace("\\", "/").lstrip("./")
    return any(norm == p.rstrip("/") or norm.startswith(p) for p in _GENERATED_NOISE_PREFIXES)


def resolve_repo_path(
    repo_name: str,
    code_roots: list[str],
    expected_git_url: str | None = None,
) -> tuple[Path, str]:
    for root_str in code_roots:
        root = Path(root_str).expanduser().resolve()
        candidate = (root / repo_name).resolve()
        if candidate.exists() and (candidate / ".git").exists():
            remote = _run_git(candidate, ["remote", "get-url", "origin"]).strip() if _has_origin(candidate) else ""
            if expected_git_url and remote and _norm_git_url(remote) != _norm_git_url(expected_git_url):
                raise BridgeError(
                    "REPO_REMOTE_MISMATCH",
                    f"仓库 {repo_name} 的本地 origin ({remote}) 与项目登记地址 ({expected_git_url}) 不匹配，防拿错测试副本！",
                )
            return candidate, remote
        # Also support when `code_roots` points directly to the repo itself
        if root.name == repo_name and (root / ".git").exists():
            remote = _run_git(root, ["remote", "get-url", "origin"]).strip() if _has_origin(root) else ""
            return root, remote

    raise BridgeError(
        "REPO_NOT_FOUND",
        f"在配置的可信代码根目录 code_roots ({code_roots}) 下未找到 Git 仓库 '{repo_name}'。",
    )


def _has_origin(repo_dir: Path) -> bool:
    try:
        out = _run_git(repo_dir, ["remote"])
        return "origin" in out.splitlines()
    except BridgeError:
        return False


def _norm_git_url(url: str) -> str:
    return url.strip().rstrip("/").removesuffix(".git").lower()


def inspect_repos_root(
    code_roots: list[str],
    workspace_root: str,
    store: LocalBridgeStore,
    repo_names: list[str] | None = None,
    repos_registry: dict[str, str] | None = None,
) -> dict[str, Any]:
    resolved: dict[str, Any] = {}
    targets = repo_names or []
    if not targets:
        for r_str in code_roots:
            rp = Path(r_str).expanduser().resolve()
            if (rp / ".git").exists():
                targets.append(rp.name)
            elif rp.is_dir():
                for child in sorted(rp.iterdir()):
                    if child.is_dir() and (child / ".git").exists():
                        targets.append(child.name)

    for name in dict.fromkeys(targets):
        try:
            path, remote = resolve_repo_path(name, code_roots, (repos_registry or {}).get(name))
            branch = _run_git(path, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
            status_lines = [
                ln for ln in _run_git(path, ["status", "--porcelain"]).splitlines() if not _is_noise_path(ln[3:])
            ]
            lock = store.get_repo_lock(path)
            resolved[name] = {
                "path": str(path),
                "remote_url": remote,
                "current_branch": branch,
                "clean": len(status_lines) == 0,
                "local_locked_by": lock,
            }
        except BridgeError as exc:
            resolved[name] = {"error": exc.code, "message": exc.message}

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
) -> dict[str, Any]:
    branch_name = branch_name.strip()
    if not branch_name or branch_name in _PROTECTED_BRANCHES:
        raise BridgeError("INVALID_BRANCH_NAME", f"禁止直接使用保护分支作为开发分支: {branch_name}")
    if not change_repos:
        raise BridgeError("EMPTY_CHANGE_REPOS", "当前 Track 尚未确认可修改仓库范围 (change_repos)。")

    repo_paths = [resolve_repo_path(r, code_roots)[0] for r in change_repos]
    # 1. Acquire local directory lock BEFORE touching any working tree
    store.acquire_repo_locks(repo_paths, story_key, track_id, branch_name)

    results = []
    for r_name, r_path in zip(change_repos, repo_paths):
        cur_branch = _run_git(r_path, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
        if cur_branch == branch_name and existing_target_branch == branch_name:
            base_commit = _run_git(r_path, ["rev-parse", "HEAD"]).strip()
            results.append({"repo": r_name, "branch": branch_name, "base_commit": base_commit, "reused": True})
            continue

        dirty = [ln for ln in _run_git(r_path, ["status", "--porcelain"]).splitlines() if not _is_noise_path(ln[3:])]
        if dirty:
            raise BridgeError(
                "DIRTY_WORKING_TREE",
                f"仓库 {r_name} 存在未提交的本地改动，拒绝自动切分支以防丢失代码: {dirty[:5]}",
            )

        if _has_origin(r_path) and existing_target_branch != branch_name:
            ls_out = _run_git(r_path, ["ls-remote", "--heads", "origin", branch_name]).strip()
            if ls_out:
                raise BridgeError("REMOTE_BRANCH_EXISTS", f"远端仓库 {r_name} 已存在同名分支 {branch_name}，请更换分支名防撞车。")

        local_branches = [b.strip() for b in _run_git(r_path, ["branch", "--format=%(refname:short)"]).splitlines()]
        if branch_name in local_branches:
            _run_git(r_path, ["checkout", branch_name])
        else:
            start_pt = base_ref or "HEAD"
            _run_git(r_path, ["checkout", "-b", branch_name, start_pt])

        base_commit = _run_git(r_path, ["rev-parse", "HEAD"]).strip()
        results.append({"repo": r_name, "branch": branch_name, "base_commit": base_commit, "reused": False})

    return {"target_branch": branch_name, "repos": results}


def build_review_snapshot(
    *,
    repos: list[str],
    code_roots: list[str],
    base_branch_hint: str = "HEAD",
) -> dict[str, Any]:
    """Read-only snapshot + cryptographic `code_tree_sha` fingerprint (raw diff NEVER leaves local machine!)."""
    code_tree_sha: dict[str, dict[str, str]] = {}
    snapshots: list[dict[str, Any]] = []

    for r_name in repos:
        r_path, _ = resolve_repo_path(r_name, code_roots)
        branch = _run_git(r_path, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
        merge_base = _resolve_merge_base(r_path, base_branch_hint)

        diff_committed_and_work = _run_git(r_path, ["diff", "--unified=3", merge_base])
        raw_untracked = _run_git(r_path, ["ls-files", "--others", "--exclude-standard"]).splitlines()
        untracked: list[str] = []
        untracked_blobs: list[str] = []
        for raw_rel in raw_untracked:
            f_rel = raw_rel.strip().strip('"')
            if f_rel and not _is_noise_path(f_rel):
                untracked.append(f_rel)
                fp = r_path / f_rel
                if fp.is_file():
                    raw_bytes = fp.read_bytes()
                    untracked_blobs.append(f"UNTRACKED:{f_rel}:{hashlib.sha256(raw_bytes).hexdigest()}")

        changed_files = [
            f.strip()
            for f in _run_git(r_path, ["diff", "--name-only", merge_base]).splitlines()
            if f.strip() and not _is_noise_path(f.strip())
        ]
        all_changed = list(dict.fromkeys([*changed_files, *untracked]))

        combined_fingerprint_material = diff_committed_and_work + "\n" + "\n".join(sorted(untracked_blobs))
        diff_sha = hashlib.sha256(combined_fingerprint_material.encode("utf-8")).hexdigest()
        code_tree_sha[r_name] = {"base_commit": merge_base, "diff_sha256": diff_sha}

        snapshots.append(
            {
                "repo": r_name,
                "branch": branch,
                "base_commit": merge_base,
                "changed_files": all_changed,
                "untracked_files": untracked,
                "diff_text": diff_committed_and_work,
            }
        )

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
        except BridgeError:
            continue
    return _run_git(repo_dir, ["rev-parse", "HEAD"]).strip()


def commit_and_push_repos(
    *,
    change_repos: list[str],
    code_roots: list[str],
    expected_branch: str,
    approved_code_tree_sha: dict[str, Any],
    commit_message: str,
    track_id: str,
    store: LocalBridgeStore,
    push_remote: bool = True,
) -> dict[str, Any]:
    if not expected_branch or expected_branch in _PROTECTED_BRANCHES:
        raise BridgeError("PROTECTED_BRANCH_FORBIDDEN", f"严禁直接提交或推送到保护分支: {expected_branch}")
    if not approved_code_tree_sha:
        raise BridgeError("CODE_TREE_MISSING", "缺少确认点③锁定的 code_tree_sha 代码指纹，拒绝提交。")

    # Cryptographic tamper check: recompute local diff fingerprint and compare against approved code_tree_sha!
    live_snap = build_review_snapshot(repos=change_repos, code_roots=code_roots)
    for r_name in change_repos:
        expected_info = approved_code_tree_sha.get(r_name) or {}
        actual_info = live_snap["code_tree_sha"].get(r_name) or {}
        if expected_info.get("diff_sha256") != actual_info.get("diff_sha256"):
            raise BridgeError(
                "CODE_TREE_MISMATCH",
                f"仓库 {r_name} 的当前本地代码与确认点③评审通过时的代码指纹不一致（疑似审后被偷改）！请重新核对评审后再提交。",
                details={"repo": r_name, "approved": expected_info, "current": actual_info},
            )

    pushed = []
    for r_name in change_repos:
        r_path, remote_url = resolve_repo_path(r_name, code_roots)
        cur_branch = _run_git(r_path, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
        if cur_branch != expected_branch:
            raise BridgeError("BRANCH_MISMATCH", f"仓库 {r_name} 当前分支 ({cur_branch}) 与授权分支 ({expected_branch}) 不一致。")

        _run_git(r_path, ["add", "-A"])
        dirty = [ln for ln in _run_git(r_path, ["status", "--porcelain"]).splitlines() if not _is_noise_path(ln[3:])]
        if dirty:
            _run_git(r_path, ["commit", "-m", commit_message])

        commit_sha = _run_git(r_path, ["rev-parse", "HEAD"]).strip()
        pushed_flag = False
        if push_remote and _has_origin(r_path):
            _run_git(r_path, ["push", "-u", "origin", expected_branch], timeout=60.0)
            pushed_flag = True

        pushed.append(
            {
                "repo": r_name,
                "branch": expected_branch,
                "commit_sha": commit_sha,
                "remote_url": remote_url,
                "pushed": pushed_flag,
            }
        )

    store.release_track_locks(track_id)
    return {"pushed_repos": pushed, "local_locks_released": True}
