"""Small offline checks. No model, host, DB or repository required."""
from types import SimpleNamespace

import pytest

from spechub_content.requirements import focus, source_hash, validate_analysis
from spechub_server.services.requirement_analysis import ensure_current
from spechub_server.services.state_machine import DomainError


def test_preserved_behavior_needs_a_source_and_scenario():
    text = "暂停期内，历史补正不受影响。"
    data = dict(goal="保留补正", issues=[],
                rules=[dict(id="R1", text="补正仍可提交", kind="preserve", quote="补正不受影响")],
                scenarios=[dict(rule_id="R1", when="补正", expected="允许", basis="explicit",
                                topics=list(focus(text)))])
    assert not validate_analysis(data, text)
    data["rules"][0]["quote"] = "所有提交都禁止"
    data["scenarios"][0].update(rule_id="R2", topics=["time"])
    fields = {e["field"] for e in validate_analysis(data, text)}
    assert {"analysis.rules.0.quote", "analysis.scenarios", "analysis.preserve"} <= fields


async def test_changed_source_invalidates_pending_approval():
    async def latest(_query):
        return SimpleNamespace(sha256=source_hash("已变更"))
    with pytest.raises(DomainError) as exc:
        await ensure_current(SimpleNamespace(scalar=latest), SimpleNamespace(story_id=None),
                             {"source_sha": source_hash("旧版")})
    assert exc.value.code == "REQUIREMENT_STALE"
