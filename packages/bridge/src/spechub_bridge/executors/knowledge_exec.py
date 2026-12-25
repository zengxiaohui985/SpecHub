"""`knowledge_read` executor: read-only paginated reader for local knowledge Git repo with path guardrails."""

from __future__ import annotations

import subprocess
from pathlib import Path, PurePosixPath
from typing import Any

from spechub_bridge.local_store import BridgeError

_FORBIDDEN_TOP_DIRS = {"templates", "standards", ".git"}


def _kb_short_commit(kb_root: Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(kb_root),
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None
    except (OSError, subprocess.SubprocessError):
        return None


def read_knowledge_file(knowledge_root: str, rel_path: str, offset: int = 1, limit: int = 80) -> dict[str, Any]:
    if not knowledge_root.strip():
        raise BridgeError("KNOWLEDGE_ROOT_UNCONFIGURED", "未在 ~/.spechub/config.json 中配置本地知识库路径 knowledge_root。")
    kb_root = Path(knowledge_root).expanduser().resolve()
    if not kb_root.exists() or not kb_root.is_dir():
        raise BridgeError("KNOWLEDGE_UNAVAILABLE", f"本地知识库目录不存在: {kb_root}")

    if not rel_path or "\\" in rel_path or rel_path.startswith("/"):
        raise BridgeError("KNOWLEDGE_PATH_FORBIDDEN", "rel_path 必须是使用正斜杠的规范相对路径（如 'INDEX.md'）。")

    posix = PurePosixPath(rel_path)
    parts = posix.parts
    if not parts or any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        raise BridgeError("KNOWLEDGE_PATH_FORBIDDEN", f"禁止访问包含 '..' 或隐藏目录的知识库路径: {rel_path}")
    if parts[0].lower() in _FORBIDDEN_TOP_DIRS:
        raise BridgeError(
            "KNOWLEDGE_PATH_FORBIDDEN",
            f"物理禁区拦截：禁止通过 knowledge_read 读取 '{parts[0]}/' 目录（强制规范请调用 spec_get_rules）。",
        )

    target = (kb_root / Path(*parts)).resolve()
    if not target.is_relative_to(kb_root):
        raise BridgeError("KNOWLEDGE_PATH_FORBIDDEN", "禁止通过符号链接逃逸出知识库根目录。")
    if not target.exists() or not target.is_file():
        raise BridgeError("KNOWLEDGE_FILE_NOT_FOUND", f"知识库中不存在该条目: {rel_path}")

    offset = max(1, int(offset))
    limit = min(max(1, int(limit)), 200)

    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    total_lines = len(lines)
    start_idx = offset - 1
    end_idx = min(start_idx + limit, total_lines)

    numbered = "\n".join(f"{idx + 1}: {lines[idx]}" for idx in range(start_idx, end_idx)) if start_idx < total_lines else ""
    next_offset = (end_idx + 1) if end_idx < total_lines else None

    return {
        "rel_path": posix.as_posix(),
        "offset": offset,
        "limit": limit,
        "total_lines": total_lines,
        "next_offset": next_offset,
        "kb_commit": _kb_short_commit(kb_root),
        "content": numbered,
    }
