#!/usr/bin/env bash
# Generate a self-signed TLS cert for the GPU server's WireGuard IP.
#
# Usage:  ./generate.sh 10.42.0.1
#
# Output: gpu-server.crt (distribute to clients), gpu-server.key (keep on
# the server only).
#
# Clients pin this cert via the ``ca_bundle`` setting in ~/.gpuc/config.toml.
# The web backend pins it via GPU_WEB_GPU_SERVER_CA_BUNDLE.

set -euo pipefail

if [[ $# -lt 1 ]]; then
    echo "usage: $0 <gpu-server-ip-or-hostname> [days]" >&2
    exit 2
fi

NAME="$1"
DAYS="${2:-3650}"
DIR="$(cd "$(dirname "$0")" && pwd)"

cat > "$DIR/openssl.cnf" <<EOF
[req]
prompt = no
distinguished_name = dn
req_extensions = v3
[dn]
CN = ${NAME}
[v3]
subjectAltName = @alt
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
[alt]
$( if [[ $NAME =~ ^[0-9.]+$ ]]; then echo "IP.1 = ${NAME}"; else echo "DNS.1 = ${NAME}"; fi )
EOF

openssl req -x509 -newkey rsa:4096 -nodes \
    -keyout "$DIR/gpu-server.key" \
    -out "$DIR/gpu-server.crt" \
    -days "$DAYS" \
    -config "$DIR/openssl.cnf" \
    -extensions v3

chmod 600 "$DIR/gpu-server.key"
echo "Wrote $DIR/gpu-server.{crt,key}"
echo "Distribute gpu-server.crt to every client and the web app host."
