from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ServerSettings(BaseSettings):
    """Configuration for the GPU server.

    Values come from environment variables (prefix ``GPU_SERVER_``) or a
    ``.env`` file in the working directory. Sensitive values - the JWT secret
    in particular - should never be checked in.
    """

    model_config = SettingsConfigDict(
        env_prefix="GPU_SERVER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8443
    tls_certfile: Path | None = None
    tls_keyfile: Path | None = None

    jwt_secret: str = Field(..., min_length=32)
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_audience: str = "gpu-server"
    jwt_issuer: str = "gpu-web"

    workspace_root: Path = Path("./workspaces")
    models_root: Path = Path("./models")
    max_concurrent_jobs: int = 1
    default_job_timeout_seconds: int = 7200
    log_level: str = "INFO"

    pip_index_url: str | None = None
    allow_install_requirements: bool = True

    def ensure_dirs(self) -> None:
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.models_root.mkdir(parents=True, exist_ok=True)
