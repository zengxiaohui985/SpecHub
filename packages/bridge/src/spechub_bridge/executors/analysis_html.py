"""Standalone, script-free test documents for sandboxed board previews."""
from collections import Counter
import re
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
nav{display:flex;gap:20px;border-bottom:1px solid #d6dfeb;margin:16px 0;padding-bottom:10px;flex-wrap:wrap}
a{color:#15589e;text-underline-offset:4px}h1{letter-spacing:1px}
h2{color:#193955;margin-top:28px}
.caption{display:inline-block;width:75px;color:#5b708c;font-size:13px}
table{border-collapse:collapse;width:100%;font-size:13px;background:white}
th,td{text-align:left;vertical-align:top;padding:10px;border-bottom:1px solid #dde5ef}
th{background:#e9eff7;font-weight:500}td small{display:block}
caption{text-align:left;padding:8px 0;color:#425c78}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px;align-items:start}
.panel table{table-layout:fixed}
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
    links = "　".join(f'<a class="file-link" href="../{s}/test-report.html">来源报告 · {s}</a>'
                     for s in sorted({r["execution_id"] for r in data["ledger"] if r["execution_id"] != data["execution_id"]})
                     if re.fullmatch("exec_[a-f0-9]+", s))
    return f"""<aside>累计偏差 {counts['MISMATCH']} 条　·　累计符合 {counts['MATCH']} / {progress['total']}　·　本轮复核 {progress['current_count']} 条
    <br>累计待确认 {counts['NEEDS_CONFIRMATION']} 条　·　未验证 {counts['UNVERIFIED']} 条　·　不适用 {counts['NOT_APPLICABLE']} 条
    <details><summary>历史结果 {len(history)} 条，本轮未复核</summary>{links}{_list(history)}</details></aside>"""


def _page(data, title, body, styles=""):
    story = e(data["story_key"])
    mode = {"retest": "复测", "supplement": "设计变更补测"}.get((data.get("progress") or {}).get("mode"), "首轮分析")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{story} · {title}</title><style>{CSS}{styles}</style></head><body><main>
    <header><small><b>SpecHub</b>　/　{story}　/　{e(data['track_key'])}　/　{mode}</small>
    <small>静态分析，实际执行 0 条</small></header><h1>{title}</h1>
    {_metadata(data, title)}
    {_progress(data)}{body}
    <footer>执行编号 {e(data['execution_id'])}　·　分析深度 {e(data['depth'])}　·　{e(data.get('generated_at'))}</footer>
    </main></body></html>"""


def _row(case, points, facets=""):
    status = case["status"]
    meta = " · ".join(e(case[k]) for k in ("module", "category") if case.get(k))
    notes = _notes(case, [("question", "待确认问题"), ("impact", "影响"), ("retest", "复测建议")])
    inputs = case.get("input")
    if isinstance(inputs, (dict, list)):
        inputs = json.dumps(inputs, ensure_ascii=False, indent=2) if inputs else "无"
    basis = [f'{pid}　{points[pid]["rule"]}　{points[pid]["basis"]}' for pid in case.get("point_ids", []) if pid in points]
    evidence = [f'{ev.get("repo")}/{ev.get("file")}　{", ".join(map(str, ev.get("lines") or []))}'
                for ev in case.get("evidence") or []]
    return f"""<details class="{e(status)} {facets}"><summary class="row">
    <span class="id">{e(case['id'])}</span><b>{e(case.get('priority') or '—')}</b>
    <strong>{e(case['title'])}<small>{meta}</small></strong><span class="tag">{LABELS[status]}</span></summary>
    <div class="panel"><div class="pair">
    <div class="cell"><strong>业务预期</strong>{e(case['expected'])}</div>
    <div class="cell actual"><strong>源码推演</strong>{e(case.get('inferred') or '暂无推演结果')}</div></div>
    {_assertions(case)}{notes}<details><summary>人工复测步骤与输入</summary>
    <b>前置条件</b>　{_list(case.get('preconditions'))}<br><b>测试输入</b><pre>{e(inputs)}</pre>
    <b>操作步骤</b>　{_list(case.get('steps')) if case.get('steps') else '未提供'}</details>
    <details><summary>需求依据与源码位置</summary>{e(case.get('origin'))} · {e(case.get('level'))}
    {_list(basis)}<b>源码证据</b>　{_list(evidence)}</details></div></details>"""


def _ordered(data):
    return sorted(data["cases"], key=lambda c: (list(LABELS).index(c["status"]), str(c.get("priority")), c["id"]))


def render_report(data):
    conclusion = data["test_conclusion"]
    counts = "　 ·　 ".join(f'{label} {data["counts"][key]}' for key, label in LABELS.items() if data["counts"].get(key))
    body = [f'<h2>二、测试结果统计</h2><aside class="{e(conclusion)}"><h3>本轮结论　{LABELS.get(conclusion, e(conclusion))}</h3>{counts}</aside>']
    if data.get("has_evidence_gap"):
        body.append("<p>部分源码证据不足，请结合人工复测核实。</p>")
    if data.get("has_rule_gap"):
        body.append("<p>规范覆盖存在缺口，请查看下方规范明细。</p>")
    if data.get("unreadable_files"):
        body.append("<details><summary>未能读取的文件</summary>" + _list(data["unreadable_files"]) + "</details>")
    if data.get("pack_missing"):
        body.append("<p>未加载适用规范包，仅做通用分析。</p>")
    body.append(_notes(data, [("coverage_scope", "覆盖范围")]))
    body.append(_stats(data))
    body.append("<h2>三、业务功能验证</h2>" + _rows(data))
    findings = data.get("findings") or []
    body.append(f"<h2>四、测试偏差 · 问题与影响 · {len(findings)}</h2><section>")
    if not findings:
        body.append("<article>本轮没有独立问题记录。</article>")
    for item in findings:
        refs = "、".join(map(e, item.get("case_ids") or []))
        notes = _notes(item, [("impact", "业务影响"), ("suggestion", "整改建议"), ("acceptance", "验收条件"), ("review_issue_id", "关联评审")])
        body.append(f"""<article><small>{e(item['id'])}　/　{refs}</small>
            <h3>{e(item.get('trigger') or item.get('title'))}</h3>{notes}</article>""")
    body.append("</section><h2>五、安全与规范验证</h2>")
    body.append(_category(data, ("权限控制", "安全规范")))
    rules = data.get("rules") or []
    body.append(f'<section><article><details><summary>规范覆盖 · {len(rules)}</summary>')
    for rule in rules:
        label = "适用" if rule.get("applicable", True) else "不适用"
        refs = "、".join(map(e, rule.get("case_ids") or []))
        body.append(f'<p><b>{e(rule.get("rule_code") or rule.get("code"))}</b>　{label}　{refs}　'
                    f'{e(rule.get("gap_reason") or rule.get("reason"))}</p>')
    body.append("</details></article><article>未执行编译、接口请求或数据库操作。")
    if data.get("limitations"):
        body.append(_list(data["limitations"]))
    body.append("</article></section>")
    body.append("<h2>六、历史兼容性验证</h2>" + _category(data, ("兼容性",)))
    if (data.get("progress") or {}).get("mode") in ("retest", "supplement"):
        body.append("<h2>七、复测记录</h2>" + _history(data))
    reviews = [(c, r) for c in data["cases"] for r in c.get("premise_reviews", [])]
    if reviews and data.get("schema_version") == "3.0":
        body.append("<h2>八、前提复核记录</h2><section>")
        for c, r in reviews:
            body.append(f'<article><b>{e(c["id"])} / {e(r["id"])}</b>' + _notes(r, [
                ("premise","原预期"), ("prediction","预测"), ("distribution","影响分布"),
                ("observation","观察"), ("decision","处理"), ("basis","依据")]) +
                _notes(dict(proposal=c.get("revision", {}).get(r["id"])), [("proposal","待批准的新预期")]) + "</article>")
        body.append("</section>")
    body.append("<h2>九、待人工确认与运行验证</h2>" + _manual(data))
    body.append(f'<h2>十、测试结论</h2><aside>本轮静态分析 · {LABELS.get(conclusion, e(conclusion))}。'
                '实际执行 0 条。历史结论仅对应各自快照，运行效果需另行验证。</aside>')
    return _page(data, "独立测试分析报告", "".join(body))


def _metadata(data, title):
    baseline = data.get("baseline") or {}
    tree = baseline.get("code_tree_sha") or {}
    progress = data.get("progress") or {}
    version = progress.get("suite_version") or baseline.get("plan_sha256") or "未记录"
    detail = _list(f'{repo} · 基准 {info.get("base_commit", "—")} · 差异 {info.get("diff_sha256", "—")}'
                   for repo, info in tree.items() if isinstance(info, dict))
    strategy = "　".join(f'{e(m["method"])}（{e(m["reason"])}）' for m in data.get("test_strategy", []))
    archive = "" if data.get("schema_version") == "3.0" else (
        "<aside>历史记录重排 · 沿用当时的判定与证据，未重新分析。原记录没有逐项预期时仅展示整体结论。</aside>")
    companion = '<a class="file-link" href="test-cases.html">查看测试用例清单</a>' if "报告" in title else '<a class="file-link" href="test-report.html">查看分析报告</a>'
    return f"""{archive}<nav>{companion}<a href="#coverage">测试依据</a><a href="#cases">用例明细</a>
    <a href="#manual">人工验证</a></nav><h2>一、测试基本信息</h2><section><article>
    <b>本轮范围</b>　{len(data["cases"])} 条用例　·　{len(data["points"])} 个测试点　·　{len(tree)} 个仓库
    <p>分析方法　静态代码推演　{strategy}</p><details><summary>计划版本与代码快照</summary>
    <p>计划　{e(version)}<br>分支　{e(data.get('branch') or '未记录')}<br>需求快照　{e(baseline.get('req_snapshot_sha'))}</p>
    {detail}</details></article></section><div id="coverage"></div>"""


def _assertions(case):
    rows = {r["id"]: r for r in case.get("assertion_results", [])}
    if not rows:
        return ""
    kinds = {"result": "结果", "side_effect": "副作用", "forbidden": "禁止发生"}
    out = ['<table><caption>逐项判定 · 证据编号对应下方源码位置</caption>']
    for exp in case["expectations"]:
        r = rows[exp["id"]]
        refs = "、".join(str(n) for n in r.get("evidence_ids", []))
        out.append(f"""<tr><td>{e(exp["id"])} · {kinds[exp["kind"]]}<br>{e(exp["expected"])}</td>
        <td>{LABELS[r["status"]]}　{e(r["inferred"])}<small>{'证据 '+e(refs) if refs else ''}</small>
        {_notes(r, [('countercheck', '反证核对')])}</td></tr>""")
    return "".join(out) + "</table>" + _notes(case, [("method", "设计方法"), ("no_effect_reason", "无需核对副作用的依据")])


def _stats(data):
    tables = []
    for key, title in (("module", "功能模块"), ("category", "测试类别"), ("priority", "优先级")):
        buckets = {}
        for c in data["cases"]:
            buckets.setdefault(c.get(key) or "未记录", Counter())[c["status"]] += 1
        rows = "".join(f'<tr><td>{e(name)}</td><td>{sum(b.values())}</td><td>{b["MATCH"]}</td>'
                       f'<td>{b["MISMATCH"]}</td><td>{b["NEEDS_CONFIRMATION"]+b["UNVERIFIED"]}</td></tr>'
                       for name, b in buckets.items())
        tables.append(f'<table><caption>本轮 · {title}</caption><tr><th>分组</th><th>总数</th><th>一致</th>'
                      f'<th>偏差</th><th>待核</th></tr>{rows}</table>')
    return '<div class="stats">' + "".join(tables) + "</div>"


def _category(data, categories):
    rows = [c for c in data["cases"] if c.get("category") in categories]
    if not rows:
        return "<p>本轮没有对应分类记录，不能据此判断已覆盖。</p>"
    return "<section>" + "".join(f'<article>{e(c["id"])}　{e(c["title"])} · {LABELS[c["status"]]}</article>'
                                for c in rows) + "</section>"


def _manual(data):
    rows = []
    for c in _ordered(data):
        if c.get("question") or c.get("retest") or c["status"] in ("UNVERIFIED", "NEEDS_CONFIRMATION"):
            notes = _notes(c, [("question", "确认问题"), ("retest", "验证步骤")])
            rows.append(f'<article><b>{e(c["id"])}</b>　{e(c["title"])}{notes or e(c.get("inferred"))}</article>')
    return '<section id="manual">' + ("".join(rows) or "<article>未单列人工事项。</article>") + "</section>"


def _history(data):
    prior = {r["id"]: r for r in data.get("history", [])}
    body = []
    for source in sorted({r["execution_id"] for r in prior.values()}):
        if re.fullmatch("exec_[a-f0-9]+", source):
            body.append(f'<article><a class="file-link" href="../{source}/test-report.html">上轮报告 · {source}</a></article>')
    for c in data["cases"]:
        old = prior.get(c["id"], {})
        changes = data.get("revisions", {}).get(c["id"], {})
        revised = "".join(f'<p>已批准修订　{e(a)}　{e(v["before"])} → {e(v["after"])}</p>'
                          for a, v in changes.items())
        body.append(f'<article><b>{e(c["id"])}</b>　{e(old.get("execution_id"))}　'
                    f'{LABELS.get(old.get("status"), "上轮未记录")} → {LABELS[c["status"]]}'
                    f'{revised}{_notes(old, [("inferred","上轮推演")])}{_notes(c, [("inferred","本轮推演")])}</article>')
    return "<section>" + "".join(body) + "</section>"


def _rows(data):
    points = {p["id"]: p for p in data["points"]}
    styles, tabs, rows = [], [], []
    facets = {c["id"]: [] for c in data["cases"]}
    for key, title in (("status", "分析结论"), ("module", "功能模块"), ("category", "测试类别"), ("priority", "优先级")):
        groups = Counter(c.get(key) for c in data["cases"] if c.get(key))
        if not groups:
            continue
        tabs.append(f'<span class="caption">{title}</span>')
        for i, value in enumerate([None, *sorted(groups)]):
            token = value if key == "status" and value in LABELS else f"{key}-{i}"
            label = (LABELS[value] if key == "status" and value else value) or "全部"
            if value:
                styles.append(f"#{token}:checked~section>details:not(.{token}){{display:none}}")
                if key != "status":
                    for c in data["cases"]:
                        if c.get(key) == value:
                            facets[c["id"]].append(token)
            count = groups[value] if value else len(data["cases"])
            tabs.append(f'<input type="radio" name="{key}" id="{token}" {"" if i else "checked"}>'
                        f'<label for="{token}">{e(label)}　{count}</label>')
        tabs.append("<br>")
    for c in _ordered(data):
        if data.get("schema_version") != "3.0":
            c = dict(c, assertion_results=[])
        rows.append(_row(c, points, " ".join(facets[c["id"]])))
    return f"""<div id="cases"><style>{''.join(styles)}</style>{''.join(tabs)}
    <section><div class="row head"><span>编号</span><span>优先级</span><span>业务场景</span>
    <span style="text-align:center">分析结论</span></div>{''.join(rows)}</section></div>"""


def render_cases(data):
    lines = []
    for point in data["points"]:
        refs = [c for c in data["cases"] if point["id"] in c["point_ids"]]
        modules = "、".join(dict.fromkeys(c["module"] for c in refs if c.get("module")))
        ids = "、".join(c["id"] + (" · " + c["check_id"] if c.get("check_id") else "") for c in refs)
        lines.append(f'<tr><td>{e(point["id"])}<small>{e(modules)}</small></td><td>{e(point["rule"])}'
                     f'<small>{e(point["basis"])}</small></td><td>{e(ids)}</td></tr>')
    excluded = "".join(f'<p>不适用 · {e(k)}　{e(v)}</p>' for k, v in data.get("excluded_checks", {}).items())
    body = f"""<h2>二、业务功能与测试点</h2><section><table>
    <tr><th>测试点</th><th>业务规则与依据</th><th>用例与验收编号</th></tr>{''.join(lines)}</table>{excluded}</section>
    <h2>三、测试用例汇总</h2>{_stats(data)}<h2>四、测试用例明细</h2>
    <p>按结论、优先级和编号排列。展开查看前置条件、输入、操作步骤和预期。</p>{_rows(data)}
    <h2>五、专项测试场景</h2>"""
    for title, keys in (("权限与安全", ("权限控制", "安全规范")), ("异常与边界", ("异常流程", "边界值")), ("兼容性", ("兼容性",))):
        body += f"<h3>{title}</h3>" + _category(data, keys)
    return _page(data, "测试用例清单", body + "<h2>六、需要人工补充的测试条件</h2>" + _manual(data))
