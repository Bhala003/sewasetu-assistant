#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ ! -f .env.production ]]; then
  echo "Missing $ROOT_DIR/.env.production; copy the VPS production environment file here first." >&2
  exit 1
fi

if [[ -n "$(git status --porcelain)" ]]; then
  echo "Git checkout has local changes. Review or preserve them before deploying." >&2
  git status --short >&2
  exit 1
fi

branch="$(git branch --show-current)"
if [[ -z "$branch" ]]; then
  echo "Could not determine the current Git branch." >&2
  exit 1
fi

compose=(
  docker compose -p sewasetu
  --env-file "$ROOT_DIR/.env.production"
  -f "$ROOT_DIR/docker-compose.yml"
  -f "$ROOT_DIR/docker-compose.prod.yml"
  -f "$ROOT_DIR/docker-compose.host-proxy.yml"
)

GIT_SSH_COMMAND='ssh -i /root/.ssh/sewasetu_assistant_readonly -o IdentitiesOnly=yes' \
  git pull --ff-only origin "$branch"
"${compose[@]}" config --quiet
"${compose[@]}" build app scheduler smsgw mcp-citizen mcp-officer
"${compose[@]}" up -d db app scheduler smsgw mcp-citizen mcp-officer
"${compose[@]}" ps
