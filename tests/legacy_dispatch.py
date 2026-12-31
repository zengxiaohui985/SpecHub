"""Replay clients predating specialist receipts in tests that inject result_json."""
from unittest.mock import patch


def legacy_dispatch(runtime, **kwargs):
    assert kwargs["role"] in ("requirement", "design", "development", "code-review")
    with patch("spechub_bridge.specialists.prepare", return_value=(runtime.pack_mgr, None)):
        return runtime.task_dispatch(**kwargs)
