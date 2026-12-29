import json
import subprocess
import sys
from fnmatch import fnmatchcase

import pytest
import yaml

from spechub_bridge import cli, opencode1
from spechub_bridge.executors.git_exec import development_branch
from spechub_bridge.local_store import BridgeError
from spechub_content.compiler import compile_opencode_target, _v1_permissions


def test_branch_from_registered_title():
    story = dict(story_key="SH-1042", external_source="zentao", external_ref="1042")
    title = "【示例】申请流程优化"
    assert development_branch(dict(story, title="SH-1042 " + title)) == "story_1042_" + title
    for unsafe in ("改造:菜单 / 页面..修复[1].lock", "用例😀" * 180, "xyz" * 120, "混合\\<>?: 标题"):
        name = development_branch(dict(story, title=unsafe))
        assert len(name) <= 128 and len(name.encode()) <= 220
        subprocess.run(["git", "check-ref-format", "--branch", name], check=True)
    for missing in (None, "", "需求-1042", "SH-1042", "////"):
        with pytest.raises(BridgeError, match="标题"):
            development_branch(dict(story, title=missing))


def _rules(path):
    header = yaml.safe_load(path.read_text(encoding="utf-8").split("---", 2)[1])
    return header.get("permission") or _v1_permissions(header["permissions"])


@pytest.mark.parametrize("version", [1, 2])
def test_development_grant_scope_and_protection(tmp_path, version):
    def compile(auto):
        dst = tmp_path / str(auto)
        compile_opencode_target(target_opencode_dir=dst, version=version, stack_profile="demo",
                                pack_paths=[], development_auto=auto)
        return dst / "agents"
    standard, granted = compile(False), compile(True)
    for path in standard.glob("*.md"):
        other = granted / path.name
        if path.name != "spechub-development.md":
            assert other.read_bytes() == path.read_bytes()
            continue
        for agent, default in [(path, "ask"), (other, "allow")]:
            rules = _rules(agent)["bash"]
            def effect(cmd):
                return [v for k, v in rules.items() if fnmatchcase(cmd, k)][-1]
            assert effect("mvn test") == default
            for cmd in ("git status -s", "git diff -U0 --stat", "git diff -U0", "git branch --show-current"):
                assert effect(cmd) == "allow"
            for cmd in ("git branch -D old", "git -C repo branch --delete old", "git branch -rd origin/old",
                        "git branch -v -d old", "git branch new", "git commit", "git.exe commit --amend",
                        "git -C repo push origin :old", "git update-ref -d refs/heads/old",
                        "git status; git commit -m oops", "cat ~/.spechub/config.json", "git reset --hard"):
                assert effect(cmd) == "deny", cmd


def test_development_auto_persists_across_sync(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text('{"custom_key": 123}')
    monkeypatch.setenv("SPECHUB_CONFIG", str(config))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(opencode1, "detect_version", lambda: "1.18.35")
    agent = tmp_path / "opencode/agents/spechub-development.md"
    for flags, expected in [(["--development-auto"], True), ([], True), (["--no-development-auto"], False)]:
        monkeypatch.setattr(sys, "argv", ["spechub", "sync", "--client", "opencode1", *flags])
        with pytest.raises(SystemExit) as result:
            cli.main()
        assert result.value.code == 0
        assert json.loads(config.read_bytes()) == {"custom_key": 123, "development_auto": expected}
        assert (_rules(agent)["bash"]["*"] == "allow") == expected
        assert ("开发者已预先授权" in agent.read_text(encoding="utf-8")) == expected
