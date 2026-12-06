#!/usr/bin/env bash
# Ubuntu 24.04. Requires a real DNS name and an existing trusted TLS certificate.
set -euo pipefail
umask 077
SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ $(uname -s) == Darwin ]]; then
  exec "${PYTHON_BIN:-python3}" "$SOURCE_DIR/deploy_remote.py" "$@"
fi
if [[ $EUID -ne 0 || $# -ne 4 ]]; then
  echo "Usage: sudo $0 DOMAIN TLS_FULLCHAIN TLS_PRIVATE_KEY SERVER_ENV_FILE" >&2
  exit 2
fi
PROXY=nginx
CREDENTIAL_SOURCE=-
if [[ $1 == --traefik ]]; then
  PROXY=traefik
  DOMAIN=$2
  ENV_SOURCE=$(realpath -- "$3")
  CREDENTIAL_SOURCE=$4
  CERT=
  KEY=
else
  DOMAIN=$1
  CERT=$(realpath -- "$2")
  KEY=$(realpath -- "$3")
  ENV_SOURCE=$(realpath -- "$4")
fi
if [[ ! "$DOMAIN" =~ ^[a-zA-Z0-9]([a-zA-Z0-9.-]*[a-zA-Z0-9])?$ || "$DOMAIN" != *.* ]]; then
  echo 'A DNS hostname is required.' >&2
  exit 2
fi
SOURCES=("$ENV_SOURCE")
if [[ $PROXY == nginx ]]; then SOURCES+=("$CERT" "$KEY"); fi
if [[ $CREDENTIAL_SOURCE != - ]]; then SOURCES+=("$CREDENTIAL_SOURCE"); fi
for source_file in "${SOURCES[@]}"; do
  [[ -f "$source_file" ]] || { echo "Missing file: $source_file" >&2; exit 2; }
done
# Do not source .env as shell code.
. /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 ]] || { echo 'Ubuntu 24.04 required.' >&2; exit 2; }
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=3 -o Acquire::http::Timeout=25 -o Acquire::https::Timeout=25 update
PACKAGES=(python3-venv ca-certificates openssl)
if [[ $PROXY == nginx ]]; then PACKAGES+=(nginx ufw); fi
apt-get -o Acquire::Retries=3 -o Acquire::http::Timeout=25 -o Acquire::https::Timeout=25 install -y "${PACKAGES[@]}"
if [[ $PROXY == nginx ]]; then
  openssl x509 -in "$CERT" -noout -checkend 86400 >/dev/null
  openssl x509 -in "$CERT" -noout -checkhost "$DOMAIN" >/dev/null
fi
id agentrunner >/dev/null 2>&1 || useradd --system --home /nonexistent --shell /usr/sbin/nologin agentrunner
install -d -o root -g root -m 0755 /opt/screen-agent
install -d -o root -g agentrunner -m 0750 /etc/screen-agent
for source_file in server.py chatgpt_auth.py configure_traefik.py bridge.py test_bridge.py requirements-server.lock; do
  install -o root -g root -m 0644 "$SOURCE_DIR/$source_file" "/opt/screen-agent/$source_file"
done
if [[ "$ENV_SOURCE" != /etc/screen-agent/.env ]]; then
  install -o root -g agentrunner -m 0640 "$ENV_SOURCE" /etc/screen-agent/.env
else
  chown root:agentrunner /etc/screen-agent/.env
  chmod 0640 /etc/screen-agent/.env
fi
(
  umask 022
  python3 -m venv /opt/screen-agent/.venv
  /opt/screen-agent/.venv/bin/python -m pip install --disable-pip-version-check --timeout 25 --retries 3 -r /opt/screen-agent/requirements-server.lock
)
# This tree contains code only, never credentials; the service must traverse it.
chmod -R go+rX /opt/screen-agent/.venv
cd /opt/screen-agent
install -d -o agentrunner -g agentrunner -m 0700 /var/lib/screen-agent
if [[ $CREDENTIAL_SOURCE != - ]]; then
  if [[ -e /var/lib/screen-agent/chatgpt.json ]]; then
    echo 'A VM ChatGPT session already exists. Omit --chatgpt-credentials to preserve its rotating tokens.' >&2
    exit 2
  fi
  # Assign the VM its own stable identity before importing laptop credentials.
  runuser -u agentrunner -- /opt/screen-agent/.venv/bin/python - <<'PY'
from pathlib import Path
import uuid
from chatgpt_auth import save_private
path = Path("/var/lib/screen-agent/chatgpt.host.json")
if not path.exists():
    save_private(path, {"ext_agent_host_id": "urn:uuid:" + str(uuid.uuid4())})
PY
  install -o agentrunner -g agentrunner -m 0600 "$CREDENTIAL_SOURCE" /var/lib/screen-agent/chatgpt.json
  runuser -u agentrunner -- /opt/screen-agent/.venv/bin/python - <<'PY'
from pathlib import Path
from chatgpt_auth import read_private, save_private, require_plan
path = Path("/var/lib/screen-agent/chatgpt.json")
record = read_private(path)
require_plan(record)
record.update(read_private(path.with_suffix(".host.json")))
save_private(path, record)
PY
fi
runuser -u agentrunner -- env AGENT_ENV_FILE=/etc/screen-agent/.env /opt/screen-agent/.venv/bin/python -c 'from server import Settings; Settings.load()'
install -o root -g root -m 0644 "$SOURCE_DIR/screen-agent.service" /etc/systemd/system/screen-agent.service
# Paths remain references so certificate renewals take effect after nginx reload.
# Reject nginx metacharacters before using paths in its config.
if [[ $PROXY == nginx ]]; then
if [[ "$CERT" == *[\"\;\{\}\$]* || "$KEY" == *[\"\;\{\}\$]* ]]; then
  echo 'Certificate paths contain unsupported characters.' >&2
  exit 2
fi
cat > /etc/nginx/conf.d/screen-agent.conf <<NGINX
limit_req_zone \$binary_remote_addr zone=screen_agent_requests:10m rate=2r/s;
limit_conn_zone \$binary_remote_addr zone=screen_agent_connections:10m;
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name $DOMAIN;
    ssl_certificate "$CERT";
    ssl_certificate_key "$KEY";
    ssl_protocols TLSv1.2 TLSv1.3;
    server_tokens off;
    client_max_body_size 540k;
    client_body_timeout 5s;
    client_header_timeout 5s;
    send_timeout 25s;
    keepalive_timeout 5s;
    limit_conn screen_agent_connections 4;
    limit_req zone=screen_agent_requests burst=4 nodelay;
    limit_req_status 429;
    access_log off;
    add_header Strict-Transport-Security "max-age=31536000" always;
    location ~ ^/(health|v1/screen)$ {
        proxy_pass http://127.0.0.1:8765;
        proxy_set_header Host \$host;
        proxy_set_header Connection "";
        proxy_http_version 1.1;
        proxy_request_buffering off;
        proxy_buffering off;
        proxy_connect_timeout 2s;
        proxy_send_timeout 5s;
        proxy_read_timeout 25s;
        proxy_next_upstream off;
    }
    location / { return 404; }
}
NGINX
nginx -t
# Preserve all active SSH listening ports before enabling the firewall.
mapfile -t SSH_PORTS < <(/usr/sbin/sshd -T | awk '$1 == "port" {print $2}')
[[ ${#SSH_PORTS[@]} -gt 0 ]] || { echo 'Unable to detect SSH port; firewall not changed.' >&2; exit 1; }
for ssh_port in "${SSH_PORTS[@]}"; do
  ufw limit "$ssh_port/tcp"
done
ufw limit 443/tcp
ufw deny 8765/tcp
ufw --force enable
fi
systemctl daemon-reload
systemctl enable --now screen-agent.service
systemctl restart screen-agent.service
if [[ $PROXY == nginx ]]; then
  systemctl enable --now nginx.service
  systemctl reload nginx.service
else
  # Existing shared VPS: preserve firewall policy and other Docker applications.
  # The backend binds only loopback; this route has its own rate/in-flight limits.
  python3 /opt/screen-agent/configure_traefik.py "$DOMAIN"
fi
for attempt in 0 1 2; do
  if runuser -u agentrunner -- /opt/screen-agent/.venv/bin/python /opt/screen-agent/test_bridge.py \
    --env /etc/screen-agent/.env --url http://127.0.0.1:8765 --allow-loopback; then
    echo "Service ready. Verify public TLS: python test_bridge.py --url https://$DOMAIN --env CLIENT_ENV_FILE"
    exit 0
  fi
  sleep "$((1 << attempt))"
done
echo 'Bridge verification failed; inspect journalctl -u screen-agent --no-pager.' >&2
exit 1
