#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

HOST="${KVM_WEB_HOST:-0.0.0.0}"
PORT="${KVM_WEB_PORT:-8000}"

if [ -d ".venv" ]; then
  source .venv/bin/activate
fi

echo "Menjalankan HaluBox (Simple KVM Web-Based Manager) di http://${HOST}:${PORT}"
exec uvicorn backend.main:app --host "$HOST" --port "$PORT"
