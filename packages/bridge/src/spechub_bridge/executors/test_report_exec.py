"""Test Analysis Agent deterministic executors:
1. `classify_snapshot_risk_signals`: local-only risk classification from git review snapshot (never uploads full diff).
2. `save_test_plan`: Step-1 requirement-first baseline persistence (`test-plan.json`) with idempotent conflict guard.
3. `render_test_analysis_report`: Step-2 strict structural/evidence/baseline verification + deterministic HTML rendering
   (`test-result.json`, `test-cases.html`, `test-report.html`) with zero `<script>` tags for empty-sandbox preview.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final

from spechub_bridge.executors.git_exec import resolve_repo_path
from spechub_bridge.local_store import BridgeError

VALID_CASE_STATUSES: Final[tuple[str, ...]] = (
    "MATCH",
    "MISMATCH",
    "NEEDS_CONFIRMATION",
    "UNVERIFIED",
    "NOT_APPLICABLE",
)

_DOC_EXTS = (".md", ".markdown", ".txt", ".rst", ".adoc")
_STYLE_EXTS = (".css", ".scss", ".sass", ".less", ".styl")
_EXEC_UNKNOWN_EXTS = (".sh", ".bash", ".zsh", ".bat", ".cmd", ".ps1", ".exe", ".dll", ".so", ".dylib", ".jar", ".bin")
_CODE_EXTS = (".java", ".kt", ".py", ".ts", ".tsx", ".js", ".jsx", ".vue", ".go", ".rs", ".sql", ".xml", ".yml", ".yaml")

_HIGH_RISK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("new_api", re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping|@router\.(get|post|put|delete|patch)|Route\(")),
    ("auth_or_perm", re.compile(r"@PreAuthorize|@Secured|hasPermission|SecurityContext|authorize|permission|org_id|tenant_id", re.I)),
    ("file_handling", re.compile(r"MultipartFile|FileInputStream|FileOutputStream|Files\.(read|write|copy)|upload|download", re.I)),
    ("third_party_call", re.compile(r"RestTemplate|WebClient|FeignClient|HttpClient|OkHttp|httpx\.|requests\.|axios\.|fetch\(", re.I)),
    ("persistence_write", re.compile(r"@Transactional|\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b|\.(save|insert|update|delete)\w*\(", re.I)),
    ("sensitive_data", re.compile(r"\b(password|passwd|idCard|id_card|bankCard|secret|privateKey|accessToken|mobile|phone)\b", re.I)),
    ("state_transition", re.compile(r"\b(status|state|stage|workflow|approve|reject|withdraw|cancel)\b", re.I)),
    ("core_submit", re.compile(r"\b(submit|apply|dispatch|commit|order|pay|refund|born|subsidy)\b", re.I)),
]

_INTERACTIVE_STYLE_RE = re.compile(r"\b(display\s*:\s*none|visibility\s*:|pointer-events\s*:|z-index\s*:|opacity\s*:\s*0|disabled)\b", re.I)
_LINE_RANGE_RE = re.compile(r"^(\d+)(?:-(\d+))?$")


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def classify_snapshot_risk_signals(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """Classify local git review snapshot into structured risk signals without exposing raw diffs."""
    if not isinstance(snapshot, dict):
        return {"classified": False, "snapshot_empty": True, "unknown_executable": False, "risk_tags": []}

    snaps = snapshot.get("snapshots") or []
    if not isinstance(snaps, list) or not snaps:
        return {"classified": True, "snapshot_empty": True, "unknown_executable": False, "risk_tags": []}

    all_files: list[str] = []
    added_lines: list[str] = []
    for rs in snaps:
        if not isinstance(rs, dict):
            continue
        files = rs.get("changed_files") or []
        all_files.extend(str(f) for f in files if f)
        diff_txt = str(rs.get("diff_text") or rs.get("diff") or "")
        for line in diff_txt.splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                added_lines.append(line[1:])

    if not all_files:
        return {"classified": True, "snapshot_empty": True, "unknown_executable": False, "risk_tags": []}

    risk_tags: set[str] = set()
    unknown_exec = False
    only_docs = True
    only_styles = True
    has_interactive_style = False
    has_ui_files = False
    has_backend_code = False

    for f in all_files:
        lf = f.lower()
        if lf.endswith(_EXEC_UNKNOWN_EXTS):
            unknown_exec = True
            risk_tags.add("unknown_executable")
            only_docs = False
            only_styles = False
            continue
        if lf.endswith(("api_draft.json", "openapi.json", "openapi.yaml", "swagger.json", "swagger.yaml")):
            risk_tags.add("contract_change")
            only_docs = False
            only_styles = False
            continue
        if lf.endswith(".sql"):
            risk_tags.add("persistence_write")
            only_docs = False
            only_styles = False
            continue
        if lf.endswith(_DOC_EXTS):
            only_styles = False
            continue
        if lf.endswith(_STYLE_EXTS):
            only_docs = False
            continue
        only_docs = False
        only_styles = False
        if lf.endswith((".vue", ".tsx", ".jsx", ".ts", ".js")):
            has_ui_files = True
        elif lf.endswith(_CODE_EXTS):
            has_backend_code = True
        else:
            unknown_exec = True
            risk_tags.add("unknown_executable")

    joined_added = "\n".join(added_lines)

    if only_docs:
        risk_tags.add("docs_only")
    elif only_styles:
        if _INTERACTIVE_STYLE_RE.search(joined_added):
            has_interactive_style = True
            risk_tags.add("style_interactive")
        else:
            risk_tags.add("non_interactive_style")
    else:
        # Check if all non-empty added lines are pure comments
        non_empty = [ln.strip() for ln in added_lines if ln.strip()]
        if non_empty and all(
            ln.startswith(("//", "#", "/*", "*", "*/", "<!--", "-->")) for ln in non_empty
        ):
            risk_tags.add("comments_only")
        else:
            for tag, pat in _HIGH_RISK_PATTERNS:
                if pat.search(joined_added):
                    risk_tags.add(tag)
            if not (risk_tags - {"unknown_executable"}):
                if has_ui_files:
                    risk_tags.add("ui_interaction")
                elif has_backend_code:
                    risk_tags.add("local_logic")

    return {
        "classified": True,
        "snapshot_empty": False,
        "unknown_executable": unknown_exec,
        "has_interactive_style": has_interactive_style,
        "file_count": len(all_files),
        "risk_tags": sorted(risk_tags),
    }


def save_test_plan(plan: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    """Validate and persist Step-1 requirement-first baseline (`test-plan.json`)."""
    if not isinstance(plan, dict):
        raise BridgeError("INVALID_TEST_PLAN", "plan 必须为 JSON 对象。")

    points = plan.get("points")
    cases = plan.get("cases")
    if not isinstance(points, list) or not points:
        raise BridgeError("INVALID_TEST_PLAN", "test-plan 必须包含非空 points 数组（业务测试点）。")
    if not isinstance(cases, list) or not cases:
        raise BridgeError("INVALID_TEST_PLAN", "test-plan 必须包含非空 cases 数组（首轮业务预期用例）。")

    seen_point_ids: set[str] = set()
    norm_points: list[dict[str, Any]] = []
    for idx, pt in enumerate(points, 1):
        if not isinstance(pt, dict):
            raise BridgeError("INVALID_TEST_PLAN", f"points[{idx}] 必须为对象。")
        pid = str(pt.get("id") or "").strip()
        rule = str(pt.get("rule") or "").strip()
        basis = str(pt.get("basis") or "").strip()
        if not pid or not rule or not basis:
            raise BridgeError("INVALID_TEST_PLAN", f"points[{idx}] 缺少必填字段 id / rule / basis。")
        if pid in seen_point_ids:
            raise BridgeError("INVALID_TEST_PLAN", f"存在重复的测试点 ID: {pid}")
        seen_point_ids.add(pid)
        norm_points.append({"id": pid, "rule": rule, "basis": basis})

    seen_case_ids: set[str] = set()
    norm_cases: list[dict[str, Any]] = []
    for idx, c in enumerate(cases, 1):
        if not isinstance(c, dict):
            raise BridgeError("INVALID_TEST_PLAN", f"cases[{idx}] 必须为对象。")
        cid = str(c.get("id") or "").strip()
        title = str(c.get("title") or "").strip()
        expected = str(c.get("expected") or "").strip()
        pids = c.get("point_ids") or []
        if not cid or not title or not expected:
            raise BridgeError("INVALID_TEST_PLAN", f"cases[{idx}] 缺少必填字段 id / title / expected。")
        if cid in seen_case_ids:
            raise BridgeError("INVALID_TEST_PLAN", f"存在重复的用例 ID: {cid}")
        if not isinstance(pids, list) or not pids:
            raise BridgeError("INVALID_TEST_PLAN", f"用例 {cid} 必须通过 point_ids 关联至少一个测试点。")
        for pid in pids:
            if str(pid) not in seen_point_ids:
                raise BridgeError("INVALID_TEST_PLAN", f"用例 {cid} 引用了不存在的测试点 ID: {pid}")
        seen_case_ids.add(cid)
        norm_cases.append(
            {
                "id": cid,
                "point_ids": [str(p) for p in pids],
                "origin": str(c.get("origin") or "REQUIREMENT"),
                "priority": str(c.get("priority") or "P1"),
                "level": str(c.get("level") or "SERVICE"),
                "title": title,
                "preconditions": list(c.get("preconditions") or []),
                "input": c.get("input") if c.get("input") is not None else {},
                "steps": [str(s) for s in (c.get("steps") or [])],
                "expected": expected,
            }
        )

    normalized = {
        "schema_version": "1.0",
        "points": norm_points,
        "cases": norm_cases,
        "open_questions": [str(q) for q in (plan.get("open_questions") or []) if str(q).strip()],
    }
    plan_text = json.dumps(normalized, ensure_ascii=False, indent=2) + "\n"
    plan_sha = _sha256(_canonical_json(normalized))

    output_dir.mkdir(parents=True, exist_ok=True)
    plan_path = output_dir / "test-plan.json"
    if plan_path.exists():
        existing_raw = json.loads(plan_path.read_text(encoding="utf-8"))
        existing_sha = _sha256(_canonical_json(existing_raw))
        if existing_sha == plan_sha:
            return {
                "idempotent_replay": True,
                "plan_path": str(plan_path),
                "plan_sha256": plan_sha,
                "point_count": len(norm_points),
                "case_count": len(norm_cases),
            }
        raise BridgeError(
            "TEST_PLAN_CONFLICT",
            "本轮执行已保存过不同的首轮业务预期基线 (test-plan.json)，禁止在读完代码后篡改首轮预期！",
            details={"existing_plan_sha256": existing_sha, "incoming_plan_sha256": plan_sha},
        )

    plan_path.write_text(plan_text, encoding="utf-8")
    return {
        "idempotent_replay": False,
        "plan_path": str(plan_path),
        "plan_sha256": plan_sha,
        "point_count": len(norm_points),
        "case_count": len(norm_cases),
    }


def compute_test_conclusion(counts: dict[str, int], total_cases: int, has_baseline: bool = True) -> str:
    """Deterministic conclusion priority (Section 6.3):
    Empty cases / all NOT_APPLICABLE / missing baseline -> UNVERIFIED (never MATCH).
    Otherwise: MISMATCH > NEEDS_CONFIRMATION > UNVERIFIED > MATCH.
    """
    if not has_baseline or total_cases <= 0:
        return "UNVERIFIED"
    if counts.get("NOT_APPLICABLE", 0) == total_cases:
        return "UNVERIFIED"
    if counts.get("MISMATCH", 0) > 0:
        return "MISMATCH"
    if counts.get("NEEDS_CONFIRMATION", 0) > 0:
        return "NEEDS_CONFIRMATION"
    if counts.get("UNVERIFIED", 0) > 0:
        return "UNVERIFIED"
    return "MATCH"


def _verify_evidence_location(ev: dict[str, Any], code_roots: list[str], allowed_repos: set[str]) -> None:
    repo = str(ev.get("repo") or "").strip()
    rel_file = str(ev.get("file") or "").strip().replace("\\", "/").lstrip("/")
    if not repo or not rel_file:
        raise BridgeError("INVALID_TEST_EVIDENCE", f"证据项缺少 repo 或 file: {ev}")
    if allowed_repos and repo not in allowed_repos:
        raise BridgeError("INVALID_TEST_EVIDENCE", f"证据引用了未授权仓库 '{repo}'（允许: {sorted(allowed_repos)}）。")
    if ".." in rel_file.split("/"):
        raise BridgeError("INVALID_TEST_EVIDENCE", f"证据文件路径越界: {rel_file}")
    if not code_roots:
        return
    resolved = resolve_repo_path(repo, code_roots)
    repo_root = resolved[0] if isinstance(resolved, tuple) else resolved
    target = (repo_root / rel_file).resolve()
    if not target.is_relative_to(repo_root) or not target.is_file():
        raise BridgeError("INVALID_TEST_EVIDENCE", f"证据文件在本地仓库中不存在: {repo}/{rel_file}")
    lines_raw = ev.get("lines") or []
    if lines_raw:
        total_lines = len(target.read_text(encoding="utf-8", errors="replace").splitlines())
        for item in lines_raw:
            m = _LINE_RANGE_RE.match(str(item).strip())
            if not m:
                raise BridgeError("INVALID_TEST_EVIDENCE", f"证据行号格式非法: {item!r}（应为 '12' 或 '12-20'）")
            start_ln = int(m.group(1))
            end_ln = int(m.group(2) or start_ln)
            if start_ln < 1 or end_ln < start_ln or end_ln > max(total_lines, 1):
                raise BridgeError(
                    "INVALID_TEST_EVIDENCE",
                    f"证据行号越界: {repo}/{rel_file}:{item}（文件实际共 {total_lines} 行）。",
                )


def render_test_analysis_report(
    *,
    result: dict[str, Any],
    output_dir: Path,
    story_key: str,
    track_key: str,
    execution_id: str,
    depth: str,
    code_tree_sha: dict[str, Any],
    code_roots: list[str],
    allowed_repos: list[str] | None = None,
    required_rule_codes: list[str] | None = None,
) -> dict[str, Any]:
    """Validate Step-2 test analysis result against Step-1 plan & local files, then render JSON + 2 HTML files."""
    if not isinstance(result, dict):
        raise BridgeError("INVALID_TEST_RESULT", "result 必须为 JSON 对象。")

    plan_path = output_dir / "test-plan.json"
    if not plan_path.is_file():
        raise BridgeError(
            "TEST_PLAN_REQUIRED",
            "尚未保存首轮业务预期基线 (test-plan.json)，请先调用 test_plan_save 后再生成测试报告。",
        )
    plan_data = json.loads(plan_path.read_text(encoding="utf-8"))
    plan_sha = _sha256(_canonical_json(plan_data))

    # Reject forged runtime execution counts
    if result.get("executed_count") not in (None, 0):
        raise BridgeError("FORGED_EXECUTION_COUNT", "首版测试分析仅做静态分析，executed_count 必须为 0，禁止伪造执行数量。")
    if result.get("method") not in (None, "STATIC_ANALYSIS"):
        raise BridgeError("INVALID_METHOD", "首版 method 必须为 'STATIC_ANALYSIS'。")

    points = result.get("points") or []
    cases = result.get("cases") or []
    branches = result.get("branches") or []
    rules = result.get("rules") or []
    findings = result.get("findings") or []
    limitations = [str(x) for x in (result.get("limitations") or []) if str(x).strip()]

    if not isinstance(points, list) or not isinstance(cases, list):
        raise BridgeError("INVALID_TEST_RESULT", "points 和 cases 必须为数组。")

    # 1. Verify points uniqueness & that all Step-1 points are preserved unchanged
    point_map: dict[str, dict[str, Any]] = {}
    for pt in points:
        if not isinstance(pt, dict):
            raise BridgeError("INVALID_TEST_RESULT", "points 项必须为对象。")
        pid = str(pt.get("id") or "").strip()
        if not pid:
            raise BridgeError("INVALID_TEST_RESULT", "存在缺少 id 的测试点。")
        if pid in point_map:
            raise BridgeError("DUPLICATE_ID", f"重复的测试点 ID: {pid}")
        point_map[pid] = pt

    for orig_pt in plan_data.get("points") or []:
        oid = orig_pt["id"]
        if oid not in point_map:
            raise BridgeError("PLAN_TAMPERED", f"首轮测试点 {oid} 被删除，禁止删改首轮预期基线。")
        if str(point_map[oid].get("basis") or "").strip() != str(orig_pt.get("basis") or "").strip():
            raise BridgeError("PLAN_TAMPERED", f"首轮测试点 {oid} 的依据 (basis) 被篡改。")

    # 2. Verify branches uniqueness
    branch_map: dict[str, dict[str, Any]] = {}
    for br in branches:
        if not isinstance(br, dict):
            raise BridgeError("INVALID_TEST_RESULT", "branches 项必须为对象。")
        bid = str(br.get("id") or "").strip()
        if not bid:
            raise BridgeError("INVALID_TEST_RESULT", "存在缺少 id 的分支项。")
        if bid in branch_map:
            raise BridgeError("DUPLICATE_ID", f"重复的分支 ID: {bid}")
        branch_map[bid] = br

    # 3. Verify findings uniqueness & collect referenced case_ids
    finding_map: dict[str, dict[str, Any]] = {}
    mismatch_linked_cases: set[str] = set()
    for fd in findings:
        if not isinstance(fd, dict):
            raise BridgeError("INVALID_TEST_RESULT", "findings 项必须为对象。")
        fid = str(fd.get("id") or "").strip()
        if not fid:
            raise BridgeError("INVALID_TEST_RESULT", "存在缺少 id 的问题项 (finding)。")
        if fid in finding_map:
            raise BridgeError("DUPLICATE_ID", f"重复的问题 ID: {fid}")
        fcases = fd.get("case_ids") or []
        if not isinstance(fcases, list) or not fcases:
            raise BridgeError("INVALID_TEST_RESULT", f"问题 {fid} 必须通过 case_ids 关联至少一条用例。")
        finding_map[fid] = fd
        for cid in fcases:
            mismatch_linked_cases.add(str(cid))

    # 4. Verify cases uniqueness, Step-1 preservation, dangling refs, evidence & status rules
    allowed_repo_set = set(allowed_repos or [])
    case_map: dict[str, dict[str, Any]] = {}
    counts: dict[str, int] = {k: 0 for k in VALID_CASE_STATUSES}

    for c in cases:
        if not isinstance(c, dict):
            raise BridgeError("INVALID_TEST_RESULT", "cases 项必须为对象。")
        cid = str(c.get("id") or "").strip()
        if not cid:
            raise BridgeError("INVALID_TEST_RESULT", "存在缺少 id 的用例。")
        if cid in case_map:
            raise BridgeError("DUPLICATE_ID", f"重复的用例 ID: {cid}")
        case_map[cid] = c

        status = str(c.get("status") or "").strip()
        if status not in counts:
            raise BridgeError(
                "INVALID_CASE_STATUS",
                f"用例 {cid} 的 status 非法: {status!r}（允许: {list(VALID_CASE_STATUSES)}）。",
            )
        counts[status] += 1

        # Point & branch reference integrity
        for pid in c.get("point_ids") or []:
            if str(pid) not in point_map:
                raise BridgeError("DANGLING_REFERENCE", f"用例 {cid} 引用了不存在的测试点 ID: {pid}")
        for bid in c.get("branch_ids") or []:
            if str(bid) not in branch_map:
                raise BridgeError("DANGLING_REFERENCE", f"用例 {cid} 引用了不存在的分支 ID: {bid}")

        ev_list = c.get("evidence") or []
        if not isinstance(ev_list, list):
            raise BridgeError("INVALID_TEST_EVIDENCE", f"用例 {cid} 的 evidence 必须为数组。")
        for ev in ev_list:
            if not isinstance(ev, dict):
                raise BridgeError("INVALID_TEST_EVIDENCE", f"用例 {cid} 包含非对象证据项。")
            _verify_evidence_location(ev, code_roots, allowed_repo_set)

        inferred = str(c.get("inferred") or "").strip()
        retest = str(c.get("retest") or "").strip()
        if status == "MATCH":
            if not ev_list or not inferred:
                raise BridgeError(
                    "MISSING_EVIDENCE",
                    f"用例 {cid} 标记为 MATCH（静态符合），但缺少源码位置 evidence 或推演结果 inferred。",
                )
        elif status == "MISMATCH":
            if not ev_list or not inferred or cid not in mismatch_linked_cases:
                raise BridgeError(
                    "MISSING_EVIDENCE",
                    f"用例 {cid} 标记为 MISMATCH（明确偏差），必须提供 evidence、inferred 并在 findings 中关联该用例。",
                )
        elif status == "NEEDS_CONFIRMATION":
            if not inferred and not str(c.get("question") or "").strip():
                raise BridgeError(
                    "MISSING_EVIDENCE",
                    f"用例 {cid} 标记为 NEEDS_CONFIRMATION（待确认），必须说明待确认问题或推演分歧。",
                )
        elif status == "UNVERIFIED":
            if not inferred and not retest:
                raise BridgeError(
                    "MISSING_EVIDENCE",
                    f"用例 {cid} 标记为 UNVERIFIED（未验证），必须说明缺口或复测建议 (retest)。",
                )
        elif status == "NOT_APPLICABLE":
            if not inferred:
                raise BridgeError(
                    "MISSING_EVIDENCE",
                    f"用例 {cid} 标记为 NOT_APPLICABLE（不适用），必须在 inferred 中写明排除理由。",
                )

    # Check Step-1 cases were NOT deleted or had their `expected` modified
    for orig_c in plan_data.get("cases") or []:
        oid = orig_c["id"]
        if oid not in case_map:
            raise BridgeError("PLAN_TAMPERED", f"首轮业务用例 {oid} 被删除，禁止删改首轮业务预期。")
        if str(case_map[oid].get("expected") or "").strip() != str(orig_c.get("expected") or "").strip():
            raise BridgeError("PLAN_TAMPERED", f"首轮业务用例 {oid} 的 expected（业务预期）被改写，发现冲突应标 MISMATCH 而非改预期！")

    # Check reverse references from branches & findings to cases
    for bid, br in branch_map.items():
        for cid in br.get("case_ids") or []:
            if str(cid) not in case_map:
                raise BridgeError("DANGLING_REFERENCE", f"分支 {bid} 引用了不存在的用例 ID: {cid}")
    for fid, fd in finding_map.items():
        for cid in fd.get("case_ids") or []:
            if str(cid) not in case_map:
                raise BridgeError("DANGLING_REFERENCE", f"问题 {fid} 引用了不存在的用例 ID: {cid}")

    # 5. Verify required security/company rules are all accounted for (either linked to a case or have gap_reason)
    rule_by_code: dict[str, dict[str, Any]] = {}
    for r in rules:
        if not isinstance(r, dict):
            raise BridgeError("INVALID_TEST_RESULT", "rules 项必须为对象。")
        rc = str(r.get("rule_code") or r.get("code") or "").strip()
        if rc:
            rule_by_code[rc] = r
            applicable = r.get("applicable", True)
            linked = r.get("case_ids") or []
            reason = str(r.get("gap_reason") or r.get("reason") or "").strip()
            if applicable and not linked and not reason:
                raise BridgeError(
                    "RULE_COVERAGE_GAP",
                    f"适用强制规范 {rc} 既未关联用例 (case_ids)，也未写明未验证原因 (gap_reason)。",
                )
    for req_code in required_rule_codes or []:
        if req_code not in rule_by_code:
            raise BridgeError(
                "RULE_OMITTED",
                f"本轮已加载的强制规范 {req_code} 在测试结果 rules 清单中被遗漏，请补充关联用例或不适用依据。",
            )

    # 6. Compute deterministic conclusion & assemble canonical result JSON
    baseline = dict(result.get("baseline") or {})
    baseline["plan_sha256"] = plan_sha
    baseline["code_tree_sha"] = code_tree_sha
    has_baseline = bool(plan_sha)
    conclusion = compute_test_conclusion(counts, len(cases), has_baseline=has_baseline)

    final_result = {
        "schema_version": "1.0",
        "story_key": story_key,
        "track_key": track_key,
        "execution_id": execution_id,
        "depth": depth,
        "method": "STATIC_ANALYSIS",
        "executed_count": 0,
        "test_conclusion": conclusion,
        "counts": counts,
        "total_cases": len(cases),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "baseline": baseline,
        "points": points,
        "cases": cases,
        "branches": branches,
        "rules": rules,
        "findings": findings,
        "limitations": limitations,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    result_path = output_dir / "test-result.json"
    cases_html_path = output_dir / "test-cases.html"
    report_html_path = output_dir / "test-report.html"

    result_text = json.dumps(final_result, ensure_ascii=False, indent=2) + "\n"
    cases_html = _render_cases_html(final_result)
    report_html = _render_report_html(final_result)

    result_path.write_text(result_text, encoding="utf-8")
    cases_html_path.write_text(cases_html, encoding="utf-8")
    report_html_path.write_text(report_html, encoding="utf-8")

    return {
        "test_conclusion": conclusion,
        "counts": counts,
        "total_cases": len(cases),
        "executed_count": 0,
        "method": "STATIC_ANALYSIS",
        "depth": depth,
        "baseline": baseline,
        "files": {
            "test-plan.json": {"path": str(plan_path), "sha256": _sha256(plan_path.read_text(encoding="utf-8"))},
            "test-result.json": {"path": str(result_path), "sha256": _sha256(result_text)},
            "test-cases.html": {"path": str(cases_html_path), "sha256": _sha256(cases_html)},
            "test-report.html": {"path": str(report_html_path), "sha256": _sha256(report_html)},
        },
    }


_BASE_CSS = """
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#f8fafc;color:#0f172a;margin:0;padding:24px;line-height:1.55;}
.wrap{max-width:1080px;margin:0 auto;}
.card{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:18px 20px;margin-bottom:16px;}
.banner{background:#eff6ff;border:1px solid #bfdbfe;color:#1e40af;padding:10px 14px;border-radius:8px;font-size:13px;margin-bottom:16px;}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin:12px 0;}
.kpi{background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;}
.kpi .lbl{font-size:12px;color:#64748b;}.kpi .val{font-size:20px;font-weight:700;margin-top:2px;}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;}
.b-MISMATCH{background:#fee2e2;color:#b91c1c;}
.b-NEEDS_CONFIRMATION{background:#fef3c7;color:#b45309;}
.b-UNVERIFIED{background:#e0e7ff;color:#3730a3;}
.b-MATCH{background:#dcfce7;color:#15803d;}
.b-NOT_APPLICABLE{background:#f1f5f9;color:#475569;}
table{width:100%;border-collapse:collapse;font-size:13px;margin-top:8px;}
th,td{border:1px solid #e2e8f0;padding:8px 10px;text-align:left;vertical-align:top;}
th{background:#f1f5f9;color:#334155;}
details{border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;margin-bottom:10px;background:#fff;}
summary{cursor:pointer;font-weight:600;}
pre{background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;overflow-x:auto;font-size:12px;white-space:pre-wrap;}
.muted{color:#64748b;font-size:12px;}
"""

_CONCLUSION_LABELS = {
    "MISMATCH": "存在明确偏差",
    "NEEDS_CONFIRMATION": "存在待确认项",
    "UNVERIFIED": "存在未验证项",
    "MATCH": "静态符合",
}


def _render_evidence_html(ev_list: list[dict[str, Any]]) -> str:
    if not ev_list:
        return "<span class='muted'>无</span>"
    parts = []
    for ev in ev_list:
        repo = _esc(ev.get("repo"))
        fp = _esc(ev.get("file"))
        lines = ", ".join(_esc(ln) for ln in (ev.get("lines") or []))
        loc = f"{repo}/{fp}" + (f":{lines}" if lines else "")
        parts.append(f"<code>{loc}</code>")
    return "<br/>".join(parts)


def _render_report_html(data: dict[str, Any]) -> str:
    conc = str(data["test_conclusion"])
    counts = data["counts"]
    order_rank = {"MISMATCH": 0, "NEEDS_CONFIRMATION": 1, "UNVERIFIED": 2, "MATCH": 3, "NOT_APPLICABLE": 4}
    sorted_cases = sorted(data["cases"], key=lambda x: (order_rank.get(str(x.get("status")), 9), str(x.get("id"))))

    findings_rows = ""
    for fd in data.get("findings") or []:
        cids = ", ".join(_esc(c) for c in (fd.get("case_ids") or []))
        rev_ref = f"（关联评审: {_esc(fd.get('review_issue_id'))}）" if fd.get("review_issue_id") else ""
        findings_rows += (
            f"<tr><td>{_esc(fd.get('id'))}</td><td>{cids}</td>"
            f"<td>{_esc(fd.get('trigger') or fd.get('title'))}{rev_ref}</td>"
            f"<td>{_esc(fd.get('impact'))}</td><td>{_esc(fd.get('suggestion'))}</td></tr>"
        )

    case_rows = ""
    for c in sorted_cases:
        st = str(c.get("status"))
        case_rows += (
            f"<tr><td><a id='case-{_esc(c.get('id'))}'>{_esc(c.get('id'))}</a></td>"
            f"<td><span class='badge b-{_esc(st)}'>{_esc(st)}</span></td>"
            f"<td>{_esc(c.get('title'))}</td>"
            f"<td>{_esc(c.get('inferred'))}</td>"
            f"<td>{_render_evidence_html(c.get('evidence') or [])}</td>"
            f"<td>{_esc(c.get('retest'))}</td></tr>"
        )

    rule_rows = ""
    for r in data.get("rules") or []:
        rc = _esc(r.get("rule_code") or r.get("code"))
        app = "适用" if r.get("applicable", True) else "不适用"
        cids = ", ".join(_esc(x) for x in (r.get("case_ids") or [])) or "-"
        gap = _esc(r.get("gap_reason") or r.get("reason") or "-")
        rule_rows += f"<tr><td>{rc}</td><td>{app}</td><td>{cids}</td><td>{gap}</td></tr>"

    lim_items = "".join(f"<li>{_esc(x)}</li>" for x in (data.get("limitations") or [])) or "<li>无额外说明</li>"

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/><title>测试分析报告 - {_esc(data['story_key'])} / {_esc(data['track_key'])}</title>
<style>{_BASE_CSS}</style></head><body><div class="wrap">
<div class="banner"><strong>静态分析，实际执行 0 条</strong> ｜ 结论仅基于需求基线与本地源码路径推演，未执行编译、接口请求或数据库操作。</div>
<div class="card">
  <h2 style="margin:0 0 8px 0;">测试分析报告：{_esc(data['story_key'])} / {_esc(data['track_key'])}</h2>
  <div class="muted">执行 ID：{_esc(data['execution_id'])} ｜ 分析深度：{_esc(data['depth'])} ｜ 生成时间：{_esc(data['generated_at'])}</div>
  <div style="margin-top:10px;">综合结论：<span class="badge b-{_esc(conc)}">{_esc(_CONCLUSION_LABELS.get(conc, conc))} ({_esc(conc)})</span></div>
  <div class="grid">
    <div class="kpi"><div class="lbl">实际执行数</div><div class="val">0</div></div>
    <div class="kpi"><div class="lbl">明确偏差 (MISMATCH)</div><div class="val">{counts.get('MISMATCH', 0)}</div></div>
    <div class="kpi"><div class="lbl">待确认 (NEEDS_CONFIRMATION)</div><div class="val">{counts.get('NEEDS_CONFIRMATION', 0)}</div></div>
    <div class="kpi"><div class="lbl">未验证 (UNVERIFIED)</div><div class="val">{counts.get('UNVERIFIED', 0)}</div></div>
    <div class="kpi"><div class="lbl">静态符合 (MATCH)</div><div class="val">{counts.get('MATCH', 0)}</div></div>
    <div class="kpi"><div class="lbl">不适用 (NOT_APPLICABLE)</div><div class="val">{counts.get('NOT_APPLICABLE', 0)}</div></div>
  </div>
</div>
<div class="card"><h3>明确偏差与风险发现 ({len(data.get('findings') or [])})</h3>
  {("<table><thead><tr><th>问题 ID</th><th>关联用例</th><th>触发条件</th><th>影响</th><th>建议</th></tr></thead><tbody>" + findings_rows + "</tbody></table>") if findings_rows else "<div class='muted'>本轮未发现明确偏差问题。</div>"}
</div>
<div class="card"><h3>场景分析总览（按风险排序）</h3>
  <table><thead><tr><th>用例 ID</th><th>结论</th><th>场景标题</th><th>源码推演结果</th><th>源码证据</th><th>复测建议</th></tr></thead><tbody>{case_rows}</tbody></table>
</div>
<div class="card"><h3>适用规范与安全覆盖 ({len(data.get('rules') or [])})</h3>
  {("<table><thead><tr><th>规范编号/章节</th><th>适用性</th><th>关联用例</th><th>缺口/依据说明</th></tr></thead><tbody>" + rule_rows + "</tbody></table>") if rule_rows else "<div class='muted'>本轮无额外强制规范条目。</div>"}
</div>
<div class="card"><h3>静态分析边界与局限</h3><ul>{lim_items}</ul></div>
</div></body></html>"""


def _render_cases_html(data: dict[str, Any]) -> str:
    blocks = []
    for c in data["cases"]:
        cid = _esc(c.get("id"))
        st = _esc(c.get("status"))
        inp_txt = _esc(json.dumps(c.get("input"), ensure_ascii=False, indent=2)) if isinstance(c.get("input"), (dict, list)) else _esc(c.get("input"))
        steps_html = "".join(f"<li>{_esc(s)}</li>" for s in (c.get("steps") or []))
        pre_html = "".join(f"<li>{_esc(p)}</li>" for p in (c.get("preconditions") or [])) or "<li>无</li>"
        blocks.append(
            f"<details id='case-{cid}' open><summary>[{cid}] <span class='badge b-{st}'>{st}</span> "
            f"{_esc(c.get('title'))} <span class='muted'>({_esc(c.get('priority'))} / {_esc(c.get('level'))} / {_esc(c.get('origin'))})</span></summary>"
            f"<div style='margin-top:8px;'><strong>测试点：</strong>{', '.join(_esc(p) for p in (c.get('point_ids') or []))}</div>"
            f"<div><strong>前置条件：</strong><ul>{pre_html}</ul></div>"
            f"<div><strong>输入：</strong><pre>{inp_txt}</pre></div>"
            f"<div><strong>操作步骤：</strong><ol>{steps_html}</ol></div>"
            f"<div><strong>业务预期：</strong>{_esc(c.get('expected'))}</div>"
            f"<div><strong>源码推演：</strong>{_esc(c.get('inferred'))}</div>"
            f"<div><strong>源码证据：</strong>{_render_evidence_html(c.get('evidence') or [])}</div>"
            f"<div><strong>复测建议：</strong>{_esc(c.get('retest'))}</div>"
            f"</details>"
        )
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/><title>测试用例清单 - {_esc(data['story_key'])} / {_esc(data['track_key'])}</title>
<style>{_BASE_CSS}</style></head><body><div class="wrap">
<div class="banner"><strong>静态分析，实际执行 0 条</strong> ｜ 共 {len(data['cases'])} 条测试用例，可供人工复测与逐条核对。</div>
<h2>测试用例清单：{_esc(data['story_key'])} / {_esc(data['track_key'])}</h2>
<div class="muted" style="margin-bottom:14px;">执行 ID：{_esc(data['execution_id'])} ｜ 深度：{_esc(data['depth'])}</div>
{"".join(blocks)}
</div></body></html>"""
