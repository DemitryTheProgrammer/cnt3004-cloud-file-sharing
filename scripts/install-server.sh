#!/usr/bin/env bash
# Run the file-sharing server permanently on this machine (the Compute Engine VM).
#
# Installs a systemd service that starts the server at boot and restarts it if
# it crashes. Run it once, as your normal user (it uses sudo where needed):
#
#     bash scripts/install-server.sh
#
# Re-running it is safe; it rewrites the service and restarts the server.
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="$(pwd)"
SERVICE=fileshare
PORT_LINE=$(grep -E '^FS_PORT=' .env 2>/dev/null | head -1 || true)
PORT=$(echo "${PORT_LINE#FS_PORT=}" | awk '{print $1}')
PORT=${PORT:-5050}

if [[ $EUID -eq 0 ]]; then
  echo "Run this as your normal user, not root (it calls sudo itself)." >&2
  exit 1
fi

# 1. Python environment and .env
if [[ ! -x .venv/bin/python ]]; then
  echo "==> Creating the Python environment"
  bash scripts/setup.sh
fi
[[ -f .env ]] || cp .env.example .env
if ! grep -qE '^FS_HOST=0\.0\.0\.0([[:space:]]|$)' .env; then
  echo "WARNING: .env does not set FS_HOST=0.0.0.0, so clients on other machines may not be able to connect." >&2
fi

# 2. Make sure nothing else (e.g. a server started by hand) already holds the port
if ! systemctl is-active --quiet "$SERVICE" && ss -ltn "sport = :$PORT" | grep -q LISTEN; then
  echo "Port $PORT is already in use, probably by a server you started by hand." >&2
  echo "Stop it first (Ctrl+C in its window, or: pkill -f 'python -m server.server'), then re-run this script." >&2
  exit 1
fi

# 3. Install and start the service
echo "==> Installing the $SERVICE service (runs as $USER from $REPO)"
sudo tee "/etc/systemd/system/$SERVICE.service" >/dev/null <<UNIT
[Unit]
Description=CNT3004 central file-sharing server
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$REPO
ExecStart=$REPO/.venv/bin/python -m server.server
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE" >/dev/null
sudo systemctl restart "$SERVICE"
sleep 2

if systemctl is-active --quiet "$SERVICE"; then
  echo "==> The server is running on port $PORT and will start automatically at boot."
else
  echo "The service failed to start. Recent log lines:" >&2
  sudo journalctl -u "$SERVICE" -n 20 --no-pager >&2
  exit 1
fi
.venv/bin/python -m server.auth list | grep -q '(no users)' && \
  echo "NOTE: no user accounts yet. Add one with: .venv/bin/python -m server.auth add <username>"
echo "Logs:    sudo journalctl -u $SERVICE -f"
echo "Update:  bash scripts/update-server.sh"
