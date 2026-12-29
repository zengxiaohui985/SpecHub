import json
from types import SimpleNamespace

import pytest

from spechub_bridge import cli, specialists
from spechub_bridge.config import LocalBridgeConfig, load_local_config
from spechub_bridge.drafts import Drafts
from spechub_bridge.local_store import BridgeError
from spechub_server.services.quality_issue import classify_tweak


def test_tweak_uses_reviewed_snapshot_not_the_label():
    old = {"demo": dict(base_commit="1", diff_sha256="abc")}
    new = {"demo": dict(base_commit="1", diff_sha256="xyz")}
    review = SimpleNamespace(output_json=dict(code_tree_sha=old), input_scope={})
    assert classify_tweak(review, old, {}, {}) == ("unchanged", [])
    assert classify_tweak(review, new, {}, {}) == ("full", [])
    file = "demo/App.java"
    review.input_scope.update(_file_index={file: "1"}, _layout_index={file: "a"})
    assert classify_tweak(review, new, {file: "2"}, {file: "a"}) == ("presentation", [file])
    assert classify_tweak(review, new, {file: "2"}, {file: "b"}) == ("incremental", [file])
    assert classify_tweak(review, new, {file: "1", "demo/db.sql": "3"}, {}) == ("incremental", ["demo/db.sql"])
    assert classify_tweak(review, new, {file: None, "demo/db.sql": "3"}, {}) == ("full", [])
    assert classify_tweak(review, new, {file: "1", "demo/README.md": "3"}, {})[0] == "presentation"
    assert classify_tweak(review, {"demo": None}, {file: "1"}, {})[0] == "full"


def test_drafts_are_scoped_and_never_mutate_source():
    drafts = Drafts()
    obj = dict(cases=[dict(id="x"), dict(id="y")])
    err = BridgeError("INVALID_TEST_PLAN", "invalid")
    drafts.rejected(err, "run", "plan", obj)
    patch = dict(draft_id=err.details["draft_id"], cases=[dict(id="x", title="OK")])
    assert drafts.merge("run", "plan", patch)["cases"] == [dict(id="x", title="OK"), dict(id="y")]
    assert "title" not in obj["cases"][0]
    for args in (("other", "plan"), ("run", "result")):
        with pytest.raises(BridgeError) as exc:
            drafts.merge(*args, patch)
        assert exc.value.code == "DRAFT_EXPIRED"


def test_capability_flags_recompute_without_credentials(tmp_path):
    cfg = LocalBridgeConfig()
    assert not any(specialists.local_tools(cfg).values())
    cfg.knowledge_root = str(tmp_path)
    cfg.api_platform.options.update(access_token="private", project_id=1)
    assert specialists.local_tools(cfg) == dict(knowledge_read=True, api_list=True, api_get=True)


def test_pilot_checks_before_writing(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setenv("SPECHUB_CONFIG", str(path))
    path.write_text(json.dumps(dict(keep=True, code_roots=[str(tmp_path)])))
    assert cli.cmd_pilot(SimpleNamespace(repo="*", disable=False)) == 2
    assert cli.cmd_pilot(SimpleNamespace(repo="missing", disable=False)) == 2
    assert not load_local_config().specialist_pilots and json.loads(path.read_text())["keep"]
