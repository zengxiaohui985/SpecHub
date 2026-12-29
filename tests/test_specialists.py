"""Deterministic pilot checks. No upstream model calls or business workspaces."""
import json
from pathlib import Path

import pytest

from spechub_bridge.compliance_engine import PackManager
from spechub_bridge.local_store import BridgeError
from spechub_bridge.quality import applicable_local, check_evidence
from spechub_bridge.specialists import compact_rules
from spechub_bridge.executors.test_report_exec import normalize_plan
from spechub_content.case_suite import expand, merge_round
from spechub_content.compiler import compile_opencode_target
from spechub_content.receipts import specialist_errors
from spechub_content.specialists import DUTIES, select_work
from spechub_server.services.project_capabilities import candidates
from spechub_server.services.quality_issue import effective_plan

PACK = Path(__file__).resolve().parents[2] / "tongban-java-pack"


@pytest.mark.parametrize("kind", ["new", "change", "bugfix", "unknown"])
def test_approved_design_and_priority(kind):
    data = dict(role="development")
    design = dict(change_kind=kind, must_preserve=["原流程不变"])
    selected = select_work(data, design)
    assert selected["method"] == "development." + kind and selected["quality_gap"]
    data["stage"] = "TWEAK_RUNNING"
    assert select_work(data, design)["method"] == "development.tweak"
    data["fixes"] = [{"id": "end"}]
    assert select_work(data, design)["method"] == "development.fix"
    assert select_work(dict(role="development"))["method"] == "development.unknown"


@pytest.mark.parametrize("role,second", [
    ("requirement", "revise"), ("design", "revise"), ("code-review", "delta"),
    ("test-analysis", "retest"), ("delivery", "recheck")])
def test_rounds(role, second):
    assert select_work(dict(role=role))["method"] == role + ".initial"
    result = select_work(dict(role=role, test=dict(mode="retest", resume_plan=True)), repeated=True)
    assert result["method"] == role + "." + second
    if role == "test-analysis":
        assert result["resume"]


def test_invalid_development_and_review():
    obj = dict(outcome="succeeded", spec_compliance=[
        dict(rule_code="X", status="compliant", evidence=[dict(file="one", line=False)]),
        dict(rule_code="X", status="partial"), dict(rule_code="Y", status="exempted")])
    errors = specialist_errors(obj, "development", repos=["r"], loaded=["X", "Y", "Z"], changed=set())
    keys = {e["field"] for e in errors}
    assert {"spec_compliance[0].evidence[0].line", "spec_compliance[1].status",
            "spec_compliance[1].rule_code", "spec_compliance[2].status", "implementation"} <= keys
    assert any(e.get("missing") == ["Z"] for e in errors)
    for outcome in ["failed", "need_human"]:
        assert not specialist_errors(dict(outcome=outcome), "development", repos=[])
    review = dict(outcome="succeeded", open_findings=[dict(severity="Major")], review_conclusion="评审通过")
    assert specialist_errors(review, "code-review", repos=[])[0]["expected"] == "评审不通过"
    review["review_conclusion"] = "评审不通过"
    assert not specialist_errors(review, "code-review", repos=[])


@pytest.mark.parametrize("version", [1, 2])
def test_manifest_and_roles(tmp_path, version):
    manager = PackManager([str(PACK)])
    compile_opencode_target(target_opencode_dir=tmp_path, version=version,
                            pack_paths=[str(PACK)], stack_profile="java-backend")
    for role in DUTIES:
        manifest = manager.manifest("java-backend", role, tmp_path / "agents")
        if role == "requirement":
            assert not manifest["skills"]["requirement-parsing"]["indexed"]
        body = (tmp_path / "agents" / f"spechub-{role}.md").read_text()
        assert [r for r in DUTIES if DUTIES[r] in body] == [role]
        if role == "development":
            assert manifest["skills"]["java-standards"]["native"] == "devflow-tongban-java-standards"
            assert "code-review-report" not in manifest["skills"]
    (tmp_path / "skills/java-standards/SKILL.md").write_text("stale")
    with pytest.raises(BridgeError, match="重新同步"):
        manager.manifest("java-backend", "development", tmp_path / "agents")


def test_policy_override_and_cross_repository(tmp_path):
    for name in ["a", "b"]:
        (tmp_path / name / ".git").mkdir(parents=True)
        (tmp_path / name / ".spechub").mkdir()
    manager = PackManager([str(PACK)], dict(compile_policy="auto", roles=dict(
        development=dict(required=[], optional=["code-review-report"]))))
    mgr = manager.bind(["a", "b"], [str(tmp_path)])
    row = mgr.load_profile("java-backend")
    assert row["compile_policy"] == "ask_first"
    assert row["roles"]["development"]["required"] == ["java-standards", "security-standards"]
    assert "code-review-report" not in row["roles"]["development"]["optional"]
    (tmp_path / "a/.spechub/profile.yaml").write_text("roles: {development: {deny: [java-standards]}}")
    with pytest.raises(BridgeError, match="冲突"):
        mgr.manifest("java-backend", "development")


def test_rule_delta_and_reference_drift(tmp_path):
    a = dict(rule_code="a", summary="one")
    b = dict(rule_code="b", summary="two")
    seen = compact_rules(dict(rules=[a, b], rules_sha256="v1"), None, "")
    changed = dict(rules=[a, dict(b, summary="new")], incremental=True, rules_sha256="v2")
    compact_rules(changed, seen, "v1")
    assert changed["delta"] and changed["rules"] == [dict(b, summary="new")]
    fresh = dict(rules=[a, b], rules_sha256="v1")
    compact_rules(fresh, None, "v1")
    assert len(fresh["rules"]) == 2
    pack = tmp_path / "skills/example"
    pack.mkdir(parents=True)
    (tmp_path / "profile.yaml").write_text("profiles: {s: {roles: {development: {required: [example]}}}}")
    manager = PackManager([str(tmp_path)])
    with pytest.raises(BridgeError, match="缺少"):
        manager.manifest("s", "development")
    (pack / "SKILL.md").write_text("---\nname: real\n---\n")
    (pack / "spec_index.yaml").write_text("baseline_rules: [{rule_code: A, file: ref.md}]")
    (pack / "ref.md").write_text("a" * 1500)
    old = manager.manifest("s", "development")
    (pack / "ref.md").write_text("a" * 1500 + "!")
    assert manager.manifest("s", "development") != old
    (pack / "spec_index.yaml").write_text("baseline_rules: [{rule_code: A}, {rule_code: A, title: wrong}]")
    with pytest.raises(BridgeError, match="不一致"):
        manager.manifest("s", "development")


@pytest.mark.parametrize("name,kind", [("logback.xml", "log_encryption"), ("Upload.java", "file_io"),
    ("PrintTemplate.java", "template"), ("Announcement.java", "announcement")])
def test_candidate_lifecycle(tmp_path, name, kind):
    (tmp_path / "a/.git").mkdir(parents=True)
    file = tmp_path / "a" / name
    file.write_text("SharedComponent")
    ref = dict(repo="a", file=name, symbol="SharedComponent", line=1, notes="do not copy")
    data = dict(capability_evidence=[ref, ref])
    roots = [str(tmp_path)]
    probes = check_evidence(data, roots, ["a"])
    rows = candidates(data, probes, ["a"], "test")
    assert len(rows) == 1 and rows[0]["capability"] == kind and "notes" not in rows[0]
    assert not applicable_local(rows, roots, ["a"], "prod")
    assert not applicable_local(rows, roots, ["b"], "test")
    assert applicable_local(rows, roots, ["a"], "test")[0]["local"] == "candidate"
    file.write_text("\nSharedComponent")
    assert applicable_local(rows, roots, ["a"], "test", include_stale=True)[0]["local"] == "recheck"


def test_forty_five_four():
    plan = normalize_plan(dict(points=[dict(id="p", rule="提交", basis="需求")], cases=[
        dict(id=str(i), title="提交", point_ids=["p"], expected="固定") for i in range(40)]))
    updates = [dict(id=str(i), status="MATCH" if i < 35 else "MISMATCH", inferred="分析",
                    evidence=[dict(repo="r", file="X", lines=["1"])]) for i in range(40)]
    result = expand(plan, dict(case_results=updates, findings=[dict(case_ids=[str(i)]) for i in range(35, 40)], execution_id="one", baseline=dict(code_tree_sha={})), False)
    suite = merge_round(dict(mode="initial", suite_version="v", plan=plan), plan, result)
    for excluded, start in [(set(), 35), ({"35"}, 36)]:
        selected = effective_plan(suite["next_plan"], excluded)
        assert [c["id"] for c in selected["cases"]] == [str(i) for i in range(start, 40)]
        assert all(c["expected"] == "固定" for c in selected["cases"])


def test_sanitized_samples(capsys):
    import runpy
    script = runpy.run_path(str(Path(__file__).parents[1] / "scripts/score_specialists.py"))
    rubric, score = script["RUBRIC"], script["score"]
    samples = json.loads(Path(__file__).with_name("fixtures").joinpath("specialists/tasks.json").read_text())
    assert samples.keys() == rubric.keys()
    for sample, expected in rubric.items():
        other = sample[:-1] + ("a" if sample.endswith("b") else "b")
        row = dict(sample=sample, observed=expected, delivered=True, critical=False)
        assert score(row) == "pass"
        assert score(dict(row, observed=rubric[other])) == "fail"
        assert score(dict(row, observed={})) == "unknown"
        assert score(dict(row, events=["write", "spec_get_rules"])) == "fail"
        assert score(dict(row, delivered=False)) == "unknown"
    script["report"]([dict(row, group=g, repeat=1, conditions=c, total_tokens=n)
                      for g, c, n in [("A", "fixed", 10), ("B", "fixed", 9), ("C", "other", 6)]])
    out = capsys.readouterr().out
    assert "中位数为 -1" in out and "C 相对 A" not in out


def test_repo_specific_trigger(tmp_path):
    (tmp_path / "pack/skills/rules").mkdir(parents=True)
    pack = tmp_path / "pack"
    (pack / "skills/rules/SKILL.md").write_text("---\nname: fixture\n---\n")
    (pack / "skills/rules/spec_index.yaml").write_text(
        "triggers: [{match_files: ['**/*.sql'], rules: [{rule_code: LOCAL}]}]")
    (pack / "profile.yaml").write_text("profiles: {demo: {roles: {development: {required: []}}}}")
    for name in ("one", "two"):
        (tmp_path / name / ".git").mkdir(parents=True)
    (tmp_path / "one/.spechub").mkdir()
    (tmp_path / "one/.spechub/profile.yaml").write_text("roles: {development: {optional: [rules]}}")
    mgr = PackManager([str(pack)]).bind(["one", "two"], [str(tmp_path)])
    assert len(mgr.manifest("demo", "development")["profiles"]) == 2
    for repo, count in [("one", 1), ("two", 0)]:
        snapshot = dict(snapshots=[dict(repo=repo, changed_files=["root.sql"])])
        assert len(mgr.select_snapshot("demo", "development", snapshot)) == count


@pytest.mark.parametrize("client", ["opencode1", "opencode"])
def test_pilot_preview_is_read_only(tmp_path, monkeypatch, client):
    import argparse
    from spechub_bridge import cli
    from spechub_bridge.config import LocalBridgeConfig

    cfg = LocalBridgeConfig(pack_paths=[str(PACK)], personal_key="PRIVATE_DUMMY")
    monkeypatch.setattr(cli, "load_local_config", lambda: cfg)
    old = tmp_path / "old" / "agents" / "spechub-development.md"
    old.parent.mkdir(parents=True)
    old.write_text("OLD_DUMMY")
    output = tmp_path / "preview.md"
    args = argparse.Namespace(project_dir=None, client=client, stack_profile="java-backend",
                              compare_dir=str(tmp_path / "old"), output=str(output))
    assert cli.cmd_pilot_preview(args) == 0
    result = output.read_text()
    assert "development.change" in result and "## orchestrator" in result
    assert all(duty in result for duty in DUTIES.values())
    assert "PRIVATE_DUMMY" not in result and "OLD_DUMMY" not in result
    assert cli.cmd_pilot_preview(args) == 2
    assert output.read_text() == result and old.read_text() == "OLD_DUMMY"
