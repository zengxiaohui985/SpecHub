"""Menu compatibility and invalid decisions across all four gates."""
import pytest

from spechub_server.services.gate_choices import checked_choice, gate_choices
from spechub_server.services.state_machine import DomainError


@pytest.mark.parametrize("gate, expected", [
    ("confirm_design_scope", ["approve", "reject", "cancel"]),
    ("confirm_design", ["approve", "reject"]),
    ("confirm_code", ["approve", "reject"]),
    ("git_authorize", ["approve", "defer", "reject"]),
])
def test_gate_defaults(gate, expected):
    menu = gate_choices(gate, {})
    assert [item["decision"] for item in menu] == expected
    assert all(item["effect"] and not item["disabled_reason"] for item in menu)
    assert gate_choices(gate, {"choices": []}) == menu


def test_disabled_and_duplicate_choices_keep_original_numbers():
    raw = {"choices": [
        {"label": "仅修改设计", "decision": "tweak"},
        {"label": "确认 A", "decision": "approve"},
        {"label": "确认 B", "decision": "approve"},
        {"label": "暂缓提交", "decision": "defer"},
        "malformed",
    ]}
    menu = gate_choices("confirm_design", raw)
    assert [item["index"] for item in menu if not item["disabled_reason"]] == [2, 3]
    assert checked_choice("confirm_design", raw, 3, "approve")["label"] == "确认 B"
    for index, action in [(True, "approve"), (1, "tweak"), (4, "defer"), (0, "approve"),
                          (2, "reject"), (6, "approve"), (5, "approve")]:
        with pytest.raises(DomainError, match=".+"):
            checked_choice("confirm_design", raw, index, action)
    assert checked_choice("confirm_code", {"tweak_allowed": True}, 2, "tweak")["index"] == 2
