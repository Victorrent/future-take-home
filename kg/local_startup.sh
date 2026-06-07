#!/usr/bin/env bash
# One-command local startup. Runs from any folder (cd's to its own dir).
#
#   ./local_startup.sh            hermetic demo — in-memory graph, mock auth, no keys (recommended)
#   ./local_startup.sh --docker   full stack — Neo4j + API + UI via docker compose (.env auto-seeded)
#
# Either way the dashboard is at http://localhost:8000.
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required and was not found on PATH." >&2
  echo "Install:  curl -LsSf https://astral.sh/uv/install.sh | sh   (see https://docs.astral.sh/uv/)" >&2
  exit 1
fi

if [[ "${1:-}" == "--docker" ]]; then
  command -v docker >/dev/null 2>&1 || { echo "docker is required for --docker (omit it for the no-Docker demo)." >&2; exit 1; }
  [ -f .env ] || cp .env.example .env
  exec docker compose up
fi

echo "Starting the hermetic demo (in-memory graph · mock auth · deterministic generator · no keys)…"
echo "→ http://localhost:8000"
exec uv run uvicorn api.main:app --reload
