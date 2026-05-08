# Security and the WireGuard tunnel

The system uses defense in depth: a private VPN tunnel under TLS under
OAuth+allowlist authentication.

## Threat model

* Attackers on the public Internet cannot reach the GPU server's API port
  because WireGuard drops every packet that does not match a peer's
  pre-shared public key.
* Attackers who somehow get on the WireGuard network still cannot use the
  API because they do not have a valid JWT signed by the shared secret.
* Attackers who steal a Google or Microsoft account that is not on the
  allowlist cannot sign in because the web app refuses unknown emails.
* The GPU server runs untrusted code (uploaded jobs) - it is not a security
  boundary against the user submitting the job. Run the server in an
  account that does not have admin privileges and ideally in a Windows
  Sandbox or a separate machine. See "Hardening" below.

## Step 1 - WireGuard tunnel

WireGuard is open source (GPL-2.0), kernel-level on Linux, and ships
official apps for Windows and macOS. It uses Curve25519 for keys,
ChaCha20-Poly1305 for data, and BLAKE2s for MACs.

### Generate keys (do this once per peer)

```bash
# On Linux/macOS:
wg genkey | tee priv.key | wg pubkey > pub.key
chmod 600 priv.key

# On Windows: use the WireGuard GUI to "Add empty tunnel...", which
# generates a key pair automatically.
```

### Server config (Site B - GPU host)

Copy [`infra/wireguard/server.conf.example`](../infra/wireguard/server.conf.example),
fill in the keys, and import it via the Windows WireGuard app
(C:\Program Files\WireGuard). Open UDP/51820 on the host's firewall and
forward it on the site's router.

If you do not have a static IP at Site B, use a free dynamic-DNS provider
(DuckDNS is open source) and put the hostname in the client `Endpoint`.

### Client config (Site A - per device)

Copy [`infra/wireguard/client.conf.example`](../infra/wireguard/client.conf.example),
fill in the keys, and import:

* Linux: `sudo cp gpu-tunnel.conf /etc/wireguard/ && sudo wg-quick up gpu-tunnel`
* macOS: open the WireGuard app from the App Store, **Import tunnel from file**.
* Windows: open WireGuard for Windows, **Add Tunnel > Import from file**.

Verify connectivity:

```bash
ping 10.42.0.1
```

## Step 2 - TLS on top of WireGuard

Even though traffic is already encrypted by WireGuard, the GPU server
terminates TLS so that the API behaves identically whether or not a tunnel
is in front of it. This also lets you front it with nginx/Caddy later.

### Self-signed cert (default)

```bash
cd distributed-gpu-service/infra/tls
./generate.sh 10.42.0.1
```

Ship `gpu-server.crt` to every client and to the web app host. Each client
config (`~/.gpuc/config.toml`) sets `ca_bundle = "/path/to/gpu-server.crt"`,
which pins the cert. The web app sets `GPU_WEB_GPU_SERVER_CA_BUNDLE`.

### Let's Encrypt (alternative, if Site B has a DNS name)

Use Caddy (open source, Apache-2.0). See
[`infra/Caddyfile.example`](../infra/Caddyfile.example) - point Caddy at
the GPU server's plaintext port and let it manage the certificate. Clients
no longer need a `ca_bundle` setting.

## Step 3 - JWT secret

Generate one strong random secret and use it on the GPU server *and* the
web app:

```bash
python -c "import secrets;print(secrets.token_urlsafe(48))"
```

Set it as both `GPU_SERVER_JWT_SECRET` (GPU server `.env`) and
`GPU_WEB_GPU_SERVER_JWT_SECRET` (web app `.env`). The values must match
byte for byte.

If a token is leaked, rotate the secret - all existing tokens become
invalid immediately.

## Step 4 - OAuth setup

### Google (personal Gmail accounts)

1. Go to <https://console.cloud.google.com/>, create a project.
2. **APIs & Services > Credentials > Create credentials > OAuth client ID**.
   Choose **Web application**.
3. Authorized redirect URIs:
   `https://gpu.example.org/auth/callback/google` (replace with your
   web app's public URL).
4. Copy the client ID and secret into the web app `.env`:

   ```
   GPU_WEB_GOOGLE_CLIENT_ID=...
   GPU_WEB_GOOGLE_CLIENT_SECRET=...
   ```
5. Add the personal Gmail addresses you want to authorize to
   `GPU_WEB_ALLOWED_GOOGLE_EMAILS=alice@gmail.com,bob@gmail.com`.

### Microsoft (personal MSA - outlook.com / hotmail.com / live.com)

1. Go to <https://portal.azure.com/> > **Microsoft Entra ID** >
   **App registrations** > **New registration**.
2. Set **Supported account types** to **Personal Microsoft accounts only**.
   This restricts sign-ins to consumer MSAs and matches the
   ``consumers/v2.0`` endpoint the web app uses.
3. Redirect URI (Web): `https://gpu.example.org/auth/callback/microsoft`.
4. Once created, **Certificates & secrets > New client secret**. Copy the
   value (you can only see it once).
5. Set in the web app `.env`:

   ```
   GPU_WEB_MICROSOFT_CLIENT_ID=...
   GPU_WEB_MICROSOFT_CLIENT_SECRET=...
   ```
6. Add personal Microsoft email addresses to
   `GPU_WEB_ALLOWED_MICROSOFT_EMAILS`.

## Hardening checklist

* Run the GPU server under a dedicated Windows local user (not an
  administrator). The user only needs read/write access to the workspace
  and models directories.
* Keep the GPU server's listener bound to the WireGuard interface IP, not
  `0.0.0.0`. Verify with `netstat -ano | findstr :8443`.
* Set `GPU_SERVER_ALLOW_INSTALL_REQUIREMENTS=false` if you want to refuse
  arbitrary `pip install` from job bundles. Pre-build a venv with the
  dependencies you allow and have job scripts use it directly.
* Set `GPU_SERVER_DEFAULT_JOB_TIMEOUT_SECONDS` to bound runaway jobs.
* Review `GPU_WEB_ALLOWED_*_EMAILS` whenever team membership changes.
* Front the web app with Caddy (see `infra/Caddyfile.example`) for HTTPS
  + HSTS + CSP headers.
* Audit `gpu-server.{out,err}.log` regularly - every job submission, GPU
  allocation, and OAuth decision is logged.
