from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - py3.10 fallback
    import tomli as tomllib  # type: ignore[no-redef]


@dataclass
class ClientConfig:
    server_url: str
    token: str
    verify_tls: bool = True
    ca_bundle: str | None = None

    @classmethod
    def load(
        cls,
        path: Path | None = None,
        *,
        server_url: str | None = None,
        token: str | None = None,
    ) -> "ClientConfig":
        """Load config from (in order of precedence):

        1. explicit ``server_url`` and ``token`` arguments,
        2. ``GPUC_SERVER_URL`` / ``GPUC_TOKEN`` environment variables,
        3. ``~/.gpuc/config.toml`` (or ``$GPUC_CONFIG``).
        """

        path = path or Path(
            os.environ.get(
                "GPUC_CONFIG", str(Path.home() / ".gpuc" / "config.toml")
            )
        )

        file_data: dict = {}
        if path.is_file():
            with open(path, "rb") as f:
                file_data = tomllib.load(f)

        url = (
            server_url
            or os.environ.get("GPUC_SERVER_URL")
            or file_data.get("server_url")
        )
        tok = token or os.environ.get("GPUC_TOKEN") or file_data.get("token")
        if not url or not tok:
            raise RuntimeError(
                "missing server_url or token. Set GPUC_SERVER_URL/GPUC_TOKEN, "
                f"pass --server/--token, or create {path} (see README)."
            )
        return cls(
            server_url=str(url).rstrip("/"),
            token=str(tok),
            verify_tls=bool(file_data.get("verify_tls", True)),
            ca_bundle=file_data.get("ca_bundle"),
        )
