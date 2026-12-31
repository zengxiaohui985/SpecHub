"""Receipt contract shared by the worker, recovery watcher and server."""
import json
from typing import Any


class ReceiptError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _object(pairs):
    fields = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError("duplicate key")
        if name.lower() == "run_token":
            raise ReceiptError("RECEIPT_SECRET", "回执不得包含 run_token，凭证只用于调用工具。")
        fields[name] = value
    return fields


def _invalid_number(value):
    raise ValueError("non-finite number")


def parse_receipt(text: str, *, execution_id: str, run_id: str, role: str,
                  track_id: str | None = None, **_context) -> dict[str, Any]:
    """The execution-specific path binds legacy receipts. Never infer an outcome."""
    try:
        obj = json.loads(text, object_pairs_hook=_object, parse_constant=_invalid_number)
    except ReceiptError:
        raise
    except (ValueError, RecursionError) as exc:
        raise ReceiptError("RECEIPT_INVALID", "回执必须是合法 JSON 对象，字段不得重复。") from exc
    if not isinstance(obj, dict):
        raise ReceiptError("RECEIPT_INVALID", "回执必须是 JSON 对象。")
    identity = dict(execution_id=execution_id, run_id=run_id, role=role, track_id=track_id)
    for key, expected in identity.items():
        if expected is not None and key in obj and obj[key] != expected:
            raise ReceiptError("RECEIPT_MISMATCH", f"回执 {key} 与本轮执行不一致。")
    outcome = obj.get("outcome")
    if outcome not in ("succeeded", "failed", "need_human"):
        raise ReceiptError("RECEIPT_OUTCOME_INVALID", "回执必须明确填写 outcome，取值 succeeded、failed 或 need_human。")
    if outcome == "succeeded" and role == "code-review" and not (
            (_context.get("specialist") or {}).get("review_template") == 2):
        if (obj.get("review_conclusion") not in ("评审通过", "需人工确认", "评审不通过")
                or not isinstance(obj.get("code_tree_sha"), dict)
                or not isinstance(obj.get("report_paths"), (dict, list)) or not obj["report_paths"]
                or not isinstance(obj.get("open_findings"), list)):
            raise ReceiptError("RECEIPT_REVIEW_INVALID",
                               "评审完成须填写 review_conclusion、code_tree_sha、非空 report_paths 和 open_findings。")
    if outcome == "succeeded" and role == "test-analysis" and not obj.get("test_conclusion"):
        raise ReceiptError("RECEIPT_TEST_INVALID", "测试完成须填写本轮 test_conclusion。")
    return obj


def expected_review_conclusion(severity_counts: dict[str, int]) -> str:
    if severity_counts.get("Blocker", 0) or severity_counts.get("Major", 0):
        return "评审不通过"
    if severity_counts.get("Needs manual confirmation", 0):
        return "需人工确认"
    return "评审通过"


def specialist_errors(obj, role, *, repos, loaded=(), catalog=None, exempted=(),
                      changed=None, probes=None, open_codes=(), review_v2=False):
    """Collect correctable errors in one pass. No inferred professional judgements."""
    from collections import Counter
    from spechub_content.quality import design_checks, evidence_id, evidence_path, validate_items

    errors = []
    if obj.get("outcome") != "succeeded":
        return errors

    def issue(field, reason, **more):
        errors.append(dict(field=field, reason=reason, **more))

    def location(ref, key, parent):
        if not isinstance(ref, dict):
            issue(key, "需要证据对象")
            return
        file, line = ref.get("file"), ref.get("line")
        if type(line) is not int or line < 1:
            issue(key + ".line", "需要正整数行号")
        if not evidence_path(file):
            issue(key + ".file", "需要仓库相对路径")
            return
        repo = ref.get("repo") or parent.get("repo") or ""
        prefix, sep, short = file.partition("/")
        if sep and prefix in repos:
            if repo and repo != prefix:
                issue(key + ".repo", "路径与仓库不符")
                return
            actual = prefix
        else:
            short = file
            actual = repo or (repos[0] if len(repos) == 1 else "")
        if actual not in repos:
            issue(key + ".repo", "明确指定本轮变更仓库")
            return
        if changed is not None and "capability_id" not in ref and f"{actual}/{short}" not in changed:
            issue(key + ".file", "不在该仓库的当前变更中")
        if probes is not None and type(line) is int and line > 0:
            proof = probes.get(evidence_id(repo, file, line, ref.get("symbol", parent.get("symbol"))), {})
            if proof.get("status") != "located" or proof.get("repo") != actual or proof.get("path") != short:
                issue(key, "未在当前文件定位到证据")

    if role == "design":
        try:
            design_checks(obj, repos)
        except ValueError as exc:
            issue("quality_checks", str(exc))
        reason = obj.get("quality_gap_reason")
        if not obj.get("quality_checks") and not (isinstance(reason, str) and len(reason.strip()) >= 4):
            issue("quality_checks", "缺少业务场景，确实无适用项时填写 quality_gap_reason")
        if obj.get("change_kind") not in ("new", "change", "bugfix", "unknown"):
            issue("change_kind", "填写 new/change/bugfix/unknown")
        return errors

    if role not in ("development", "code-review"):
        return errors
    if isinstance(obj.get("quality_verifications"), list):
        for i, row in enumerate(obj["quality_verifications"]):
            if isinstance(row, dict) and (not row.get("check_id") or not row.get("evidence")):
                issue(f"quality_verifications[{i}]", "专项复核需要清单编号和证据")
    for name in (("spec_compliance" if role == "development" else "open_findings"), "quality_verifications"):
        try:
            validate_items(obj.get(name, []), catalog or {})
        except ValueError as exc:
            issue(name, str(exc))
    if role == "code-review":
        for field, verdict in (("open_findings", "review_conclusion"), ("sql_open_findings", "sql_review_conclusion")):
            if field not in obj and verdict not in obj:
                continue
            rows = obj.get(field)
            counts = Counter()
            if not isinstance(rows, list):
                issue(field, "需要数组")
                continue
            for i, item in enumerate(rows):
                sev = item.get("severity") if isinstance(item, dict) else None
                if sev not in ("Blocker", "Major", "Needs manual confirmation", "Minor"):
                    issue(f"{field}[{i}].severity", "缺少有效严重度")
                else:
                    counts[sev] += 1
            expected = expected_review_conclusion(counts)
            if review_v2 and verdict == "review_conclusion" and "code_review_conclusion" in obj:
                verdict = "code_review_conclusion"
            if review_v2 and verdict == "sql_review_conclusion" and not rows and obj.get(verdict) == "不适用":
                continue
            if obj.get(verdict) != expected:
                issue(verdict, "与问题严重度不一致", expected=expected)
        return errors

    rows = obj.get("spec_compliance")
    if not isinstance(rows, list):
        issue("spec_compliance", "需要对象数组")
        rows = []
    seen = set()
    for i, item in enumerate(rows):
        key = f"spec_compliance[{i}]"
        if not isinstance(item, dict):
            issue(key, "需要对象")
            continue
        code = item.get("rule_code")
        if not isinstance(code, str) or not code.strip() or code in seen:
            issue(key + ".rule_code", "编号缺失或重复")
            code = ""
        else:
            seen.add(code)
        status = item.get("status")
        if status == "compliant":
            if code in open_codes:
                issue(key + ".status", "仍有未决扫描项")
            evidence = item.get("evidence")
            if not isinstance(evidence, list) or not evidence:
                issue(key + ".evidence", "符合必须附非空证据数组")
            else:
                for j, ref in enumerate(evidence):
                    location(ref, f"{key}.evidence[{j}]", item)
        elif status == "not_applicable":
            if not isinstance(item.get("reason"), str) or len(item["reason"].strip()) < 4:
                issue(key + ".reason", "请写明具体不适用原因，至少四字")
        elif status == "exempted":
            if code not in exempted:
                issue(key + ".status", "未获人工豁免")
        else:
            issue(key + ".status", "填写 compliant/not_applicable/已批准的 exempted")
    missing = sorted(set(loaded) - seen - set(exempted))
    if missing:
        issue("spec_compliance", "缺少规则自检", missing=missing)
    items = obj.get("implementation")
    if not isinstance(items, list) or (repos and not items):
        issue("implementation", "列出关键变更、预期、实际结果和验证方式")
        return errors
    for i, item in enumerate(items):
        key = f"implementation[{i}]"
        if not isinstance(item, dict) or "capability_id" in item:
            issue(key, "需要本次实现证据")
            continue
        location(item, key, item)
        for name in ("expected", "observed"):
            if not isinstance(item.get(name), str) or not item[name].strip():
                issue(key + "." + name, "不可为空")
        if item.get("verification") not in ("static", "executed", "unverified"):
            issue(key + ".verification", "填写 static/executed/unverified")
        elif item["verification"] == "executed" and not (
                isinstance(item.get("command"), str) and item["command"].strip()):
            issue(key + ".command", "实跑需记录脱敏验证命令")
    return errors
