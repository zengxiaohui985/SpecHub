"""Bounded, process-local correction cache. Only the normal validators can publish."""
from collections import OrderedDict
from copy import deepcopy
import json
from threading import Lock
from uuid import uuid4

from spechub_content.case_suite import CATEGORIES, PRIORITIES
from .local_store import BridgeError


def template(checks, version=None):
    result = dict(allowed_check_ids=sorted(checks), points=[dict(id="P1", rule="业务规则", basis="需求位置")],
                categories=list(CATEGORIES), priorities=list(PRIORITIES),
                cases=[dict(point_ids=["P1"], module="业务模块", title="触发条件与行为", category="正常流程",
                            priority="P1", preconditions=[], input={}, steps=["具体操作"], expected="可观察结果")])
    if version == 3:
        from spechub_content.testing import METHODS
        result.update(methods=list(METHODS), excluded_checks={})
        result["cases"][0].update(method="行为场景", expectations=[
            dict(id="A1", kind="result", expected="可观察结果"),
            dict(id="A2", kind="forbidden", expected="拒绝后不得产生新记录")])
    return result


def key(field, item):
    if not isinstance(item, dict):
        return ""
    value = (item.get("rule_code") or item.get("code")) if field == "rules" else item.get("id")
    return value.strip() if isinstance(value, str) else ""


def diagnostics(kind, obj, checks, required):
    errors = []
    def rows(field, mandatory=False):
        value = obj.get(field, [])
        if not isinstance(value, list) or (mandatory and not value):
            errors.append(f"{field}: 需要{'非空' if mandatory else ''}数组")
            return
        seen = set()
        for i, row in enumerate(value):
            name = key(field, row)
            if not name or name in seen:
                errors.append(f"{field}[{i}]: 需要唯一的对象标识 " + ("rule_code" if field == "rules" else "id"))
                continue
            seen.add(name)
            yield name, row

    def missing(name, row, fields):
        for field in fields.split():
            if not str(row.get(field) or "").strip():
                errors.append(f"{name}.{field}: 必填")

    if kind == "plan":
        points = dict(rows("points", True))
        for name, row in points.items():
            missing(name, row, "rule basis")
        for name, row in rows("cases", True):
            missing(name, row, "title expected")
            refs = row.get("point_ids")
            if not isinstance(refs, list) or not refs or any(str(p) not in points for p in refs):
                errors.append(f"{name}.point_ids: 需要引用已有测试点")
            if "check_id" in row and row["check_id"] not in checks:
                errors.append(f"{name}.check_id: 仅限设计清单，清单外省略此字段")
    else:
        cases = dict(rows("case_results" if "case_results" in obj else "cases", True))
        cases.update(rows("extra_cases"))
        for name, row in cases.items():
            status = row.get("status")
            if status in ("MATCH", "MISMATCH"):
                missing(name, row, "inferred")
                ev = row.get("evidence")
                if not isinstance(ev, list) or not ev or any(
                    not isinstance(e, dict) or not e.get("repo") or not e.get("file") or
                    not isinstance(e.get("lines"), list) or not e["lines"] for e in ev
                ):
                    errors.append(f"{name}.evidence: 需要含 repo、file 和非空 lines 数组的证据")
            elif status not in ("NOT_APPLICABLE", "NEEDS_CONFIRMATION", "UNVERIFIED"):
                errors.append(f"{name}.status: 无效状态")
        rules = dict(rows("rules"))
        for name, row in rules.items():
            links = row.get("case_ids") or []
            if not isinstance(links, list) or any(str(i) not in cases for i in links):
                errors.append(f"{name}.case_ids: 需要引用本轮用例")
            if not (row.get("applicable", True) and links or row.get("reason") or row.get("gap_reason")):
                errors.append(f"{name}: 关联用例或说明未覆盖原因")
        errors.extend(f"rules: 缺少 {code}" for code in required if code not in rules)
    return errors


class Drafts:
    def __init__(self):
        self.cache = OrderedDict()
        self.lock = Lock()

    def merge(self, execution, kind, patch):
        if not isinstance(patch, dict) or "draft_id" not in patch:
            return patch
        with self.lock:
            obj = deepcopy(self.cache.get((execution, kind, str(patch["draft_id"]))))
        if obj is None:
            raise BridgeError("DRAFT_EXPIRED", "本轮草稿不存在或已失效，请提交完整对象。")
        for field, updates in patch.items():
            if field == "draft_id":
                continue
            if field not in ("cases", "points", "case_results", "rules", "findings", "extra_cases", "extra_points"):
                obj[field] = updates
                continue
            if not isinstance(updates, list):
                raise BridgeError("INVALID_DRAFT_PATCH", f"{field} 必须为数组。")
            rows = obj.get(field)
            if not isinstance(rows, list) or not updates:
                obj[field] = updates
                continue
            old = {key(field, r): r for r in rows}
            if "" in old or len(old) != len(rows):
                # Unkeyed or duplicate rows cannot be merged safely. Replace this collection.
                obj[field] = updates
                continue
            seen = set()
            for row in updates:
                k = key(field, row)
                if not k or k in seen:
                    raise BridgeError("INVALID_DRAFT_PATCH", f"{field} 补交对象缺少唯一 ID。")
                seen.add(k)
                old[k] = {**old.get(k, {}), **row}
            obj[field] = list(old.values())
        return obj

    def rejected(self, exc, execution, kind, obj, checks=(), required=()):
        if not isinstance(obj, dict) or exc.retryable:
            return
        errors = diagnostics(kind, obj, checks, required)
        exc.details.update(errors=list(dict.fromkeys([exc.message, *errors])))
        if kind == "plan":
            exc.details["test_template"] = template(checks, 3 if obj.get("schema_version") == "3.0" else None)
        else:
            exc.details["required_rule_codes"] = required
        if len(json.dumps(obj, ensure_ascii=False).encode()) > 1024 * 1024:
            return
        token = uuid4().hex
        with self.lock:
            self.cache[execution, kind, token] = deepcopy(obj)
            if len(self.cache) > 16:
                self.cache.popitem(last=False)
        exc.details.update(draft_id=token, patch_hint="同轮携带 draft_id 按 id 或 rule_code 补交，有缺失或重复 ID 的数组整体重传。")
