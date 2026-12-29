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

from spechub_content.case_suite import expand, merge_round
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
    ("sensitive_data", re.compile(r"(?:^|[^a-zA-Z])(password|passwd|idCard|id_card|bankCard|secret|privateKey|accessToken|mobile|phone)(?=[A-Z0-9_(\s.,;:=\"']|$)|[a-z](Password|Passwd|IdCard|BankCard|Secret|PrivateKey|AccessToken|Mobile|Phone)(?=[A-Z0-9_(\s.,;:=\"']|$)")),
    ("state_transition", re.compile(r"(?:^|[^a-zA-Z])(status|state|stage|workflow|approve|reject|withdraw|cancel)(?=[A-Z0-9_(\s.,;:=\"']|$)|[a-z](Status|State|Stage|Workflow|Approve|Reject|Withdraw|Cancel)(?=[A-Z0-9_(\s.,;:=\"']|$)")),
    # CamelCase-safe core business & submit keywords (matches `submitMotherOrder` & `BornMotherServiceImpl`, avoids `border`)
    ("core_submit", re.compile(r"(?:^|[^a-zA-Z])(submit|apply|dispatch|commit|order|pay|refund|born|subsidy)(?=[A-Z0-9_(\s.,;:=\"'/-]|$)|[a-z](Submit|Apply|Dispatch|Commit|Order|Pay|Refund|Born|Subsidy)(?=[A-Z0-9_(\s.,;:=\"'/-]|$)")),
]

_INTERACTIVE_STYLE_RE = re.compile(
    r"(display\s*:\s*none|visibility\s*:|pointer-events\s*:|z-index\s*:|opacity\s*:\s*0(?:\.0+)?\b|disabled\b)",
    re.I,
)
_LINE_RANGE_RE = re.compile(r"^(\d+)(?:-(\d+))?$")


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def collect_snapshot_local_texts(snapshot: dict[str, Any] | None) -> tuple[str, list[str]]:
    """Combine local diff texts and untracked new text file bodies (never uploaded to server)."""
    if not isinstance(snapshot, dict):
        return "", []
    chunks: list[str] = []
    unreadable: list[str] = []
    for rs in snapshot.get("snapshots") or []:
        if not isinstance(rs, dict):
            continue
        d_txt = str(rs.get("diff_text") or rs.get("diff") or "")
        if d_txt:
            chunks.append(d_txt)
        ut = rs.get("untracked_texts")
        if isinstance(ut, dict):
            for fname, body in sorted(ut.items()):
                if body:
                    chunks.append(f"/* untracked:{fname} */\n{body}")
        for uf in rs.get("unreadable_untracked_files") or []:
            unreadable.append(f"{rs.get('repo') or ''}/{uf}".lstrip("/"))
    return "\n".join(chunks), unreadable


_C_LINE_COMMENT_EXTS = frozenset(
    {".java", ".kt", ".go", ".rs", ".js", ".jsx", ".ts", ".tsx", ".c", ".cpp", ".h", ".scss", ".sass", ".less", ".styl"}
)
_BLOCK_COMMENT_EXTS = _C_LINE_COMMENT_EXTS | {".css", ".sql"}
_HASH_COMMENT_EXTS = frozenset({".py", ".sh", ".bash", ".zsh", ".yml", ".yaml", ".toml", ".properties", ".ini", ".cfg"})
_HTML_COMMENT_EXTS = frozenset({".vue", ".html", ".htm", ".xml", ".svg", ".md", ".markdown"})
_INLINE_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/")
_INLINE_HTML_COMMENT_RE = re.compile(r"<!--.*?-->")


def _file_ext(path: str) -> str:
    p = path.strip().lower()
    idx = p.rfind(".")
    return p[idx:] if idx >= 0 else ""


def _is_pure_comment_line_for_ext(line: str, ext: str, *, in_block_comment: bool = False) -> bool:
    """Strictly verify whether a single line is 100% comment for `ext`.

    Without enclosing full-file block-comment context (`in_block_comment=True`),
    lines starting with `*` (e.g. `* 0.75;`) or unclosed openers are NEVER treated as comments.
    Lines with code after `-->` or `*/` (e.g. `<!-- submit --> <button @click="submit">`) return False.
    """
    if in_block_comment:
        return True
    s = line.strip()
    if not s:
        return True
    if ext in _C_LINE_COMMENT_EXTS and s.startswith("//"):
        return True
    if ext in _HASH_COMMENT_EXTS and s.startswith("#"):
        return True
    if ext == ".sql" and s.startswith("--"):
        return True
    if ext in _HTML_COMMENT_EXTS and "<!--" in s:
        stripped = _INLINE_HTML_COMMENT_RE.sub("", s).strip()
        if not stripped:
            return True
        return False
    if ext in _BLOCK_COMMENT_EXTS and "/*" in s:
        stripped = _INLINE_BLOCK_COMMENT_RE.sub("", s).strip()
        if not stripped:
            return True
        return False
    return False


def _untracked_file_lines_are_pure_comments(body: str, ext: str) -> bool:
    """Linear state-machine check for complete untracked text files (supports multi-line block comments)."""
    in_block: str | None = None  # "/*" | "<!--" | None
    for raw_ln in body.splitlines():
        s = raw_ln.strip()
        if not s:
            continue
        if in_block == "/*":
            end_i = s.find("*/")
            if end_i < 0:
                continue
            rest = s[end_i + 2 :].strip()
            in_block = None
            if rest and not _is_pure_comment_line_for_ext(rest, ext):
                return False
            continue
        if in_block == "<!--":
            end_i = s.find("-->")
            if end_i < 0:
                continue
            rest = s[end_i + 3 :].strip()
            in_block = None
            if rest and not _is_pure_comment_line_for_ext(rest, ext):
                return False
            continue
        if ext in _BLOCK_COMMENT_EXTS and s.startswith("/*") and "*/" not in s:
            in_block = "/*"
            continue
        if ext in _HTML_COMMENT_EXTS and s.startswith("<!--") and "-->" not in s:
            in_block = "<!--"
            continue
        if not _is_pure_comment_line_for_ext(s, ext):
            return False
    return in_block is None


def classify_snapshot_risk_signals(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """Classify local git review snapshot into structured risk signals without exposing raw diffs.

    Inspects BOTH added (`+`) and removed (`-`) diff lines, hunk headers (`@@ ... @@ ctx`),
    changed file paths, and local untracked text file bodies so behavioral removals,
    camelCase methods, interactive CSS toggles, and brand-new files are never mis-skipped.
    """
    if not isinstance(snapshot, dict):
        return {"classified": False, "snapshot_empty": True, "unknown_executable": False, "risk_tags": []}

    snaps = snapshot.get("snapshots") or []
    if not isinstance(snaps, list) or not snaps:
        return {"classified": True, "snapshot_empty": True, "unknown_executable": False, "risk_tags": []}

    all_files: list[str] = []
    changed_lines: list[tuple[str, str]] = []  # (ext, line_text)
    context_headers: list[str] = []
    untracked_items: list[tuple[str, str]] = []  # (ext, full_body)
    unreadable_files: list[str] = []

    for rs in snaps:
        if not isinstance(rs, dict):
            continue
        files = [str(f) for f in (rs.get("changed_files") or []) if f]
        all_files.extend(files)
        default_ext = _file_ext(files[0]) if len(files) == 1 else ""
        cur_ext = default_ext
        diff_txt = str(rs.get("diff_text") or rs.get("diff") or "")
        for line in diff_txt.splitlines():
            if line.startswith("diff --git "):
                parts = line.split()
                if len(parts) >= 4:
                    b_path = parts[3]
                    if b_path.startswith("b/"):
                        b_path = b_path[2:]
                    cur_ext = _file_ext(b_path)
            elif line.startswith("+++ "):
                b_path = line[4:].strip()
                if b_path and b_path != "/dev/null":
                    if b_path.startswith("b/"):
                        b_path = b_path[2:]
                    cur_ext = _file_ext(b_path)
            elif line.startswith("@@"):
                parts = line.split("@@")
                if len(parts) >= 3 and parts[2].strip():
                    context_headers.append(parts[2].strip())
            elif (line.startswith("+") and not line.startswith("+++")) or (
                line.startswith("-") and not line.startswith("---")
            ):
                changed_lines.append((cur_ext or default_ext, line[1:]))
        ut = rs.get("untracked_texts")
        if isinstance(ut, dict):
            for fname, body in ut.items():
                if body:
                    untracked_items.append((_file_ext(str(fname)), str(body)))
        for uf in rs.get("unreadable_untracked_files") or []:
            unreadable_files.append(f"{rs.get('repo') or ''}/{uf}".lstrip("/"))

    if not all_files:
        return {"classified": True, "snapshot_empty": True, "unknown_executable": False, "risk_tags": []}

    risk_tags: set[str] = set()
    unknown_exec = bool(unreadable_files)
    if unknown_exec:
        risk_tags.add("unknown_executable")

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

    changed_texts = [ln for _, ln in changed_lines]
    untracked_bodies = [body for _, body in untracked_items]
    analysis_corpus = "\n".join([*changed_texts, *context_headers, *untracked_bodies, *all_files])

    if only_docs and not unknown_exec:
        risk_tags.add("docs_only")
    elif only_styles and not unknown_exec:
        style_corpus = "\n".join([*changed_texts, *untracked_bodies])
        if _INTERACTIVE_STYLE_RE.search(style_corpus):
            has_interactive_style = True
            risk_tags.add("style_interactive")
        else:
            risk_tags.add("non_interactive_style")
    else:
        non_empty_diff = [(ext, ln) for ext, ln in changed_lines if ln.strip()]
        non_empty_ut = [(ext, body) for ext, body in untracked_items if body.strip()]
        has_any_change = bool(non_empty_diff or non_empty_ut)
        all_diff_comments = all(_is_pure_comment_line_for_ext(ln, ext) for ext, ln in non_empty_diff)
        all_ut_comments = all(_untracked_file_lines_are_pure_comments(body, ext) for ext, body in non_empty_ut)
        if not unknown_exec and has_any_change and all_diff_comments and all_ut_comments:
            risk_tags.add("comments_only")
        else:
            for tag, pat in _HIGH_RISK_PATTERNS:
                if pat.search(analysis_corpus):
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
        "has_unreadable_file": bool(unreadable_files),
        "unreadable_files": unreadable_files[:10],
        "has_interactive_style": has_interactive_style,
        "file_count": len(all_files),
        "risk_tags": sorted(risk_tags),
    }


def normalize_plan(plan: dict[str, Any]) -> dict[str, Any]:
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
                **({"check_id": c["check_id"]} if "check_id" in c else {}),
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
    return normalized


def save_test_plan(plan: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    normalized = normalize_plan(plan)
    norm_points, norm_cases = normalized["points"], normalized["cases"]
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


def compute_test_conclusion(
    counts: dict[str, int],
    total_cases: int,
    has_baseline: bool = True,
    *,
    has_rule_gap: bool = False,
    has_evidence_gap: bool = False,
    pack_missing: bool = False,
) -> str:
    """Deterministic conclusion priority (Section 6.3):
    Empty cases / all NOT_APPLICABLE / missing baseline -> UNVERIFIED (never MATCH).
    Otherwise: MISMATCH > NEEDS_CONFIRMATION > (UNVERIFIED or uncovered rule/evidence/pack gap) > MATCH.
    """
    if not has_baseline or total_cases <= 0:
        return "UNVERIFIED"
    if counts.get("NOT_APPLICABLE", 0) == total_cases:
        return "UNVERIFIED"
    if counts.get("MISMATCH", 0) > 0:
        return "MISMATCH"
    if counts.get("NEEDS_CONFIRMATION", 0) > 0:
        return "NEEDS_CONFIRMATION"
    if counts.get("UNVERIFIED", 0) > 0 or has_rule_gap or has_evidence_gap or pack_missing:
        return "UNVERIFIED"
    return "MATCH"


def _verify_evidence_location(
    ev: dict[str, Any],
    code_roots: list[str],
    allowed_repos: set[str],
    *,
    require_lines: bool = False,
) -> None:
    repo = str(ev.get("repo") or "").strip()
    rel_file = str(ev.get("file") or "").strip().replace("\\", "/").lstrip("/")
    if not repo or not rel_file:
        raise BridgeError("INVALID_TEST_EVIDENCE", f"证据项缺少 repo 或 file: {ev}")
    if allowed_repos and repo not in allowed_repos:
        raise BridgeError("INVALID_TEST_EVIDENCE", f"证据引用了未授权仓库 '{repo}'（允许: {sorted(allowed_repos)}）。")
    if ".." in rel_file.split("/"):
        raise BridgeError("INVALID_TEST_EVIDENCE", f"证据文件路径越界: {rel_file}")
    lines_raw = ev.get("lines")
    if require_lines and (not isinstance(lines_raw, list) or not [x for x in lines_raw if str(x).strip()]):
        raise BridgeError(
            "MISSING_EVIDENCE",
            f"确定性结论证据必须包含非空行号 (lines): {repo}/{rel_file}",
        )
    if not code_roots:
        return
    resolved = resolve_repo_path(repo, code_roots)
    repo_root = resolved[0] if isinstance(resolved, tuple) else resolved
    target = (repo_root / rel_file).resolve()
    if not target.is_relative_to(repo_root) or not target.is_file():
        raise BridgeError("INVALID_TEST_EVIDENCE", f"证据文件在本地仓库中不存在: {repo}/{rel_file}")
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


def _norm_case_value(c: dict[str, Any]) -> dict[str, Any]:
    return {
        "point_ids": [str(p) for p in (c.get("point_ids") or [])],
        "title": str(c.get("title") or "").strip(),
        "preconditions": [str(x) for x in (c.get("preconditions") or [])],
        "input": c.get("input") if c.get("input") is not None else {},
        "steps": [str(s) for s in (c.get("steps") or [])],
        "expected": str(c.get("expected") or "").strip(),
    }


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
    locked_code_tree_sha: dict[str, Any] | None = None,
    rules_sha256: str | None = None,
    input_sha256: str | None = None,
    req_snapshot_sha: str | None = None,
    design_snapshot_sha: str | None = None,
    contract_version: int | None = None,
    pack_missing: bool = False,
    coverage_scope: str | None = None,
    require_step2_lock: bool = False,
    step2_meta: dict[str, Any] | None = None,
    unreadable_files: list[str] | None = None,
    test_scope: dict[str, Any] | None = None,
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

    try:
        result = expand(plan_data, result, (test_scope or {}).get("mode") == "retest")
    except ValueError as exc:
        raise BridgeError("TEST_SUITE_CONFLICT", str(exc)) from exc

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
        if str(point_map[oid].get("rule") or "").strip() != str(orig_pt.get("rule") or "").strip():
            raise BridgeError("PLAN_TAMPERED", f"首轮测试点 {oid} 的规则 (rule) 被篡改。")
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
        need_lines = status in ("MATCH", "MISMATCH")
        for ev in ev_list:
            if not isinstance(ev, dict):
                raise BridgeError("INVALID_TEST_EVIDENCE", f"用例 {cid} 包含非对象证据项。")
            _verify_evidence_location(ev, code_roots, allowed_repo_set, require_lines=need_lines)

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

    # Check Step-1 cases were NOT deleted or substantially modified (`point_ids`, `title`, `preconditions`, `input`, `steps`, `expected`)
    for orig_c in plan_data.get("cases") or []:
        oid = orig_c["id"]
        if oid not in case_map:
            raise BridgeError("PLAN_TAMPERED", f"首轮业务用例 {oid} 被删除，禁止删改首轮业务预期。")
        orig_norm = _norm_case_value(orig_c)
        cur_norm = _norm_case_value(case_map[oid])
        for fk in ("expected", "point_ids", "input", "steps", "preconditions", "title"):
            if _canonical_json(cur_norm[fk]) != _canonical_json(orig_norm[fk]):
                raise BridgeError(
                    "PLAN_TAMPERED",
                    f"首轮业务用例 {oid} 的实质字段 '{fk}' 被篡改！禁止改写首轮业务场景（可新增独立 ID 的实现用例）。",
                )

    # Check reverse references from branches & findings to cases
    for bid, br in branch_map.items():
        for cid in br.get("case_ids") or []:
            if str(cid) not in case_map:
                raise BridgeError("DANGLING_REFERENCE", f"分支 {bid} 引用了不存在的用例 ID: {cid}")
    for fid, fd in finding_map.items():
        for cid in fd.get("case_ids") or []:
            if str(cid) not in case_map:
                raise BridgeError("DANGLING_REFERENCE", f"问题 {fid} 引用了不存在的用例 ID: {cid}")

    # 5. Verify required security/company rules: bidirectional case_ids integrity + gap tracking
    rule_by_code: dict[str, dict[str, Any]] = {}
    has_rule_gap = False
    for r in rules:
        if not isinstance(r, dict):
            raise BridgeError("INVALID_TEST_RESULT", "rules 项必须为对象。")
        rc = str(r.get("rule_code") or r.get("code") or "").strip()
        if rc:
            rule_by_code[rc] = r
            applicable = r.get("applicable", True)
            linked = r.get("case_ids") or []
            if not isinstance(linked, list):
                raise BridgeError("INVALID_TEST_RESULT", f"规范 {rc} 的 case_ids 必须为数组。")
            for cid in linked:
                if str(cid) not in case_map:
                    raise BridgeError("DANGLING_REFERENCE", f"规范 {rc} 引用了不存在的用例 ID: {cid}")
            reason = str(r.get("gap_reason") or r.get("reason") or "").strip()
            if applicable:
                if not linked:
                    if not reason:
                        raise BridgeError(
                            "RULE_COVERAGE_GAP",
                            f"适用强制规范 {rc} 既未关联用例 (case_ids)，也未写明未验证原因 (gap_reason)。",
                        )
                    has_rule_gap = True
            elif not reason:
                raise BridgeError(
                    "RULE_REASON_REQUIRED",
                    f"标记为不适用的规范 {rc} 必须填写排除理由 (reason 或 gap_reason)。",
                )
    for req_code in required_rule_codes or []:
        if req_code not in rule_by_code:
            raise BridgeError(
                "RULE_OMITTED",
                f"本轮已加载的强制规范 {req_code} 在测试结果 rules 清单中被遗漏，请补充关联用例或不适用依据。",
            )

    # 6. Strict baseline, Step-2 lock & snapshot lock check (never silently bypass or overwrite!)
    if require_step2_lock:
        if not isinstance(step2_meta, dict) or step2_meta.get("phase") != "step2":
            raise BridgeError(
                "TEST_STEP2_RULES_REQUIRED",
                "尚未在保存 test-plan.json 后完成第二步 spec_get_rules（基于真实代码与未跟踪文件正文装配规范），"
                "首轮规则或零规则不能替代第二步！",
            )
        if step2_meta.get("plan_sha256") != plan_sha:
            raise BridgeError(
                "TEST_BASELINE_MISMATCH",
                "第二步规则锁定的 plan_sha256 与当前 test-plan.json 不一致，请重新调用第二步 spec_get_rules。",
            )
        if allowed_repos and not (isinstance(locked_code_tree_sha, dict) and locked_code_tree_sha):
            raise BridgeError(
                "TEST_SNAPSHOT_REQUIRED",
                "本 Track 存在变更仓库，尚未完成代码快照锁取证（git_review_snapshot / 第二步 spec_get_rules），禁止生成报告！",
            )
        if allowed_repos and step2_meta.get("snapshot_ok") is not True:
            raise BridgeError(
                "TEST_SNAPSHOT_REQUIRED",
                "第二步取证快照未成功完成，禁止生成报告。",
            )

    if isinstance(locked_code_tree_sha, dict) and locked_code_tree_sha and code_tree_sha != locked_code_tree_sha:
        raise BridgeError(
            "TEST_SNAPSHOT_STALE",
            "读取代码后本地快照发生变更，当前结果无法绑定到新代码版本，请重新执行测试分析。",
            details={"locked_code_tree_sha": locked_code_tree_sha, "current_code_tree_sha": code_tree_sha},
        )
    incoming_baseline = dict(result.get("baseline") or {})
    if incoming_baseline.get("code_tree_sha") and isinstance(incoming_baseline["code_tree_sha"], dict):
        if _canonical_json(incoming_baseline["code_tree_sha"]) != _canonical_json(code_tree_sha):
            raise BridgeError(
                "TEST_BASELINE_MISMATCH",
                "传入的 baseline.code_tree_sha 与当前锁定快照不一致，禁止将旧代码分析结果绑定到新版本！",
                details={"incoming": incoming_baseline["code_tree_sha"], "current": code_tree_sha},
            )
    if incoming_baseline.get("plan_sha256") and str(incoming_baseline["plan_sha256"]) != plan_sha:
        raise BridgeError(
            "TEST_BASELINE_MISMATCH",
            "传入的 baseline.plan_sha256 与首轮基线 test-plan.json 不一致。",
        )

    baseline = dict(incoming_baseline)
    baseline["plan_sha256"] = plan_sha
    baseline["code_tree_sha"] = code_tree_sha
    if rules_sha256 is not None:
        baseline["rules_sha256"] = rules_sha256
    if input_sha256 is not None:
        baseline["input_sha256"] = input_sha256
    if req_snapshot_sha is not None:
        baseline["req_snapshot_sha"] = req_snapshot_sha
    if design_snapshot_sha is not None:
        baseline["design_snapshot_sha"] = design_snapshot_sha
    if contract_version is not None:
        baseline["contract_version"] = contract_version

    norm_unreadable = sorted({str(x) for x in (unreadable_files or []) if str(x).strip()})
    has_evidence_gap = bool(norm_unreadable)
    has_baseline = bool(plan_sha)
    conclusion = compute_test_conclusion(
        counts,
        len(cases),
        has_baseline=has_baseline,
        has_rule_gap=has_rule_gap,
        has_evidence_gap=has_evidence_gap,
        pack_missing=bool(pack_missing),
    )
    eff_cov_scope = coverage_scope or ("仅通用分析（未加载当前技术栈专项规范包）" if pack_missing else None)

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
        "has_rule_gap": has_rule_gap,
        "has_evidence_gap": has_evidence_gap,
        "unreadable_files": norm_unreadable,
        "pack_missing": bool(pack_missing),
        "coverage_scope": eff_cov_scope,
        "step2_meta": step2_meta,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "baseline": baseline,
        "points": points,
        "cases": cases,
        "branches": branches,
        "rules": rules,
        "findings": findings,
        "limitations": limitations,
    }

    if test_scope:
        try:
            suite = merge_round(test_scope, plan_data, final_result)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise BridgeError("TEST_SUITE_CONFLICT", str(exc)) from exc
        final_result.update(progress=suite["progress"], ledger=suite["rows"])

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

    files_meta = {
        "test-plan.json": {"path": str(plan_path), "sha256": _sha256(plan_path.read_text(encoding="utf-8"))},
        "test-result.json": {"path": str(result_path), "sha256": _sha256(result_text)},
        "test-cases.html": {"path": str(cases_html_path), "sha256": _sha256(cases_html)},
        "test-report.html": {"path": str(report_html_path), "sha256": _sha256(report_html)},
    }
    return {
        "test_conclusion": conclusion,
        "counts": counts,
        "total_cases": len(cases),
        "has_rule_gap": has_rule_gap,
        "has_evidence_gap": has_evidence_gap,
        "unreadable_files": norm_unreadable,
        "pack_missing": bool(pack_missing),
        "coverage_scope": eff_cov_scope,
        "executed_count": 0,
        "method": "STATIC_ANALYSIS",
        "depth": depth,
        "baseline": baseline,
        "artifact_shas": {k: v["sha256"] for k, v in files_meta.items()},
        "files": files_meta,
        "progress": final_result.get("progress"),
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
.q-box{margin-top:6px;padding:7px 10px;background:#fffbeb;border:1px solid #fcd34d;border-radius:6px;color:#92400e;font-size:12px;}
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


def _progress_html(data):
    p = data.get("progress")
    if not p:
        return ""
    counts = p["counts"]
    rows = []
    for row in data["ledger"]:
        label = "本轮" if row["execution_id"] == data["execution_id"] else "历史，未复核"
        fields = [row["id"], row["title"], label, row["status"], row.get("reason", ""),
                  row["execution_id"], row["snapshot"][:12]]
        rows.append("<tr>" + "".join(f"<td>{_esc(x)}</td>" for x in fields) + "</tr>")
    return f"""<section class="card"><h2>固定用例集 · {_esc(p["suite_version"])}</h2>
    <p>本轮复核 {p["current_count"]} 条，符合 {data["counts"]["MATCH"]} 条，仍不符合 {counts["MISMATCH"]} 条。
    历史符合 {p["historical_match"]} 条本轮未复核。累计符合 {counts["MATCH"]}/{p["total"]}，不代表当前快照全部重验。</p>
    <p>人工测试交接 · 待确认 {counts["NEEDS_CONFIRMATION"]}，证据不足 {counts["UNVERIFIED"]}，不适用 {counts["NOT_APPLICABLE"]}。
    回归风险由人工测试复核，历史证据见来源执行目录的 test-result.json。</p>
    <details><summary>累计清单与来源快照</summary><table><thead><tr><th>ID</th><th>用例</th><th>范围</th>
    <th>最近结论</th><th>原因或待办</th><th>来源执行</th><th>快照摘要</th></tr></thead><tbody>{"".join(rows)}</tbody></table></details>
    </section><h2>本轮静态分析明细</h2>"""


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

    point_basis_map = {
        str(pt.get("id")): str(pt.get("basis") or "")
        for pt in (data.get("points") or [])
        if isinstance(pt, dict) and pt.get("id")
    }
    case_rows = ""
    for c in sorted_cases:
        st = str(c.get("status"))
        q_txt = str(c.get("question") or "").strip()
        basis_txt = "；".join(
            b for pid in (c.get("point_ids") or []) if (b := point_basis_map.get(str(pid), ""))
        )
        inferred_cell = _esc(c.get("inferred"))
        if q_txt:
            q_extra = f"<div class='q-box'><strong>待确认问题：</strong>{_esc(q_txt)}"
            if basis_txt:
                q_extra += f"<br/><span class='muted'>依据：{_esc(basis_txt)}</span>"
            if c.get("impact"):
                q_extra += f"<br/><span class='muted'>影响：{_esc(c.get('impact'))}</span>"
            q_extra += "</div>"
            inferred_cell = (inferred_cell + q_extra) if inferred_cell else q_extra
        case_rows += (
            f"<tr><td><a id='case-{_esc(c.get('id'))}'>{_esc(c.get('id'))}</a></td>"
            f"<td><span class='badge b-{_esc(st)}'>{_esc(st)}</span></td>"
            f"<td>{_esc(c.get('title'))}</td>"
            f"<td>{inferred_cell}</td>"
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
{_progress_html(data)}
<div class="banner"><strong>静态分析，实际执行 0 条</strong> ｜ 结论仅基于需求基线与本地源码路径推演，未执行编译、接口请求或数据库操作。</div>
<div class="card">
  <h2 style="margin:0 0 8px 0;">测试分析报告：{_esc(data['story_key'])} / {_esc(data['track_key'])}</h2>
  <div class="muted">执行 ID：{_esc(data['execution_id'])} ｜ 分析深度：{_esc(data['depth'])} ｜ 生成时间：{_esc(data['generated_at'])}</div>
  {f"<div class='q-box' style='margin-top:8px'><strong>覆盖边界：</strong>{_esc(data['coverage_scope'])}</div>" if data.get("coverage_scope") else ""}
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
    point_basis_map = {
        str(pt.get("id")): str(pt.get("basis") or "")
        for pt in (data.get("points") or [])
        if isinstance(pt, dict) and pt.get("id")
    }
    blocks = []
    for c in data["cases"]:
        cid = _esc(c.get("id"))
        st = _esc(c.get("status"))
        inp_txt = _esc(json.dumps(c.get("input"), ensure_ascii=False, indent=2)) if isinstance(c.get("input"), (dict, list)) else _esc(c.get("input"))
        steps_html = "".join(f"<li>{_esc(s)}</li>" for s in (c.get("steps") or []))
        pre_html = "".join(f"<li>{_esc(p)}</li>" for p in (c.get("preconditions") or [])) or "<li>无</li>"
        basis_txt = "；".join(
            b for pid in (c.get("point_ids") or []) if (b := point_basis_map.get(str(pid), ""))
        )
        q_txt = str(c.get("question") or "").strip()
        q_html = f"<div class='q-box'><strong>待确认问题：</strong>{_esc(q_txt)}"
        if c.get("impact"):
            q_html += f"<br/><span class='muted'>影响：{_esc(c.get('impact'))}</span>"
        q_html += "</div>"
        blocks.append(
            f"<details id='case-{cid}' open><summary>[{cid}] <span class='badge b-{st}'>{st}</span> "
            f"{_esc(c.get('title'))} <span class='muted'>({_esc(c.get('priority'))} / {_esc(c.get('level'))} / {_esc(c.get('origin'))})</span></summary>"
            f"<div style='margin-top:8px;'><strong>测试点：</strong>{', '.join(_esc(p) for p in (c.get('point_ids') or []))}"
            f"{(f' ｜ <strong>依据：</strong>{_esc(basis_txt)}') if basis_txt else ''}</div>"
            f"<div><strong>前置条件：</strong><ul>{pre_html}</ul></div>"
            f"<div><strong>输入：</strong><pre>{inp_txt}</pre></div>"
            f"<div><strong>操作步骤：</strong><ol>{steps_html}</ol></div>"
            f"<div><strong>业务预期：</strong>{_esc(c.get('expected'))}</div>"
            f"<div><strong>源码推演：</strong>{_esc(c.get('inferred'))}</div>"
            f"{q_html if q_txt else ''}"
            f"<div><strong>源码证据：</strong>{_render_evidence_html(c.get('evidence') or [])}</div>"
            f"<div><strong>复测建议：</strong>{_esc(c.get('retest'))}</div>"
            f"</details>"
        )
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/><title>测试用例清单 - {_esc(data['story_key'])} / {_esc(data['track_key'])}</title>
<style>{_BASE_CSS}</style></head><body><div class="wrap">
{_progress_html(data)}
<div class="banner"><strong>静态分析，实际执行 0 条</strong> ｜ 共 {len(data['cases'])} 条测试用例，可供人工复测与逐条核对。</div>
<h2>测试用例清单：{_esc(data['story_key'])} / {_esc(data['track_key'])}</h2>
<div class="muted" style="margin-bottom:14px;">执行 ID：{_esc(data['execution_id'])} ｜ 深度：{_esc(data['depth'])}</div>
{"".join(blocks)}
</div></body></html>"""
