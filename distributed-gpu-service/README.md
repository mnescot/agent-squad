# Distributed GPU Service

A self-hostable service that lets clients on Windows, macOS, and Linux PCs at one
location use the GPUs of a Windows PC at another location for machine learning
training and inference. Includes a web app for management and monitoring at both
locations, with sign-in via select personal Microsoft or Google accounts. The
link between sites runs over the public Internet inside a WireGuard tunnel with
mutual TLS on top.

Everything is free and open source.

## Components

| Path                | What it is                                                    |
|---------------------|---------------------------------------------------------------|
| `server/`           | GPU host service (Windows, exposes jobs + inference API).     |
| `client/`           | Cross-platform Python client library and `gpuc` CLI.          |
| `web/backend/`      | FastAPI web backend with OAuth (Microsoft + Google).          |
| `web/frontend/`     | Vanilla-JS dashboard served by the backend.                   |
| `infra/wireguard/`  | WireGuard configuration templates.                            |
| `infra/tls/`        | Self-signed TLS certificate generation.                       |
| `infra/systemd/`    | Sample unit files for Linux web-app deployment.               |
| `docs/`             | Setup, security, and API documentation.                       |

## High-level architecture

```
  Site A (any OS clients)               public Internet              Site B (Windows + GPUs)
  ----------------------                ----------------              -----------------------
  +-------------------+                                                +----------------------+
  | Web app (FastAPI) |  <--- OAuth (Google / Microsoft) --->          | Web app (FastAPI)    |
  | + browser UI      |                                                | + browser UI         |
  +---------+---------+                                                +-----------+----------+
            |                                                                      |
            |  HTTPS (TLS, JWT)                                  HTTPS (TLS, JWT)  |
            v                                                                      v
  +-------------------+        +----------------------+         +----------------------+
  | gpuc / Python lib | ====== | WireGuard VPN tunnel | ======> | GPU server (FastAPI) |
  +-------------------+        +----------------------+         | + PyTorch + CUDA     |
                                                                +----------------------+
```

* The Windows GPU host runs the **GPU server** as a Windows service.
* Clients (Win/Mac/Linux) use **`gpuc`** or the Python library to submit jobs
  and run inference. The Windows GPU host can also act as a client.
* A **web app** is deployed at each location; users sign in with a personal
  Microsoft or Google account that is on the allowlist, and use the dashboard
  to submit jobs, watch logs, and download artifacts.
* The **WireGuard tunnel** carries all client/web ↔ GPU-server traffic; the
  GPU server's TLS listener is bound to the WireGuard interface only.

## Quick start

1. Read [`docs/architecture.md`](docs/architecture.md) for the full picture.
2. Set up the WireGuard tunnel: [`docs/security.md`](docs/security.md).
3. Install the GPU server on the Windows host:
   [`docs/server-setup.md`](docs/server-setup.md).
4. Install the web app at one or both locations:
   [`docs/web-setup.md`](docs/web-setup.md).
5. Install the client on each user PC:
   [`docs/client-setup.md`](docs/client-setup.md).

## License

Same license as the parent repository. All third-party dependencies are free
and open source.
