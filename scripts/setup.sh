#!/usr/bin/env bash
# Create a virtual environment, install dependencies, and prepare local config.
# Usage: scripts/setup.sh [--dev]
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
"$PYTHON" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip
if [[ "${1:-}" == "--dev" ]]; then
  pip install -r requirements-dev.txt
else
  pip install -r requirements.txt
fi

[[ -f .env ]] || { cp .env.example .env; echo "created .env from .env.example; edit it before running"; }
mkdir -p storage results/raw test_files

echo
echo "Setup complete. Next steps:"
echo "  source .venv/bin/activate"
echo "  python -m server.auth add <username>     # create an account"
echo "  python -m server.server                  # start the server"
