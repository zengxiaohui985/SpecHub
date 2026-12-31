"""V2 review receipt, shared by local preflight and authoritative record."""
from collections import Counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import premise
from .quality import evidence_id, validate_items, missing_features
from .receipts import expected_review_conclusion
from .requirements import Text


def enabled(ctx):
    return (ctx or {}).get("role") == "code-review" and (ctx.get("specialist") or {}).get("review_template") == 2


def instructions(side):
    focus = ("页面入口、联动与隐藏值、旧响应覆盖、重复操作、失败恢复、组件兼容、权限展示"
             if side == "frontend" else "身份归属、写入范围、幂等事务、回滚、超时、接口兼容、日志统一保护")
    return [
        "核对原文、获批设计与人工决定，逐功能从入口追踪正常、拒绝、异常和最终副作用。解释计划外改动、遗漏和等价复用。"
        "按变更核对" + focus + "。查原意和直接调用方，先用上游校验、公共机制与例外反驳自己。历史无关问题单列。",
        "review 对象含 differences,impact_analysis,excluded_findings,historical,exemptions,verification_gaps 字符串数组；"
        "feature_reviews 数组每项 feature_id(有功能索引时填写编号),feature(获批原名),files(仓库/路径数组),basis,chain,paths,result；"
        "technical_checks 每项 subject,evidence,result；sql_checks 覆盖变更 SQL 和 design_sql，设计 SQL 证据 repo=@design，file 用交接完整路径。每项 file(仓库/路径或设计 SQL 路径),evidence,result，逐项核对范围、历史数据、索引、顺序、回退。",
        "顶层 open_findings 和 sql_open_findings 均为数组，每项 id(稳定),severity,title,feature,trigger,expected,observed,chain,impact,basis,countercheck,"
        "premise,suggestion,acceptance,evidence([{repo,file,行号line为整数,可选symbol}])，关联时加 check_id 和 repo。"
        "严重度仅 Blocker/Major/Needs manual confirmation/Minor。静态无法证明写验证缺口，关键争议列人工确认。",
        "review.recheck_results 逐一回答 previous，填 id,status(fixed/open/excluded/manual),evidence；明确反证需另查填 challenge=true，保持问题开放。"
        "同一问题沿用 id、trigger、premise、check_id。review.investigations 仅逐项回答 pending=true 的问题，填 id,premise原文,prediction(可证伪预测),"
        "distribution(成败分布),observation(直接观察),decision(change_method/new_cause/false_positive/redesign/manual),basis(新依据)。"
        "前两类保持 open 并更新建议，新根因改写 premise；误报用 excluded，设计冲突和证据不足用 manual 且列人工确认。"
        "所有数组无项填 []，文本限600字。只交回执，不填报告路径或结论，不调用旧渲染工具。"
    ]


class Row(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)


class Feature(Row):
    feature: Text
    feature_id: Text | None = None
    files: list[Text]
    basis: Text
    chain: Text
    paths: Text
    result: Text


class Check(Row):
    subject: Text
    evidence: Text
    result: Text


class SqlCheck(Row):
    file: Text
    evidence: Text
    result: Text


class Review(Row):
    differences: list[Text]
    feature_reviews: list[Feature] = Field(min_length=1)
    technical_checks: list[Check] = Field(min_length=1)
    sql_checks: list[SqlCheck]
    impact_analysis: list[Text] = Field(min_length=1)
    excluded_findings: list[Text]
    historical: list[Text]
    exemptions: list[Text]
    verification_gaps: list[Text]
    recheck_results: list[premise.Recheck]
    investigations: list[premise.Investigation]


class Ref(Row):
    repo: Text
    file: Text
    line: int = Field(gt=0)
    symbol: Text | None = None


class Finding(Row):
    id: Text
    severity: Literal["Blocker", "Major", "Needs manual confirmation", "Minor"]
    title: Text
    feature: Text
    trigger: Text
    expected: Text
    observed: Text
    chain: Text
    impact: Text
    basis: Text
    countercheck: Text
    premise: Text
    suggestion: Text
    acceptance: Text
    evidence: list[Ref] = Field(min_length=1)
    check_id: Text | None = None
    repo: Text | None = None
    rule_code: Text | None = None


class Receipt(BaseModel):
    review: Review
    open_findings: list[Finding]
    sql_open_findings: list[Finding]


def computed(obj, plan):
    code, sql = obj["open_findings"], obj["sql_open_findings"]
    paths = [plan["directory"] + "review.html"]
    if obj["review"]["sql_checks"] or sql:
        paths.append(plan["directory"] + "sql-review.html")
    def verdict(rows):
        return expected_review_conclusion(Counter(r["severity"] for r in rows))
    return dict(report_paths=paths, review_conclusion=verdict(code + sql),
                code_review_conclusion=verdict(code), sql_review_conclusion=verdict(sql) if len(paths) > 1 else "不适用")


def failure_state(plan, review):
    return premise.transition(plan["previous"], review.recheck_results, plan["attempts"], review.investigations)


def verify(obj, plan, catalog, changed, probes, *, prepare=False):
    receipt = Receipt.model_validate(obj)
    review = receipt.review
    if review.model_dump(exclude_unset=True) != obj["review"]:
        raise ValueError("请移除字段两端空白")
    files = {p for f in review.feature_reviews for p in f.files}
    if files != set(plan["files"]) or not files <= changed or (plan["mode"] == "full" and files != changed):
        raise ValueError("逐功能归属须覆盖本轮指定文件且不得越界")
    features = {f.feature for f in review.feature_reviews}
    approved = plan.get("feature_index") or [dict(name=name) for name in plan["features"]]
    if approved and missing_features(approved, review.feature_reviews):
        raise ValueError("缺少获批功能审查")
    if plan.get("scope_changed") and not review.differences:
        raise ValueError("须说明实际文件与计划差异")
    design_sql = set(plan["design_sql"])
    sql_files = {p for p in files if p.lower().endswith(".sql")} | design_sql
    if not sql_files <= {c.file for c in review.sql_checks} or any(c.file not in changed | design_sql for c in review.sql_checks):
        raise ValueError("SQL 变更漏审或引用了范围外文件")
    validate_items(obj["open_findings"], catalog)
    validate_items(obj["sql_open_findings"], catalog)
    issues = receipt.open_findings + receipt.sql_open_findings
    current = {x.id: x for x in issues}
    if len(current) != len(issues):
        raise ValueError("问题编号不得重复")
    for item, raw in zip(issues, obj["open_findings"] + obj["sql_open_findings"]):
        if item.model_dump(exclude_none=True) != raw or item.feature not in features:
            raise ValueError("问题需关联已审功能，不能填空值或首尾空白")
        if item.check_id and item.repo != catalog[item.check_id]["repo"]:
            raise ValueError("验收编号与仓库不一致")
        for e in item.evidence:
            key = evidence_id(e.repo, e.file, e.line, e.symbol)
            proof = probes.get(key, {})
            is_design = e.repo == "@design" and e.file in design_sql and item in receipt.sql_open_findings
            if is_design and prepare:
                continue  # Only the server can verify the approved SQL artifact.
            if ((not is_design and e.repo not in plan["repos"]) or proof.get("status") != "located"
                    or proof.get("repo") != e.repo or proof.get("path") != e.file):
                raise ValueError(f"{item.id} 源码证据未定位")
    old = {r["id"]: r for r in plan["previous"]}
    answers = {a.id: a for a in review.investigations}
    state = failure_state(plan, review)
    for c in review.recheck_results:
        item = current.get(c.id)
        if bool(item) != (c.status in ("open", "manual")):
            raise ValueError("未解决问题必须保留，已关闭问题不得重复出现")
        if not item:
            continue
        if (c.status == "manual") != (item.severity == "Needs manual confirmation"):
            raise ValueError("人工确认状态与严重度不一致")
        prior = old[item.id]
        if item.trigger != prior["trigger"] or item.check_id != prior.get("check_id") or item.feature != prior["feature"]:
            raise ValueError("原问题不得更换触发条件或检查编号")
        answer = answers.get(c.id)
        new = answer and answer.decision == "new_cause"
        if bool(new) != (item.premise != prior["premise"]):
            raise ValueError("仅查明新根因时须更新前提")
        if c.status == "open" and prior["severity"] in ("Blocker", "Major") and item.severity == "Minor":
            raise ValueError("原阻断项不能直接降级，须核实解决或交人工确认")
        if answer and c.status == "open" and item.suggestion == prior["suggestion"]:
            raise ValueError("必须更新整改方法")
    for item in issues:
        if item.id not in old and any((item.trigger, item.feature) == (o["trigger"], o["feature"])
                                      for o in plan["previous"]):
            raise ValueError("同一问题须沿用原编号")
        for key, closed in plan["excluded"].items():
            if (item.trigger, item.feature) == (closed["trigger"], closed["feature"]) and item.id != key:
                raise ValueError("重开已排除问题须沿用原编号")
            if item.id == key and item.basis == closed["basis"]:
                raise ValueError("重开已排除问题须有新依据")
    return state


def validate(obj, plan, catalog, changed, probes, *, prepare=False):
    try:
        verify(obj, plan, catalog, changed, probes, prepare=prepare)
        for key, value in computed(obj, plan).items():
            if prepare and key not in obj:
                obj[key] = value
            if obj.get(key) != value:
                raise ValueError(key + " 与本轮问题或报告路径不一致")
    except ValidationError as exc:
        return [dict(field=".".join(map(str, e["loc"])), reason=e["msg"]) for e in exc.errors()[:20]]
    except ValueError as exc:
        return [dict(field="review", reason=str(exc))]
    return []


def check_tools(ctx, acknowledged, tree):
    errors = []
    scan = ctx.get("lint_scan") or {}
    if not acknowledged:
        errors.append(dict(field="spec_get_rules", reason="请先领取评审规范"))
    if ctx.get("lint_required") and (scan.get("scan_status") != "ok" or not scan.get("is_full_scan")
                                     or scan.get("code_tree_sha") != tree):
        errors.append(dict(field="spec_lint_files", reason="须核对当前开发基线及完整扫描结果"))
    return errors


def sections(obj, plan, branches, *, sql=False):
    result = []
    r = obj["review"]
    def add(title, *blocks):
        result.append(dict(title=title, blocks=list(blocks) or [dict(lines=["无"])]))
    def table(columns, rows, title=""):
        return dict(title=title, columns=columns, rows=rows) if rows else dict(title=title, lines=["无"])
    def lines(title, values):
        return dict(title=title, lines=values or ["无"])
    mode = {"full":"完整评审", "delta":"增量复评", "premise":"前提复核"}.get(plan["mode"], plan["mode"])
    add("评审基本信息", lines("", [f"第 {plan['round']} 轮 · {mode}", *plan.get("references", [])]),
        table(["仓库", "分支", "基线提交", "差异指纹"],
              [[repo, branches.get(repo, "未记录"), sha["base_commit"], sha["diff_sha256"]]
               for repo, sha in obj["code_tree_sha"].items()]))
    if not sql:
        stats = Counter(plan["actions"].values())
        add("代码变更范围", lines("本轮文件统计", [f"{k} · {v}" for k,v in stats.items()]), table(["变更", "文件"], [[action, p] for p, action in plan["actions"].items()]),
            lines("范围差异", r["differences"]))
        add("功能实现审查", *[table(["核查内容", "记录"], [
            ["依据", f["basis"]], ["文件", "\n".join(f["files"])], ["调用链", f["chain"]],
            ["正常、异常与副作用", f["paths"]], ["结论", f["result"]]], f["feature"]) for f in r["feature_reviews"]])
        add("专项技术审查", table(["专项", "核查依据", "结果"],
            [[c["subject"], c["evidence"], c["result"]] for c in r["technical_checks"]]))
        add("历史影响与兼容性审查", lines("", r["impact_analysis"]))
    else:
        add("SQL 逐项审查", table(["文件", "依据", "结果"],
            [[c["file"], c["evidence"], c["result"]] for c in r["sql_checks"]]))
    items = obj["sql_open_findings"] if sql else obj["open_findings"] + obj["sql_open_findings"]
    counts = Counter(i["severity"] for i in items)
    add("评审问题汇总", lines("共 " + str(len(items)) + " 项", [f"{k} · {v}" for k,v in counts.items()]),
        table(["编号", "级别", "功能", "问题"], [[i["id"], i["severity"], i["feature"], i["title"]] for i in items]))
    labels = dict(check_id="验收编号", rule_code="规范", trigger="触发条件", expected="预期行为", observed="实际行为",
                  chain="调用链", impact="影响范围", basis="判断依据", premise="前提", countercheck="反证核查",
                  suggestion="整改建议", acceptance="验收条件")
    details = []
    for i in items:
        refs = [f"{e['repo']}/{e['file']}:{e['line']} {e.get('symbol', '')}" for e in i["evidence"]]
        details.append(table(["项目", "记录"], [["代码位置", "\n".join(refs) or "未记录"]] +
                             [[label, i.get(k) or "未记录"] for k,label in labels.items()], i["id"]+" · "+i["title"]))
    add("评审问题明细", *details)
    if not sql:
        if r["recheck_results"]:
            status = dict(fixed="已整改", excluded="已排除", open="未解决", manual="待裁定")
            add("整改复核记录", table(["编号", "状态", "依据"], [
                [c["id"], status[c["status"]], c["evidence"]] for c in r["recheck_results"]]))
        if plan.get("previous"):
            add("上轮问题与整改依据", table(["编号", "原问题", "原前提", "整改建议"], [
                [i["id"], i["title"], i["premise"], i["suggestion"]] for i in plan["previous"]]))
            attempts = [[i["id"], h["execution"], h["action"]] for i in plan["previous"] for h in i.get("history", [])]
            if attempts:
                result[-1]["blocks"].append(table(["编号", "开发批次", "整改内容"], attempts))
        if r["investigations"]:
            decisions = dict(change_method="更换整改方式", new_cause="查明新根因", false_positive="排除误报",
                             redesign="重新设计", manual="人工裁定")
            add("原始前提复核", *[table(["项目", "记录"], [
                ["共同前提", a["premise"]], ["可验证预测", a["prediction"]], ["成败分布", a["distribution"]],
                ["直接观察", a["observation"]], ["结论", decisions[a["decision"]]], ["新依据", a["basis"]]],
                a["id"]) for a in r["investigations"]])
        add("其他核查事项", lines("历史遗留", r["historical"]), lines("已排除及依据", r["excluded_findings"]),
            lines("豁免", r["exemptions"]), lines("待验证", r["verification_gaps"]))
    rows = [["SQL", obj["sql_review_conclusion"]]]
    if not sql:
        rows = [["代码", obj["code_review_conclusion"]], *rows, ["综合", obj["review_conclusion"]]]
    add("评审结论", table(["类别", "结论"], rows))
    if plan.get("next_label"):
        result[-1]["blocks"].append(lines("后续处理", [plan["next_label"]]))
    return result
