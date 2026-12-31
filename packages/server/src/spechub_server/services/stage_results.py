"""Bounded, display-only projections of run results for the requirement timeline."""

from typing import Any


def stage_result(role: str, output: Any) -> dict[str, Any]:
    if not isinstance(output, dict) or role == "orchestrator":
        return {}

    def text(value, limit=480):
        if not isinstance(value, str):
            return ""
        value = value.strip()
        return value[:limit] + ("…" if len(value) > limit else "")

    def rows(field):
        items = output.get(field)
        return items if isinstance(items, list) else []

    def finding(item):
        if not isinstance(item, dict):
            return {"title": text(item)}
        location = "/".join(filter(None, (text(item.get("repo"), 100), text(item.get("file"), 240))))
        line = item.get("line")
        if location and type(line) is int and line > 0:
            location += f"#{line}"
        return {
            "id": text(item.get("id"), 60),
            "severity": text(item.get("severity"), 40),
            "title": text(item.get("title") or item.get("message")),
            "location": location,
            "suggestion": text(item.get("suggestion")),
            "acceptance": text(item.get("acceptance")),
        }

    result = {"summary": text(output.get("summary"), 900), "outcome": text(output.get("outcome"), 60)}
    if role == "development":
        checks = rows("spec_compliance")
        files = rows("implemented_files")
        result.update(
            check_count=len(checks),
            checks=[
                {"rule": text(c.get("rule_code"), 100), "status": text(c.get("status"), 60),
                 "note": text(c.get("reason") or c.get("note"))}
                for c in checks[:50] if isinstance(c, dict)
            ],
            files=[text(f, 300) for f in files[:100] if isinstance(f, str)],
            file_count=len(files),
        )
    elif role == "code-review":
        items = rows("open_findings") + rows("sql_open_findings")
        result.update(
            conclusion=text(output.get("review_conclusion") or output.get("review_verdict"), 100),
            finding_count=len(items),
            findings=[finding(i) for i in items[:25]],
        )
    elif role == "test-analysis":
        counts = output.get("counts")
        result["counts"] = {
            key: counts[key] for key in ("MATCH", "MISMATCH", "NEEDS_CONFIRMATION", "UNVERIFIED", "NOT_APPLICABLE")
            if isinstance(counts, dict) and type(counts.get(key)) is int and counts[key] >= 0
        }
        result["conclusion"] = text(output.get("test_conclusion"), 80)
    return result
