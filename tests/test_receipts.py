"""Regression for a completed review with no explicit execution outcome."""
import json

import pytest

from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.server import SpecHubBridgeRuntime
from spechub_content.receipts import parse_receipt, ReceiptError


CTX = dict(execution_id="exec_a", run_id="run-a", track_id="track-a", role="code-review")
REVIEW = dict(review_conclusion="评审通过", report_paths={"repo": "03-review/one.html"},
              open_findings=[], code_tree_sha={"repo": {"base_commit": "abc"}})


@pytest.mark.parametrize("bad", [
    "[]", "{", '{"outcome":"succeeded","outcome":"failed"}', '{"outcome":"success"}',
    '{"outcome":"failed","notes":{"run_token":"example"}}',
    '{"outcome":"failed","execution_id":"exec_b"}', '{"outcome":"failed","role":"development"}',
    '{"outcome":"failed","run_id":"run-b"}', '{"outcome":"failed","track_id":"track-b"}',
    '{"outcome":"succeeded"}', json.dumps(REVIEW),
])
def test_invalid_receipts(bad):
    with pytest.raises(ReceiptError):
        parse_receipt(bad, **CTX)


def test_review_commit_and_inspect(tmp_path, monkeypatch):
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    rt = SpecHubBridgeRuntime(LocalBridgeConfig(workspace_root=str(tmp_path / "ws")))
    ctx = dict(CTX, story_key="SH-DEMO", story_id="story-id", track_key="backend")
    uploads = []

    def request(method, path, **kwargs):
        if path.endswith("verify-token"):
            return ctx
        if path.endswith("artifacts"):
            uploads.append(kwargs["json_body"])
            return {"committed": []}
        return dict(story={"story_key": ctx["story_key"]}, track={"track_key": ctx["track_key"]},
                    active_run=dict(CTX))

    monkeypatch.setattr(rt.api, "request", request)
    monkeypatch.setattr(rt.api, "record_audit_best_effort", lambda **kw: None)
    ws = rt.store.ensure_workspace_dir(tmp_path / "ws", ctx["story_key"], "backend")
    dest = ws / "tracks/backend/.receipts/exec_a.json"
    path = str(dest.relative_to(ws))
    note = dest.parent.parent / "03-review/check.txt"

    def commit(obj):
        return rt.artifact_commit(run_token="example-token", files=[
            dict(rel_path="03-review/check.txt", content="note"),
            dict(rel_path=path, content=json.dumps(obj)),
        ])

    def inspect():
        return rt.task_inspect(track_id=ctx["track_id"])["data"]["active_run"]

    assert commit(REVIEW)["code"] == "RECEIPT_OUTCOME_INVALID"
    assert not dest.exists() and not note.exists() and not uploads
    dest.write_text(json.dumps(REVIEW))
    assert not inspect()["local_receipt_ready"]
    assert inspect()["local_receipt_error"] == "RECEIPT_OUTCOME_INVALID"
    assert rt.artifact_commit(run_token="example-token", files=[dict(rel_path=path)])["code"] == "RECEIPT_OUTCOME_INVALID"
    assert not uploads
    completed = dict(REVIEW, outcome="succeeded", execution_id="exec_a", review_conclusion="评审不通过")
    assert commit(completed)["ok"]
    assert inspect()["local_receipt_ready"] and inspect()["local_receipt_outcome"] == "succeeded"
    assert len(uploads) == 1 and note.exists()
    assert commit(dict(completed, execution_id="other"))["code"] == "RECEIPT_MISMATCH"
    assert json.loads(dest.read_text()) == completed


def test_rejected_receipt_does_not_block_other_outbox_items(tmp_path, monkeypatch):
    import httpx

    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    rt = SpecHubBridgeRuntime(LocalBridgeConfig())
    rt.store.enqueue_outbox("old", {"files": []})
    rt.store.enqueue_outbox("new", {"files": []})

    def post(self, url, **kwargs):
        if "/old/" in url:
            return httpx.Response(409, json={"ok": False, "code": "RECEIPT_MISMATCH"})
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(httpx.Client, "post", post)
    assert rt.api.flush_outbox_best_effort() == 1
    assert [story for _, story, _ in rt.store.drain_outbox()] == ["old"]


def test_parallel_workers_do_not_mix_receipt_alerts(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from spechub_bridge.local_store import BridgeError

    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    rt = SpecHubBridgeRuntime(LocalBridgeConfig())
    barrier = Barrier(2)
    audits = []

    def verify(method, path, json_body):
        key = json_body["run_token"]
        return dict(CTX, run_id=key, track_id=key)

    def submit(key):
        def worker():
            rt._verify_worker_token(key, "artifact_commit")
            barrier.wait(timeout=3)
            raise BridgeError("RECEIPT_INVALID", key)
        return rt._execute_audited("artifact_commit", worker)

    monkeypatch.setattr(rt.api, "request", verify)
    monkeypatch.setattr(rt.api, "record_audit_best_effort", lambda **kw: audits.append(kw))
    with ThreadPoolExecutor(2) as pool:
        assert all(not response["ok"] for response in pool.map(submit, ["a", "b"]))
    assert len(audits) == 2
    assert all(a["run_id"] == a["track_id"] == a["summary"]["message"] for a in audits)
