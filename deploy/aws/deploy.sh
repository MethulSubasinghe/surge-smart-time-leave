#!/usr/bin/env bash
# Deploy a commit to the EC2 server: deploy/aws/deploy.sh [branch or commit], by default the one checked out.
# Works from any network. If it cannot connect: aws login --profile surge
set -euo pipefail
cd "$(dirname "$0")/../.."
ref=${1:-HEAD}
commit=$(git rev-parse --short "$ref^{commit}")
# Only released work goes live: Sprint 2 stays off the server until it is merged to main.
git merge-base --is-ancestor "$commit" origin/main || { echo "Refusing: $commit is not in origin/main." >&2; exit 1; }
[ -z "$(git status --porcelain)" ] || echo "Note: uncommitted changes are not deployed."

echo "Deploying $ref ($commit)"
git archive "$commit" | ssh surge-aws 'rm -rf /opt/surge/src.new && mkdir /opt/surge/src.new && tar -x -C /opt/surge/src.new'
status=0
# One function: bash reads all of it before running, so a dropped connection cannot cut the rollback off.
ssh surge-aws 'bash -s' <<'REMOTE' || status=$?
deploy() {
  cd /opt/surge || exit 1
  exec >deploy.log 2>&1 </dev/null
  rm -rf src && mv src.new src && cp src/deploy/aws/docker-compose.yml . || exit 1
  if docker compose build -q app && docker compose up -d app && healthy; then
    docker tag surge-prod:latest surge-prod:previous  # the last version known to work
    docker image prune -f
    echo "Healthy."
    exit 0
  fi
  docker compose logs --tail 30 app
  docker tag surge-prod:previous surge-prod:latest && docker compose up -d --no-build app && healthy \
    && echo "FAILED: the new version did not start; the previous one is running again." \
    || echo "FAILED: the new version did not start, and neither did the previous one."
  exit 1
}
healthy() {
  for _ in $(seq 1 30); do
    curl -fsS http://127.0.0.1:8095/api/health >/dev/null 2>&1 && return 0
    sleep 2
  done
  return 1
}
deploy
REMOTE
ssh surge-aws 'tail -n 35 /opt/surge/deploy.log'
[ "$status" = 0 ] || exit "$status"
curl -fsS -m 15 https://app.nutechsolutions.online/api/health >/dev/null
echo "Live: $commit at https://app.nutechsolutions.online"
