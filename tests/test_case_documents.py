"""Template and presentation invariants for the two sandboxed test documents."""
import pytest

from spechub_bridge.executors.analysis_html import render_cases, render_report
from spechub_bridge.executors.test_report_exec import normalize_plan
from spechub_bridge.local_store import BridgeError
from spechub_content.case_suite import merge_round


def plan():
    return dict(schema_version="2.0", points=[dict(id="P", rule="防重", basis="需求")],
                cases=[dict(id="BE-001", module="申报", category="状态流转", priority="P0",
                            title="重复申报", point_ids=["P"], preconditions=[], input={},
                            steps=["重复提交"], expected="拒绝")])


@pytest.mark.parametrize("bad", [dict(steps=[]), dict(steps="提交"), dict(steps=[" "]), dict(priority=""),
                                 dict(module=None), dict(category="其它"), dict(input=None), dict(preconditions="无")])
def test_reject_bad_template(bad):
    data = plan()
    data["cases"][0].update(bad)
    with pytest.raises(BridgeError, match="BE-001"):
        normalize_plan(data)


def test_template_retest_and_documents():
    frozen = normalize_plan(plan())
    case = dict(frozen["cases"][0], status="MISMATCH", inferred="允许", evidence=[dict(repo="repo", file="f", lines=[1])])
    data = dict(story_key="S", track_key="backend", depth="full", execution_id="exec", test_conclusion="MISMATCH",
                baseline=dict(code_tree_sha={}), points=frozen["points"], cases=[case], counts={"MISMATCH": 1},
                findings=[dict(id="F", case_ids=["BE-001"], trigger="<script>")])
    scope = dict(mode="initial", suite_version="exec", plan=frozen)
    next_plan = merge_round(scope, frozen, data)["next_plan"]
    assert normalize_plan(next_plan) == frozen
    for field in ("module", "category", "priority"):
        with pytest.raises(ValueError):
            merge_round(scope, frozen, dict(data, cases=[dict(case, **{field: "变更"})]))
    second = dict(case, id="C2", status="MATCH", title="<img>")
    data.update(cases=[second, case], counts={"MISMATCH": 1, "MATCH": 1})
    cases = render_cases(data)
    report = render_report(data)
    assert "type=\"radio\"" in cases and "#MISMATCH:checked" in cases
    assert "问题与影响" in report and "&lt;script&gt;" in report
    for doc in (cases, report):
        assert "<script" not in doc and "<img" not in doc and "&lt;img&gt;" in doc
        assert doc.index("重复申报") < doc.index("&lt;img&gt;")
        assert "业务预期" in doc and "静态分析，实际执行 0 条" in doc and " open>" not in doc
