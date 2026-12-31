"""Version 3 static test contracts. The Bridge and server run the same checks."""
from .case_suite import STATUSES, index
from .premise import Investigation, Recheck, transition

SIGNALS = {
    "边界值": ("时间", "期限", "日期", "上限", "数量", "金额", "长度", "分页", "截止"),
    "决策表": ("且", "或者", "同时", "组合", "条件", "角色", "否则"),
    "状态迁移": ("状态", "提交", "审核", "撤回", "重复", "审批", "恢复"),
    "异常路径": ("失败", "超时", "异常", "中断", "依赖", "下载", "上传"),
    "权限与安全": ("登录", "权限", "身份", "授权", "敏感", "日志", "范围", "脱敏"),
    "影响面": ("兼容", "共用", "既有", "历史", "复用", "迁移"),
}
METHODS = ("行为场景", "等价类", "反例分析", "副作用验证", *SIGNALS)


def is_frontend(context):
    side = context.get("track_type")
    if side:
        return side == "frontend"
    return (context.get("spec_profile") or context.get("stack_profile") or "").endswith("frontend")


def strategy(handoff):
    analysis = handoff.get("requirement_analysis") or {}
    sources = [r["text"] for r in analysis.get("rules", [])]
    sources.extend(c["scenario"] + c["expected"] for c in handoff.get("quality_checks", {}).values())
    sources.extend(s["when"] + s["expected"] for s in analysis.get("scenarios", []))
    sources.extend(d.get("scope_notes") or "" for d in handoff.get("decisions", []))
    frontend = is_frontend(handoff)
    focus = "交互与异步恢复" if frontend else "数据范围与事务"
    result = [dict(method="行为场景", reason=focus)]
    if any(word in s for s in sources for word in ("类型", "分类", "字段", "格式", "枚举", "参数")):
        result.append(dict(method="等价类", reason="不同输入类别"))
    if any(word in s for s in sources for word in ("提交", "保存", "写入", "删除", "更新", "发送")):
        result.append(dict(method="副作用验证", reason="会改变数据或触发外部操作"))
    for method, terms in SIGNALS.items():
        hits = [word for word in terms if any(word in s for s in sources)]
        if hits:
            result.append(dict(method=method, reason="、".join(hits[:3])))
    return result


def text(value):
    return isinstance(value, str) and bool(value.strip())


def check_plan(plan, checks=None):
    cases = index(plan["cases"])
    used, covered = set(), set()
    for key, c in cases.items():
        if c.get("method") not in METHODS:
            raise ValueError(f"{key}.method 请选择测试方法")
        expected = index(c.get("expectations"))
        if len(key) > 96 or any(len(a) > 96 for a in expected):
            raise ValueError(f"{key} 用例或预期编号过长")
        results = []
        for item in expected.values():
            if (set(item) != {"id", "kind", "expected"} or not text(item["expected"])
                    or item["kind"] not in ("result", "side_effect", "forbidden")):
                raise ValueError(f"{key} 预期项需提供 id、kind 和具体 expected")
            if len(item["expected"]) > 600 or item["expected"] != item["expected"].strip():
                raise ValueError(f"{key} 预期应不超过600字，无首尾空白")
            if item["kind"] == "result":
                results.append(item["expected"])
        if results != [c["expected"]]:
            raise ValueError(f"{key} 只允许一个与 expected 一致的主结果，独立目标请拆用例")
        if len(expected) > 1 and "no_effect_reason" in c:
            raise ValueError(f"{key} 已列副作用时请省略 no_effect_reason")
        if len(expected) == 1 and not text(c.get("no_effect_reason")):
            raise ValueError(f"{key} 请列出副作用、禁止行为或填写 no_effect_reason")
        if c.get("check_id") is not None:
            if not text(c["check_id"]):
                raise ValueError(f"{key} 无效验收编号")
            covered.add(c["check_id"])
        used.update(c["point_ids"])
    if used != set(index(plan["points"])):
        raise ValueError("测试点必须关联用例")
    excluded = plan.get("excluded_checks", {})
    if not isinstance(excluded, dict) or any(not text(v) for v in excluded.values()) or covered.intersection(excluded):
        raise ValueError("不适用验收项需逐项填写原因，且不得与已覆盖项重复")
    if checks is not None and covered.union(excluded) != set(checks):
        raise ValueError("验收项须关联用例或在 excluded_checks 说明不适用依据：" +
                         "、".join(sorted(covered.union(excluded).symmetric_difference(checks))))


def verify_case(case, old, scope, snapshot):
    key = case["id"]
    if not case.get("assertion_results"):
        raise ValueError(f"{key}.assertion_results 需逐项判定")
    actual = index(case.get("assertion_results"))
    expected = index(case["expectations"])
    if actual.keys() != expected.keys():
        raise ValueError(f"{key} 预期与判定须逐项对应")
    evidence = case.get("evidence") or []
    statuses = set()
    for aid, item in actual.items():
        state = item.get("status")
        if state not in STATUSES or not text(item.get("inferred")):
            raise ValueError(f"{key}/{aid} 缺少有效结论或推演依据")
        statuses.add(state)
        refs = item.get("evidence_ids", [])
        if not isinstance(refs, list) or any(type(n) is not int or not 1 <= n <= len(evidence)
                or not all(evidence[n-1].get(f) for f in ("repo", "file", "lines")) for n in refs):
            raise ValueError(f"{key}/{aid} 证据序号须引用本用例有效源码位置，从 1 开始")
        if state in ("MATCH", "MISMATCH") and not refs:
            raise ValueError(f"{key}/{aid} 明确判断缺少 evidence_ids")
        if state == "MISMATCH" and not text(item.get("countercheck")):
            raise ValueError(f"{key}/{aid} 偏差缺少反证核对 countercheck")
    status = next(s for s in ("MISMATCH", "NEEDS_CONFIRMATION", "UNVERIFIED", "MATCH", "NOT_APPLICABLE")
                  if s in statuses)
    if "NOT_APPLICABLE" in statuses and len(statuses) > 1:
        raise ValueError(f"{key} 不适用必须针对整个场景，必要预期不能跳过")
    if status != case["status"]:
        raise ValueError(f"{key} 逐项结论要求整体为 {status}")
    if "NEEDS_CONFIRMATION" in statuses and not text(case.get("question")):
        raise ValueError(f"{key} 待确认必须填写 question")
    if "UNVERIFIED" in statuses and not text(case.get("retest")):
        raise ValueError(f"{key} 需记录人工确认问题或运行验证步骤")
    if status != "MISMATCH":
        if case.get("premise_reviews") or case.get("revision"):
            raise ValueError(f"{key} 不能通过改判消除原偏差")
        return {}
    if not text(case.get("inferred")):
        raise ValueError(f"{key} 需提供本轮偏差推演")
    failed = sorted(a for a, v in actual.items() if v["status"] == "MISMATCH")
    prior = (old or {}).get("failures", {})
    states = {}
    pending = []
    for aid in failed:
        premise = expected[aid]["expected"]
        previous = dict(id=aid, premise=premise, attempts=prior.get(aid, []))
        check = Recheck(id=aid, status="open", evidence=actual[aid]["inferred"].strip()[:600])
        attempts = {}
        if aid in prior and key in scope.get("targeted", []) and old["snapshot"] != snapshot:
            attempts[aid] = snapshot
        state = transition([previous], [check], attempts, [])[aid]
        states[aid] = state["attempts"]
        if state["pending"]:
            pending.append(dict(previous, **state))
    reviews = case.get("premise_reviews", [])
    if not isinstance(reviews, list):
        raise ValueError(f"{key}.premise_reviews 需要数组")
    investigations = [Investigation.model_validate(r) for r in reviews]
    outcomes = {"false_positive": "excluded", "manual": "manual", "redesign": "manual"}
    checks = [Recheck(id=i.id, status=outcomes.get(i.decision, "open"), evidence=i.observation)
              for i in investigations]
    if pending or investigations:
        try:
            transition(pending, checks, {}, investigations)
        except ValueError as exc:
            raise ValueError(f"{key} 需复核原预期 {[p['id'] for p in pending]}，{exc}") from exc
        for p in pending:
            states[p["id"]] = []
    revisions = {i.id for i in investigations if i.decision == "redesign"}
    proposal = case.get("revision", {})
    if not isinstance(proposal, dict) or set(proposal) != revisions or any(
            not text(v) or len(v) > 600 or v != v.strip() or v == expected[k]["expected"] for k, v in proposal.items()):
        raise ValueError(f"{key} 预期修订须按复核项提供 revision 新文案，禁止直接修改原值")
    return dict(failures=states, inferred=case["inferred"][:600], **({"revision": proposal} if proposal else {}))


def summary(cases):
    groups = dict(feature_coverage=[], side_effects=[], counterchecks=[], premise_reviews=[], manual_verifications=[])
    for c in cases:
        key = c["id"]
        groups["feature_coverage"].append(dict(case_id=key, module=c["module"], point_ids=c["point_ids"],
                                                check_id=c.get("check_id")))
        for exp in c["expectations"]:
            if exp["kind"] != "result":
                groups["side_effects"].append([key, exp["id"]])
        for item in c["assertion_results"]:
            if item.get("countercheck"):
                groups["counterchecks"].append([key, item["id"]])
            if item["status"] in ("UNVERIFIED", "NEEDS_CONFIRMATION"):
                groups["manual_verifications"].append([key, item["id"]])
        for r in c.get("premise_reviews", []):
            groups["premise_reviews"].append([key, r["id"], r["decision"]])
    return groups
