#!/usr/bin/env bash
# Update the central server on the VM to the latest main and restart it.
#
#     bash scripts/update-server.sh
#
# User accounts (users.json), uploaded files (storage/) and .env are not in git,
# so updating never touches them.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> Pulling the latest code"
git pull --ff-only
echo "==> Installing dependencies"
.venv/bin/pip install -q -r requirements.txt
echo "==> Restarting the server"
sudo systemctl restart fileshare
sleep 2
if systemctl is-active --quiet fileshare; then
  echo "==> Updated to $(git log -1 --format='%h %s') and running."
else
  echo "The server failed to start after the update. Recent log lines:" >&2
  sudo journalctl -u fileshare -n 20 --no-pager >&2
  exit 1
fi
