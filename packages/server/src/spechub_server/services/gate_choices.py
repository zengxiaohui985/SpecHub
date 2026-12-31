"""One numbered menu for the terminal and the board. Never modify the frozen payload."""

from typing import Any

from spechub_server.services.state_machine import DomainError

# Default label and the actual effect of each state transition.
_ACTIONS = {
    "confirm_design_scope": {
        "approve": ("确认原文无误，进入设计", "锁定需求原文，进入方案设计"),
        "reject": ("原文提取有误或漏附件，退回重提", "退回需求分析"),
        "cancel": ("作废整个需求", "终止前后端全部任务"),
    },
    "confirm_design": {
        "approve": ("确认设计方案", "锁定方案，进入代码开发"),
        "reject": ("退回修改方案", "退回方案设计"),
    },
    "confirm_code": {
        "approve": ("确认代码，进入交付准备", "进入交付准备，提交代码仍需单独授权"),
        "tweak": ("微调代码", "免重新评审，按策略决定是否复测"),
        "reject": ("退回开发", "返工后重新评审"),
    },
    "git_authorize": {
        "approve": ("授权提交并推送", "允许终端提交、推送并按项目配置创建合并请求"),
        "defer": ("暂缓提交", "保留交付进度，稍后可重新授权"),
        "reject": ("退回交付准备", "重新准备交付材料"),
    },
}


def gate_choices(gate_type: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    actions = _ACTIONS[gate_type]
    supplied = payload.get("choices")
    allow_tweak = gate_type == "confirm_code" and payload.get("tweak_allowed") is True
    if not isinstance(supplied, list) or not supplied:
        supplied = [
            {"decision": key, "label": label} for key, (label, _) in actions.items()
            if key != "tweak" or allow_tweak
        ]
    result = []
    for index, item in enumerate(supplied, 1):
        row = item if isinstance(item, dict) else {}
        decision = str(row.get("decision") or "").strip().lower()
        label = str(row.get("label") or "").strip()
        reason = ""
        if not label:
            reason = "缺少选项标题，请重新发起确认"
        elif decision == "tweak" and not allow_tweak:
            reason = "仅在代码评审通过后的代码确认环节可微调"
        elif decision == "defer" and gate_type != "git_authorize":
            reason = "仅在提交授权环节可暂缓"
        elif decision not in actions and decision != "cancel":
            reason = "当前环节不支持该操作"
        effect = ("终止前后端全部任务" if decision == "cancel" else
                  actions.get(decision, ("", ""))[1])
        if gate_type == "git_authorize" and decision == "approve" and (payload.get("delivery_plan") or {}).get("commit_only"):
            label, effect = "仅授权本地提交", "只在本地提交代码，不推送或创建合并请求"
        if gate_type == "git_authorize" and decision == "approve" and (payload.get("delivery_plan") or {}).get("api_preview_hash"):
            effect += "，并授权同步本轮最终接口文档"
        result.append({
            "index": index, "label": label or "未命名选项", "decision": decision,
            "description": str(row.get("description") or "").strip(),
            "comment": str(row.get("comment") or "").strip(),
            "effect": effect, "disabled_reason": reason,
        })
    return result


def checked_choice(gate_type, payload, index, decision):
    menu = gate_choices(gate_type, payload)
    if type(index) is not int or not 1 <= index <= len(menu):
        raise DomainError("GATE_CHOICE_INVALID", "选项编号无效，请刷新确认单。")
    choice = menu[index - 1]
    if choice["disabled_reason"] or decision != choice["decision"] or decision == "cancel":
        raise DomainError("GATE_CHOICE_INVALID", choice["disabled_reason"] or "选项与操作不一致，请刷新确认单。")
    return choice
