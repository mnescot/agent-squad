from __future__ import annotations

from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _split(v: str | list[str]) -> list[str]:
    if isinstance(v, list):
        return [s.strip().lower() for s in v if s.strip()]
    return [s.strip().lower() for s in str(v).split(",") if s.strip()]


class WebSettings(BaseSettings):
    """Configuration for the web app.

    Environment variables use the ``GPU_WEB_`` prefix. Lists (the email
    allowlists) accept either a real list or a comma-separated string.
    """

    model_config = SettingsConfigDict(
        env_prefix="GPU_WEB_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "0.0.0.0"
    port: int = 8080
    public_base_url: str = "http://localhost:8080"

    session_secret: Annotated[str, Field(min_length=32)]
    jwt_session_seconds: int = 3600

    google_client_id: str | None = None
    google_client_secret: str | None = None
    microsoft_client_id: str | None = None
    microsoft_client_secret: str | None = None

    allowed_google_emails: list[str] = []
    allowed_microsoft_emails: list[str] = []

    @field_validator("allowed_google_emails", "allowed_microsoft_emails", mode="before")
    @classmethod
    def _split_lists(cls, v):  # noqa: ANN001
        return _split(v) if v else []

    gpu_server_url: str = "https://10.42.0.1:8443"
    gpu_server_jwt_secret: Annotated[str, Field(min_length=32)]
    gpu_server_jwt_audience: str = "gpu-server"
    gpu_server_jwt_issuer: str = "gpu-web"
    gpu_server_ca_bundle: str | None = None
    gpu_server_verify_tls: bool = True

    static_dir: Path = Path(__file__).resolve().parent.parent.parent.parent / "frontend"

    log_level: str = "INFO"
