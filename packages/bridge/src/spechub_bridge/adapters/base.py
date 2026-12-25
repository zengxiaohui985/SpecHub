"""5-Category Pluggable SPI Auto-Registry (`__init_subclass__`, zero hardcoded platform `if` branches)."""

from __future__ import annotations

import importlib.util
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, ClassVar

from spechub_bridge.diff_filter import DiffScope


class _AutoRegisteredPlugin(ABC):
    """Base metaclass hook: concrete subclasses declaring `name` auto-register into `_registry`."""

    _registry: ClassVar[dict[str, type[Any]]]
    name: ClassVar[str] = ""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        # Intermediate abstract bases get their own isolated registry dict
        if ABC in cls.__bases__:
            cls._registry = {}
            return
        if getattr(cls, "__abstractmethods__", None):
            return
        if not cls.name:
            raise ValueError(f"SPI 插件类 {cls.__name__} 必须声明唯一的非空类属性 `name`。")
        # User/project plugins loaded later intentionally override builtin plugins of the same name
        cls._registry[cls.name] = cls

    def __init__(self, **options: Any) -> None:
        self.options = options

    @classmethod
    def create(cls, adapter_name: str, **options: Any) -> Any:
        target = cls._registry.get(adapter_name)
        if target is None:
            available = sorted(cls._registry.keys())
            raise KeyError(f"未找到名为 '{adapter_name}' 的 {cls.__name__} 插件（已注册: {available}）")
        return target(**options)

    @classmethod
    def registered_names(cls) -> list[str]:
        return sorted(cls._registry.keys())


# 1. Requirement Source SPI (zentao / file / inline / jira ...)
class RequirementSourceAdapter(_AutoRegisteredPlugin, ABC):
    @abstractmethod
    def fetch(
        self,
        *,
        source_ref: str | None,
        inline_content: str | None,
        target_dir: Path,
    ) -> dict[str, Any]:
        """Fetch raw requirement facts and attachments read-only into `target_dir`."""


# 2. API Contract Platform SPI (apifox / yapi / ...)
class ApiPlatformAdapter(_AutoRegisteredPlugin, ABC):
    @abstractmethod
    def api_list(self, keyword: str = "", group: str = "") -> dict[str, Any]: ...

    @abstractmethod
    def api_get(self, api_id: str = "", method: str = "", path: str = "") -> dict[str, Any]: ...

    @abstractmethod
    def api_diff(self, apis: list[dict[str, Any]], target_group: str, publish_mode: str) -> dict[str, Any]: ...

    @abstractmethod
    def api_publish(
        self,
        apis: list[dict[str, Any]],
        target_group: str,
        publish_mode: str,
        preview_hash: str,
    ) -> dict[str, Any]: ...


# 3. Stack Linter SPI (java-sql-linter / eslint-tsc-linter / ...)
class LinterRulePlugin(_AutoRegisteredPlugin, ABC):
    @abstractmethod
    def scan_repo(
        self,
        *,
        repo_dir: Path,
        diff_scope: DiffScope,
        context: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Scan ONLY modified/added lines in `diff_scope` and return finding dicts."""


# 4. Git Hosting MR/PR SPI (github / gitlab / ...)
class GitHostAdapter(_AutoRegisteredPlugin, ABC):
    @abstractmethod
    def create_or_get_mr(
        self,
        *,
        remote_url: str,
        source_branch: str,
        target_branch: str,
        title: str,
        description_md: str,
    ) -> dict[str, Any]:
        """Create or idempotently return MR/PR `{mr_iid, url, status}`."""


# 5. Host Token & Model Usage Collector SPI (opencode2 / codex / ...)
class UsageCollectorAdapter(_AutoRegisteredPlugin, ABC):
    @abstractmethod
    def collect(self, engine_session_id: str | None) -> dict[str, Any]:
        """Read host local DB/logs read-only and return `{model_name, input_tokens, output_tokens, cached_tokens, total_tokens, usage_source}`."""


def load_external_plugin_dirs(dirs: list[Path]) -> list[tuple[Path, str]]:
    """Fault-isolated dynamic plugin loader: bad 3rd-party `.py` files are logged & skipped without crashing Bridge."""
    errors: list[tuple[Path, str]] = []
    for d in dirs:
        if not d.exists() or not d.is_dir():
            continue
        for py_file in sorted(d.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            mod_name = f"spechub_ext_plugin_{py_file.stem}_{abs(hash(str(py_file)))}"
            try:
                spec = importlib.util.spec_from_file_location(mod_name, py_file)
                if spec and spec.loader:
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[mod_name] = module
                    spec.loader.exec_module(module)
            except Exception as exc:  # noqa: BLE001
                errors.append((py_file, f"{type(exc).__name__}: {exc}"))
                print(f"[spechub-bridge] 跳过加载异常插件 {py_file}: {exc}", file=sys.stderr)
    return errors
