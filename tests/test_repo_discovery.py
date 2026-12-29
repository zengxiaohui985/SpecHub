"""Local-only regression fixtures for the SH-10001 directory layout."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from spechub_bridge.executors import repo_discovery
from spechub_bridge.executors.git_exec import (
    build_review_snapshot, inspect_repos_root, prepare_clean_branches, resolve_repo_path,
)
from spechub_bridge.local_store import BridgeError, LocalBridgeStore
from test_toolchain_hardening import _git, _init_temp_repo

NAME = "sample_backend"


def prepare(roots, store):
    return prepare_clean_branches(change_repos=[NAME], code_roots=roots, branch_name="story_10001",
        base_ref="master", story_key="SH-10001", track_id="track", existing_target_branch=None, store=store)


def test_nested_lock_branch_and_snapshot(tmp_path):
    root = tmp_path / "IdeaProjects"
    roots = [str(root)]
    repo = root / "shanghai" / NAME
    head = _init_temp_repo(repo)
    store = LocalBridgeStore(tmp_path / "state.db")
    for names in (None, [NAME]):
        info = inspect_repos_root(roots, str(tmp_path / "ws"), store, repo_names=names)
        assert info["resolved_repos"][NAME]["path"] == str(repo.resolve())
    assert prepare(roots, store)["repos"][0]["base_commit"] == head
    assert store.get_repo_lock(repo)["track_id"] == "track"
    assert not store.get_repo_lock(root / NAME)
    (repo / "App.java").write_text("changed")
    snapshot = build_review_snapshot(repos=[NAME], code_roots=roots)["snapshots"][0]
    assert snapshot["branch"] == "story_10001" and "App.java" in snapshot["changed_files"]


def test_group_listing_cache_refresh(tmp_path, monkeypatch):
    roots = [str(tmp_path)]
    a = tmp_path / "team" / "上海" / "区县" / NAME
    _init_temp_repo(a)
    assert resolve_repo_path(NAME, roots)[0] == a.resolve()
    with monkeypatch.context() as m:
        m.setattr(repo_discovery.os, "scandir", lambda *_: pytest.fail("repeated scan"))
        assert resolve_repo_path(NAME, roots)[0] == a.resolve()
    b = tmp_path / "team" / "other" / NAME
    b.parent.mkdir()
    a.rename(b)
    assert resolve_repo_path(NAME, roots)[0] == b.resolve()
    (b / ".git").rename(b / "former")
    with pytest.raises(BridgeError) as err:
        resolve_repo_path(NAME, roots)
    assert err.value.code == "REPO_NOT_FOUND"


def test_duplicate_even_after_cache_hit_and_explicit_choice(tmp_path):
    root = tmp_path / "projects"
    a, b = root / NAME, root / "sh" / NAME
    roots = [str(root)]
    _init_temp_repo(a)
    assert resolve_repo_path(NAME, roots)[0] == a.resolve()
    _init_temp_repo(b)
    store = LocalBridgeStore(tmp_path / "state.db")
    with pytest.raises(BridgeError) as err:
        prepare(roots, store)
    assert err.value.code == "REPO_AMBIGUOUS" and not store.repo_locks()
    assert set(err.value.details["candidates"]) == {str(a.resolve()), str(b.resolve())}
    assert all(_git(p, "branch", "--show-current") == "master" for p in [a,b])
    assert resolve_repo_path(NAME, roots + [str(b), str(b.parent)])[0] == b.resolve()
    _git(a, "remote", "add", "origin", "git@example.org:other/demo.git")
    _git(b, "remote", "add", "origin", "git@example.org:team/demo.git")
    url = "https://example.org/team/demo.git"
    assert resolve_repo_path(NAME, roots, url)[0] == b.resolve()
    with pytest.raises(BridgeError) as err:
        resolve_repo_path(NAME, roots, "https://example.org/missing/demo.git")
    assert err.value.code == "REPO_REMOTE_MISMATCH"
    _git(a, "remote", "set-url", "origin", url)
    with pytest.raises(BridgeError) as err:
        resolve_repo_path(NAME, roots, url)
    assert err.value.code == "REPO_AMBIGUOUS"


def test_ignores_build_dirs_and_outside_links(tmp_path):
    root = tmp_path / "authorized"
    outside = tmp_path / "elsewhere" / NAME
    _init_temp_repo(outside)
    root.mkdir()
    for directory in ["target", "build", "node_modules", ".venv", "dist"]:
        (root / directory / NAME / ".git").mkdir(parents=True)
    (root / "nested").symlink_to(outside.parent, target_is_directory=True)
    (root / NAME).symlink_to(outside, target_is_directory=True)
    (root / "cycle").symlink_to(root, target_is_directory=True)
    assert not repo_discovery.discover([str(root)])[1]
    with pytest.raises(BridgeError) as err:
        resolve_repo_path(NAME, [str(root)])
    assert err.value.code == "REPO_NOT_FOUND"
    assert repo_discovery._link(SimpleNamespace(st_mode=0, st_reparse_tag=0xA0000003))


@pytest.mark.parametrize("name", ["", "..", "../repo", "shanghai/repo", "shanghai\\repo", "D:repo", "/repo"])
def test_reject_paths(tmp_path, name):
    with pytest.raises(BridgeError) as err:
        resolve_repo_path(name, [str(tmp_path)])
    assert err.value.code == "INVALID_REPO_NAME"


def test_worktree_git_file(tmp_path):
    original = tmp_path / "original"
    _init_temp_repo(original)
    worktree = tmp_path / "worktrees" / NAME
    _git(original, "worktree", "add", "--detach", str(worktree))
    assert (worktree / ".git").is_file()
    assert resolve_repo_path(NAME, [str(tmp_path)])[0] == worktree.resolve()


def test_cached_request_revalidates_checkout(tmp_path):
    repo = tmp_path / "group" / NAME
    _init_temp_repo(repo)
    token = repo_discovery.request_indexes.set({})
    try:
        roots = [str(tmp_path)]
        assert repo_discovery.discover(roots) is repo_discovery.discover(roots)
        (repo / ".git").rename(repo / "moved")
        with pytest.raises(BridgeError) as err:
            resolve_repo_path(NAME, roots)
        assert err.value.code == "REPO_NOT_FOUND"
    finally:
        repo_discovery.request_indexes.reset(token)


def test_inspection_omits_origin_credentials(tmp_path):
    repo = tmp_path / "group" / NAME
    _init_temp_repo(repo)
    _git(repo, "remote", "add", "origin", "https://user:secret@example.org/team/demo.git?token=x")
    store = LocalBridgeStore(tmp_path / "state.db")
    info = inspect_repos_root([str(tmp_path)], str(tmp_path / "ws"), store,
                              repos_registry={NAME: "git@example.org:team/demo.git"})
    assert info["resolved_repos"][NAME]["remote_url"] == "https://example.org/team/demo.git"
