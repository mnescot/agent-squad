# Client setup (Windows / macOS / Linux)

The client is pure Python, installs the same way on every OS. The Windows
GPU host can also run the client.

## Prerequisites

* Python 3.10+ on the client PC.
* WireGuard installed and configured to peer with the GPU host (see
  [`security.md`](security.md)).

## Install

```bash
git clone <repo-url>
cd distributed-gpu-service/client
python -m venv .venv

# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

pip install -e .
```

## Configure

You need two pieces of information:

1. The GPU server URL (for example `https://10.42.0.1:8443`).
2. A JWT API token. Get it from the web app: sign in, open the **API
   token** tab, copy the value.

Create `~/.gpuc/config.toml` (or `%USERPROFILE%\.gpuc\config.toml` on
Windows):

```toml
server_url = "https://10.42.0.1:8443"
token      = "<paste JWT here>"
ca_bundle  = "/absolute/path/to/gpu-server.crt"
verify_tls = true
```

Alternatively, set environment variables `GPUC_SERVER_URL` and
`GPUC_TOKEN`, or pass `--server` and `--token` on every command.

## Smoke test

```bash
gpuc health
gpuc gpus
```

## Submit the bundled example

```bash
cd distributed-gpu-service
gpuc submit server/examples/example_job \
    -n demo -e train.py \
    --arg --steps --arg 100
```

`gpuc` follows the logs in real time. When the job ends, list jobs and
download the trained model:

```bash
gpuc jobs
gpuc get <job-id> model.pt ./model.pt
```

## Use from Python

```python
from gpu_client import GpuClient
from gpu_client.config import ClientConfig

cfg = ClientConfig.load()
with GpuClient(cfg) as c:
    job = c.submit_job(
        "./my_training_dir",
        {
            "name": "exp-1",
            "entrypoint": "train.py",
            "gpus": 1,
            "args": ["--epochs", "10"],
        },
        follow=True,
    )
    print("done:", job)
```

## Using the GPU server's Windows host as a client

Install `gpuc` exactly the same way inside a venv on the Windows host.
Set `server_url = "https://127.0.0.1:8443"` (no tunnel needed for local
access) and the same JWT/CA bundle.
