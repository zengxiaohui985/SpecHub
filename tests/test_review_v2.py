from copy import deepcopy

import pytest

from spechub_content import premise, review
from spechub_content.quality import evidence_id
from spechub_server.services.review_cycle import decide


def test_common_premise_is_per_issue_and_attempt():
    old = [dict(id="A", premise="同一入口", attempts=["d1"]), dict(id="B", premise="其他入口")]
    checks = [premise.Recheck(id=k, status="open", evidence="旧条件仍可触发") for k in ("A", "B")]
    for attempts in ({}, {"A": "d1"}, {"B": "d2"}):
        assert not premise.transition(old, checks, attempts, [])["A"]["pending"]
    assert premise.transition(old, checks, {"A": "d2"}, [])["A"]["pending"]
    old[0]["pending"] = True
    with pytest.raises(ValueError):
        premise.transition(old, checks, {}, [])
    with pytest.raises(ValueError):
        premise.transition(old, checks[:1], {}, [])
    answer = premise.Investigation(id="A", premise="不同入口", prediction="同页面请求重复",
        distribution="跨端也重复", observation="并发写入未约束", decision="new_cause", basis="并发")
    with pytest.raises(ValueError):
        premise.transition(old, checks, {}, [answer])
    answer.premise = "同一入口"
    assert premise.transition(old, checks, {}, [answer])["A"]["attempts"] == []


def test_review_scope_sql_evidence_and_budget():
    path = "app/m.sql"
    plan = dict(files=[path], mode="full", features=["提交"], repos=["app"], excluded={}, previous=[],
                round=1, automatic=0, directory="03-review/x/", attempts={}, design_sql={})
    row = dict(feature="提交", files=[path], basis="设计", chain="写入", paths="失败后回滚", result="异常")
    obj = dict(review=dict(feature_reviews=[row], technical_checks=[dict(subject="事务", evidence="写入", result="核实")],
        impact_analysis=["共用"], historical=[], verification_gaps=[], differences=[], excluded_findings=[],
        exemptions=[], recheck_results=[], investigations=[], sql_checks=[]), open_findings=[], sql_open_findings=[])
    def errors():
        return review.validate(deepcopy(obj), plan, {}, {path}, proofs, prepare=True)
    proofs = {}
    assert errors()
    obj["review"]["sql_checks"] = [dict(file=path, evidence="约束", result="缺少")]
    assert not errors()
    row["feature"] = "另一功能"
    assert errors()
    row["feature"] = "提交"
    issue = dict(id="SQL-01", title="约束缺失", feature="提交", trigger="重复写", expected="拒绝",
        observed="允许", severity="Major", chain="提交", impact="重复写", basis="DDL",
        premise="无唯一约束", countercheck="已核查索引", suggestion="补约束", acceptance="拒绝重复写",
        evidence=[dict(repo="app", file="m.sql", line=2)])
    obj["sql_open_findings"] = [issue]
    assert errors()
    proofs[evidence_id("app", "m.sql", 2, None)] = dict(status="located", repo="app", path="m.sql")
    assert not errors()
    issue["check_id"] = "missing"
    assert errors()
    del issue["check_id"]
    computed = review.computed(obj, plan)
    assert computed["review_conclusion"] == "评审不通过" and len(computed["report_paths"]) == 2
    assert decide(plan, obj, {})["next"] == "DEVELOPMENT_RUNNING"
    assert decide(dict(plan, automatic=3), obj, {})["next"] == "CODE_CONFIRMING"
    assert decide(plan, obj, {"SQL-01": dict(pending=True, attempts=["a","b"])})["next"] == "REVIEW_RUNNING"


def test_review_routing_never_grants_delivery():
    from spechub_server.services.state_machine import DomainError, resolve_record_next_stage

    def route(target):
        return resolve_record_next_stage("REVIEW_RUNNING", "code-review", "succeeded", review_next=target)
    for target in ("DESIGN_RUNNING", "DEVELOPMENT_RUNNING", "REVIEW_RUNNING", "CODE_CONFIRMING"):
        assert route(target) == target
    with pytest.raises(DomainError):
        route("DELIVERY_RUNNING")
