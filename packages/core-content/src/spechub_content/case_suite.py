"""Pure invariants shared by the local renderer and the authoritative record transaction."""
import hashlib
import json
from collections import Counter

STATUSES = ("MATCH", "MISMATCH", "NEEDS_CONFIRMATION", "UNVERIFIED", "NOT_APPLICABLE")


CATEGORIES = ("正常流程", "异常流程", "边界值", "权限控制", "状态流转", "数据一致性", "安全规范", "兼容性")
PRIORITIES = ("P0", "P1", "P2")


def validate_template(plan):
    """Validate raw input before normalization can invent defaults or split strings."""
    def text(v):
        return isinstance(v, str) and bool(v.strip())

    points = index(plan.get("points"))
    for pid, point in points.items():
        if not text(point.get("basis")) or not text(point.get("rule")):
            raise ValueError(f"{pid} 缺少业务规则或需求依据")
    for key, row in index(plan.get("cases")).items():
        for field in ("module", "title", "expected"):
            if not text(row.get(field)):
                raise ValueError(f"{key}.{field} 必须填写")
        for field, options in (("category", CATEGORIES), ("priority", PRIORITIES)):
            if row.get(field) not in options:
                raise ValueError(f"{key}.{field} 仅支持 {'、'.join(options)}")
        for field in ("steps", "preconditions", "point_ids"):
            items = row.get(field)
            if not isinstance(items, list) or not all(map(text, items)) or (field != "preconditions" and not items):
                raise ValueError(f"{key}.{field} 需要文本数组，只有前置条件允许空数组")
        if any(pid not in points for pid in row["point_ids"]):
            raise ValueError(f"{key} 引用了未知测试点")
        value = row.get("input")
        if not (text(value) or isinstance(value, (dict, list, int, float))):
            raise ValueError(f"{key}.input 必填，无输入请显式填空对象")


def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def index(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("用例和测试点集合不能为空")
    result = {}
    for row in rows:
        key = row.get("id") if isinstance(row, dict) else None
        if not isinstance(key, str) or not key or key != key.strip() or key in result:
            raise ValueError("缺失、非法或重复的 ID")
        result[key] = row
    return result


def expand(plan, result, retest):
    """Fill immutable fields once. Never silently overwrite a supplied expectation."""
    if "case_results" not in result:
        if "extra_cases" in result or "extra_points" in result:
            raise ValueError("补充字段仅用于 case_results 增量格式")
        return result
    if "cases" in result or "points" in result:
        raise ValueError("增量和完整格式不能混用")
    base = index(plan["cases"])
    updates = index(result["case_results"])
    if base.keys() != updates.keys():
        raise ValueError("case_results 必须恰好覆盖本轮派发的每个用例")
    cases = []
    for key, original in base.items():
        update = updates[key]
        if any(k in original and digest(original[k]) != digest(v) for k, v in update.items()):
            raise ValueError(f"{key} 不能修改固定字段")
        cases.append({**original, **update})
    extra = result.get("extra_cases", [])
    points = result.get("extra_points", [])
    if not isinstance(extra, list) or not isinstance(points, list) or (retest and (extra or points)):
        raise ValueError("仅首次分析可补充实现用例和测试点")
    return {**result, "cases": cases + extra, "points": plan["points"] + points}


def definition(c, strict=False, v3=False):
    return dict(**({k: c[k] for k in ("method", "expectations", "no_effect_reason") if k in c} if v3 else {}),
                **({k: c[k] for k in ("module", "category")} if strict else {}),
                **({"check_id": c["check_id"]} if "check_id" in c else {}), id=c["id"], point_ids=c.get("point_ids") or [], title=str(c.get("title") or "").strip(),
                expected=str(c.get("expected") or "").strip(), input=c.get("input") if c.get("input") is not None else {},
                preconditions=c.get("preconditions") or [], steps=c.get("steps") or [],
                origin=c.get("origin") or "REQUIREMENT", priority=c.get("priority") or "P1",
                level=c.get("level") or "SERVICE")


def merge_round(scope, plan, result):
    """Recompute this round and the next queue from trusted prior rows and fresh evidence."""
    original = index(plan.get("cases"))
    points = index(result.get("points"))
    cases = index(result.get("cases"))
    original_points = index(plan.get("points"))
    v3 = plan.get("schema_version") == "3.0"
    strict = v3 or plan.get("schema_version") == "2.0"
    if strict:
        validate_template(plan)
        validate_template(result)  # Includes implementation-only additions.
    if v3:
        from .testing import check_plan, verify_case, text
        check_plan(plan)
        check_plan(result)
        if result.get("method") != "STATIC_ANALYSIS" or result.get("executed_count") != 0:
            raise ValueError("测试分析仅允许静态推演")
    if not scope.get("plan") or digest(scope["plan"]) != digest(plan):
        raise ValueError("本轮计划与服务端锁定内容不一致")
    if scope["mode"] in ("retest", "supplement"):
        if set(scope["selected_case_ids"]) != cases.keys() or cases.keys() != original.keys() or points.keys() != original_points.keys():
            raise ValueError("复测或补测只能提交服务端冻结的本轮用例和测试点")
    for key, c in original.items():
        if key not in cases or digest(definition(c, strict, v3)) != digest(definition(cases[key], strict, v3)):
            raise ValueError(f"{key} 用例缺失或含义发生变化")
    for key, point in original_points.items():
        if any(points.get(key, {}).get(k) != point.get(k) for k in ("rule", "basis")):
            raise ValueError(f"{key} 测试依据变化")
    source = result["execution_id"]
    snapshot = digest(result["baseline"]["code_tree_sha"])
    prior = scope.get("history") or []
    rows = {r["id"]: r for r in prior}
    pending = []
    locations = {}
    for key, c in cases.items():
        base = definition(c, strict, v3)
        status = c.get("status")
        if (status not in STATUSES or not base["title"] or not base["expected"] or not base["point_ids"]
                or not set(base["point_ids"]).issubset(points)):
            raise ValueError(f"{key} 缺少预期、依据或有效状态")
        evidence = c.get("evidence") or []
        if status in ("MATCH", "MISMATCH"):
            if not c.get("inferred") or not evidence or not all(
                isinstance(e, dict) and e.get("repo") and e.get("file") and e.get("lines") for e in evidence
            ):
                raise ValueError(f"{key} 缺少本轮推演或证据")
        if status == "MISMATCH":
            if not any(key in f.get("case_ids", []) for f in result.get("findings", [])):
                raise ValueError(f"{key} 缺少关联问题")
            if v3 and not any(key in f.get("case_ids", []) and all(text(f.get(field)) for field in
                              ("trigger", "impact", "acceptance")) for f in result.get("findings", [])):
                raise ValueError(f"{key} 关联问题须给出 trigger、impact、acceptance")
            pending.append(base)
            locations[key] = [{k: e[k] for k in ("repo", "file", "lines")} for e in evidence]
        row = dict(id=key, title=base["title"], status=status, execution_id=source, snapshot=snapshot)
        if status not in ("MATCH", "MISMATCH"):
            row["reason"] = c.get("question") or c.get("retest") or c.get("inferred")
            if not row["reason"]:
                raise ValueError(f"{key} 缺少未决原因")
        if v3:
            row.update(verify_case(c, rows.get(key), scope, snapshot))
        rows[key] = row
    linked = {p for c in pending for p in c["point_ids"]}
    next_plan = dict(schema_version=plan.get("schema_version", "1.0"), cases=pending, open_questions=[],
                     points=[{k: p[k] for k in ("id", "rule", "basis")} for k0, p in points.items() if k0 in linked])
    if v3:
        next_plan["excluded_checks"] = {}
    counts = Counter(r["status"] for r in rows.values())
    progress = dict(suite_version=scope["suite_version"], mode=scope["mode"], current_count=len(cases),
                    historical_count=len(rows)-len(cases), total=len(rows),
                    historical_match=sum(r["status"] == "MATCH" and k not in cases for k, r in rows.items()),
                    counts={k: counts[k] for k in STATUSES})
    pending_ids = set(locations)
    rule_refs = {key: [] for key in pending_ids}
    for rule in result.get("rules") or []:
        for key in rule.get("case_ids") or []:
            if key in pending_ids and rule.get("rule_code"):
                rule_refs[key].append(rule["rule_code"])
    return dict(rows=list(rows.values()), progress=progress, next_plan=next_plan,
                locations=locations, rule_refs=rule_refs)
