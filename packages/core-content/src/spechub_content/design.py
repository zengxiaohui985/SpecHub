"""Design v2. A single typed plan feeds review, the reader and implementation."""
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .case_suite import digest
from .quality import design_checks, evidence_id, evidence_path
from .requirements import Identifier, Text, focus

MD = "02-design/design.md"
REPORT = "02-design/design.html"


def enabled(handoff):
    return (handoff or {}).get("role") == "design" and (
        (handoff.get("specialist") or {}).get("design_template") == 2)


def work_plan(handoff):
    analysis = handoff.get("requirement_analysis") or {}
    facts = [analysis.get("goal", ""), *(rule["text"] for rule in analysis.get("rules", [])),
             *(d.get("scope_notes") or "" for d in handoff.get("decisions", []))]
    preserve = any(r["kind"] == "preserve" for r in analysis.get("rules", []))
    facts.extend(d.get("comment") or "" for d in handoff.get("decisions", []))
    facts.extend(issue["question"] for issue in analysis.get("issues", []))
    return dict(version=2, detail_version=1, requires_preserve=preserve, rule_ids=[r["id"] for r in analysis.get("rules", [])],
                focus=focus("\n".join(facts)), steps=[
        "先核原文、人工决定及上轮变动。明确业务对象、状态归属、验收条件和不可改变的行为。推导不当成决定。",
        "沿每个重要入口追到首次写入或外部副作用，找其他调用方依赖的行为。核实已有能力及特殊分支原因，查不到列缺口。新功能也查同类入口。",
        "先试最小改动。关键分歧比较可行方案，举出能推翻选择的具体输入，核对真实约束。需要运行或原型才能判断时写验证办法，不虚构结果。",
        "按实际风险补查。写入查拒绝、重复、中断及事务外副作用；权限查可信来源；前端查竞态和失败恢复。跨边界明确契约。缺陷追首个偏差。",
        "逐端逐功能写到可开发粒度。给出现状、入口、字段来源、处理顺序、分支结果和失败路径。多仓写清依赖和调用顺序。"
        "按实际涉及的内容展开状态、事务、并发、缓存、超时、安全、页面交互、计算示例、兼容及回滚。不得用摘要代替细节。",
        "将已确认场景关联决策及保留行为，按依赖拆成可验证步骤。业务关键冲突先返回 need_human，修订时重查受影响证据，交完整新版。",
    ], receipt=(
        "成功回执顶层 planned_files 为 仓库/相对路径 数组，must_preserve、risk_tags 为字符串数组。"
        "另填 design 对象，下列字段必填，列名用逗号分隔。summary 只写总体技术方案。按原需求顺序逐项保留各端功能与例外规则，不写业务导读、不挑选重点代替完整设计。建议、待核实项与人工确认分开，不擅自确定业务取舍。flows[] 每项 entry,chain,impact,"
        "evidence[]（repo,file 仓内相对路径,line 正整数,symbol 须位于该行）；新项目无证据时 flows 可空并写 gaps。"
        "reuse[] 逐条说明复用依据或不能复用的原因。decisions[] 每项 id,choice,reason,counterexample,response,"
        "alternatives[]（含淘汰原因）,rule_ids[]（关联本轮规则，覆盖全部编号，跨端说明依赖）,check_ids[]（关联 quality_checks）。steps[] 每项 action,verify。"
        "safeguards[] 每项 topic,action，risk_tags 采用 write（写入）、access（权限）、contract（契约）、interaction（交互）或其他主题，前四项要有同名专项。"
        "design.detail 必填。scope 写基线及范围内外，clarifications[] 逐项记录原疑问、依据和结论，architecture 写总体流程和数据归属。"
        "features[] 每项 name,entry,current,logic[]（有序处理含分支）,failures[],decision_ids[],specifics（自定义小节名到非空字符串数组的对象）。"
        "contracts[] 按接口列 name（方法与路径）,request[],response[],errors[],compatibility，含字段、类型、必填、来源、错误返回，涉及接口即填。"
        "data[] 列表字段、约束、索引、历史数据和 SQL 影响或不变依据，operations[] 写配置、发布、回退和人工核实。"
        "files[] 每项 path（与 planned_files 一一对应）,action（新增/修改/删除/迁移）,purpose（类或方法及职责）。"
        "其余原有业务细节在对应功能的 specifics 自定小节完整保留，不能虚构确认结果。"
        "gaps[] 写未验证条件和验证办法。未指定子字段的数组元素为字符串，无适用项填 []。"
    ))


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Ref(Row):
    repo: Text
    file: Text
    line: Annotated[int, Field(gt=0)]
    symbol: Text


class Flow(Row):
    entry: Text
    chain: Text
    impact: Text
    evidence: list[Ref] = Field(min_length=1)


class Decision(Row):
    id: Identifier
    choice: Text
    reason: Text
    counterexample: Text
    response: Text
    alternatives: list[Text]
    rule_ids: list[Identifier] = Field(default_factory=list)
    check_ids: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")]]


class Step(Row):
    action: Text
    verify: Text


class Safeguard(Row):
    topic: Text
    action: Text


Items = Annotated[list[Text], Field(min_length=1)]


class Feature(Row):
    name: Text
    entry: Text
    current: Text
    logic: Items
    failures: Items
    decision_ids: list[Identifier] = Field(min_length=1)
    specifics: dict[Text, Items]


class Contract(Row):
    name: Text
    request: list[Text]
    response: Items
    errors: Items
    compatibility: Text


class FileChange(Row):
    path: Text
    action: Literal["新增", "修改", "删除", "迁移"]
    purpose: Text


class Detail(Row):
    scope: Text
    clarifications: list[Text]
    architecture: Text
    features: list[Feature] = Field(min_length=1)
    contracts: list[Contract]
    data: Items
    operations: Items
    files: list[FileChange] = Field(min_length=1)


class Design(Row):
    # Already-dispatched runs retain their frozen contract.
    detail: Detail | None = None
    summary: Text
    flows: list[Flow]
    reuse: list[Text] = Field(min_length=1)
    decisions: list[Decision] = Field(min_length=1)
    steps: list[Step] = Field(min_length=1)
    safeguards: list[Safeguard]
    gaps: list[Text]


class Plan(BaseModel):
    model_config = ConfigDict(strict=True)
    change_kind: Literal["new", "change", "bugfix", "unknown"]
    planned_files: list[Annotated[str, Field(min_length=1, max_length=600, pattern=r"^\S.*\S$")]] = Field(min_length=1)
    must_preserve: list[Text]
    risk_tags: list[Text]
    design: Design


RISKS = {
    "write": {"persistence_write", "database_write", "state_transition", "core_submit"},
    "access": {"auth_or_perm", "sensitive_data", "file_handling"},
    "contract": {"new_api", "contract_change", "third_party_call", "external_api"},
    "interaction": {"ui_interaction", "style_interactive"},
}


def valid_path(path):
    return bool(evidence_path(path) and all(part not in ("", ".") for part in path.split("/")))


def validate(obj, repos, references, probes=None, *, work=None):
    errors = []

    def issue(field, reason):
        errors.append(dict(field=field, reason=reason))

    try:
        plan = Plan.model_validate(obj)
        catalog = design_checks(obj, repos)
    except ValidationError as exc:
        return [dict(field=".".join(map(str, err["loc"])), reason=err["msg"])
                for err in exc.errors(include_input=False, include_url=False)]
    except ValueError as exc:
        return [dict(field="quality_checks", reason=str(exc))]
    if "quality_checks" not in obj:
        issue("quality_checks", "请列出验收场景，无适用项填空数组并说明原因")
    d = plan.design
    for i, path in enumerate(plan.planned_files):
        repo, _, file = path.partition("/")
        if repo not in repos or not valid_path(file) or "\n" in path or "\r" in path:
            issue(f"planned_files.{i}", "仅允许可修改仓库内的 仓库/相对路径")
    if not d.flows and (plan.change_kind != "new" or not d.gaps):
        issue("design.flows", "列出入口、调用链和依据。全新工程无现成入口时需说明取证限制")
    if (work or {}).get("requires_preserve") and not plan.must_preserve:
        issue("must_preserve", "请核对需求中明确要求保留的行为及本端范围")
    if plan.must_preserve and not catalog:
        issue("quality_checks", "保留行为需要对应验收条件")
    allowed = set(repos) | set(references)
    for i, flow in enumerate(d.flows):
        for ref in flow.evidence:
            field = f"design.flows.{i}.evidence"
            if ref.repo not in allowed or not valid_path(ref.file):
                issue(field, "源码依据超出授权范围或路径无效")
            elif probes is not None:
                proof = probes.get(evidence_id(ref.repo, ref.file, ref.line, ref.symbol)) or {}
                if (proof.get("status") != "located" or proof.get("repo") != ref.repo
                        or proof.get("path") != ref.file or proof.get("line") != ref.line
                        or not re.fullmatch("[0-9a-f]{64}", str(proof.get("sha256")))):
                    issue(field, f"请核对 {ref.file} 第 {ref.line} 行的 {ref.symbol}")
    linked = {key for item in d.decisions for key in item.rule_ids}
    if work is not None and linked != set(work["rule_ids"]):
        issue("design.decisions", "请核对决策关联的需求规则编号：" + "、".join(sorted(linked ^ set(work["rule_ids"]))))
    ids, covered = set(), set()
    for i, decision in enumerate(d.decisions):
        if decision.id in ids:
            issue(f"design.decisions.{i}.id", "决策编号重复")
        ids.add(decision.id)
        if catalog and not decision.check_ids:
            issue(f"design.decisions.{i}.check_ids", "请关联可验证的验收条件")
        if set(decision.check_ids) - catalog.keys():
            issue(f"design.decisions.{i}.check_ids", "引用了不存在的验收条件")
        covered.update(decision.check_ids)
    if catalog.keys() - covered:
        issue("design.decisions", "未关联决策的验收条件：" + "、".join(sorted(catalog.keys() - covered)))
    if (work or {}).get("detail_version") and not d.detail:
        issue("design.detail", "缺少按功能展开的详细设计，不能只交方案摘要")
    if d.detail:
        paths = [f.path for f in d.detail.files]
        if len(set(paths)) != len(paths) or sorted(paths) != sorted(plan.planned_files):
            issue("design.detail.files", "每个计划文件均需且仅需一条改动说明")
        linked_decisions = {k for feature in d.detail.features for k in feature.decision_ids}
        if linked_decisions != ids:
            issue("design.detail.features", "请核对功能与决策编号：" + "、".join(sorted(linked_decisions ^ ids)))
        if not d.detail.contracts and (RISKS["contract"] | {"contract"}).intersection(plan.risk_tags):
            issue("design.detail.contracts", "契约变动需要列明接口字段、异常结果与兼容处理")
    topics = {item.topic for item in d.safeguards}
    for topic, tags in RISKS.items():
        if (tags | {topic}).intersection(plan.risk_tags) and topic not in topics:
            issue("design.safeguards", f"风险已识别，请补充 {topic} 专项设计")
    return errors


def refs(obj):
    for flow in Plan.model_validate(obj).design.flows:
        for ref in flow.evidence:
            yield evidence_id(ref.repo, ref.file, ref.line, ref.symbol), ref


def fingerprint(obj, probes):
    return digest({k: probes.get(k) for k, _ in refs(obj)})


def feature_sections(feature):
    return [("入口", [feature["entry"]]), ("原有行为", [feature["current"]]),
            ("处理顺序", feature["logic"]), *feature["specifics"].items(), ("失败处理", feature["failures"])]


def contract_sections(contract):
    return [("输入", contract["request"] or ["无入参"]), ("输出", contract["response"]),
            ("异常返回", contract["errors"]), ("兼容处理", [contract["compatibility"]])]


def _legacy_markdown(obj):
    """Stable text view of the same confirmed plan, without HTML formatting."""
    from html import escape

    d = obj["design"]
    rows = ["# 技术设计", "", escape(d["summary"]), ""]

    def section(name, items):
        lines = ["- " + escape(" ".join(item.splitlines())) for item in items]
        if lines:
            rows.extend(["## " + name, "", *lines, ""])

    detail = d.get("detail")
    if detail:
        section("基线与范围", [detail["scope"]])
        section("疑问与处理依据", detail["clarifications"])
        section("总体设计", [detail["architecture"]])
        for i, feature in enumerate(detail["features"], 1):
            rows.extend([f'## 功能 {i} · ' + escape(feature["name"]), "",
                         "关联决策 · " + "、".join(feature["decision_ids"]), ""])
            for title, values in feature_sections(feature):
                rows.extend(["### " + escape(title), ""])
                rows.extend(f"{n}. " + escape(value) for n, value in enumerate(values, 1))
                rows.append("")
        for contract in detail["contracts"]:
            rows.extend(["## 接口 · " + escape(contract["name"]), ""])
            for title, values in contract_sections(contract):
                rows.extend(["### " + title, "", *["- " + escape(v) for v in values], ""])
        section("数据模型与数据库变更", detail["data"])
        section("文件改动清单", (f'{f["action"]} · {f["path"]} · {f["purpose"]}' for f in detail["files"]))
        section("配置、发布与回退", detail["operations"])
    else:
        section("计划文件", obj["planned_files"])
    section("保持不变", obj["must_preserve"])
    section("核实范围", d["gaps"])
    section("调用链", (f'{f["entry"]} · {f["chain"]}。{f["impact"]} ' + "、".join(
        f'{e["repo"]}/{e["file"]}:{e["line"]} {e["symbol"]}' for e in f["evidence"]) for f in d["flows"]))
    section("复用", d["reuse"])
    for item in d["decisions"]:
        section(item["id"] + " · 设计决策", [item["choice"], *item.get("rule_ids", []), item["reason"], *item["alternatives"],
                "反例 · " + item["counterexample"], "应对 · " + item["response"], *item["check_ids"]])
    section("风险", obj["risk_tags"])
    section("专项设计", (f'{s["topic"]} · {s["action"]}' for s in d["safeguards"]))
    section("实施步骤", (f'{i}. {s["action"]} · 验证方式 · {s["verify"]}' for i, s in enumerate(d["steps"], 1)))
    section("验收预期（非实测）", (" · ".join(c[k] for k in ("check_id", "repo", "subject", "scenario", "expected"))
                              for c in obj["quality_checks"]))
    if not obj["quality_checks"]:
        section("验收限制", [obj["quality_gap_reason"]])
    return "\n".join(rows)


def ordered_view(obj):
    """Keep custom subsection order across sorted JSON and JSONB without changing the receipt."""
    if "design_section_order" not in obj:
        return obj
    detail = obj["design"].get("detail")
    features = (detail or {}).get("features", [])
    orders = obj["design_section_order"]
    if not isinstance(orders, list) or len(orders) != len(features):
        raise ValueError("设计小节顺序与功能数量不符")
    ordered = []
    for feature, keys in zip(features, orders):
        sections = feature["specifics"]
        if (not isinstance(keys, list) or not all(isinstance(k, str) for k in keys)
                or len(keys) != len(sections) or set(keys) != sections.keys()):
            raise ValueError("设计小节顺序必须完整且不重复")
        ordered.append(dict(feature, specifics={k: sections[k] for k in keys}))
    if not features:
        return obj
    return dict(obj, design=dict(obj["design"], detail=dict(detail, features=ordered)))


def markdown(obj):
    """The receipt pins the layout because existing approvals cover the exact Markdown bytes."""
    from html import escape

    d = ordered_view(obj)["design"]
    detail = d.get("detail")
    if obj.get("design_layout") != 2 or not detail:
        return _legacy_markdown(obj)
    rows = ["# 技术设计", ""]
    chapter = 0

    def heading(name):
        nonlocal chapter
        chapter += 1
        rows.extend([f"## {chapter}. {name}", ""])

    def items(values, title=None, ordered=False):
        if not values:
            return
        if title:
            rows.extend(["#### " + escape(title), ""])
        for i, value in enumerate(values, 1):
            prefix = f"{i}. " if ordered else "- "
            rows.append(prefix + escape(" ".join(value.splitlines())))
        rows.append("")

    heading("设计范围与已确认事项")
    items([detail["scope"], *obj["must_preserve"]])
    if detail["clarifications"]:
        heading("需求疑问与处理依据")
        items(detail["clarifications"], ordered=True)
    heading("总体设计与调用关系")
    items([d["summary"], detail["architecture"]])
    for flow in d["flows"]:
        items([flow["chain"], flow["impact"], *[
            f'{e["repo"]}/{e["file"]}:{e["line"]} · {e["symbol"]}' for e in flow["evidence"]
        ]], flow["entry"])
    items(d["reuse"], "已有能力复用")
    heading("功能详细设计")
    decisions = {item["id"]: item for item in d["decisions"]}
    for i, feature in enumerate(detail["features"], 1):
        rows.extend([f'### {chapter}.{i} ' + escape(feature["name"]), "",
                     "关联决策 · " + "、".join(feature["decision_ids"]), ""])
        for title, values in feature_sections(feature):
            items(values, title, ordered=title == "处理顺序")
        for key in feature["decision_ids"]:
            item = decisions.pop(key, None)
            if item:
                items([item["choice"], item["reason"], *item["alternatives"],
                       "反例 · " + item["counterexample"], "应对 · " + item["response"],
                       *item.get("rule_ids", []), *item["check_ids"]], key + " · 设计依据")
    heading("计划改动文件")
    items([f'{f["action"]} · {f["path"]} · {f["purpose"]}' for f in detail["files"]])
    if detail["contracts"]:
        heading("接口契约")
        for c in detail["contracts"]:
            rows.extend(["### " + escape(c["name"]), ""])
            for title, values in contract_sections(c):
                items(values, title)
    heading("数据模型与数据库变更")
    items(detail["data"])
    if obj["risk_tags"] or d["safeguards"]:
        heading("安全与专项设计")
        items(obj["risk_tags"])
        items([f'{s["topic"]} · {s["action"]}' for s in d["safeguards"]])
    heading("实施步骤与验证方法")
    items([f'{s["action"]} · 验证方式 · {s["verify"]}' for s in d["steps"]], ordered=True)
    heading("验收场景与预期结果" if obj["quality_checks"] else "验收限制")
    items([" · ".join(c[k] for k in ("check_id", "repo", "subject", "scenario", "expected"))
           for c in obj["quality_checks"]] or [obj["quality_gap_reason"]])
    heading("部署配置与回退")
    items(detail["operations"])
    if d["gaps"]:
        heading("待核实事项")
        items(d["gaps"])
    return "\n".join(rows)
