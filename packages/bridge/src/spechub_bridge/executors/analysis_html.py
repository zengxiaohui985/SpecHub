"""Standalone, script-free test documents for sandboxed board previews."""
import html
import json

LABELS = {"MISMATCH": "推演不符", "NEEDS_CONFIRMATION": "待确认", "UNVERIFIED": "未验证",
          "MATCH": "推演一致", "NOT_APPLICABLE": "不适用"}


def e(value):
    return html.escape(str(value if value is not None else ""), quote=True)


CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f4f6fa;color:#192b40;font:14px/1.7 system-ui,"PingFang SC",sans-serif}
main{max-width:1170px;margin:auto;padding:32px 4%}
small,.id,footer{font:13px/1.7 ui-monospace,monospace;color:#526882}
header{display:flex;justify-content:space-between;flex-wrap:wrap;align-items:center}
h1{margin:8px 0 0;font-size:27px}
p{margin:5px 0 18px;color:#536780}
b{color:#1255b8}
input{position:absolute;opacity:0;width:1px}
label{display:inline-block;margin:4px 6px 12px 0;border:1px solid #dbe2ef;border-radius:7px;background:white;padding:7px 13px;cursor:pointer}
input:checked+label{background:#1b4f9c;color:white;border-color:#1b4f9c}
input:focus-visible+label{outline:3px solid #79b9ff}

section{background:white;border:1px solid #dbe2ed;border-radius:12px;overflow:hidden}
.row{display:grid;grid-template-columns:74px 60px 1fr 96px 15px;gap:10px;align-items:center;padding:15px 18px}
.head{background:#e9eff7;color:#475e78;font-size:13px;padding-block:10px}
details{border-top:1px solid #e6ebf2}
summary{cursor:pointer;list-style:none}
summary::-webkit-details-marker{display:none}
summary:hover,details[open]>summary{background:#f6f9fe}
summary:after{content:'＋';color:#516988;float:right}
details[open]>summary:after{content:'−'}
.tag{font-size:13px;text-align:center;border-radius:6px;padding:2px;color:#475e78;background:#edf1f5}
.MISMATCH .tag{background:#ffe9e6;color:#ad3022}
.MATCH .tag{background:#e2f5ee;color:#086544}
.NEEDS_CONFIRMATION .tag{background:#fff1d6;color:#895309}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.panel{padding:0 18px 16px;overflow-wrap:anywhere}
.cell{background:#f2f6fb;border-radius:8px;padding:12px 16px;margin:12px 0}
.cell strong{display:block;margin-bottom:5px}
.MISMATCH .actual{background:#fff2ef}
.panel summary{padding:11px 0;font-weight:600}
.panel summary:after{float:right}
pre{white-space:pre-wrap;overflow-wrap:anywhere}
footer{margin-top:18px}
li{margin-bottom:4px}

@media(max-width:700px){.pair{display:block}
.row{grid-template-columns:64px 1fr 80px 16px;padding:12px;gap:5px}
.row strong{grid-column:1/-1;grid-row:2}
.head{display:none}
main{padding:16px 3%}
label{padding:5px 9px;margin-bottom:5px}
section{margin-top:10px}
}


main{overflow-wrap:anywhere}
h2{font-size:18px;margin:22px 0 8px}
h3{font-size:15px;margin:0 0 6px}
.row>*{min-width:0}
.row small{display:block;font-weight:400}
article{padding:16px 18px;border-bottom:1px solid #e6ebf2}
article:last-child{border-bottom:0}
article p{margin:5px 0}
article summary{cursor:pointer;color:#1255b8}
aside{background:#e6eefb;padding:12px 16px;border-radius:8px;margin:12px 0}
aside.MISMATCH{background:#ffede9}
aside.NEEDS_CONFIRMATION,aside.UNVERIFIED{background:#fff3d9}
@media print{main{padding:0}label,input{display:none}section>details{display:block!important}article,.row{break-inside:avoid}}
"""


def _list(values):
    return "<ol>" + "".join(f"<li>{e(v)}</li>" for v in values) + "</ol>" if values else "无"


def _notes(row, fields):
    return "".join(f"<p><b>{label}</b>　{e(row[key])}</p>" for key, label in fields if row.get(key))


def _progress(data):
    progress = data.get("progress")
    if not progress:
        return ""
    counts = progress["counts"]
    if not progress.get("historical_count"):
        return f"<p>累计符合 {counts['MATCH']} / {progress['total']}　·　本轮分析 {progress['current_count']} 条</p>"
    history = []
    for row in data["ledger"]:
        if row["execution_id"] != data["execution_id"]:
            history.append(f'{row["id"]} · {LABELS[row["status"]]} · {row["title"]}　{row.get("reason", "")}'
                           f'　来源 {row["execution_id"]} / {row["snapshot"][:12]}')
    return f"""<aside>累计符合 {counts['MATCH']} / {progress['total']}　·　本轮复核 {progress['current_count']} 条
    <br>累计待确认 {counts['NEEDS_CONFIRMATION']} 条　·　未验证 {counts['UNVERIFIED']} 条　·　不适用 {counts['NOT_APPLICABLE']} 条
    <details><summary>历史结果 {len(history)} 条，本轮未复核</summary>{_list(history)}</details></aside>"""


def _page(data, title, body, styles=""):
    story = e(data["story_key"])
    mode = "复测" if (data.get("progress") or {}).get("mode") == "retest" else "首轮分析"
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{story} · {title}</title><style>{CSS}{styles}</style></head><body><main>
    <header><small><b>SpecHub</b>　/　{story}　/　{e(data['track_key'])}　/　{mode}</small>
    <small>静态分析，实际执行 0 条</small></header><h1>{title}</h1>
    {_progress(data) if title == "测试分析报告" or (data.get("progress") or {}).get("historical_count") else ""}{body}
    <footer>执行编号 {e(data['execution_id'])}　·　分析深度 {e(data['depth'])}　·　{e(data.get('generated_at'))}</footer>
    </main></body></html>"""


def _row(case, points):
    status = case["status"]
    meta = " · ".join(e(case[k]) for k in ("module", "category") if case.get(k))
    notes = _notes(case, [("question", "待确认问题"), ("impact", "影响"), ("retest", "复测建议")])
    inputs = case.get("input")
    if isinstance(inputs, (dict, list)):
        inputs = json.dumps(inputs, ensure_ascii=False, indent=2) if inputs else "无"
    basis = [f'{pid}　{points[pid]["rule"]}　{points[pid]["basis"]}' for pid in case.get("point_ids", []) if pid in points]
    evidence = [f'{ev.get("repo")}/{ev.get("file")}　{", ".join(map(str, ev.get("lines") or []))}'
                for ev in case.get("evidence") or []]
    return f"""<details class="{e(status)}"><summary class="row">
    <span class="id">{e(case['id'])}</span><b>{e(case.get('priority') or '—')}</b>
    <strong>{e(case['title'])}<small>{meta}</small></strong><span class="tag">{LABELS[status]}</span></summary>
    <div class="panel"><div class="pair">
    <div class="cell"><strong>业务预期</strong>{e(case['expected'])}</div>
    <div class="cell actual"><strong>源码推演</strong>{e(case.get('inferred') or '暂无推演结果')}</div></div>
    {notes}<details><summary>人工复测步骤与输入</summary>
    <b>前置条件</b>　{_list(case.get('preconditions'))}<br><b>测试输入</b><pre>{e(inputs)}</pre>
    <b>操作步骤</b>　{_list(case.get('steps')) if case.get('steps') else '未提供'}</details>
    <details><summary>需求依据与源码位置</summary>{e(case.get('origin'))} · {e(case.get('level'))}
    {_list(basis)}<b>源码证据</b>　{_list(evidence)}</details></div></details>"""


def _ordered(data):
    return sorted(data["cases"], key=lambda c: (list(LABELS).index(c["status"]), str(c.get("priority")), c["id"]))


def render_cases(data):
    points = {p["id"]: p for p in data["points"]}
    styles, tabs = [], []
    for key, label in {"all": "全部", **LABELS}.items():
        count = len(data["cases"]) if key == "all" else data["counts"].get(key, 0)
        if not count:
            continue
        if key != "all":
            styles.append(f"#{key}:checked~section>details:not(.{key}){{display:none}}")
        checked = "checked" if key == "all" else ""
        tabs.append(f'<input type="radio" name="filter" id="{key}" {checked}><label for="{key}">{label}　{count}</label>')
    rows = "".join(_row(c, points) for c in _ordered(data))
    return _page(data, "测试用例清单", f"""<p>本轮用例按结论、优先级和编号排列。展开查看业务预期与源码推演。</p>
    {''.join(tabs)}<section><div class="row head"><span>编号</span><span>优先级</span><span>业务场景</span>
    <span style="text-align:center">分析结论</span></div>{rows}</section>""", "".join(styles))


def render_report(data):
    conclusion = data["test_conclusion"]
    counts = "　 ·　 ".join(f'{label} {data["counts"][key]}' for key, label in LABELS.items() if data["counts"].get(key))
    body = [f'<aside class="{e(conclusion)}"><h3>本轮结论　{LABELS.get(conclusion, e(conclusion))}</h3>{counts}</aside>']
    if data.get("has_evidence_gap"):
        body.append("<p>部分源码证据不足，请结合人工复测核实。</p>")
    if data.get("has_rule_gap"):
        body.append("<p>规范覆盖存在缺口，请查看下方规范明细。</p>")
    if data.get("unreadable_files"):
        body.append("<details><summary>未能读取的文件</summary>" + _list(data["unreadable_files"]) + "</details>")
    if data.get("pack_missing"):
        body.append("<p>未加载适用规范包，仅做通用分析。</p>")
    body.append(_notes(data, [("coverage_scope", "覆盖范围")]))
    findings = data.get("findings") or []
    body.append(f"<h2>问题与影响 · {len(findings)}</h2><section>")
    if not findings:
        body.append("<article>本轮没有独立问题记录。</article>")
    for item in findings:
        refs = "、".join(map(e, item.get("case_ids") or []))
        notes = _notes(item, [("impact", "业务影响"), ("suggestion", "建议"), ("review_issue_id", "关联评审")])
        body.append(f"""<article><small>{e(item['id'])}　/　{refs}</small>
            <h3>{e(item.get('trigger') or item.get('title'))}</h3>{notes}</article>""")
    body.append("</section><h2>本轮用例分析</h2><section>")
    points = {p["id"]: p for p in data["points"]}
    for case in _ordered(data):
        body.append(_row(case, points))
    body.append("</section>")
    rules = data.get("rules") or []
    body.append(f'<h2>规范与分析边界</h2><section><article><details><summary>规范覆盖 · {len(rules)}</summary>')
    for rule in rules:
        label = "适用" if rule.get("applicable", True) else "不适用"
        refs = "、".join(map(e, rule.get("case_ids") or []))
        body.append(f'<p><b>{e(rule.get("rule_code") or rule.get("code"))}</b>　{label}　{refs}　'
                    f'{e(rule.get("gap_reason") or rule.get("reason"))}</p>')
    body.append("</details></article><article>未执行编译、接口请求或数据库操作。")
    if data.get("limitations"):
        body.append(_list(data["limitations"]))
    body.append("</article></section>")
    return _page(data, "测试分析报告", "".join(body))
