# Web app setup

The web app can run at one or both locations. Each instance:

* serves the dashboard on port 8080 (front it with Caddy/nginx for HTTPS),
* signs users in with personal Google or Microsoft accounts on the
  allowlist,
* proxies `/api/v1/*` to the GPU server over the WireGuard tunnel.

## Prerequisites

* Python 3.11+.
* WireGuard configured so this host can reach the GPU server (`ping 10.42.0.1`).
* The GPU server's TLS cert (`gpu-server.crt`) copied to this host.
* Registered OAuth apps - see [`security.md`](security.md) "Step 4 - OAuth
  setup".
* (Recommended) Caddy or nginx for HTTPS.

## Install

```bash
git clone <repo-url>
cd distributed-gpu-service/web/backend
python -m venv .venv
source .venv/bin/activate         # PowerShell: .venv\Scripts\Activate.ps1
pip install -e .
```

## Configure

```bash
cp .env.example .env
$EDITOR .env
```

Required values:

| Key                                | Notes                                              |
|------------------------------------|----------------------------------------------------|
| `GPU_WEB_PUBLIC_BASE_URL`          | The HTTPS URL where users reach the dashboard.     |
| `GPU_WEB_SESSION_SECRET`           | `python -c "import secrets;print(secrets.token_urlsafe(48))"` |
| `GPU_WEB_GPU_SERVER_JWT_SECRET`    | **Must match** `GPU_SERVER_JWT_SECRET`.            |
| `GPU_WEB_GPU_SERVER_URL`           | `https://10.42.0.1:8443`                           |
| `GPU_WEB_GPU_SERVER_CA_BUNDLE`     | Absolute path to `gpu-server.crt`.                 |
| `GPU_WEB_GOOGLE_CLIENT_ID/SECRET`  | From Google Cloud Console.                         |
| `GPU_WEB_MICROSOFT_CLIENT_ID/SECRET` | From Azure portal.                               |
| `GPU_WEB_ALLOWED_GOOGLE_EMAILS`    | Comma-separated allowlist.                         |
| `GPU_WEB_ALLOWED_MICROSOFT_EMAILS` | Comma-separated allowlist.                         |

## Run

```bash
gpu-web
```

Open `http://<host>:8080/` (use Caddy in front for HTTPS in production).

## Linux service install

```bash
sudo useradd -r -s /usr/sbin/nologin gpuweb
sudo mkdir /opt/gpu-web
sudo cp -r distributed-gpu-service/web /opt/gpu-web/
cd /opt/gpu-web/web/backend
sudo python3 -m venv /opt/gpu-web/.venv
sudo /opt/gpu-web/.venv/bin/pip install -e .
sudo cp .env /opt/gpu-web/.env
sudo chown -R gpuweb:gpuweb /opt/gpu-web

sudo cp distributed-gpu-service/infra/systemd/gpu-web.service /etc/systemd/system/
sudo systemctl enable --now gpu-web
sudo systemctl status gpu-web
```

## Caddy reverse proxy

```bash
sudo apt install caddy   # or follow https://caddyserver.com/docs/install
sudo cp distributed-gpu-service/infra/Caddyfile.example /etc/caddy/Caddyfile
# edit hostname and run
sudo systemctl reload caddy
```

## First sign-in

1. Open `https://gpu.example.org/` in a browser.
2. Click "Sign in with Google" or "Sign in with Microsoft".
3. After redirect, you land on the dashboard.
4. Open **API token**, copy the JWT, paste it into your client config
   (`~/.gpuc/config.toml`).
