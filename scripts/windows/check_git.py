"""Windows update self-check. No business repo, commits or network."""
import os
import tempfile
from pathlib import Path

from spechub_bridge.executors.git_process import run_git

# Refuse to use an inherited repository or worktree outside our temporary directory.
for key in list(os.environ):
    if key.upper().startswith("GIT_"):
        del os.environ[key]
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
with tempfile.TemporaryDirectory(prefix="spechub-git-check-") as directory:
    root = Path(directory)
    repo = root / "临时仓库"
    repo.mkdir()
    branch = "story_12345_中文分支-事项库、证照库"
    run_git(repo, ["init", "-q", "--template="])
    run_git(repo, ["symbolic-ref", "HEAD", "refs/heads/" + branch])
    if run_git(repo, ["symbolic-ref", "--short", "HEAD"]).strip() != branch:
        raise SystemExit("Unicode branch check failed.")
    (repo / "测试.txt").write_text("test", encoding="utf-8")
    if "?? 测试.txt" not in run_git(repo, ["status", "--porcelain", "-uall"]).splitlines():
        raise SystemExit("Unicode filename check failed.")
print("Git UTF-8 check passed.")
