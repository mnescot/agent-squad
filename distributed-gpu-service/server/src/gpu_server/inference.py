from __future__ import annotations

import asyncio
import json
import logging
import shutil
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import ServerSettings
from .jobs import _safe_extract

log = logging.getLogger(__name__)


@dataclass
class Model:
    name: str
    version: str
    directory: Path
    handler: str = "handler.py"

    @property
    def key(self) -> str:
        return f"{self.name}:{self.version}"


@dataclass
class _Worker:
    process: asyncio.subprocess.Process
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_WORKER_RUNNER = r"""
import importlib.util
import json
import os
import sys
import traceback

model_dir = os.environ["MODEL_DIR"]
handler_path = os.path.join(model_dir, os.environ.get("HANDLER", "handler.py"))

spec = importlib.util.spec_from_file_location("handler", handler_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

if not hasattr(mod, "load") or not hasattr(mod, "predict"):
    print(json.dumps({"ok": False, "error": "handler must define load() and predict()"}), flush=True)
    sys.exit(2)

try:
    state = mod.load(model_dir)
except Exception as e:
    print(json.dumps({"ok": False, "error": f"load failed: {e}",
                       "trace": traceback.format_exc()}), flush=True)
    sys.exit(3)

print(json.dumps({"ok": True, "ready": True}), flush=True)

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        result = mod.predict(state, req.get("payload", {}))
        print(json.dumps({"ok": True, "result": result}), flush=True)
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e),
                           "trace": traceback.format_exc()}), flush=True)
"""


class InferenceManager:
    """Manages registered models and a long-lived worker process for each.

    Each worker runs the model's ``handler.py``: ``load(model_dir)`` is called
    once at startup, then ``predict(state, payload)`` is called per request.
    Requests are serialised per worker so the handler doesn't need to be
    thread-safe.
    """

    def __init__(self, settings: ServerSettings) -> None:
        self.settings = settings
        self._models: dict[str, Model] = {}
        self._workers: dict[str, _Worker] = {}
        self._lifecycle_lock = asyncio.Lock()

    async def register(self, name: str, version: str, bundle_bytes: bytes) -> Model:
        if not name or "/" in name or ":" in name:
            raise ValueError("invalid model name")
        target = self.settings.models_root / name / version
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        tarball = target / "_bundle.tar.gz"
        tarball.write_bytes(bundle_bytes)
        try:
            with tarfile.open(tarball, "r:gz") as tf:
                _safe_extract(tf, target)
        except tarfile.TarError as e:
            shutil.rmtree(target, ignore_errors=True)
            raise ValueError(f"invalid bundle: {e}") from e
        finally:
            tarball.unlink(missing_ok=True)

        if not (target / "handler.py").is_file():
            shutil.rmtree(target, ignore_errors=True)
            raise ValueError("bundle is missing handler.py")

        model = Model(name=name, version=version, directory=target)
        self._models[model.key] = model
        log.info("registered model %s", model.key)
        return model

    def list(self) -> list[Model]:
        return sorted(self._models.values(), key=lambda m: (m.name, m.version))

    def get(self, name: str, version: str) -> Model | None:
        return self._models.get(f"{name}:{version}")

    async def predict(
        self, name: str, version: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        model = self.get(name, version)
        if model is None:
            raise KeyError(f"model not found: {name}:{version}")
        worker = await self._ensure_worker(model)
        async with worker.lock:
            line = json.dumps({"payload": payload}) + "\n"
            assert worker.process.stdin is not None
            assert worker.process.stdout is not None
            worker.process.stdin.write(line.encode())
            await worker.process.stdin.drain()
            raw = await worker.process.stdout.readline()
            if not raw:
                code = worker.process.returncode
                self._workers.pop(model.key, None)
                raise RuntimeError(f"worker for {model.key} exited (code={code})")
            try:
                msg = json.loads(raw.decode())
            except json.JSONDecodeError as e:
                raise RuntimeError(f"worker returned non-json: {raw[:200]!r}") from e
            if not msg.get("ok"):
                raise RuntimeError(msg.get("error", "predict failed"))
            return msg["result"]

    async def stop(self) -> None:
        async with self._lifecycle_lock:
            for key, w in list(self._workers.items()):
                try:
                    w.process.terminate()
                    await asyncio.wait_for(w.process.wait(), timeout=5)
                except (ProcessLookupError, asyncio.TimeoutError):
                    try:
                        w.process.kill()
                    except ProcessLookupError:
                        pass
                self._workers.pop(key, None)

    async def _ensure_worker(self, model: Model) -> _Worker:
        async with self._lifecycle_lock:
            existing = self._workers.get(model.key)
            if existing and existing.process.returncode is None:
                return existing

            import sys as _sys

            env = {"MODEL_DIR": str(model.directory), "HANDLER": model.handler}
            import os as _os

            full_env = _os.environ.copy()
            full_env.update(env)
            full_env["PYTHONUNBUFFERED"] = "1"

            proc = await asyncio.create_subprocess_exec(
                _sys.executable,
                "-c",
                _WORKER_RUNNER,
                env=full_env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            assert proc.stdout is not None
            ready_line = await proc.stdout.readline()
            if not ready_line:
                err = b""
                if proc.stderr is not None:
                    err = await proc.stderr.read()
                raise RuntimeError(
                    f"model {model.key} failed to start: {err.decode(errors='replace')[:500]}"
                )
            try:
                msg = json.loads(ready_line.decode())
            except json.JSONDecodeError as e:
                raise RuntimeError(
                    f"model {model.key} returned non-json on startup: {ready_line!r}"
                ) from e
            if not msg.get("ok"):
                raise RuntimeError(msg.get("error", "worker failed to load"))

            worker = _Worker(process=proc)
            self._workers[model.key] = worker
            log.info("worker started for model %s", model.key)
            return worker
