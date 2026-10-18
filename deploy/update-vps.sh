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

GIT_SSH_COMMAND='ssh -i /root/.ssh/sewasetu_assistant_readonly -o IdentitiesOnly=yes' \
  git pull --ff-only origin "$branch"
exec "$ROOT_DIR/deploy.sh"
