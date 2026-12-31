from copy import deepcopy
from types import SimpleNamespace

import pytest

from spechub_bridge.executors.test_report_exec import normalize_plan
from spechub_content.case_suite import expand, merge_round
from spechub_content.testing import check_plan, strategy
from spechub_server.services.case_queue import apply_revisions, revised_plan
from spechub_server.services.quality_aggregator import aggregate
from spechub_server.services.quality_issue import decide, effective_plan, restore_deferred
from spechub_server.services.state_machine import resolve_gate_decision, DomainError


def frozen_plan():
    return normalize_plan(dict(schema_version="3.0", points=[dict(id="P", rule="重复提交", basis="原文")],
        cases=[dict(id="C", method="状态迁移", module="提交", title="重复提交", check_id="repeat",
                    category="状态流转", priority="P0", preconditions=[], input={}, point_ids=["P"],
                    steps=["提交两次"], expected="拒绝", expectations=[
                        dict(id="A", kind="result", expected="拒绝"),
                        dict(id="B", kind="forbidden", expected="不得再次写入")])]))


def result(plan, version):
    return expand(plan, dict(method="STATIC_ANALYSIS", executed_count=0, execution_id="exec_" + str(version),
        schema_version="3.0", baseline=dict(code_tree_sha={"repo": str(version)}),
        case_results=[dict(id="C", status="MISMATCH", inferred="重复写入",
            evidence=[dict(repo="repo", file="service.java", lines=[1])],
            assertion_results=[dict(id="A", status="MATCH", inferred="拒绝", evidence_ids=[1]),
                dict(id="B", status="MISMATCH", inferred="新增办件", countercheck="无事务回滚", evidence_ids=[1])])],
        findings=[dict(id="F", case_ids=["C"], trigger="重复申请", impact="重复写入", acceptance="不写入")]), False)


def test_contract():
    plan = frozen_plan()
    scope = dict(mode="initial", plan=plan, suite_version="v")
    with pytest.raises(ValueError, match="other"):
        check_plan(plan, ["repeat", "other"])
    check_plan(dict(plan, excluded_checks={"other": "仅适用于前端"}), ["repeat", "other"])
    methods = strategy(dict(spec_profile="web-frontend", requirement_analysis=dict(rules=[dict(text="提交截止时间")])))
    assert {"状态迁移", "边界值"} <= {s["method"] for s in methods}
    for bad in (dict(status="MATCH"), dict(assertion_results=[]), dict(expectations=[])):
        r = result(plan, 1)
        r["cases"][0].update(bad)
        with pytest.raises(ValueError):
            merge_round(scope, plan, r)
    for bad in (dict(evidence_ids=[2]), dict(countercheck=""), dict(evidence_ids=[])):
        r = result(plan, 1)
        r["cases"][0]["assertion_results"][1].update(bad)
        with pytest.raises(ValueError):
            merge_round(scope, plan, r)


def test_repeated_failure_requires_human_for_revision():
    plan = frozen_plan()
    scope = dict(mode="initial", plan=plan, suite_version="v")
    for version, targets in [(1, []), (2, []), (2, ["C"]), (3, ["C"])]:
        scope["targeted"] = targets
        suite = merge_round(scope, plan, result(plan, version))
        assert normalize_plan(suite["next_plan"]) == plan
        scope.update(mode="retest", selected_case_ids=["C"], history=suite["rows"])
    assert len(scope["history"][0]["failures"]["B"]) == 1
    r = result(plan, 4)
    with pytest.raises(ValueError, match="复核原预期"):
        merge_round(scope, plan, r)
    r["cases"][0].update(premise_reviews=[dict(id="B", premise="不得再次写入", prediction="没有写操作",
        distribution="仅审计表", observation="新增审计", decision="redesign", basis="原文约束办件")],
        revision={"B": "不得新增有效办件"})
    suite = merge_round(scope, plan, r)
    snapshot = aggregate({}, {}, r, {"repeat": dict(check_id="repeat", expected="拒绝")})
    snapshot.update(suite="v", test_status="completed", totals={}, failures={"C": "exec_4"})
    report = SimpleNamespace(snapshot=snapshot, gate_id="g", decisions={})
    assert not revised_plan(report, suite)
    choices = [dict(id=snapshot["issues"][0]["id"], action="revise")]
    with pytest.raises(DomainError):
        decide(report, choices, "approve", "human", "同意")
    decide(report, choices, "reject", "human", "同意")
    revisions = revised_plan(report, suite)
    assert resolve_gate_decision("confirm_code", "CODE_CONFIRMING", "reject",
                                 revise_cases=True).next_stage == "TEST_ANALYSIS_RUNNING"
    full = deepcopy(plan)
    full["cases"].append(dict(plan["cases"][0], id="D"))
    revised = apply_revisions(effective_plan(full, {"D"}), revisions, suite["rows"])
    assert [c["id"] for c in revised["cases"]] == ["C"]
    assert revised["cases"][0]["expectations"][1]["expected"] == "不得新增有效办件"
    assert plan["cases"][0]["expectations"][1]["expected"] == "不得再次写入"
    restore_deferred(suite, dict(plan=effective_plan(full, {"C"}), locations={}, rule_refs={}))
    assert {c["id"] for c in suite["next_plan"]["cases"]} == {"C", "D"}
