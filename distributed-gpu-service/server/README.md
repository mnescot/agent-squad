# GPU server

The GPU server runs on the Windows host that owns the GPUs. It exposes the
job and inference API documented in [`../docs/api.md`](../docs/api.md).

## Install (Windows)

```powershell
# 1. Install Python 3.11+ from python.org and the matching CUDA driver from NVIDIA.
# 2. Clone the repo and install the server.
cd distributed-gpu-service\server
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[gpu]"

# 3. Configure
copy .env.example .env
# edit .env - set GPU_SERVER_JWT_SECRET to a long random value, point
# GPU_SERVER_HOST at your WireGuard interface IP, and choose a TLS cert.

# 4. Run interactively
gpu-server
```

To run as a Windows service, see
[`scripts/install-windows-service.ps1`](scripts/install-windows-service.ps1).

## Test the API

```bash
curl -k https://127.0.0.1:8443/v1/system/health
# {"status":"ok","version":"0.1.0"}
```

Use `gpuc` (the client) for everything else. See
[`../client/README.md`](../client/README.md) and
[`examples/example_job/`](examples/example_job/).
