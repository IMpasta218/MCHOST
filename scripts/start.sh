#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if ! command -v python3 >/dev/null 2>&1; then
  echo "[MCHOST] Error: python3 is required." >&2
  exit 1
fi

if ! command -v java >/dev/null 2>&1; then
  echo "[MCHOST] Warning: java was not found. Install Java 21 to launch Minecraft servers." >&2
fi

export MCHOST_PORT="${MCHOST_PORT:-8080}"
export MCHOST_HOST="${MCHOST_HOST:-0.0.0.0}"

exec python3 -m mchost
