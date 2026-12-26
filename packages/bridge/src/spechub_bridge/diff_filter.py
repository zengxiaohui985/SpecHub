"""Diff-Hunk line-range filter: guarantees historical untouched code is NEVER flagged by spec_lint."""

from __future__ import annotations

import re
from dataclasses import dataclass

_DIFF_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")
_HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class DiffScope:
    """Line numbers (1-indexed) modified or added per relative file path, plus newly created files."""

    added_lines_by_file: dict[str, set[int]]
    new_files: set[str]
    hunk_count: int = 0

    def includes(self, rel_path: str, line_no: int | None) -> bool:
        norm = rel_path.replace("\\", "/").lstrip("./")
        if norm in self.new_files:
            return True
        if norm not in self.added_lines_by_file:
            return False
        if line_no is None:
            return bool(self.added_lines_by_file[norm])
        return line_no in self.added_lines_by_file[norm]


def parse_unified_diff_hunks(diff_text: str, untracked_files: list[str] | None = None) -> DiffScope:
    added_by_file: dict[str, set[int]] = {}
    new_files: set[str] = {f.replace("\\", "/").lstrip("./") for f in (untracked_files or [])}

    current_file: str | None = None
    pending_new_file = False
    hunk_count = 0

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            current_file = None
            pending_new_file = False
        elif line.startswith("new file mode "):
            pending_new_file = True
        elif m_file := _DIFF_FILE_RE.match(line):
            current_file = m_file.group(1).strip()
            added_by_file.setdefault(current_file, set())
            if pending_new_file:
                new_files.add(current_file)
        elif current_file and (m_hunk := _HUNK_HEADER_RE.match(line)):
            start = int(m_hunk.group(1))
            count = int(m_hunk.group(2)) if m_hunk.group(2) is not None else 1
            hunk_count += 1
            if count > 0:
                added_by_file[current_file].update(range(start, start + count))

    for nf in new_files:
        added_by_file.setdefault(nf, set())

    return DiffScope(added_lines_by_file=added_by_file, new_files=new_files, hunk_count=hunk_count)
