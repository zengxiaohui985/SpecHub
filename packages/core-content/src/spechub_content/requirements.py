"""Business analysis v2. Facts belong to req.md, decisions to human gates."""
import re
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

REQ_PATH = "01-requirement/req.md"
REPORT_PATH = "01-analysis/requirement.html"

# Matches select questions to investigate. They never establish a business rule.
TOPICS = {
    "time": (r"暂停期|有效期|截止|时间段|日期|申报期|\d{1,2}月\d{1,2}日|\d{4}[-/]\d{1,2}[-/]\d{1,2}", "时间边界", "比较边界前、当时、之后。起止包含关系、时区或判断时点不明确就列疑问。"),
    "quantity": (r"金额|限额|数量|上限|下限|至少|至多|不得超过|不低于", "数量与金额", "核对单位、精度、等号归属及超限后果，不猜舍入规则。"),
    "state": (r"补正|撤回|重提|重复提交|审批|草稿|驳回", "状态与例外", "区分首次操作、重入和例外，写出动作前后的可观察结果。"),
    "access": (r"权限|仅限|仅允许|可见范围|所属机构|数据范围|管理员", "角色与权限", "对照允许和禁止操作的主体、资源与范围，区分隐藏入口和业务限制。"),
    "preserve": (r"不受影响|保持不变|沿用|仍可|照常|不变更", "保留行为", "为必须保持的行为构造反例，说明新规则在哪种情况下会误伤它。"),
    "interaction": (r"按钮|弹窗|页面|表单|点击|提示语", "操作体验", "沿用户操作路径检查失败后的反馈、输入保留及再次操作。"),
}


def focus(source):
    return {key: step for key, (pattern, _, step) in TOPICS.items() if re.search(pattern, source)}


def work_plan():
    return {
        "version": 2,
        "steps": [
            "先核正文、评论和附件，区分原话与解释。按角色、动作、前置状态、结果归纳目标。",
            "按 requirement_fetch 返回的 analysis_focus 及实际材料调查。主动找与主规则冲突的例外，检查已有能力与明确不改的范围。",
            "每条规则给出有区分力的可观察场景。反查若实现只满足主路径，会误伤哪个用户？",
            "从原材料消解疑点。业务选择、来源冲突、不可读材料和需查代码的问题分别列出，不替人决策。逐条回查否定、数字、例外和引文。",
        ],
        "receipt": (
            "成功回执必须含 analysis 对象。goal 为业务目标。rules 数组每项 id（如 R1）、kind（rule/preserve）、text、quote（req.md 连续原文）。"
            "scenarios 数组每项 rule_id、when、expected、basis（explicit 原文或 inferred 推导）。每条规则至少一个场景。"
            "issues 数组每项 kind（question/conflict/missing/investigate）、question、impact。无疑问填 []。"
            "场景和疑问可带 topics 字符串数组，覆盖命中专项。误命中用 excluded 对象按专项名说明依据。"
            "全部可用专项为 " + "、".join(TOPICS) + "。不得把未决口径标成原文。"
        ),
    }


Text = Annotated[str, Field(min_length=1, max_length=600)]
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,47}$")]


class _Row(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Rule(_Row):
    id: Identifier
    kind: Literal["rule", "preserve"]
    text: Text
    quote: Text


class Scenario(_Row):
    rule_id: Identifier
    when: Text
    expected: Text
    basis: Literal["explicit", "inferred"]
    topics: list[Identifier] = Field(default_factory=list)


class Issue(_Row):
    kind: Literal["question", "conflict", "missing", "investigate"]
    question: Text
    impact: Text
    topics: list[Identifier] = Field(default_factory=list)


class Analysis(_Row):
    goal: Text
    rules: list[Rule] = Field(min_length=1)
    scenarios: list[Scenario] = Field(min_length=1)
    issues: list[Issue]
    excluded: dict[Identifier, Text] = Field(default_factory=dict)


def source_hash(source):
    return sha256(source.encode("utf-8")).hexdigest()


def validate_analysis(value, source):
    """Validate references, not the truth of an agent's interpretation."""
    errors = []
    if not source or not source.strip():
        return [dict(field="req.md", reason="需要本轮非空的共享需求原文")]
    try:
        data = Analysis.model_validate(value)
    except ValidationError as exc:
        return [dict(field=".".join(["analysis", *map(str, e["loc"])]), reason=e["msg"])
                for e in exc.errors(include_input=False, include_url=False)]

    def error(field, reason):
        errors.append(dict(field="analysis." + field, reason=reason))

    rules = set()
    for i, rule in enumerate(data.rules):
        if rule.id in rules:
            error(f"rules.{i}.id", "规则编号重复")
        rules.add(rule.id)
        if rule.quote not in source:
            error(f"rules.{i}.quote", "未在 req.md 找到连续原文，请核对出处")
    covered = set()
    for i, scenario in enumerate(data.scenarios):
        if scenario.rule_id not in rules:
            error(f"scenarios.{i}.rule_id", "引用的规则不存在")
        covered.add(scenario.rule_id)
    if rules - covered:
        error("scenarios", "下列规则缺少验收场景：" + "、".join(sorted(rules - covered)))
    topics = {t for row in [*data.scenarios, *data.issues] for t in row.topics}
    excluded = set(data.excluded)
    if (topics | excluded) - TOPICS.keys() or topics & excluded:
        error("excluded", "专项名称无效或同时标为适用和排除")
    for key, step in focus(source).items():
        if key not in topics | excluded:
            error(key, step + " 请关联到场景或疑问的 topics，误命中在 excluded 说明原因。")
    return errors
