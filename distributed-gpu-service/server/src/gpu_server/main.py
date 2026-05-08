from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import FileResponse, JSONResponse

from . import __version__
from .auth import authorize_ws_token, require_user
from .config import ServerSettings
from .gpu import list_gpus
from .inference import InferenceManager
from .jobs import JobManager, JobSpec, JobStatus

log = logging.getLogger("gpu_server")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: ServerSettings = app.state.settings
    settings.ensure_dirs()
    jobs = JobManager(settings)
    inference = InferenceManager(settings)
    await jobs.start()
    app.state.jobs = jobs
    app.state.inference = inference
    try:
        yield
    finally:
        await jobs.stop()
        await inference.stop()


def create_app(settings: ServerSettings | None = None) -> FastAPI:
    settings = settings or ServerSettings()  # type: ignore[call-arg]
    app = FastAPI(title="GPU Server", version=__version__, lifespan=lifespan)
    app.state.settings = settings

    @app.get("/v1/system/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/v1/system/gpus")
    def gpus(_user: Annotated[dict, Depends(require_user)]) -> dict:
        cuda_ok, devices = list_gpus()
        return {
            "cuda_available": cuda_ok,
            "device_count": len(devices),
            "devices": [d.to_dict() for d in devices],
        }

    @app.post("/v1/jobs")
    async def submit_job(
        request: Request,
        _user: Annotated[dict, Depends(require_user)],
        spec: Annotated[str, Form()],
        bundle: Annotated[UploadFile, File()],
    ) -> dict:
        try:
            job_spec = JobSpec.parse(spec)
        except ValueError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e)) from e
        contents = await bundle.read()
        if not contents:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "empty bundle")
        try:
            job = await request.app.state.jobs.submit(job_spec, contents)
        except ValueError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e)) from e
        return {"job_id": job.id}

    @app.get("/v1/jobs")
    def list_jobs(
        request: Request,
        _user: Annotated[dict, Depends(require_user)],
        status_: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict:
        jobs = request.app.state.jobs.list(status=status_, limit=limit, offset=offset)
        return {"jobs": [j.to_public() for j in jobs]}

    @app.get("/v1/jobs/{job_id}")
    def get_job(
        request: Request,
        job_id: str,
        _user: Annotated[dict, Depends(require_user)],
    ) -> dict:
        job = request.app.state.jobs.get(job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
        return job.to_public()

    @app.delete("/v1/jobs/{job_id}")
    async def cancel_job(
        request: Request,
        job_id: str,
        _user: Annotated[dict, Depends(require_user)],
    ) -> dict:
        ok = await request.app.state.jobs.cancel(job_id)
        if not ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
        return {"cancelled": True}

    @app.get("/v1/jobs/{job_id}/artifacts/{path:path}")
    def get_artifact(
        request: Request,
        job_id: str,
        path: str,
        _user: Annotated[dict, Depends(require_user)],
    ) -> FileResponse:
        job = request.app.state.jobs.get(job_id)
        if job is None or job.workspace is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
        output = (job.workspace / "output").resolve()
        target = (output / path).resolve()
        if not str(target).startswith(str(output)) or not target.is_file():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "artifact not found")
        return FileResponse(target, filename=target.name)

    @app.websocket("/v1/jobs/{job_id}/logs")
    async def stream_logs(websocket: WebSocket, job_id: str) -> None:
        token = websocket.query_params.get("token")
        try:
            authorize_ws_token(token, websocket.app.state.settings)
        except HTTPException as e:
            await websocket.close(code=4401, reason=e.detail)
            return
        job = websocket.app.state.jobs.get(job_id)
        if job is None:
            await websocket.close(code=4404, reason="job not found")
            return
        await websocket.accept()
        manager = websocket.app.state.jobs
        q = manager.subscribe_logs(job)
        try:
            while True:
                if job._finished.is_set() and q.empty():
                    break
                try:
                    frame = await asyncio.wait_for(q.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    if job._finished.is_set() and q.empty():
                        break
                    continue
                await websocket.send_text(json.dumps(frame))
            await websocket.send_text(
                json.dumps(
                    {
                        "stream": "control",
                        "event": "ended",
                        "status": job.status.value,
                        "exit_code": job.exit_code,
                    }
                )
            )
        except WebSocketDisconnect:
            pass
        finally:
            manager.unsubscribe_logs(job, q)
            try:
                await websocket.close()
            except RuntimeError:
                pass

    @app.post("/v1/models")
    async def register_model(
        request: Request,
        _user: Annotated[dict, Depends(require_user)],
        spec: Annotated[str, Form()],
        bundle: Annotated[UploadFile, File()],
    ) -> dict:
        try:
            payload = json.loads(spec)
            name = str(payload["name"])
            version = str(payload.get("version", "1"))
        except (KeyError, ValueError, TypeError) as e:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "invalid spec"
            ) from e
        bundle_bytes = await bundle.read()
        try:
            model = await request.app.state.inference.register(
                name, version, bundle_bytes
            )
        except ValueError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e)) from e
        return {"name": model.name, "version": model.version}

    @app.get("/v1/models")
    def list_models(
        request: Request, _user: Annotated[dict, Depends(require_user)]
    ) -> dict:
        models = request.app.state.inference.list()
        return {
            "models": [{"name": m.name, "version": m.version} for m in models]
        }

    @app.post("/v1/inference")
    async def infer(
        request: Request,
        _user: Annotated[dict, Depends(require_user)],
    ) -> dict:
        body = await request.json()
        name = body.get("model")
        version = str(body.get("version", "1"))
        payload = body.get("payload") or {}
        if not name:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "missing 'model'"
            )
        try:
            result = await request.app.state.inference.predict(name, version, payload)
        except KeyError as e:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
        except RuntimeError as e:
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, str(e)) from e
        return {"result": result}

    @app.exception_handler(HTTPException)
    async def http_error(_req: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": "http_error", "detail": exc.detail},
        )

    return app


def run() -> None:
    """Console entry point: ``gpu-server``."""

    import uvicorn

    settings = ServerSettings()  # type: ignore[call-arg]
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    app = create_app(settings)

    cert = settings.tls_certfile
    key = settings.tls_keyfile
    if (cert is None) != (key is None):
        raise SystemExit("tls_certfile and tls_keyfile must be set together")
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        ssl_certfile=str(cert) if cert else None,
        ssl_keyfile=str(key) if key else None,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    run()
