from types import SimpleNamespace
from uuid import uuid4

import pytest

from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from spechub_bridge.repo_locks import reconcile, track_operation


@pytest.fixture
def owned(tmp_path):
    tid = str(uuid4())
    store = LocalBridgeStore(tmp_path / "db")
    repo = tmp_path / "repo"
    store.acquire_repo_locks([repo], "SH-9", tid, "feature")
    state = dict(track=dict(track_id=tid, status="cancelled", current_stage="DEVELOPMENT_RUNNING",
                            target_branch="feature"), story=dict(story_key="SH-9"),
                 active_run=False, cancelled_writer=False)
    return store, SimpleNamespace(request=lambda *args, **kwargs: state), state, tid, repo


def test_no_reclaim_unsafe_owners(owned):
    store, api, state, tid, repo = owned
    def check(expected):
        actual = reconcile(store, api)[0]
        assert actual["state"] == expected and actual["released"] == 0
        assert store.get_repo_lock(repo)["track_id"] == tid
    state["cancelled_writer"] = True
    check("verify_writer_stopped")
    state.update(cancelled_writer=False, active_run=True)
    check("running")
    state.update(active_run=False)
    state["story"]["story_key"] = "another"
    check("identity_mismatch")
    state["story"]["story_key"] = "SH-9"
    state["track"]["status"] = "blocked"
    check("held")
    state["track"].update(status="active", current_stage="COMMIT_CONFIRMING")
    state["latest_gate"] = dict(gate_type="git_authorize", status="deferred", decision="defer")
    check("deferred")
    for code in ["OFFLINE_OR_TIMEOUT", "FORBIDDEN", "NOT_FOUND"]:
        def failed(*args, **kwargs):
            raise BridgeError(code, "mock")
        api.request = failed
        check("missing" if code == "NOT_FOUND" else "unverified")


def test_stale_snapshot_and_overlap_cannot_drop_lock(owned):
    store, api, state, tid, repo = owned
    old = store.repo_locks()
    store.acquire_repo_locks([repo], "SH-9", tid, "changed")
    with pytest.raises(BridgeError) as exc:
        store.release_snapshot(old)
    assert exc.value.code == "LOCK_CHANGED"
    with track_operation(store, tid):
        assert reconcile(store, api)[0]["error"] == "LOCK_BUSY"
        assert store.repo_locks()
    state["track"]["status"] = "completed"
    assert reconcile(store, api, paths={"unrelated"}) == []
    assert reconcile(store, api)[0]["released"] == 1
    other = str(uuid4())
    store.acquire_repo_locks([repo], "SH-10", other, "next")
    with pytest.raises(BridgeError):
        store.release_snapshot(old)
    assert store.get_repo_lock(repo)["track_id"] == other


def test_release_needs_same_state_and_cannot_bypass_live_track(owned):
    from spechub_bridge.repo_locks import release_confirmed
    store, api, state, tid, repo = owned
    state["cancelled_writer"] = True
    item = reconcile(store, api, release=False)[0]
    state["active_run"] = True
    with pytest.raises(BridgeError) as exc:
        release_confirmed(store, api, item)
    assert exc.value.code == "LOCK_NOT_RELEASABLE"
    state["active_run"] = False
    assert release_confirmed(store, api, item) == 1
    assert not store.repo_locks()


def test_manual_deferred_stash_and_restore(owned):
    import subprocess
    from spechub_bridge.repo_locks import release_confirmed
    store, api, state, tid, repo = owned
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()
    git("init", "-b", "feature")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.org")
    (repo / "code").write_text("original")
    git("add", "code")
    git("commit", "-m", "base")
    (repo / "code").write_text("new")
    (repo / "untracked").write_text("new file")
    state["track"].update(status="active", current_stage="COMMIT_CONFIRMING")
    state["latest_gate"] = dict(gate_type="git_authorize", status="deferred", decision="defer")
    api.cfg = SimpleNamespace(code_roots=[str(repo.parent)])
    item = reconcile(store, api, release=False)[0]
    with pytest.raises(BridgeError) as exc:
        release_confirmed(store, api, item)
    assert exc.value.code == "DIRTY_WORKING_TREE"
    assert not git("stash", "list")
    assert store.get_repo_lock(repo)
    notices = []
    assert release_confirmed(store, api, item, stash=True, notify=notices.append) == 1
    assert not store.repo_locks() and not git("status", "--porcelain")
    assert (repo / "code").read_text() == "original"
    git("stash", "apply", "--index", notices[0].split()[-1])
    assert (repo / "code").read_text() == "new"
    assert (repo / "untracked").read_text() == "new file"


def test_worker_db_guards():
    from spechub_content.compiler import UNIVERSAL_ROLE_META, _v1_permissions
    rules = UNIVERSAL_ROLE_META["development"]["base_permissions"]
    for key in ("read", "edit", "shell"):
        assert {"action": key, "resource": "*local_state.db*", "effect": "deny"} in rules
    v1 = _v1_permissions(rules)
    assert v1["bash"]["*local_repo_locks*"] == "deny"
    assert v1["bash"]["*spechub locks*"] == "deny"


def test_cancelled_track_cannot_use_earlier_delivery_gate(tmp_path, monkeypatch):
    from spechub_bridge.server import SpecHubBridgeRuntime
    from spechub_bridge.config import LocalBridgeConfig
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path))
    rt = SpecHubBridgeRuntime(LocalBridgeConfig())
    monkeypatch.setattr(rt.api, "record_audit_best_effort", lambda **kwargs: None)
    approved = dict(gate_id="gate", status="approved", gate_type="git_authorize")
    def server(method, path, **kwargs):
        if path.endswith("/gate"):
            return approved
        return dict(story=dict(status="cancelled"), track=dict(status="cancelled"), latest_gate=approved)
    monkeypatch.setattr(rt.api, "request", server)
    result = rt.git_commit_push(track_id="old", gate_id="gate", commit_message="invalid")
    assert result["code"] == "GATE_NOT_APPROVED"
