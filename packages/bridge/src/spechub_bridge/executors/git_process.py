"""Run Git with byte pipes, independent of the Windows console code page."""
from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path

from spechub_bridge.local_store import BridgeError


class GitCommandFailed(BridgeError):
    """Git exited with an error. Only these errors can mean an absent ref."""


def _stop_tree(proc: subprocess.Popen[bytes], *, windows: bool) -> bool:
    """Bound cleanup even when a credential helper keeps an inherited pipe open."""
    tree_stopped = False
    try:
        if windows:
            # Never look up taskkill in the repository or kill unrelated git.exe processes.
            if proc.poll() is None:
                taskkill = Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"
                result = subprocess.run(
                    [str(taskkill), "/PID", str(proc.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=3, check=False,
                )
                tree_stopped = result.returncode == 0
        else:
            os.killpg(proc.pid, signal.SIGKILL)
            tree_stopped = True
    except (OSError, KeyError, subprocess.TimeoutExpired):
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            tree_stopped = False
    try:
        proc.communicate(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        # Do not wait indefinitely for a Windows pipe-reader thread.
        proc.poll()
        return False
    return tree_stopped


def run_git(repo_dir: Path, args: list[str], timeout: float = 30.0) -> str:
    windows = os.name == "nt"
    command = args[0]
    try:
        proc = subprocess.Popen(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=str(repo_dir), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=not windows,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if windows else 0,
        )
    except OSError as exc:
        raise BridgeError("GIT_START_FAILED", f"{repo_dir.name} 无法启动 git {command}，请检查 Git 安装和仓库目录。") from exc
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        stopped = _stop_tree(proc, windows=windows)
        cleanup = "已终止进程树" if stopped else "未能确认进程树已清理，请检查残留进程"
        raise BridgeError(
            "GIT_TIMEOUT", f"{repo_dir.name} 的 git {command} 超时（{timeout:g} 秒），{cleanup}。请先核对仓库状态。",
            details={"command": command, "timeout_s": timeout, "tree_stopped": stopped},
        ) from None

    if proc.returncode != 0:
        # Diagnostics may use a localized code page. Never use them as repository data.
        message = (err or out or b"").decode("utf-8", errors="replace").strip()[:300]
        raise GitCommandFailed(
            "GIT_COMMAND_FAILED", f"在仓库 {repo_dir.name} 执行 git {command} 失败: {message}",
            details={"command": command, "returncode": proc.returncode},
        )
    if out is None:
        raise BridgeError("GIT_OUTPUT_MISSING", f"{repo_dir.name} 的 git {command} 未能读取标准输出。")
    try:
        # Match the old text pipe's universal newlines for existing review fingerprints.
        return out.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as exc:
        raise BridgeError(
            "GIT_OUTPUT_DECODE_FAILED",
            f"{repo_dir.name} 的 git {command} 输出含非 UTF-8 数据（字节位置 {exc.start}），已停止处理。",
            details={"command": command, "offset": exc.start},
        ) from exc
