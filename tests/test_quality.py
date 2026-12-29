import json
from types import SimpleNamespace
import pytest

from spechub_bridge.quality import probe
from spechub_content.quality import design_checks, validate_items
from spechub_server.services.quality_aggregator import aggregate
from spechub_server.services.quality_issue import decide, reconcile
from spechub_server.services.state_machine import DomainError


def catalog():
    return design_checks({"quality_checks": [
        dict(check_id=s, subject="town_code", repo="a", scenario=s, expected="保存街镇编码")
        for s in ("create", "resubmit")]}, ["a"])


def test_same_check_only_and_no_vote():
    dev = dict(spec_compliance=[dict(rule_code="R", check_id="create", status="compliant")])
    rev = dict(open_findings=[dict(id="R1", check_id="resubmit", title="街镇编码")])
    test = dict(cases=[dict(id="C", check_id="create", status="MISMATCH")],
                findings=[dict(id="F", case_ids=["C"], check_id="create")])
    data = aggregate(dev, rev, test, catalog())
    assert len(data["issues"]) == 2 and data["issues"][0]["conflict"]
    assert len(data["issues"][0]["sources"]) == 3
    assert data == aggregate(dev, rev, test, catalog())
    assert not any(i["conflict"] for i in aggregate(dev, rev, test, catalog(), stale=["development"])["issues"])
    with pytest.raises(ValueError):
        validate_items([dict(check_id="create", scenario="resubmit")], catalog())
    assert aggregate({}, {}, {}, catalog())["gaps"] == ["create", "resubmit"]


def test_match_does_not_close_independent_risk():
    result = aggregate({}, {}, dict(cases=[dict(id="C", status="MATCH")],
                                   findings=[dict(id="F", case_ids=["C"])]), {})
    assert result["issues"][0]["kind"] == "risk"
    assert result["counts"] == {"MATCH": 1}


def test_local_evidence_bounded(tmp_path):
    folder = tmp_path / "r"
    folder.mkdir()
    (folder / ".git").mkdir()
    (folder / "x").write_text("foo\n")
    def locate(path, line, symbol):
        return probe("r", path, line, symbol, [str(tmp_path)], ["r"])[0]
    assert locate("x", 1, "foo") == "located"
    assert locate("x", 2, "foo") == "unverified_line"
    assert locate("x", 1, "bar") == "unverified_symbol"
    assert locate("../x", 1, "foo") == "unknown"


def test_decision_is_bound_to_report():
    result = aggregate({}, dict(open_findings=[dict(id="R", title="x")]), {}, {})
    result.update(code="sha", totals={}, test_status="skipped")
    report = SimpleNamespace(snapshot=result, decisions={}, gate_id="g")
    key = result["issues"][0]["id"]
    fix = dict(id=key, action="fix")
    for row in [dict(fix, id="unknown"), fix]:
        with pytest.raises(DomainError):
            decide(report, [row], "approve", "u", "reason")
    decide(report, [fix], "reject", "u", "reason")
    next_data = json.loads(json.dumps(result))
    reconcile(next_data, {}, report)
    assert next_data["issues"][0]["unchanged"]
    report.snapshot = next_data
    with pytest.raises(DomainError, match="证据"):
        decide(report, [fix], "reject", "u", "reason")


def test_effective_retest_requires_all_deviations_decided():
    from spechub_server.services.quality_issue import exclusions, effective_plan
    suite = dict(progress=dict(suite_version="v"), rows=[dict(id="C", execution_id="e", status="MISMATCH")])
    test = dict(execution_id="e", cases=[dict(id="C", status="MISMATCH")],
                findings=[dict(id=k, case_ids=["C"]) for k in ("F1", "F2")])
    data = dict(aggregate({}, {}, test, {}), suite="v")
    report = SimpleNamespace(snapshot=data, decisions={})
    a, b = data["issues"]
    report.decisions[a["id"]] = dict(action="false_positive")
    assert not exclusions(report, suite)
    report.decisions[b["id"]] = dict(action="manual")
    plan = dict(cases=[dict(id="C", point_ids=["P"]), dict(id="D", point_ids=["Q"])],
                points=[dict(id="P"), dict(id="Q")])
    selected = effective_plan(plan, exclusions(report, suite))
    assert selected["cases"] == plan["cases"][1:] and selected["points"] == plan["points"][1:]
    suite["rows"][0]["execution_id"] = "new"
    assert not exclusions(report, suite)


async def test_scoped_capability_and_config_drift(tmp_path):
    from uuid import uuid4
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from spechub_server.models import ProjectCapability, utcnow
    from spechub_server.services.project_capabilities import applicable, register, verified_paths
    from spechub_bridge.quality import applicable_local, check_evidence
    from spechub_server.api.routes import _validate_spec_compliance

    repo = tmp_path / "backend"
    repo.mkdir()
    (repo / ".git").mkdir()
    file = repo / "config.xml"
    file.write_text("<logging/>")
    roots, repos = [str(tmp_path)], ["backend"]
    _, sha = probe("backend", "config.xml", 1, None, roots, repos)
    owner = SimpleNamespace(id=uuid4(), has_perm=lambda _: False, role_code="member")
    admin = SimpleNamespace(id=uuid4(), has_perm=lambda _: True, role_code="admin")
    track, story = SimpleNamespace(change_repos=repos), SimpleNamespace(project_id=uuid4())
    report = SimpleNamespace(gate_id=uuid4())
    row = dict(id="a", action="covered", knowledge=dict(scope="repo", basis="统一日志组件", condition="linux",
               rule_code="LOG", repo="backend", file="config.xml", line=1, sha256=sha))
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(ProjectCapability.__table__.create)
    async with async_sessionmaker(engine)() as db:
        with pytest.raises(DomainError):
            register(db, story, track, report, row, owner)
        register(db, story, track, report, row, admin)
        await db.flush()
        assert not await applicable(db, SimpleNamespace(project_id=uuid4()), track)
        assert not await applicable(db, story, SimpleNamespace(change_repos=["other"]))
        specs = await applicable(db, story, track)
        assert applicable_local(specs, roots, repos)[0]["local"] == "verified"
        checks = [dict(rule_code="LOG", status="compliant", evidence=[dict(
            capability_id=specs[0]["id"], file="config.xml", line=1, repo="backend")])]
        def verify():
            return verified_paths(checks, specs, check_evidence(dict(spec_compliance=checks), roots, repos))
        _validate_spec_compliance(["LOG"], checks, set(), set(), ["x.java"], verify())
        file.write_text("<changed/>")
        assert not applicable_local(specs, roots, repos)
        with pytest.raises(DomainError):
            _validate_spec_compliance(["LOG"], checks, set(), set(), ["x.java"], verify())
        from uuid import UUID
        entry = await db.get(ProjectCapability, UUID(specs[0]["id"]))
        entry.revoked_at = utcnow()
        await db.flush()
        assert not await applicable(db, story, track)
    await engine.dispose()


def test_delivery_uses_final_disposition():
    from spechub_server.services.handoff import apply_quality
    snapshot = aggregate({}, dict(open_findings=[dict(id="R", title="日志")]), {}, {})
    snapshot.update(code="sha", totals={}, test_status="skipped")
    report = SimpleNamespace(snapshot=snapshot, decisions={}, gate_id="g")
    decide(report, [dict(id=snapshot["issues"][0]["id"], action="covered")], "approve", "u", "统一组件")
    data = dict(delivery=dict(approved_gate_id="g"))
    apply_quality(data, report, "delivery")
    assert data["delivery"]["quality"]["issues"][0]["reason"] == "统一组件"
    assert data["delivery"]["quality"]["issues"][0]["action"] == "covered"
