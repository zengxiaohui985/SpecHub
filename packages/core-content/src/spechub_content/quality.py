"""Optional v2 check coordinates. Findings without coordinates remain independent."""
import re
from pathlib import PurePosixPath

from spechub_content.case_suite import digest

KEYS = ("check_id", "repo", "subject", "scenario", "expected")


def design_checks(output, repos):
    checks = output.get("quality_checks", [])
    if not isinstance(checks, list) or len(checks) > 200:
        raise ValueError("quality_checks 应为不超过 200 条的清单")
    result = {}
    for item in checks:
        if not isinstance(item, dict) or not all(
                isinstance(item.get(k), str) and 0 < len(item[k].strip()) <= 300 for k in KEYS):
            raise ValueError(f"设计检查项缺少字段 {KEYS}")
        key = item["check_id"]
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", key) or key in result or item["repo"] not in repos:
            raise ValueError(f"检查项标识重复、格式错误或工程越界 {key}")
        result[key] = {k: item[k] for k in KEYS}
    return result


def coordinates(item, catalog):
    key = item.get("check_id")
    check = catalog.get(key) if isinstance(key, str) else None
    if not check or any(k in item and item[k] != check[k] for k in KEYS):
        return None
    return check


def validate_items(items, catalog):
    if not isinstance(items, list):
        raise ValueError("质量检查项必须为数组")
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("质量检查项必须为对象")
        if "evidence" in item and (not isinstance(item["evidence"], list)
                                   or any(not isinstance(e, dict) for e in item["evidence"])):
            raise ValueError("证据必须为对象数组")
        if "check_id" in item and not coordinates(item, catalog):
            raise ValueError("检查项与本轮设计清单不一致，新增发现请省略 check_id 并保留证据")


def evidence_path(path):
    return (isinstance(path, str) and path and not path.startswith(("/", "~"))
            and not any(c in path for c in ("\\", ":", "\x00"))
            and not any(p in ("..", ".git") for p in PurePosixPath(path).parts))


def evidence_id(repo, path, line, symbol):
    return digest([repo, path, str(line), symbol])
