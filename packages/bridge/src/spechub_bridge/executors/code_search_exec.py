"""Project a verified local snapshot without changing its fingerprint or lock."""
from typing import Any

from spechub_bridge.local_store import BridgeError
from .git_exec import _parse_diff_git_b_path


def snapshot_view(snapshot: dict[str, Any], view: str = "full", *, suffix: str = "",
                  path: str = "", repo: str = "", offset: int = 0,
                  limit: int | None = None, expected_sha: str = "") -> dict[str, Any]:
    if expected_sha and expected_sha != snapshot["aggregate_code_sha256"]:
        raise BridgeError("SNAPSHOT_CHANGED", "翻页期间快照已变化，请重新获取清单。")
    if view == "full":
        return snapshot
    if view not in {"summary", "files", "diff"} or offset < 0 or (limit is not None and limit < 1):
        raise BridgeError("INVALID_VIEW", "请检查 view、offset 和 limit。")
    result = {k: v for k, v in snapshot.items() if k != "snapshots"}
    result["view"] = view
    entries = [s for s in snapshot["snapshots"] if not repo or s["repo"] == repo]
    if repo and not entries:
        raise BridgeError("INVALID_REPO", "指定仓库不在本轮快照中。")
    if view == "summary":
        result["repos"] = [
            dict(repo=s["repo"], branch=s["branch"], changed=len(s["changed_files"]),
                 untracked=len(s["untracked_files"]), diff_chars=len(s["diff_text"])) for s in entries
        ]
        return result
    if view == "files":
        items = []
        for s in entries:
            untracked = set(s["untracked_files"])
            items.extend(dict(repo=s["repo"], path=p, untracked=p in untracked)
                         for p in s["changed_files"] if p.endswith(suffix))
        key, default, maximum = "files", 100, 500
    else:
        matches = [s for s in entries if path in s["changed_files"]]
        if not path or len(matches) != 1:
            raise BridgeError("INVALID_DIFF_PATH", "请用 repo 和 path 唯一定位快照清单里的文件。")
        s = matches[0]
        result.update(repo=s["repo"], path=path, untracked=path in s["untracked_files"])
        lines = []
        include = False
        for line in s["diff_text"].splitlines(keepends=True):
            if line.startswith("diff --git "):
                include = _parse_diff_git_b_path(line) == path
            if include:
                lines.append(line)
        items = "".join(lines)
        if not items:
            result["hint"] = "无可用 Git 差异正文，请核实未跟踪文件、重命名或二进制内容，按需 Read。"
        key, default, maximum = "diff_text", 12000, 60000
    end = offset + min(limit or default, maximum)
    total = len(items)
    result[key] = items[offset:end]
    result.update(offset=offset, total=total, remaining=max(total-end, 0),
                  truncated=end < total, next_offset=end if end < total else None)
    return result


def retest_focus(snapshot, locations):
    """Locate prior evidence in the current net diff. Never reuse old verdicts."""
    import re

    targets = {(e["repo"], e["file"]) for entries in locations.values() for e in entries}
    hunks = {}
    states = {}
    for repo in snapshot["snapshots"]:
        name = repo["repo"]
        for path in repo["changed_files"]:
            key = (name, path)
            if key in targets:
                states[key] = "untracked" if path in repo["untracked_files"] else "changed"
        current = None
        for line in repo["diff_text"].splitlines():
            if line.startswith("diff --git "):
                current = (name, _parse_diff_git_b_path(line))
            elif current in targets and line.startswith("@@ "):
                match = re.match(r"@@ -[0-9,]+ \+(\d+)(?:,(\d+))? @@", line)
                if match:
                    hunks.setdefault(current, []).append(dict(start=int(match[1]), count=int(match[2] or 1)))
    result = {}
    for case_id, entries in locations.items():
        result[case_id] = []
        for e in entries:
            key = (e["repo"], e["file"])
            regions = hunks.get(key, [])
            result[case_id].append(dict(repo=key[0], file=key[1], previous_lines=e["lines"],
                                        current=states.get(key, "locate_again"), diff_hunks=regions[:12],
                                        remaining_hunks=max(0, len(regions)-12)))
    return result
