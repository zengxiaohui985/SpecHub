"""A sorted receipt, a JSONB round-trip and the generated report must agree."""
import json
from copy import deepcopy

import pytest

from spechub_content import design
from spechub_server.services.design_review import document_view
from spechub_server.services.state_machine import DomainError


def plan():
    feature = dict(name="输入 & 校验", entry="申请", current="原样", logic=["先核对", "再提交"],
                   failures=["拒绝"], decision_ids=[], specifics={"Z <旧>": ["不改"], "A": ["新增"]})
    detail = dict(scope="后端", clarifications=["澄清"], architecture="入口",
                  features=[feature, dict(feature, specifics={"A": ["保留"], "Z <旧>": ["核实"]})],
                  files=[], contracts=[], data=[], operations=[])
    return dict(design_layout=2, design=dict(detail=detail, summary="处理", flows=[], reuse=[],
                decisions=[], safeguards=[], steps=[], gaps=[]), quality_checks=[], quality_gap_reason="待确认",
                must_preserve=[], risk_tags=[])


def test_existing_receipt_without_order():
    obj = plan()
    text = design.markdown(obj)
    saved = json.loads(json.dumps(obj, sort_keys=True))
    assert design.markdown(saved) != text
    assert design.markdown(document_view(saved, text)) == text
    assert list(saved["design"]["detail"]["features"][0]["specifics"]) == ["A", "Z <旧>"]
    for changed in (text.replace("核实", "略过"), text.replace("先核对", "再提交"),
                    text.replace("#### A", "#### B", 1), text.rstrip(), text + "其它"):
        with pytest.raises(DomainError) as exc:
            document_view(saved, changed)
        assert exc.value.code == "DESIGN_STALE"


def test_pinned_order_is_binding():
    obj = plan()
    text = design.markdown(obj)
    obj["design_section_order"] = [list(f["specifics"]) for f in obj["design"]["detail"]["features"]]
    saved = json.loads(json.dumps(obj, sort_keys=True))
    assert design.markdown(saved) == text
    assert list(document_view(saved, text)["design"]["detail"]["features"][0]["specifics"]) == ["Z <旧>", "A"]
    for wrong in ([], ["A", "A"], ["A", "Z <旧>"], ["A", "extra"], [None]):
        altered = deepcopy(saved)
        altered["design_section_order"][0] = wrong
        with pytest.raises(DomainError):
            document_view(altered, text)
