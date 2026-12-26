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
    in_hunk = False
    cur_line = 0
    hunk_count = 0

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            current_file = None
            pending_new_file = False
            in_hunk = False
        elif line.startswith("new file mode "):
            pending_new_file = True
        elif m_file := _DIFF_FILE_RE.match(line):
            current_file = m_file.group(1).strip().strip('"')
            added_by_file.setdefault(current_file, set())
            if pending_new_file:
                new_files.add(current_file)
            in_hunk = False
        elif line.startswith("--- "):
            in_hunk = False
        elif current_file and (m_hunk := _HUNK_HEADER_RE.match(line)):
            cur_line = int(m_hunk.group(1))
            in_hunk = True
            hunk_count += 1
        elif in_hunk and current_file:
            if line.startswith("+") and not line.startswith("+++ "):
                added_by_file[current_file].add(cur_line)
                cur_line += 1
            elif line.startswith(" ") or line == "":
                # Context line (untouched historical code): advance line counter WITHOUT adding to DiffScope!
                cur_line += 1
            elif line.startswith("-") or line.startswith("\\"):
                # Deleted line or "\ No newline at end of file": does not exist in target file
                pass
            else:
                in_hunk = False

    for nf in new_files:
        added_by_file.setdefault(nf, set())

    return DiffScope(added_lines_by_file=added_by_file, new_files=new_files, hunk_count=hunk_count)
