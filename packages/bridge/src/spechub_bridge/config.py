"""Local configuration loader (`~/.spechub/config.json`, chmod 0600)."""

from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any
from pydantic import BaseModel, Field


def default_spechub_home() -> Path:
    env_home = os.getenv("SPECHUB_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".spechub").resolve()


class AdapterConfig(BaseModel):
    adapter: str
    options: dict[str, Any] = Field(default_factory=dict)


class SpecialistPilot(BaseModel):
    stack_profile: str
    roles: list[str]
    repos: list[str]
    methods: bool = True
    rules: bool = True
    preflight: bool = True
    knowledge: bool = True
    agents_dir: str = ""
    environment: str = ""


class LocalBridgeConfig(BaseModel):
    server_url: str = "http://127.0.0.1:8765"
    personal_key: str = ""
    workspace_root: str = Field(default_factory=lambda: str(default_spechub_home() / "workspaces"))
    code_roots: list[str] = Field(default_factory=list)
    knowledge_root: str = ""
    pack_paths: list[str] = Field(default_factory=list)
    specialist_pilots: list[SpecialistPilot] = Field(default_factory=list)
    default_stack_profile: str = "java-backend"
    development_auto: bool = False

    # Pluggable SPI adapter selections (credentials live safely in 0600 config, NOT global env!)
    opencode_server_url: str = ""
    extra_noise_patterns: list[str] = Field(default_factory=list)
    requirement_sources: dict[str, dict[str, Any]] = Field(default_factory=dict)
    api_platform: AdapterConfig = Field(default_factory=lambda: AdapterConfig(adapter="apifox", options={}))
    git_host: AdapterConfig = Field(default_factory=lambda: AdapterConfig(adapter="github", options={}))
    project_api_platform_overrides: dict[str, AdapterConfig] = Field(default_factory=dict)
    role_skills_override: dict[str, Any] = Field(default_factory=dict)

    @property
    def home_dir(self) -> Path:
        return default_spechub_home()

    @property
    def local_db_path(self) -> Path:
        return self.home_dir / "local_state.db"


def config_file_path() -> Path:
    env_cfg = os.getenv("SPECHUB_CONFIG", "").strip()
    if env_cfg:
        return Path(env_cfg).expanduser().resolve()
    return default_spechub_home() / "config.json"


def load_local_config() -> LocalBridgeConfig:
    path = config_file_path()
    if not path.exists():
        return LocalBridgeConfig()
    data = json.loads(path.read_text(encoding="utf-8"))
    return LocalBridgeConfig.model_validate(data)


def set_development_auto(enabled: bool) -> None:
    _set_preference("development_auto", enabled)


def set_specialist_pilots(pilots: list[SpecialistPilot]) -> None:
    _set_preference("specialist_pilots", [p.model_dump() for p in pilots])


def _set_preference(key: str, value: Any) -> None:
    """Persist just this explicit local preference, preserving unknown keys."""
    path = config_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data[key] = value
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as out:
        tmp = Path(out.name)
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.write("\n")
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save_local_config(cfg: LocalBridgeConfig, target: Path | None = None) -> Path:
    path = target or config_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg.model_dump(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)  # 0600
    except OSError:
        pass
    return path
