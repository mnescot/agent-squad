from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import shutil
import sys
import tarfile
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from .config import ServerSettings
from .gpu import list_gpus

log = logging.getLogger(__name__)


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class JobSpec:
    name: str
    entrypoint: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    gpus: int = 1
    install_requirements: bool = True
    timeout_seconds: int | None = None

    @classmethod
    def parse(cls, raw: str | dict) -> "JobSpec":
        data = json.loads(raw) if isinstance(raw, str) else dict(raw)
        if "name" not in data or "entrypoint" not in data:
            raise ValueError("spec requires 'name' and 'entrypoint'")
        return cls(
            name=str(data["name"])[:128],
            entrypoint=str(data["entrypoint"]),
            args=[str(a) for a in data.get("args", [])],
            env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
            gpus=int(data.get("gpus", 1)),
            install_requirements=bool(data.get("install_requirements", True)),
            timeout_seconds=(
                int(data["timeout_seconds"]) if data.get("timeout_seconds") else None
            ),
        )


@dataclass
class Job:
    id: str
    spec: JobSpec
    status: JobStatus = JobStatus.QUEUED
    submitted_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    started_at: datetime | None = None
    ended_at: datetime | None = None
    exit_code: int | None = None
    assigned_gpus: list[int] = field(default_factory=list)
    workspace: Path | None = None
    error: str | None = None
    _process: asyncio.subprocess.Process | None = None
    _cancel_requested: bool = False
    _log_buffer: deque[dict] = field(default_factory=lambda: deque(maxlen=10_000))
    _log_subscribers: list[asyncio.Queue[dict]] = field(default_factory=list)
    _finished: asyncio.Event = field(default_factory=asyncio.Event)

    def to_public(self) -> dict[str, Any]:
        artifacts: list[str] = []
        if self.workspace and (self.workspace / "output").is_dir():
            output = self.workspace / "output"
            for p in output.rglob("*"):
                if p.is_file():
                    artifacts.append(str(p.relative_to(output)).replace(os.sep, "/"))
        return {
            "id": self.id,
            "name": self.spec.name,
            "status": self.status.value,
            "submitted_at": self.submitted_at.isoformat(),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "exit_code": self.exit_code,
            "gpus": self.assigned_gpus,
            "error": self.error,
            "artifacts": artifacts,
        }

    def append_log(self, frame: dict) -> None:
        self._log_buffer.append(frame)
        for q in list(self._log_subscribers):
            q.put_nowait(frame)


class JobManager:
    """Tracks jobs, schedules them onto available GPUs, and runs them as
    subprocesses inside isolated per-job workspaces."""

    def __init__(self, settings: ServerSettings) -> None:
        self.settings = settings
        self._jobs: dict[str, Job] = {}
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._gpu_locks: dict[int, asyncio.Lock] = {}
        self._scheduler_tasks: list[asyncio.Task] = []
        self._closed = False

    async def start(self) -> None:
        cuda_ok, gpus = list_gpus()
        if cuda_ok:
            for g in gpus:
                self._gpu_locks[g.index] = asyncio.Lock()
            log.info("CUDA available with %d device(s)", len(gpus))
        else:
            log.warning(
                "CUDA not available; jobs will still run but without GPU isolation"
            )
        for _ in range(max(1, self.settings.max_concurrent_jobs)):
            self._scheduler_tasks.append(asyncio.create_task(self._scheduler_loop()))

    async def stop(self) -> None:
        self._closed = True
        for j in list(self._jobs.values()):
            await self._cancel(j)
        for t in self._scheduler_tasks:
            t.cancel()
        for t in self._scheduler_tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def list(
        self, status: str | None = None, limit: int = 100, offset: int = 0
    ) -> list[Job]:
        jobs = sorted(
            self._jobs.values(), key=lambda j: j.submitted_at, reverse=True
        )
        if status:
            jobs = [j for j in jobs if j.status.value == status]
        return jobs[offset : offset + limit]

    async def submit(self, spec: JobSpec, bundle_bytes: bytes) -> Job:
        job_id = "j_" + secrets.token_hex(8)
        ws = self.settings.workspace_root / job_id
        ws.mkdir(parents=True)
        (ws / "output").mkdir()
        bundle_path = ws / "_bundle.tar.gz"
        bundle_path.write_bytes(bundle_bytes)
        try:
            with tarfile.open(bundle_path, "r:gz") as tf:
                _safe_extract(tf, ws / "src")
        except tarfile.TarError as e:
            shutil.rmtree(ws, ignore_errors=True)
            raise ValueError(f"invalid bundle: {e}") from e
        finally:
            bundle_path.unlink(missing_ok=True)

        entry = (ws / "src" / spec.entrypoint).resolve()
        if not str(entry).startswith(str((ws / "src").resolve())):
            shutil.rmtree(ws, ignore_errors=True)
            raise ValueError("entrypoint escapes workspace")
        if not entry.is_file():
            shutil.rmtree(ws, ignore_errors=True)
            raise ValueError(f"entrypoint not found in bundle: {spec.entrypoint}")

        job = Job(id=job_id, spec=spec, workspace=ws)
        self._jobs[job_id] = job
        await self._queue.put(job_id)
        log.info("job %s submitted (name=%s)", job_id, spec.name)
        return job

    async def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job is None:
            return False
        await self._cancel(job)
        return True

    async def _cancel(self, job: Job) -> None:
        job._cancel_requested = True
        if job._process and job._process.returncode is None:
            try:
                job._process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(job._process.wait(), timeout=10)
            except asyncio.TimeoutError:
                try:
                    job._process.kill()
                except ProcessLookupError:
                    pass
        if job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
            job.status = JobStatus.CANCELLED
            job.ended_at = datetime.now(timezone.utc)
            job._finished.set()

    def subscribe_logs(self, job: Job) -> asyncio.Queue[dict]:
        q: asyncio.Queue[dict] = asyncio.Queue()
        for frame in list(job._log_buffer):
            q.put_nowait(frame)
        job._log_subscribers.append(q)
        return q

    def unsubscribe_logs(self, job: Job, q: asyncio.Queue) -> None:
        try:
            job._log_subscribers.remove(q)
        except ValueError:
            pass

    async def _scheduler_loop(self) -> None:
        while not self._closed:
            try:
                job_id = await self._queue.get()
            except asyncio.CancelledError:
                return
            job = self._jobs.get(job_id)
            if job is None or job._cancel_requested:
                continue
            try:
                await self._run_job(job)
            except Exception:  # noqa: BLE001
                log.exception("job %s crashed in scheduler", job.id)
                job.status = JobStatus.FAILED
                job.error = "internal scheduler error"
                job.ended_at = datetime.now(timezone.utc)
                job._finished.set()

    async def _acquire_gpus(self, n: int) -> list[int]:
        if n <= 0 or not self._gpu_locks:
            return []
        chosen: list[int] = []
        keys = list(self._gpu_locks.keys())
        for k in keys:
            if len(chosen) == n:
                break
            lock = self._gpu_locks[k]
            if not lock.locked():
                await lock.acquire()
                chosen.append(k)
        if len(chosen) < n:
            for idx in chosen:
                self._gpu_locks[idx].release()
            chosen = []
            keys_to_take = keys[:n]
            for k in keys_to_take:
                await self._gpu_locks[k].acquire()
                chosen.append(k)
        return chosen

    def _release_gpus(self, indices: list[int]) -> None:
        for i in indices:
            lock = self._gpu_locks.get(i)
            if lock and lock.locked():
                lock.release()

    async def _run_job(self, job: Job) -> None:
        assert job.workspace is not None
        gpus = await self._acquire_gpus(job.spec.gpus)
        job.assigned_gpus = gpus
        try:
            if job._cancel_requested:
                job.status = JobStatus.CANCELLED
                job.ended_at = datetime.now(timezone.utc)
                job._finished.set()
                return

            job.status = JobStatus.RUNNING
            job.started_at = datetime.now(timezone.utc)
            log.info("job %s starting on gpus=%s", job.id, gpus)

            python = await self._prepare_venv(job)
            if python is None:
                return

            env = os.environ.copy()
            env.update(job.spec.env)
            env["PYTHONUNBUFFERED"] = "1"
            if gpus:
                env["CUDA_VISIBLE_DEVICES"] = ",".join(str(i) for i in gpus)
            else:
                env["CUDA_VISIBLE_DEVICES"] = ""
            env["GPU_JOB_ID"] = job.id
            env["GPU_OUTPUT_DIR"] = str(job.workspace / "output")

            cmd = [str(python), "-u", job.spec.entrypoint, *job.spec.args]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=job.workspace / "src",
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            job._process = proc

            timeout = (
                job.spec.timeout_seconds or self.settings.default_job_timeout_seconds
            )
            deadline = time.monotonic() + timeout

            async def pump(stream: asyncio.StreamReader, kind: str) -> None:
                while True:
                    line = await stream.readline()
                    if not line:
                        return
                    text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                    job.append_log({"stream": kind, "line": text})

            stdout_task = asyncio.create_task(pump(proc.stdout, "stdout"))
            stderr_task = asyncio.create_task(pump(proc.stderr, "stderr"))

            try:
                while proc.returncode is None:
                    if job._cancel_requested:
                        break
                    if time.monotonic() > deadline:
                        job.append_log(
                            {"stream": "stderr", "line": f"[timeout after {timeout}s]"}
                        )
                        break
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=1.0)
                    except asyncio.TimeoutError:
                        continue
            finally:
                if proc.returncode is None:
                    try:
                        proc.terminate()
                        await asyncio.wait_for(proc.wait(), timeout=10)
                    except (ProcessLookupError, asyncio.TimeoutError):
                        try:
                            proc.kill()
                            await proc.wait()
                        except ProcessLookupError:
                            pass
                await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)

            job.exit_code = proc.returncode
            job.ended_at = datetime.now(timezone.utc)
            if job._cancel_requested:
                job.status = JobStatus.CANCELLED
            elif proc.returncode == 0:
                job.status = JobStatus.SUCCEEDED
            else:
                job.status = JobStatus.FAILED
                job.error = f"exit code {proc.returncode}"
            log.info("job %s ended status=%s", job.id, job.status.value)
        finally:
            self._release_gpus(gpus)
            job._finished.set()

    async def _prepare_venv(self, job: Job) -> Path | None:
        assert job.workspace is not None
        src = job.workspace / "src"
        req = src / "requirements.txt"
        if not (job.spec.install_requirements and req.is_file()):
            return Path(sys.executable)
        if not self.settings.allow_install_requirements:
            job.append_log(
                {
                    "stream": "stderr",
                    "line": "[server policy disallows pip install; skipping requirements.txt]",
                }
            )
            return Path(sys.executable)

        venv_dir = job.workspace / "venv"
        job.append_log({"stream": "stdout", "line": "[creating venv]"})
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "venv",
            str(venv_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await proc.communicate()
        if proc.returncode != 0:
            job.append_log({"stream": "stderr", "line": out.decode(errors="replace")})
            job.status = JobStatus.FAILED
            job.error = "venv creation failed"
            job.ended_at = datetime.now(timezone.utc)
            return None

        if os.name == "nt":
            python = venv_dir / "Scripts" / "python.exe"
            pip_args = [str(python), "-m", "pip"]
        else:
            python = venv_dir / "bin" / "python"
            pip_args = [str(python), "-m", "pip"]

        install = [*pip_args, "install", "--disable-pip-version-check", "-r", str(req)]
        if self.settings.pip_index_url:
            install += ["--index-url", self.settings.pip_index_url]

        job.append_log({"stream": "stdout", "line": "[installing requirements]"})
        proc = await asyncio.create_subprocess_exec(
            *install,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert proc.stdout is not None
        async for raw in proc.stdout:
            job.append_log(
                {"stream": "stdout", "line": raw.decode(errors="replace").rstrip()}
            )
        await proc.wait()
        if proc.returncode != 0:
            job.status = JobStatus.FAILED
            job.error = "pip install failed"
            job.ended_at = datetime.now(timezone.utc)
            return None
        return python


def _safe_extract(tf: tarfile.TarFile, dest: Path) -> None:
    """Extract a tarball, refusing entries that escape the destination
    (CVE-2007-4559 / 'tarslip')."""

    dest = dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    for member in tf.getmembers():
        if member.islnk() or member.issym():
            raise ValueError("links are not allowed in job bundles")
        target = (dest / member.name).resolve()
        if not str(target).startswith(str(dest)):
            raise ValueError(f"path traversal in bundle: {member.name}")
    tf.extractall(dest)  # noqa: S202 - validated above
