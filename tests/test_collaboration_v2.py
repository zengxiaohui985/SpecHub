"""Cross-role regressions from review 63. No models, network, or persistent database."""
from copy import deepcopy
import json
from types import SimpleNamespace as Row
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from spechub_bridge.executors.test_report_exec import normalize_plan
from spechub_content import case_suite, delivery, quality, testing
from spechub_content.specialists import select_work
from spechub_server.services import case_queue, delivery_receipt, handoff, review_cycle, specialists
from spechub_server.services.gate_choices import gate_choices
from spechub_server.services.state_machine import DomainError
from test_static_assertions import frozen_plan, result


class Runs:
    def __init__(self, *runs):
        self.runs = runs

    async def __aiter__(self):
        for row in self.runs:
            yield row

    async def close(self):
        pass


def context():
    story = Row(id=uuid4(), story_key="SH-1", req_snapshot_sha="req", api_contract_version=1)
    track = Row(id=uuid4(), track_key="web", track_type="frontend", stack_profile="vue3",
                current_stage="TEST_ANALYSIS_RUNNING", design_snapshot_sha="d1", change_repos=["repo"],
                reference_repos=[], target_branch="story_1", git_bases={}, code_tree_sha={})
    return story, track


def queue():
    story, track = context()
    plan = frozen_plan()
    scope = dict(mode="initial", case_template=3, suite_version="v", plan=plan, req_snapshot_sha="req")
    suite = case_suite.merge_round(scope, plan, result(plan, 1))
    checks = {"repeat": dict(check_id="repeat", expected="拒绝", repo="repo", subject="提交", scenario="重复")}
    prior = dict(req_snapshot_sha="req", design_snapshot_sha="d1", contract_version=1, quality_checks=checks)
    run = Row(input_scope={"_handoff": prior, "_test": scope, "_suite": suite}, started_at=1)
    db = Row(stream_scalars=AsyncMock(return_value=Runs(run)), scalar=AsyncMock(return_value=None),
             scalars=AsyncMock(return_value=[]))
    return story, track, db, run, checks


@pytest.mark.asyncio
async def test_review_repairs_after_test():
    story, track, db, run, checks = queue()
    prior = dict(run.input_scope["_handoff"], workspace=dict(allowed_repos=["repo"], branch="story_1"))
    issue = dict(id="CR1", title="审核", severity="Major", basis="设计", acceptance="拒绝", evidence=[],
                 trigger="重复提交", suggestion="校验", premise="未校验")
    state = dict(next="DEVELOPMENT_RUNNING", issues=[issue])
    review = Row(input_scope={"_handoff": prior, "_review_state": state}, output_json=dict(code_tree_sha={}))
    dev = dict(prior, role="development", specialist=dict(development_template=2))
    await review_cycle.prepare(Row(scalar=AsyncMock(return_value=review)), track, dev, {})
    targets = dev["fixes"][0]["targets"]
    assert targets[0]["cases"] == [] and targets[0]["origin"] == "review"
    legacy = {k: v for k, v in targets[0].items() if k not in ("origin", "cases")}
    targets.extend([legacy, dict(origin="quality", cases=["C"])])
    db.scalars.return_value = [Row(input_scope={"_handoff": dev}, output_json=dict(outcome="succeeded"))]
    selected = await case_queue.select_round(db, story, track, "retry")
    assert selected["targeted"] == selected["selected_case_ids"] == ["C"]
    run.input_scope["_suite"]["next_plan"]["cases"] = []
    assert case_queue.empty_queue(await case_queue.select_round(db, story, track, "empty"))
    targets.append(dict(origin="quality"))
    with pytest.raises(DomainError, match="用例映射"):
        await case_queue.select_round(db, story, track, "invalid")


@pytest.mark.asyncio
async def test_supplement_only_replaces_changed_checks():
    story, track, db, run, checks = queue()
    track.design_snapshot_sha = "d2"
    same = await case_queue.select_round(db, story, track, "same", checks)
    assert same["mode"] == "retest" and same["selected_case_ids"] == ["C"]
    assert case_queue.empty_queue(await case_queue.select_round(db, story, track, "removed", {}))
    new = dict(checks["repeat"], check_id="new", expected="拒绝")
    scope = await case_queue.select_round(db, story, track, "next", dict(checks, new=new))
    assert scope["mode"] == "supplement" and scope["design_delta"]["changed"] == ["new"]
    assert select_work(dict(role="test-analysis", test=scope))["method"] == "test-analysis.supplement"
    extra = frozen_plan()
    with pytest.raises(ValueError):
        case_queue.combine_supplement(scope, extra)
    extra["cases"][0]["check_id"] = "new"
    combined = case_queue.combine_supplement(scope, extra)
    assert combined == normalize_plan(combined)
    assert [c["id"] for c in combined["cases"]] == ["C-next", "C"]
    assert combined["cases"][1] == frozen_plan()["cases"][0]
    quality.validate_items(combined["cases"], dict(checks, new=new))
    for amended in (dict(new=new), dict(repeat=dict(checks["repeat"], expected="允许"))):
        changed = await case_queue.select_round(db, story, track, "amended", amended)
        assert changed["mode"] == "supplement" and changed["retained_plan"]["cases"] == []
        assert not changed["history"]
    # A previously passing check changes while no original failure is outstanding.
    suite = run.input_scope["_suite"]
    case_queue.bind_checks(suite, {}, frozen_plan()["cases"])
    suite["next_plan"]["cases"] = []
    suite["rows"][0]["status"] = "MATCH"
    story.api_contract_version = 2
    change = await case_queue.select_round(db, story, track, "new", dict(new=new))
    assert change["mode"] == "supplement" and not change["history"]
    assert not case_queue.empty_queue(change)


@pytest.mark.asyncio
async def test_approved_contracts_and_frontend():
    story, track = context()
    gate = Row(id=uuid4(), gate_type="confirm_design", decision="approve", decided_at=2,
               payload={"design_review": {"execution_id": "design-A"}},
               comment="登录 Token 过期时保留草稿", payload_sha256="d1")
    def doc(path, date):
        return Row(id=uuid4(), version=date, created_at=date, sha256=str(date), rel_path="tracks/"+path)
    valid = "web/02-design/api_draft.json"
    refs = [doc(valid, 3), doc(valid, 1), doc("backend/02-design/api_draft.json", 1),
            doc("web/02-design/contract-private.log", 1), doc("web/02-design/design.md", 1)]
    data = await handoff.build_handoff(Row(scalars=AsyncMock(return_value=[gate]), execute=AsyncMock(return_value=refs)),
                                       story, track, "test-analysis", "test-A")
    assert data["design_execution_id"] == "design-A" and data["decisions"][0]["comment"] == gate.comment
    assert [(r["path"], r["version"]) for r in data["artifacts"]] == [("tracks/"+valid, 1)]
    assert not data["sources"] and testing.strategy(data)[0]["reason"] == "交互与异步恢复"
    assert not testing.is_frontend(dict(track_type="backend", stack_profile="wrong-frontend"))
    assert testing.is_frontend(dict(stack_profile="vue-frontend"))
    contract = dict(name="POST /apply", request=["申请编号"], response=["状态"], errors=["失败"], compatibility="兼容")
    design = Row(execution_id="design-A", input_scope={"_handoff": dict(req_snapshot_sha="req")},
                 output_json=dict(outcome="succeeded", design=dict(detail=dict(contracts=[contract], features=["内部实现"]))))
    db = Row(scalar=AsyncMock(return_value=design))
    await specialists.prepare(db, story, track, data, None, False)
    assert data["approved_contracts"] == [contract] and "内部实现" not in str(data)
    design.execution_id = "design-B"
    with pytest.raises(DomainError, match="设计"):
        await specialists.prepare(db, story, track, data, None, False)


def test_business_terms_and_feature_ids():
    text = "重置密码，修改密钥，登录 Token 过期，" + "甲"*400 + "不含补正"
    assert handoff._note(text) == text
    assert "截断" in handoff._summary(text)
    assert select_work(dict(role="development"), dict(must_preserve=[text]))["must_preserve"] == [text]
    for secret in ('password="fake value"', 'Bearer fake-token', 'api_key=fake', '密码：fake', 'token=Bearer fake'):
        assert "fake" not in handoff._note(secret)
    index = [dict(feature_id=k, name="重置密码") for k in ("f1", "f2")]
    row = Row(feature_id=None, feature="重置密码")
    with pytest.raises(ValueError, match="同名"):
        quality.missing_features(index, [row])
    assert not quality.missing_features(index[:1], [row])
    row.feature_id = "f1"
    assert quality.missing_features(index, [row]) == ["重置密码"]
    with pytest.raises(ValueError, match="编号"):
        quality.missing_features(index, [Row(feature_id="old", feature="重置密码")])


def test_compact_lock_keeps_full_report_history():
    history = [dict(id=str(k), failures={"A": [k]}, title="历史用例") for k in range(40)]
    scope = dict(mode="retest", history=history, targeted=["5"], _case_checks={"5": "a"})
    compact = case_queue.plan_response(scope, True)
    assert compact["history"] == [dict(id="5", failures={"A": True})]
    assert "_case_checks" not in compact
    assert len(json.dumps(compact)) < len(json.dumps(scope))
    assert case_queue.plan_response(scope)["history"] == history


def test_delivery_gate_binding():
    track = Row(target_branch="story_1", code_tree_sha={"repo": {"diff_sha256": "a"}}, change_repos=["repo"])
    payload = dict(target_branch=track.target_branch, code_tree_sha=track.code_tree_sha,
                   delivery_plan=dict(execution_id="e", repos={"repo": {}}, commit_only=False))
    gate = Row(id=uuid4(), payload=payload)
    row = dict(repo="repo", branch=track.target_branch, commit_sha="a"*40, tree_sha="b"*40,
               pushed=True, push_required=True)
    receipt = dict(binding=delivery.execution_binding(gate.id, payload), repos=[row], commit_only=False)
    payload["_delivery_receipt"] = receipt
    assert delivery_receipt.completion(track, gate, {}) == receipt
    for fields in (dict(pushed=False), dict(branch="other"), dict(commit_sha="x"), dict(push_required=False)):
        with pytest.raises(DomainError):
            delivery_receipt.verify(track, gate, dict(receipt, repos=[dict(row, **fields)]))
    with pytest.raises(DomainError):
        delivery_receipt.completion(track, gate, dict(commit_only=True))
    with pytest.raises(DomainError):
        delivery_receipt.completion(track, Row(id=uuid4(), payload=payload), {})
    for key, value in [("code_tree_sha", {}), ("delivery_plan", dict(payload["delivery_plan"], execution_id="e2"))]:
        stale = deepcopy(gate)
        stale.payload[key] = value
        with pytest.raises(DomainError):
            delivery_receipt.completion(track, stale, {})
    payload["delivery_plan"]["commit_only"] = True
    assert gate_choices("git_authorize", payload)[0]["label"] == "仅授权本地提交"


@pytest.mark.asyncio
async def test_supplement_lock_merge_and_resume():
    from spechub_server.api import routes

    story, track, db, run, checks = queue()
    story.api_contract_version += 1
    checks = dict(checks, added=dict(checks["repeat"], check_id="added"))
    scope = await case_queue.select_round(db, story, track, "supplement1", checks)
    pending = Row(status="in_flight", role="test-analysis",
                  input_scope={"_test": scope, "_handoff": dict(quality_checks=checks)})
    db.scalar.return_value = pending
    db.commit = AsyncMock()
    extra = frozen_plan()
    extra["cases"][0]["check_id"] = "added"

    async def submit(plan, compact):
        request = routes.TestPlanRequest(run_token="example", plan=plan, compact=compact)
        return (await routes.lock_test_plan(request, db=db))["data"]

    compact = await submit(extra, True)
    assert compact["history"] == [] and compact["selected_case_ids"] == ["C-supplement1", "C"]
    assert compact == await submit(extra, True)
    db.commit.assert_awaited_once()
    full = await submit(None, False)
    assert full["history"][0]["id"] == "C"
    assert full["plan"] == normalize_plan(compact["plan"])
    assert full["plan"]["cases"][-1] == frozen_plan()["cases"][0]
    extra["cases"][0]["title"] = "替换"
    with pytest.raises(DomainError, match="禁止覆盖"):
        await submit(extra, True)

    rows = result(frozen_plan(), 2)
    added = dict(rows["cases"][0], **full["plan"]["cases"][0])
    rows.update(cases=[added, *rows["cases"]], points=full["plan"]["points"])
    rows["findings"][0]["case_ids"].append(added["id"])
    merged = case_suite.merge_round(full, full["plan"], rows)
    case_queue.bind_checks(merged, full, rows["cases"])
    assert merged["case_checks"] == {"C": "repeat", "C-supplement1": "added"}
    assert merged["progress"]["counts"]["MISMATCH"] == 2
