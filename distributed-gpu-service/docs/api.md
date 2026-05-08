# GPU server API (v1)

Base URL: `https://<gpu-host>:8443/v1`. All requests require
`Authorization: Bearer <token>` where `<token>` is a JWT signed with the shared
secret (`GPU_SERVER_JWT_SECRET`). The web backend issues short-lived JWTs after
OAuth; the CLI uses a long-lived API token from `~/.gpuc/config.toml`.

## System

### `GET /v1/system/health`
Health probe. Returns `{"status": "ok", "version": "..."}`.

### `GET /v1/system/gpus`
Lists CUDA devices and current memory usage.

```json
{
  "cuda_available": true,
  "device_count": 2,
  "devices": [
    {"index": 0, "name": "NVIDIA RTX 4090", "total_memory_mb": 24564,
     "free_memory_mb": 23890, "compute_capability": "8.9"}
  ]
}
```

## Jobs

A job is a user-supplied Python entry point that runs in an isolated workspace
on the GPU host. The server creates a working directory, extracts the uploaded
bundle, optionally installs `requirements.txt` into a per-job venv, and runs
`python <entrypoint>` with `CUDA_VISIBLE_DEVICES` set.

### `POST /v1/jobs`
`multipart/form-data` with:
- `bundle` — `.tar.gz` archive containing the script and any data.
- `spec`   — JSON document:

```json
{
  "name": "mnist-train",
  "entrypoint": "train.py",
  "args": ["--epochs", "5"],
  "env": {"WANDB_MODE": "offline"},
  "gpus": 1,
  "install_requirements": true,
  "timeout_seconds": 7200
}
```

Returns `{"job_id": "..."}`.

### `GET /v1/jobs`
List jobs. Query params: `status` (`queued|running|succeeded|failed|cancelled`),
`limit`, `offset`.

### `GET /v1/jobs/{job_id}`
Job detail.

```json
{
  "id": "j_8f...",
  "name": "mnist-train",
  "status": "running",
  "submitted_at": "...",
  "started_at": "...",
  "ended_at": null,
  "exit_code": null,
  "gpus": [0],
  "artifacts": ["output/model.pt"]
}
```

### `DELETE /v1/jobs/{job_id}`
Cancel a queued or running job (sends SIGTERM, then SIGKILL after 10 s).

### `WS /v1/jobs/{job_id}/logs`
WebSocket. Server pushes JSON frames `{"stream": "stdout|stderr", "line": "..."}`
in real time, then closes when the job ends. Auth via `?token=<jwt>` query
parameter (WebSocket headers are awkward to set in browsers).

### `GET /v1/jobs/{job_id}/artifacts/{path}`
Streams a file from the job's `output/` directory.

## Inference

For low-latency repeated calls, register a model once and reuse it.

### `POST /v1/models`
Multipart upload:
- `bundle` — `.tar.gz` containing the model files and a `handler.py` that
  exposes `load(model_dir)` and `predict(model, payload) -> dict`.
- `spec`   — `{"name": "...", "version": "1"}`.

### `GET /v1/models`
List registered models.

### `POST /v1/inference`
JSON body:

```json
{"model": "resnet50", "version": "1", "payload": {"image_b64": "..."}}
```

The server keeps a warm worker per model, so subsequent calls reuse the loaded
weights.

## Errors

All errors are JSON: `{"error": "code", "detail": "human-readable"}` with the
matching HTTP status (`401`, `403`, `404`, `409`, `422`, `500`, `503`).
