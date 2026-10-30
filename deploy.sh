#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT="sewasetu"
BACKUP_DIR="${SEWASETU_BACKUP_DIR:-/var/backups/sewasetu}"
SERVICES=(db app scheduler smsgw mcp-citizen mcp-officer)

for command in docker curl; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "Required command not found: $command" >&2
    exit 1
  }
done

[[ -s "$ROOT_DIR/.env.production" ]] || {
  echo "Missing $ROOT_DIR/.env.production; copy the VPS production environment file here first." >&2
  exit 1
}

compose=(
  docker compose -p "$PROJECT"
  --env-file "$ROOT_DIR/.env.production"
  -f "$ROOT_DIR/docker-compose.yml"
  -f "$ROOT_DIR/docker-compose.prod.yml"
  -f "$ROOT_DIR/docker-compose.host-proxy.yml"
)

compose() { "${compose[@]}" "$@"; }

backup_tmp=""
cleanup() {
  if [[ -n "$backup_tmp" && -e "$backup_tmp" ]]; then
    rm -f -- "$backup_tmp"
  fi
}
trap cleanup EXIT

echo "Validating production Compose configuration..."
compose config --quiet

if docker volume inspect "${PROJECT}_pgdata" >/dev/null 2>&1; then
  echo "Existing PostgreSQL volume found; ensuring the database is running for a pre-deploy backup..."
  compose up -d db
  ready=false
  for _ in {1..60}; do
    if compose exec -T db sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; then
      ready=true
      break
    fi
    sleep 2
  done
  [[ "$ready" == true ]] || {
    echo "PostgreSQL did not become ready; stopping before changing application services." >&2
    exit 1
  }

  install -d -m 0700 "$BACKUP_DIR"
  timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
  backup_tmp="$BACKUP_DIR/.${PROJECT}-${timestamp}-$$.dump.tmp"
  backup_file="$BACKUP_DIR/${PROJECT}-${timestamp}-$$.dump"
  compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$backup_tmp"
  [[ -s "$backup_tmp" ]] || {
    rm -f -- "$backup_tmp"
    echo "Database dump is empty; stopping before deployment." >&2
    exit 1
  }
  chmod 0600 "$backup_tmp"
  mv -- "$backup_tmp" "$backup_file"
  backup_tmp=""
  echo "Database backup saved to $backup_file"
else
  echo "No existing PostgreSQL volume found; skipping database backup for this first deployment."
fi

echo "Ensuring PostgreSQL is running before database migrations..."
compose up -d db
db_ready=false
for _ in {1..60}; do
  if compose exec -T db sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; then
    db_ready=true
    break
  fi
  sleep 2
done
[[ "$db_ready" == true ]] || {
  echo "PostgreSQL did not become ready; stopping before applying migrations." >&2
  exit 1
}

echo "Building application images..."
compose build app scheduler smsgw mcp-citizen mcp-officer

echo "Applying additive database migrations..."
for migration in "$ROOT_DIR"/app/migrations/*.sql; do
  [[ -f "$migration" ]] || continue
  echo "Applying $(basename "$migration")..."
  compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
    < "$migration"
done

echo "Starting app services (host Nginx remains the public proxy; Caddy is not started)..."
compose up -d "${SERVICES[@]}"

wait_http_200() {
  local label="$1" url="$2" code=""
  for _ in {1..30}; do
    code="$(curl --silent --show-error --output /dev/null --write-out '%{http_code}' --max-time 5 "$url" 2>/dev/null || true)"
    if [[ "$code" == 200 ]]; then
      echo "$label: HTTP 200"
      return 0
    fi
    sleep 2
  done
  echo "$label did not return HTTP 200 (last status: ${code:-no response})." >&2
  compose ps >&2
  return 1
}

wait_http_200 "Portal" "http://127.0.0.1:18000/"
wait_http_200 "Evaluation dashboard" "http://127.0.0.1:18000/eval-dashboard"
wait_http_200 "Citizen MCP metadata" "http://127.0.0.1:18001/.well-known/oauth-protected-resource/mcp"
wait_http_200 "Officer MCP metadata" "http://127.0.0.1:18002/.well-known/oauth-protected-resource/mcp"

for service in "${SERVICES[@]}"; do
  container_id="$(compose ps -q "$service")"
  [[ -n "$container_id" ]] || {
    echo "Container for service '$service' was not created." >&2
    exit 1
  }
  policy="$(docker inspect --format '{{.HostConfig.RestartPolicy.Name}}' "$container_id")"
  [[ "$policy" == "unless-stopped" ]] || {
    echo "Unexpected restart policy for '$service': $policy" >&2
    exit 1
  }
done

echo "All core services use restart=unless-stopped. Current service status:"
compose ps
echo "Deployment completed. Verify the public HTTPS endpoints from outside the VPS."
