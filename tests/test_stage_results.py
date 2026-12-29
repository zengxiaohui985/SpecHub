"""The detail trace exposes a bounded subset of a role's receipt."""

from spechub_server.services.stage_results import stage_result


def test_stage_result_allows_only_display_fields():
    assert stage_result("orchestrator", {"summary": "private"}) == {}
    assert stage_result("requirement", None) == {}
    dev = stage_result("development", {
        "summary": "x" * 6000,
        "engine_session_id": "private",
        "spec_compliance": [{"rule_code": "R1", "reason": "checked", "extra": "private"}] * 60,
        "implemented_files": ["a.txt"] * 130,
    })
    assert "private" not in str(dev)
    assert len(dev["summary"]) == 901
    assert dev["check_count"] == 60 and len(dev["checks"]) == 50
    assert dev["file_count"] == 130 and len(dev["files"]) == 100


def test_legacy_review_and_static_analysis():
    review = stage_result("code-review", {
        "review_conclusion": "评审通过",
        "open_findings": [{"id": "R1", "repo": "web", "file": "a.js", "line": 5,
                           "suggestion": "改进提示", "acceptance": "显示原因"}, "旧格式"],
    })
    assert review["conclusion"] == "评审通过"
    first, second = review["findings"]
    assert first["location"] == "web/a.js#5"
    assert first["suggestion"] == "改进提示" and first["acceptance"] == "显示原因"
    assert second == {"title": "旧格式"}
    result = stage_result("test-analysis", {
        "counts": {"MATCH": 29, "MISMATCH": 1, "NEEDS_CONFIRMATION": 7, "UNVERIFIED": -2,
                   "NOT_APPLICABLE": True, "unknown": 9},
        "test_conclusion": "MISMATCH",
    })
    assert result["counts"] == {"MATCH": 29, "MISMATCH": 1, "NEEDS_CONFIRMATION": 7}
    assert result["conclusion"] == "MISMATCH"
