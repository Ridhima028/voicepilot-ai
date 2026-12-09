#!/usr/bin/env bash
# =============================================================================
# Deploys VoicePilot on the VM. Run ON the VM:
#   - automatically by GitHub Actions (piped over SSH after tests pass), or
#   - by hand:                 bash voicepilot-ai/deploy/deploy.sh
#   - to roll back to a commit: DEPLOY_REF=<commit-sha> bash voicepilot-ai/deploy/deploy.sh
#
# Steps: update the code -> rebuild & restart containers -> wait until the API
# is healthy -> run database migrations -> clean up old images.
# Stops at the first error (set -e), so a broken deploy never half-continues.
# =============================================================================
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/voicepilot}"
DEPLOY_REF="${DEPLOY_REF:-}"

cd "$APP_DIR"

if [ -n "$DEPLOY_REF" ]; then
  echo "==> Rolling back to $DEPLOY_REF"
  git fetch --prune origin
  git checkout --detach "$DEPLOY_REF"
else
  echo "==> Updating to the latest main"
  git fetch --prune origin
  git checkout main
  git pull --ff-only origin main
fi
echo "    now at $(git log -1 --format='%h %s')"

cd voicepilot-ai
if [ ! -f .env.prod ]; then
  echo "ERROR: $APP_DIR/voicepilot-ai/.env.prod is missing (copy .env.prod.example and fill it in)." >&2
  exit 1
fi

compose() {
  docker compose --env-file .env.prod -f docker-compose.prod.yml "$@"
}

echo "==> Building images and starting containers"
compose up -d --build --remove-orphans

echo "==> Waiting for the API to report healthy"
status="unknown"
for _ in $(seq 1 60); do
  status=$(docker inspect --format '{{.State.Health.Status}}' "$(compose ps -q backend)" 2>/dev/null || echo "starting")
  [ "$status" = "healthy" ] && break
  sleep 5
done
if [ "$status" != "healthy" ]; then
  echo "ERROR: backend is '$status' after 5 minutes. Last log lines:" >&2
  compose logs --tail 80 backend >&2
  exit 1
fi

echo "==> Running database migrations"
compose exec -T backend python -m scripts.migrate

echo "==> Removing unused images"
docker image prune -f >/dev/null

echo "==> Deployed $(git rev-parse --short HEAD)"
compose ps
