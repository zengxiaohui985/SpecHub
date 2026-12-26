"""Server configuration powered by environment variables."""

from __future__ import annotations

import getpass
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_pg_url() -> str:
    user = getpass.getuser()
    return f"postgresql+asyncpg://{user}@127.0.0.1:5432/spechub"


class ServerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SPECHUB_", env_file=".env", extra="ignore")

    database_url: str = _default_pg_url()
    auth_mode: str = "off"  # "off" for local dev, "on" for intranet team deployment
    admin_password: str = "spechub-admin"
    host: str = "127.0.0.1"
    port: int = 8765
    max_consecutive_failures: int = 3
    # Feature rollout default for independent test-analysis agent:
    # "off" keeps legacy projects untouched until explicitly enabled ("auto" | "always" | "manual").
    test_analysis_default_policy: str = "off"


settings = ServerSettings()
