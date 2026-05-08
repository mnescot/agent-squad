# Architecture

## Topology

Two locations connected over the public Internet inside a single WireGuard
tunnel.

* **Site A** - the location where users sit. Has Windows / macOS / Linux
  client PCs and (optionally) the web app. Has no GPU.
* **Site B** - the location with the Windows GPU host. Runs the GPU server,
  optionally also runs the web app and a client for local use.

```
            Site A                                                  Site B
+----------------------------+                       +-------------------------------+
| Windows / macOS / Linux    |                       |  Windows GPU host             |
|   gpuc CLI / gpu-client    |  WireGuard tunnel     |  + GPU server (FastAPI/CUDA)  |
|                            |  (UDP/51820 over      |  + (optional) web app         |
| Web app (FastAPI)          |   public Internet)    |  + (optional) gpuc client     |
|   + browser dashboard      | <==================>  |                               |
+----------------------------+                       +-------------------------------+
```

## Components and responsibilities

### GPU server (`server/`)
* FastAPI process with two long-running services: `JobManager` and
  `InferenceManager`.
* Exposes the API documented in [`api.md`](api.md) on TCP/8443 (TLS) bound to
  the WireGuard interface.
* Validates JWTs signed with the shared `GPU_SERVER_JWT_SECRET`.
* Each job runs in `<workspace_root>/<job_id>/src` with a private venv if
  `requirements.txt` is present. `CUDA_VISIBLE_DEVICES` selects the
  allocated GPUs; concurrent jobs are serialised by GPU lock.
* Inference handlers run as long-lived subprocesses; one warm worker per
  registered model.

### Web app (`web/backend/` + `web/frontend/`)
* FastAPI backend doing OAuth (Authlib for Google + personal Microsoft),
  email allowlist, JWT session, and a transparent proxy at `/api/v1/*` to
  the GPU server. WebSocket log streams are also proxied.
* Static-only frontend (vanilla HTML/CSS/JS). The browser never talks to
  the GPU server directly; everything goes through the web backend.
* Session JWT is the same shape and signed with the same secret as the
  bearer tokens that `gpuc` uses, so the API surface is uniform.

### Client (`client/`)
* Pure-Python (`httpx` + `websockets`) - no native dependencies, so it runs
  unchanged on Windows, macOS, and Linux.
* `gpuc` is the CLI, `gpu_client.GpuClient` is the library for use in user
  scripts and notebooks.
* The client gets its API token from the web app's "API token" tab; the
  same token authenticates browser sessions and CLI calls.

### Secure transport
* **WireGuard** tunnel (kernel-level on Linux, NDIS driver on Windows,
  utun on macOS) terminates at the GPU host. The GPU server's TLS listener
  binds to `10.42.0.1`, so an attacker on the public Internet cannot even
  reach the port.
* **TLS** on top of WireGuard - belt-and-braces. Self-signed cert with
  cert pinning by default; switch to Let's Encrypt + Caddy if the GPU host
  has a public DNS name.
* **OAuth** for browser sessions (no passwords stored locally).
* **Email allowlist** for both Google and Microsoft - even if an attacker
  steals OAuth credentials of a personal account, they cannot sign in
  unless their email is on the list.
* **JWT** for API tokens, signed with `HS256` and the
  `GPU_SERVER_JWT_SECRET` shared between the web app and the GPU server.

## Data flow: submit a job from a Linux laptop

1. User runs `gpuc submit ./my_job -n exp1 -e train.py`.
2. Client tars the directory and `POST`s it as multipart to
   `https://10.42.0.1:8443/v1/jobs` with the JWT.
3. Traffic enters the WireGuard tunnel at the laptop's `wg0` interface and
   exits at the GPU host's `wg0` interface.
4. GPU server validates the JWT, extracts the bundle, allocates a GPU,
   runs `python train.py` with `CUDA_VISIBLE_DEVICES=0`, streams stdout to
   a buffer that any number of subscribed WebSocket clients receive.
5. `gpuc` opens the WebSocket and prints lines as they arrive. On exit, it
   prints the final status.
6. User downloads `output/model.pt` with `gpuc get <id> model.pt model.pt`.

## Data flow: run inference from the web UI

1. User signs in at `https://gpu.example.org` (Site A web app) with Google.
   Email is checked against `GPU_WEB_ALLOWED_GOOGLE_EMAILS`. A session JWT
   cookie is set.
2. User opens the **Models** tab, types a payload, clicks **Predict**.
3. Browser POSTs to `/api/v1/inference` (same origin, cookie sent).
4. Web backend validates the cookie JWT, copies the JWT into
   `Authorization: Bearer <jwt>`, and forwards the request to the GPU server
   over the WireGuard tunnel.
5. GPU server forwards the payload to the warm worker for the model and
   returns the result back through the proxy.
