from __future__ import annotations

import asyncio
import io
import json
import os
import ssl
import tarfile
from pathlib import Path
from typing import Any, AsyncIterator, Iterable

import httpx
import websockets

from .config import ClientConfig


class GpuClient:
    """Sync + async client for the GPU server.

    Sync wrappers run an internal asyncio loop, so this is safe to call from
    plain scripts. From an async context, use the ``a*`` methods directly to
    avoid creating a nested loop.
    """

    def __init__(self, config: ClientConfig) -> None:
        self.config = config
        verify: bool | str = config.verify_tls
        if config.ca_bundle:
            verify = config.ca_bundle
        self._client = httpx.AsyncClient(
            base_url=config.server_url,
            headers={"Authorization": f"Bearer {config.token}"},
            verify=verify,
            timeout=httpx.Timeout(30.0, read=600.0),
        )

    # ----- sync convenience -------------------------------------------------

    def health(self) -> dict:
        return _run(self.ahealth())

    def gpus(self) -> dict:
        return _run(self.agpus())

    def submit_job(
        self, bundle_dir: str | Path, spec: dict, *, follow: bool = True
    ) -> dict:
        return _run(self.asubmit_job(bundle_dir, spec, follow=follow))

    def get_job(self, job_id: str) -> dict:
        return _run(self.aget_job(job_id))

    def list_jobs(self, **filters: Any) -> dict:
        return _run(self.alist_jobs(**filters))

    def cancel_job(self, job_id: str) -> dict:
        return _run(self.acancel_job(job_id))

    def download_artifact(
        self, job_id: str, remote_path: str, local_path: str | Path
    ) -> Path:
        return _run(self.adownload_artifact(job_id, remote_path, local_path))

    def register_model(
        self, name: str, version: str, model_dir: str | Path
    ) -> dict:
        return _run(self.aregister_model(name, version, model_dir))

    def list_models(self) -> dict:
        return _run(self.alist_models())

    def predict(self, model: str, payload: dict, *, version: str = "1") -> dict:
        return _run(self.apredict(model, payload, version=version))

    def close(self) -> None:
        _run(self._client.aclose())

    def __enter__(self) -> "GpuClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ----- async API --------------------------------------------------------

    async def ahealth(self) -> dict:
        r = await self._client.get("/v1/system/health")
        r.raise_for_status()
        return r.json()

    async def agpus(self) -> dict:
        r = await self._client.get("/v1/system/gpus")
        r.raise_for_status()
        return r.json()

    async def asubmit_job(
        self, bundle_dir: str | Path, spec: dict, *, follow: bool = True
    ) -> dict:
        bundle_bytes = _make_bundle(bundle_dir)
        files = {
            "bundle": ("bundle.tar.gz", bundle_bytes, "application/gzip"),
        }
        data = {"spec": json.dumps(spec)}
        r = await self._client.post("/v1/jobs", files=files, data=data)
        r.raise_for_status()
        job_id = r.json()["job_id"]
        if not follow:
            return {"job_id": job_id}
        async for _ in self.astream_logs(job_id):
            pass
        return await self.aget_job(job_id)

    async def aget_job(self, job_id: str) -> dict:
        r = await self._client.get(f"/v1/jobs/{job_id}")
        r.raise_for_status()
        return r.json()

    async def alist_jobs(self, **filters: Any) -> dict:
        r = await self._client.get("/v1/jobs", params=filters)
        r.raise_for_status()
        return r.json()

    async def acancel_job(self, job_id: str) -> dict:
        r = await self._client.delete(f"/v1/jobs/{job_id}")
        r.raise_for_status()
        return r.json()

    async def adownload_artifact(
        self, job_id: str, remote_path: str, local_path: str | Path
    ) -> Path:
        target = Path(local_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        async with self._client.stream(
            "GET", f"/v1/jobs/{job_id}/artifacts/{remote_path}"
        ) as r:
            r.raise_for_status()
            with target.open("wb") as f:
                async for chunk in r.aiter_bytes():
                    f.write(chunk)
        return target

    async def astream_logs(self, job_id: str) -> AsyncIterator[dict]:
        url = self.config.server_url
        ws_url = url.replace("https://", "wss://").replace("http://", "ws://")
        ws_url = f"{ws_url}/v1/jobs/{job_id}/logs?token={self.config.token}"
        ssl_ctx: ssl.SSLContext | None = None
        if ws_url.startswith("wss://"):
            ssl_ctx = ssl.create_default_context()
            if self.config.ca_bundle:
                ssl_ctx.load_verify_locations(self.config.ca_bundle)
            if not self.config.verify_tls:
                ssl_ctx.check_hostname = False
                ssl_ctx.verify_mode = ssl.CERT_NONE
        async with websockets.connect(ws_url, ssl=ssl_ctx) as ws:
            async for raw in ws:
                if isinstance(raw, bytes):
                    raw = raw.decode()
                yield json.loads(raw)

    async def aregister_model(
        self, name: str, version: str, model_dir: str | Path
    ) -> dict:
        bundle_bytes = _make_bundle(model_dir)
        files = {
            "bundle": ("model.tar.gz", bundle_bytes, "application/gzip"),
        }
        data = {"spec": json.dumps({"name": name, "version": version})}
        r = await self._client.post("/v1/models", files=files, data=data)
        r.raise_for_status()
        return r.json()

    async def alist_models(self) -> dict:
        r = await self._client.get("/v1/models")
        r.raise_for_status()
        return r.json()

    async def apredict(
        self, model: str, payload: dict, *, version: str = "1"
    ) -> dict:
        r = await self._client.post(
            "/v1/inference",
            json={"model": model, "version": version, "payload": payload},
        )
        r.raise_for_status()
        return r.json()


def _make_bundle(dir_path: str | Path) -> bytes:
    """Create a tar.gz of ``dir_path``'s contents (not the directory itself).

    Excludes ``__pycache__`` and ``.venv``.
    """

    root = Path(dir_path).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"not a directory: {dir_path}")

    skip = {"__pycache__", ".venv", "venv", ".git", ".mypy_cache", ".pytest_cache"}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for p in sorted(root.rglob("*")):
            if any(part in skip for part in p.relative_to(root).parts):
                continue
            arc = p.relative_to(root).as_posix()
            tf.add(p, arcname=arc, recursive=False)
    return buf.getvalue()


def _run(coro):
    """Run an awaitable in a fresh loop. Refuses if a loop is already running."""

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    raise RuntimeError(
        "GpuClient sync methods cannot be called from an async context; "
        "use the a* methods instead."
    )
