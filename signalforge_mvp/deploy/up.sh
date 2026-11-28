#!/usr/bin/env bash
# Bring up the SignalForge stack on a VM with HTTPS. Run from anywhere:
#   bash deploy/up.sh
set -euo pipefail

cd "$(dirname "$0")/.."  # -> signalforge_mvp/

if [ ! -f deploy/.env ]; then
  echo "Missing deploy/.env — copy deploy/.env.vm.example to deploy/.env and fill it in." >&2
  exit 1
fi

# Caddy needs a bcrypt hash of the dashboard password. Read that one value with
# sed instead of sourcing the file, so nothing in it is shell-expanded.
password=$(sed -n 's/^SF_DASHBOARD_PASSWORD=//p' deploy/.env | tail -n 1)
password=${password%\"}; password=${password#\"}
password=${password%\'}; password=${password#\'}
if [ -z "$password" ]; then
  echo "Set SF_DASHBOARD_PASSWORD in deploy/.env (the dashboard login)." >&2
  exit 1
fi
SF_DASHBOARD_PASSWORD_HASH=$(docker run --rm caddy:2.8-alpine caddy hash-password --plaintext "$password")
export SF_DASHBOARD_PASSWORD_HASH

docker compose --env-file deploy/.env \
  -f docker-compose.yml -f deploy/docker-compose.vm.yml \
  up -d --build

echo
echo "Up. Caddy is fetching a certificate for SF_DOMAIN (first run takes ~30s)."
echo "Then open https://<SF_DOMAIN> and log in as SF_DASHBOARD_USER (see deploy/.env)."
