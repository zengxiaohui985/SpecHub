"""OpenCode 1.x config integration, independent of the 2.x global CLI."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def config_dir(override: str | None) -> Path:
    root = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    return (Path(override) if override else root / "opencode").expanduser().resolve()


def detect_version() -> str | None:
    try:
        proc = subprocess.run(["opencode", "--version"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"\b(?:v)?(\d+\.\d+\.\d+)\b", proc.stdout)
    return match[1] if proc.returncode == 0 and match else None


def supported(version: str | None) -> bool:
    return bool(version and version.startswith("1.") and int(version.split(".")[1]) >= 18)


def _load(directory: Path) -> tuple[Path, dict[str, Any]]:
    path = directory / "opencode.json"
    # Never silently shadow a higher-priority JSONC config or rewrite comments.
    if (directory / "opencode.jsonc").exists():
        raise ValueError("检测到 opencode.jsonc。请使用独立 XDG_CONFIG_HOME，或手动合并 MCP 并指定 --skip-mcp-register。")
    if path.is_symlink():
        raise ValueError("拒绝覆盖符号链接 opencode.json")
    obj = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(obj, dict) or not isinstance(obj.get("mcp", {}), dict):
        raise ValueError("需要 JSON 对象及有效的 mcp 配置")
    v2_agents = any(
        isinstance(agent, dict) and "permissions" in agent
        for key in ("agent", "agents", "mode") if isinstance(obj.get(key), dict)
        for agent in obj[key].values()
    )
    if "servers" in obj.get("mcp", {}) or "permissions" in obj or v2_agents:
        raise ValueError("检测到 OpenCode 2.x 配置，请为 1.x 设置独立 XDG_CONFIG_HOME。")
    return path, obj


def register(directory: Path) -> dict[str, Any]:
    path, obj = _load(directory)
    servers = obj.setdefault("mcp", {})
    old = servers.get("spechub", {})
    if not isinstance(old, dict) or old.get("type", "local") != "local":
        raise ValueError("已有非本地 spechub 配置，拒绝自动覆盖")
    env = old.get("environment", {})
    if not isinstance(env, dict):
        raise ValueError("mcp.spechub.environment 需要 JSON 对象")
    cfg = {**old, "type": "local", "command": [sys.executable, "-m", "spechub_bridge"],
           "enabled": True, "timeout": 180000, "environment": {**env, "SPECHUB_CLIENT": "opencode1"}}
    result = {"mcp_registered": True, "config": str(path), "changed": False}
    if old == cfg:
        return result
    servers["spechub"] = cfg
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False, mode="w", encoding="utf-8") as out:
        tmp = Path(out.name)
        json.dump(obj, out, ensure_ascii=False, indent=2)
        out.write("\n")
    try:
        if path.exists():
            with tempfile.NamedTemporaryFile(dir=directory, prefix="opencode.json.bak-", delete=False) as backup:
                with path.open("rb") as src:
                    shutil.copyfileobj(src, backup)
                result["backup"] = backup.name
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return {**result, "changed": True}


def diagnose(directory: Path, version: str | None) -> dict[str, Any]:
    try:
        path, obj = _load(directory)
        mcp = obj.get("mcp", {}).get("spechub", {})
        timeout = mcp.get("timeout") if isinstance(mcp, dict) else None
        ok = (supported(version) and isinstance(timeout, int) and timeout >= 150000
              and mcp.get("type") == "local" and mcp.get("enabled", True) is True
              and mcp.get("command") == [sys.executable, "-m", "spechub_bridge"]
              and isinstance(mcp.get("environment"), dict)
              and mcp["environment"].get("SPECHUB_CLIENT") == "opencode1")
        return {"ok": ok, "config": str(path), "timeout_ms": timeout, "version": version}
    except (OSError, ValueError) as exc:
        return {"ok": False, "version": version, "error": str(exc)}
