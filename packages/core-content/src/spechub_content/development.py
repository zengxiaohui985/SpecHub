"""Per-run development contract. Existing implementation evidence remains authoritative."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .requirements import Text
from .quality import missing_features

DIRECTORY = "03-development/"
REPORT = "development.html"


def enabled(context):
    return (context or {}).get("role") == "development" and (
        (context.get("specialist") or {}).get("development_template") == 2)


def work_plan(handoff, design, side):
    detail = (design.get("design") or {}).get("detail") if handoff.get("design_execution_id") else None
    front = side == "frontend"
    return dict(
        version=2, side=side,
        planned_files=design.get("planned_files") if detail else None,
        fixes=[x["id"] for x in handoff.get("fixes", [])],
        premises={x["id"]: t["premise"] for x in handoff.get("fixes", [])
                  for t in x.get("targets", []) if t.get("premise")},
        steps=[
            "按本轮 method 从实际入口查到副作用，读同类实现、调用方及例外。核实复用依据，先明确修改前行为和禁止改变的行为。",
            ("按页面操作路径检查组件复用、接口字段、权限展示、加载与空态、重复点击、异步竞态、表单回显、失败恢复。按条件做类型、构建和交互验证。"
             if front else "沿接口、服务、持久层核对契约、可信身份、归属权限、事务、并发幂等、异常超时及日志保护。按条件验证 SQL、编译和业务分支。"),
            "按依赖逐功能实现并验证正常、拒绝和邻近分支。缺陷记录首次偏差和根因。只处理授权变更，超范围或业务口径冲突返回 need_human。",
            "对比设计和完整 Git 差异，说明范围内差异与影响。按整改编号核实，异议须写反证并交人工裁定，勿虚报修复或修改验收预期。",
        ],
        receipt=(
            "沿用 implementation，逐项另填 feature_id（设计索引编号）、feature（获批功能原名）、before、change，关联验收时填 check_ids 数组。"
            "首次有功能索引时逐项覆盖，额外事项说明与原功能关系。static 不代表实测，unverified 的 observed 写限制和核实方法。"
            "顶层只需提供 implementation 等原回执字段与 development 对象。development 内含以下字符串数组：differences（计划差异与原因）、contracts（接口和库表影响）、"
            "compatibility（保护的历史行为与影响）、pending（未完成或待验证）。无项填 []。"
            "development 内另含 build 字符串（编译与测试命令、结果，未执行写原因）和 fixes 数组（按本轮整改清单填 id,reason,action,verification，含修复依据；targets 含 premise 时附实际依赖的 premise，若有反证保留原 premise 并在 counterevidence 提供具体依据，禁止盲改，无整改填 []）。"
            "所有文本须脱敏，每项最多 600 字。仅交回执，系统生成报告，不重复抄写文件清单。"
        ))


class Row(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)


class Fix(Row):
    id: Text
    reason: Text
    action: Text
    verification: Text
    premise: Text | None = None
    counterevidence: Text | None = None


class Record(Row):
    differences: list[Text]
    contracts: list[Text]
    compatibility: list[Text]
    pending: list[Text]
    build: Text
    fixes: list[Fix]


class Change(BaseModel):
    model_config = ConfigDict(strict=True, str_strip_whitespace=True)
    feature: Text
    feature_id: Text | None = None
    before: Text
    change: Text
    check_ids: list[Text] = Field(default_factory=list)


class Receipt(BaseModel):
    development: Record
    implementation: list[Change]
    file_actions: dict[str, Literal["新增", "修改", "删除", "重命名", "类型变更", "待核对"]]


def validate(obj, work, catalog, changed):
    try:
        receipt = Receipt.model_validate(obj)
    except ValidationError as exc:
        return [dict(field=".".join(map(str, err["loc"])), reason=err["msg"])
                for err in exc.errors(include_input=False, include_url=False)]
    errors = []

    def issue(field, reason):
        errors.append(dict(field=field, reason=reason))

    plan = work["development_plan"]
    record = receipt.development
    if set(receipt.file_actions) != changed:
        issue("file_actions", "文件记录与本轮快照不一致，请重新核对")
    planned = plan.get("planned_files")
    if planned is not None and set(planned) != changed and not record.differences:
        issue("development.differences", "实际文件与计划不一致，请说明差异、依据和影响")
    if work.get("must_preserve") and not record.compatibility:
        issue("development.compatibility", "请记录已批准的保留行为及核对结果")
    if sorted(x["id"] for x in obj["development"]["fixes"]) != sorted(plan["fixes"]):
        issue("development.fixes", "须对本轮每个整改编号逐项答复，不得漏项或代答其他轮次")
    for fix in record.fixes:
        if fix.id in plan.get("premises", {}) and fix.premise != plan["premises"][fix.id]:
            issue("development.fixes", "整改前提不符，请核对，存在反证交人工处理")
    try:
        missing = missing_features(work.get("design_brief", {}).get("features", []), receipt.implementation)
        if missing and work["method"] not in ("development.fix", "development.tweak"):
            issue("implementation.feature", "缺少功能实现记录：" + "、".join(sorted(missing)))
    except ValueError as exc:
        issue("implementation.feature", str(exc))
    for i, item in enumerate(receipt.implementation):
        raw = obj["implementation"][i]
        if item.feature != raw["feature"] or item.check_ids != raw.get("check_ids", []):
            issue(f"implementation.{i}", "功能名与验收编号不能含首尾空格")
        repo = raw.get("repo")
        if not repo and isinstance(raw.get("file"), str):
            path = raw["file"]
            matches = {f.split("/", 1)[0] for f in changed if f == path or f.partition("/")[2] == path}
            repo = next(iter(matches)) if len(matches) == 1 else None
        for key in item.check_ids:
            check = catalog.get(key)
            if not check or check["repo"] != repo:
                issue(f"implementation.{i}.check_ids", "验收编号不存在或仓库不一致")
    return errors


def sections(obj, handoff, branches, scan, exempted=()):
    """One report for this execution. Only use the frozen handoff and recorded evidence."""
    work = handoff["work"]
    plan = work["development_plan"]
    info = obj["development"]
    tree = obj["code_tree_sha"]
    result = []

    def add(title, *blocks):
        result.append(dict(title=title, blocks=list(blocks)))

    def table(columns, rows):
        return dict(columns=columns, rows=rows)

    def notes(lines, empty):
        return dict(lines=lines or [empty])

    def location(ref):
        return f'{ref.get("repo", "")} {ref.get("file", "")}:{ref.get("line", "")}'.strip()

    modes = {"static": "静态核对", "executed": "已执行（开发回执）", "unverified": "未验证"}
    methods = {"new": "新功能", "change": "存量修改", "bugfix": "缺陷修复", "tweak": "人工微调",
               "fix": "定向返工", "unknown": "范围核实"}
    method = work["method"].split(".")[-1]
    add("开发基线与实施范围", dict(lines=[
        f'任务类型 · {methods.get(method, method)}',
        f'需求快照 · {handoff.get("req_snapshot_sha") or "未记录"}',
        f'设计快照 · {handoff.get("design_snapshot_sha") or "未记录"}',
        f'契约版本 · {handoff.get("contract_version", "未记录")}']),
        table(["仓库", "分支", "基准提交"], [[repo, branches.get(repo, "未记录"), version["base_commit"]]
                                                for repo, version in tree.items()]))
    features, checks, verifications, duties = [], {}, [], {}
    for entry in obj["implementation"]:
        mode = modes[entry["verification"]]
        path = entry["file"]
        if entry.get("repo") and not path.startswith(entry["repo"] + "/"):
            path = entry["repo"] + "/" + path
        duties.setdefault(path, []).append(entry["feature"])
        ids = entry.get("check_ids", [])
        for cid in ids:
            checks.setdefault(cid, []).append(f'{entry["feature"]} · {mode}')
        features.append(dict(title=entry["feature"], lines=[
            "原有行为 · " + entry["before"], "实现变动 · " + entry["change"], "位置 · " + location(entry),
            "预期 · " + entry["expected"], mode + " · " + entry["observed"],
            *(["关联场景 · " + "、".join(ids)] if ids else [])]))
        verifications.append([entry["feature"], mode,
                              entry.get("command", "") if entry["verification"] == "executed" else "—",
                              entry["observed"]])
    add("功能实现说明", *(features or [dict(lines=["未记录代码实现"])]))
    planned = plan.get("planned_files")
    actions = obj["file_actions"]
    diffs = list(info["differences"])
    if planned is None:
        diffs.append("没有可自动比较的获批文件清单。")
    else:
        diffs.extend("计划外改动 · " + f for f in sorted(actions.keys() - set(planned)))
        diffs.extend("计划内未见净变动 · " + f for f in sorted(set(planned) - actions.keys()))
    add("设计与实现差异", notes(diffs, "文件范围一致，回执未列出其他差异。"))
    add("文件改动清单", dict(lines=["相对于上表基准提交的工作区净变动，含未跟踪文件。"]),
        table(["仓库", "操作", "相对路径", "实现证据关联"],
              [[f.partition("/")[0], actions[f], f.partition("/")[2],
                "、".join(duties.get(f, ["—"]))] for f in sorted(actions)]))
    add("接口与数据库变更", notes(info["contracts"], "回执未列出接口或数据库变更。"))
    add("历史兼容性与影响范围", notes(info["compatibility"], "回执未提供兼容性核对记录。"))
    verify = [[k, c["scenario"], c["expected"], "、".join(checks.get(k, ["未关联实现证据"]))]
              for k, c in handoff.get("quality_checks", {}).items()]
    statuses = {"compliant": "自检符合", "not_applicable": "不适用", "exempted": "人工豁免"}
    rules = []
    for item in obj["spec_compliance"]:
        evidence = "、".join(location(e) for e in item["evidence"]) if item["status"] == "compliant" else ""
        rules.append([item["rule_code"], statuses[item["status"]], evidence or item.get("reason", "—")])
    for code in sorted(set(exempted) - {row[0] for row in rules}):
        rules.append([code, "人工豁免", "已记录"])
    scan_info = ["未记录本轮扫描结果。"]
    if scan:
        scan_info = [f'静态扫描 · {scan.get("scan_status")} · {scan.get("scanned_at", "")}',
                     "扫描仓库 · " + "、".join(scan.get("scanned_repos") or []),
                     "触发规则 · " + ("、".join(scan.get("triggered_codes") or []) or "无")]
    add("开发自检", dict(lines=scan_info),
        table(["编号", "验收场景", "预期", "证据关联"], verify) if verify else dict(lines=["本轮无获批验收清单。"]),
        table(["规范", "自检结论", "依据"], rules) if rules else dict(lines=["本轮未记录规范明细。"]))
    add("编译与测试执行记录", dict(lines=[info["build"]]),
        table(["功能", "验证方式", "命令", "观察结果或限制"], verifications))
    gaps = list(info["pending"])
    gaps.extend(f'{e["feature"]} · {e["observed"]}' for e in obj["implementation"] if e["verification"] == "unverified")
    add("未完成与未验证事项", notes(gaps, "回执未列出其他事项。静态核对不代表已实测。"))
    if info["fixes"]:
        titles = {x["id"]: x["title"] for x in handoff.get("fixes", [])}
        add("返工记录", table(["问题编号", "原问题", "原因", "处理", "验证依据"],
                              [[f["id"], titles.get(f["id"], ""), f["reason"], f["action"], f["verification"]]
                               for f in info["fixes"]]))
    return result
