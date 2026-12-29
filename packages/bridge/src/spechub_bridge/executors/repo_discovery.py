"""Discover Git working trees below configured local roots, without following links."""
from __future__ import annotations

import os
import stat
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from spechub_bridge.local_store import BridgeError

# A single MCP call may resolve the same repository from several independent tools.
# Never share one project's remote identities with another concurrent call.
project_origins: ContextVar[dict[str, str] | None] = ContextVar("project_origins", default=None)

class RepoIndex(NamedTuple):
    roots: set[Path]
    repos: dict[Path, list[Path]]


request_indexes: ContextVar[dict[tuple[str, ...], RepoIndex] | None] = ContextVar("request_indexes", default=None)

_SKIP = frozenset({
    ".git", ".svn", ".hg", ".idea", ".gradle", ".mvn", ".venv", ".cache", ".tox",
    ".pytest_cache", "__pycache__", "node_modules", "target", "build", "dist",
    ".workbuddy", ".workbuddy-ai", "$recycle.bin", "system volume information",
})


def _link(info: os.stat_result) -> bool:
    # Junctions are not is_symlink() on Windows. Check their tag on Python 3.11 too.
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == 0xA0000003


@lru_cache(maxsize=4096)
def _children(path: Path, stamp: tuple[int, ...]) -> tuple[Path, ...]:
    """Only cache directory listings. Changed parents invalidate their own entries."""
    with os.scandir(path) as entries:
        return tuple(path / e.name for e in entries if e.name.casefold() not in _SKIP
                     and e.is_dir(follow_symlinks=False))


def _is_repo(path: Path) -> bool:
    try:
        marker = (path / ".git").lstat()
    except FileNotFoundError:
        return False
    # A Git worktree has a regular .git file.
    return not _link(marker) and (stat.S_ISDIR(marker.st_mode) or stat.S_ISREG(marker.st_mode))


def discover(code_roots: list[str]) -> RepoIndex:
    """Walk grouping directories once, stopping at independent Git worktrees."""
    cache = request_indexes.get()
    key = tuple(code_roots)
    if cache is not None and key in cache:
        return cache[key]
    roots = {Path(r).expanduser().resolve() for r in code_roots if str(r).strip()}
    pending = list(roots)
    visited = set()
    repos: dict[Path, list[Path]] = {}
    while pending:
        path = pending.pop()
        if path in visited:
            continue
        visited.add(path)
        try:
            info = path.lstat()
            if _link(info) or not stat.S_ISDIR(info.st_mode):
                continue
            if _is_repo(path):
                repos.setdefault(Path(path.name), []).append(path)
                if path not in roots:
                    continue
            pending.extend(_children(path, (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)))
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            raise BridgeError("REPO_SCAN_FAILED", f"无法完整检查目录 {path}，请核实读取权限。") from exc
    index = RepoIndex(roots, repos)
    if cache is not None:
        cache[key] = index
    return index


def candidates(name: str, index: RepoIndex) -> list[Path]:
    if not name or name in (".", "..") or any(c in name for c in ("/", "\\", ":", "\x00")):
        raise BridgeError("INVALID_REPO_NAME", "请只传仓库目录名，不要传路径。")
    roots, repos = index
    paths = sorted(repos.get(Path(name), ()))
    for path in paths:
        if path.resolve() != path or not any(path.is_relative_to(r) for r in roots):
            raise BridgeError("REPO_OUTSIDE_ROOT", "仓库目录已指向授权范围外，请重新核实。")
        if not _is_repo(path):
            raise BridgeError("REPO_NOT_FOUND", f"仓库目录 {path} 已发生变化，请重新检查。")
    return paths
