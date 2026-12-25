"""`review_report_render` executor: hard conclusion-priority validation + HTML report rendering.

Reuses the exact conclusion priority rules and HTML templates from `devflow-tongban-code-review-report`.
"""

from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from spechub_bridge.local_store import BridgeError

_ASSETS_DIR = Path(__file__).parent / "assets"

_CODE_SEVERITIES = ("Blocker", "Major", "Needs manual confirmation", "Minor")
_SQL_RESULTS = ("Blocker", "Major", "Needs manual confirmation", "Minor", "Passed")
_ISSUE_REQUIRED_FIELDS = (
    "severity",
    "file",
    "line",
    "title",
    "description",
    "evidence",
    "basis",
    "impact",
    "suggestion",
)


def expected_review_conclusion(severity_counts: dict[str, int]) -> str:
    """Deterministic conclusion priority machine gate:
    - Any Blocker or Major > 0 -> MUST be '评审不通过'
    - Else any Needs manual confirmation > 0 -> MUST be '需人工确认'
    - Else -> MUST be '评审通过'
    """
    if severity_counts.get("Blocker", 0) > 0 or severity_counts.get("Major", 0) > 0:
        return "评审不通过"
    if severity_counts.get("Needs manual confirmation", 0) > 0:
        return "需人工确认"
    return "评审通过"


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _safe_name(s: str) -> str:
    return re.sub(r'[/\\:*?"<>|\s]+', "_", s.strip()).strip("_") or "report"


def render_review_html_report(report_type: str, report: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    if report_type not in ("code", "sql"):
        raise BridgeError("INVALID_REPORT_TYPE", f"report_type 仅支持 'code' 或 'sql'，收到: {report_type}")

    req_id = str(report.get("requirement_id") or "").strip()
    repo_name = str(report.get("repository_name") or ("SQL汇总" if report_type == "sql" else "")).strip()
    branch = str(report.get("development_branch") or "HEAD").strip()
    rev_time = str(report.get("review_time") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")).strip()
    actual_conclusion = str(report.get("review_conclusion") or "").strip()

    if not req_id or not repo_name or not actual_conclusion:
        raise BridgeError("INVALID_REPORT_SCHEMA", "评审报告缺少必填头字段 (requirement_id / repository_name / review_conclusion)。")

    counts = {k: 0 for k in _CODE_SEVERITIES}
    issues = report.get("issues") or []
    if not isinstance(issues, list):
        raise BridgeError("INVALID_REPORT_SCHEMA", "issues 必须为数组。")

    for idx, issue in enumerate(issues, 1):
        if not isinstance(issue, dict):
            raise BridgeError("INVALID_REPORT_SCHEMA", f"第 {idx} 条 issue 必须是对象。")
        for f_name in _ISSUE_REQUIRED_FIELDS:
            if not str(issue.get(f_name) or "").strip():
                raise BridgeError("INVALID_REPORT_SCHEMA", f"第 {idx} 条 issue 缺少必填字段 '{f_name}'。")
        sev = str(issue["severity"]).strip()
        if sev not in counts:
            raise BridgeError("INVALID_SEVERITY", f"第 {idx} 条 issue 的 severity 非法: '{sev}'（允许: {list(counts)}）。")
        counts[sev] += 1

    expected = expected_review_conclusion(counts)
    if actual_conclusion != expected:
        raise BridgeError(
            "CONCLUSION_MISMATCH",
            f"评审结论违反优先级硬校验：当前问题统计为 {counts}，按规范 review_conclusion 必须为「{expected}」，"
            f"实际传入为「{actual_conclusion}」。禁止为绕过校验擅自删除真实问题项！",
            details={
                "expected_conclusion": expected,
                "actual_conclusion": actual_conclusion,
                "severity_counts": counts,
            },
            retryable=True,
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = "SQL_" if report_type == "sql" else ""
    filename = f"{prefix}{_safe_name(repo_name)}_{_safe_name(branch)}_#{_safe_name(req_id)}_{ts}.html"
    target_path = output_dir / filename
    counter = 1
    while target_path.exists():
        target_path = output_dir / f"{prefix}{_safe_name(repo_name)}_{_safe_name(branch)}_#{_safe_name(req_id)}_{ts}_{counter}.html"
        counter += 1

    html_text = _build_clean_html(
        report_type=report_type,
        req_id=req_id,
        repo_name=repo_name,
        branch=branch,
        rev_time=rev_time,
        conclusion=actual_conclusion,
        counts=counts,
        issues=issues,
    )
    target_path.write_text(html_text, encoding="utf-8")
    sha = hashlib.sha256(html_text.encode("utf-8")).hexdigest()

    return {
        "report_path": str(target_path),
        "filename": target_path.name,
        "sha256": sha,
        "html_content": html_text,
        "issue_count": len(issues),
        "severity_counts": counts,
        "review_conclusion": actual_conclusion,
    }


def _build_clean_html(
    *,
    report_type: str,
    req_id: str,
    repo_name: str,
    branch: str,
    rev_time: str,
    conclusion: str,
    counts: dict[str, int],
    issues: list[dict[str, Any]],
) -> str:
    badge_color = "#1a7f37" if conclusion == "评审通过" else ("#9a6700" if conclusion == "需人工确认" else "#cf222e")
    cards = []
    for i, it in enumerate(issues, 1):
        cards.append(
            f"""
            <div class="issue">
              <div class="issue-head">#{i} [{_esc(it['severity'])}] {_esc(it['title'])}</div>
              <div class="meta">位置：<code>{_esc(it['file'])}:{_esc(it['line'])}</code></div>
              <p><b>问题描述：</b>{_esc(it['description'])}</p>
              <p><b>代码证据：</b><code>{_esc(it['evidence'])}</code></p>
              <p><b>规范依据：</b>{_esc(it['basis'])}</p>
              <p><b>业务影响：</b>{_esc(it['impact'])}</p>
              <p><b>修改建议：</b>{_esc(it['suggestion'])}</p>
            </div>
            """
        )
    issues_html = "\n".join(cards) if cards else "<p class='empty'>本次变更未发现违规项。</p>"
    kind_title = "SQL 独立评审报告" if report_type == "sql" else "代码独立评审报告"
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8"><title>{_esc(kind_title)} - #{_esc(req_id)}</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#1f2328;line-height:1.6}}
.hdr{{border:1px solid #d0d7de;border-radius:10px;padding:16px 20px;background:#f6f8fa;margin-bottom:18px}}
.badge{{display:inline-block;padding:3px 10px;border-radius:99px;color:#fff;background:{badge_color};font-weight:600;font-size:13px}}
.stats{{display:flex;gap:16px;margin-top:10px;font-size:13px}}
.issue{{border:1px solid #d0d7de;border-radius:8px;padding:14px 16px;margin-bottom:12px}}
.issue-head{{font-weight:700;margin-bottom:4px}}
.meta{{font-size:12px;color:#57606a;margin-bottom:8px}}
code{{background:#eff1f3;padding:2px 5px;border-radius:4px;font-size:12px}}
</style>
</head>
<body>
  <div class="hdr">
    <h2 style="margin:0 0 8px">{_esc(kind_title)} · <span class="badge">{_esc(conclusion)}</span></h2>
    <div>需求编号：<b>#{_esc(req_id)}</b> ｜ 仓库：<b>{_esc(repo_name)}</b> ｜ 分支：<code>{_esc(branch)}</code> ｜ 时间：{_esc(rev_time)}</div>
    <div class="stats">
      <span>Blocker: <b>{counts['Blocker']}</b></span>
      <span>Major: <b>{counts['Major']}</b></span>
      <span>需人工确认: <b>{counts['Needs manual confirmation']}</b></span>
      <span>Minor: <b>{counts['Minor']}</b></span>
    </div>
  </div>
  {issues_html}
</body>
</html>
"""
