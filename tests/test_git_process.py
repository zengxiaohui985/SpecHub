"""Windows output and timeout regressions for SH-10001 and SH-10002."""
import os
import subprocess
import time
from unittest.mock import Mock

import pytest

from spechub_bridge.executors import git_exec, git_process
from spechub_bridge.executors.git_process import run_git
from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from test_toolchain_hardening import _init_temp_repo

BASE = "story_10003_中文分支测试-对接样例库、文件库、项目库的需求"


def prepare(tmp_path, store, repos, base):
    return git_exec.prepare_clean_branches(
        change_repos=repos, code_roots=[str(tmp_path)], branch_name="story_10001_service",
        base_ref=base, story_key="test", track_id="track", existing_target_branch=None, store=store,
    )


def test_utf8_status_branch_and_snapshot(tmp_path, monkeypatch):
    repo = tmp_path / "shanghai" / "sample_backend"
    head = _init_temp_repo(repo)
    store = LocalBridgeStore(tmp_path / "db")
    # CPython's text-mode default on a Simplified Chinese Windows installation.
    monkeypatch.setattr(subprocess, "_text_encoding", lambda: "cp936", raising=False)
    run_git(repo, ["checkout", "-b", BASE])
    listing = git_exec.inspect_repos_root([str(tmp_path)], str(tmp_path), store)
    assert listing["resolved_repos"][repo.name]["current_branch"] == BASE
    assert BASE in run_git(repo, ["branch", "--format=%(refname:short)"]).splitlines()
    assert prepare(tmp_path, store, [repo.name], BASE)["repos"][0]["base_commit"] == head
    (repo / "中文文件.txt").write_text("测试", encoding="utf-8")
    snap = git_exec.build_review_snapshot(repos=[repo.name], code_roots=[str(tmp_path)])
    assert "中文文件.txt" in snap["snapshots"][0]["changed_files"]


@pytest.mark.parametrize("out,error", [(None, "GIT_OUTPUT_MISSING"), (b"?? \xff", "GIT_OUTPUT_DECODE_FAILED")])
def test_bad_output_never_means_clean(tmp_path, monkeypatch, out, error):
    proc = Mock(returncode=0)
    proc.communicate.return_value = out, b""
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=proc))
    with pytest.raises(BridgeError) as exc:
        git_exec._porcelain_dirty_lines(tmp_path)
    assert exc.value.code == error


def test_newlines_and_diagnostics(tmp_path, monkeypatch):
    proc = Mock(returncode=0)
    proc.communicate.return_value = b"a\r\nb\r", b"\xff"
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=proc))
    assert run_git(tmp_path, ["diff"]) == "a\nb\n"
    proc.returncode = 1
    with pytest.raises(BridgeError) as exc:
        run_git(tmp_path, ["status"])
    assert exc.value.code == "GIT_COMMAND_FAILED"


@pytest.mark.parametrize("failure", [None, OSError("missing"), subprocess.TimeoutExpired("taskkill", 3), 1])
def test_windows_cleanup_is_pid_scoped_and_bounded(tmp_path, monkeypatch, failure):
    proc = Mock(pid=789)
    proc.poll.side_effect = [None, 0 if failure is None else None]
    kill = Mock(return_value=Mock(returncode=failure or 0))
    if isinstance(failure, Exception):
        kill.side_effect = failure
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setattr(subprocess, "run", kill)
    assert git_process._stop_tree(proc, windows=True) == (failure is None)
    assert kill.call_args.args[0] == [str(tmp_path / "System32" / "taskkill.exe"), "/PID", "789", "/T", "/F"]
    assert kill.call_args.kwargs["timeout"] == 3
    assert proc.kill.called == (failure is not None)
    proc.communicate.assert_called_once_with(timeout=2)


def test_exited_parent_with_inherited_handle(tmp_path, monkeypatch):
    proc = Mock(pid=789)
    proc.poll.return_value = 0
    proc.communicate.side_effect = subprocess.TimeoutExpired("git", 2)
    kill = Mock()
    monkeypatch.setattr(subprocess, "run", kill)
    assert not git_process._stop_tree(proc, windows=True)
    kill.assert_not_called()
    proc.kill.assert_not_called()


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_real_git_timeout_with_child(tmp_path):
    _init_temp_repo(tmp_path / "demo")
    start = time.monotonic()
    with pytest.raises(BridgeError) as exc:
        run_git(tmp_path / "demo", ["-c", "alias.slow=!sleep 20 & wait", "slow"], timeout=0.4)
    assert exc.value.code == "GIT_TIMEOUT" and exc.value.details["tree_stopped"]
    assert time.monotonic() - start < 4


@pytest.mark.parametrize("stalled", ["remote", "rev-parse", "checkout"])
def test_timeout_not_hidden_and_checkout_retains_only_affected_lock(tmp_path, monkeypatch, stalled):
    store = LocalBridgeStore(tmp_path / "db")
    for name in ("a", "b"):
        _init_temp_repo(tmp_path / name)

    def fake_git(path, args, *a, **kw):
        if args[0] == stalled and (stalled != "rev-parse" or "--verify" in args):
            raise BridgeError("GIT_TIMEOUT", "timeout")
        return run_git(path, args, *a, **kw)

    monkeypatch.setattr(git_exec, "_run_git", fake_git)
    with pytest.raises(BridgeError) as exc:
        prepare(tmp_path, store, ["a", "b"], "master")
    assert exc.value.code == "GIT_TIMEOUT"
    assert bool(store.get_repo_lock(tmp_path / "a")) == (stalled == "checkout")
    assert not store.get_repo_lock(tmp_path / "b")
