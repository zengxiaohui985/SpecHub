"""Versioned role guidance. Dispatch picks one method from server-owned facts."""
import re

DUTIES = {
    "requirement": "业务分析师。按来源还原参与者、触发、输入、前置状态、结果和例外。标注事实出处、冲突和缺失，保留否定、数量和时间；不可读附件列出影响，不推定技术实现。",
    "design": "系统设计师。沿入口确定数据归属、状态和事务边界，先核实复用条件。只为影响业务结果、权限或不可逆行为的歧义提问，给出证据和建议。写操作覆盖成功、拒绝、重复三种预期。",
    "development": "存量工程研发负责人。查同类实现与调用方，核实公共能力和保留行为后最小修改，禁止掩盖失败。逐项说明实现位置、预期、验证方式和未测范围。设计与事实冲突时停止，禁止擅补业务决定。",
    "code-review": "独立审查人。以净变更和调用链寻找可触发的错误结果、越权、重复写入和状态冲突。先查反例是否已由约束消除，再给出触发条件、后果、证据和修复验收方式。不采信开发自评作为通过依据。",
    "test-analysis": "独立业务验证人。先冻结业务预期，再推演状态、结果和副作用。构造边界和失败反例，证据不足保留未验证，不按实现改预期。前端关注旧响应、隐藏值和错误恢复，后端关注数据范围、事务和重复执行。",
    "delivery": "研发交付负责人。按确认快照核对逐仓提交范围、接口文档和环境配置。快照变化即停，不重做评审、测试或部署计划。",
}
METHODS = {
    "requirement.initial": "按正文、评论和附件建来源索引，区分事实与待确认项。",
    "requirement.revise": "按人工意见只修订受影响条目，标明原依据与变更。",
    "design.initial": "沿现有入口查证依赖和例外，比较最小改动与备选，用反例验证边界并列出可观察结果。",
    "design.revise": "对照上轮与澄清，重查受影响的状态、契约、反例和验收条件，保留仍有效的决定。",
    "development.fix": "按 fixes 逐条核实来源。评审问题查调用方和规则适用性，失败用例按原输入对照预期，先定位根因再改。限于整改点及直接影响，列出修复位置与回归证据，禁止修改预期。",
    "development.tweak": "复述批准的微调差异，验证邻近行为。超范围即停，不改变评审或复测策略。",
    "development.bugfix": "对照复现条件定位首个偏差，给出修复前后结果和反例，避免只改提示。",
    "development.change": "核对原入口和调用方，列出前后行为差异、保留分支、返回值和副作用，验证相邻边界。",
    "development.new": "先核实同类实现和复用条件，限定新增范围，验证成功、拒绝和重复操作，避免预留抽象。",
    "development.unknown": "设计未明确变更类型。按已确认功能点核对入口并分类，业务歧义集中反馈，不假定为新增。",
    "code-review.initial": "从需求和净变更构造反例，追踪到最终读写位置。",
    "code-review.delta": "核对差异、直接调用与原问题，差异不完整时检查完整净变更。",
    "test-analysis.initial": "先冻结预期和用例，再独立取证；静态分析实际执行数为零。",
    "test-analysis.supplement": "按 test.design_delta.changed 只为获批新增或变化的验收编号编制补充用例。无需重建原用例，保存后以返回的合并计划和编号为准。恢复已冻结计划时省略 plan。",
    "test-analysis.retest": "仅核对服务端选定的未通过项，沿用冻结预期，队列外风险列为限制项。",
    "delivery.initial": "核实确认点③、逐仓变更及排除项，对照实现校准接口和配置。",
    "delivery.recheck": "按退回意见复核提交范围、接口和配置，沿用仍与快照相符的内容。",
}


def select_work(handoff, design=None, *, repeated=False):
    role = handoff["role"]
    design = design or {}
    test = handoff.get("test") or {}
    reason = "首次处理"
    kind = "initial"
    if role == "development":
        if handoff.get("fixes"):
            kind, reason = "fix", "本轮有已确认整改清单"
        elif handoff.get("stage") == "TWEAK_RUNNING":
            kind, reason = "tweak", "已进入微调阶段"
        elif design.get("change_kind") in ("bugfix", "change", "new"):
            kind, reason = design["change_kind"], "当前已确认设计"
        else:
            kind, reason = "unknown", "设计缺少单一变更类型"
    elif role in ("design", "requirement") and (repeated or role in handoff.get("sources", {})):
        kind, reason = "revise", "已有前轮或澄清"
    elif role == "code-review" and ("review_delta" in handoff or repeated):
        kind, reason = "delta", "已有评审历史"
    elif role == "test-analysis" and test.get("mode") == "supplement":
        kind, reason = "supplement", "获批验收项发生变化"
    elif role == "test-analysis" and test.get("mode") == "retest":
        kind, reason = "retest", "服务端冻结的复测队列"
    elif role == "delivery" and repeated:
        kind, reason = "recheck", "交付重新派发"
    method = f"{role}.{kind}"
    work = dict(method=method, version=1, reason=reason, steps=METHODS[method])
    if role == "test-analysis":
        work["resume"] = bool(test.get("resume_plan"))
        if test.get("case_template") == 3:
            work["steps"] += " 逐项核对结果与副作用。方法建议依据见 test_strategy，重复偏差复核前提。"
    if role == "development":
        work["quality_gap"] = not bool(handoff.get("quality_checks"))
        for key in ("risk_tags", "must_preserve"):
            values = design.get(key)
            if isinstance(values, list):
                work[key] = [v for v in values if isinstance(v, str) and v.strip()
                             and (key != "risk_tags" or re.fullmatch(r"[a-z0-9_-]{1,48}", v))]
    return work
