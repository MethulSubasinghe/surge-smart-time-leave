#!/usr/bin/env bash
# Deploy the last commit of a branch to the EC2 server: deploy/aws/deploy.sh [branch]
# Works from any network. If it cannot connect: aws login --profile surge
set -euo pipefail
cd "$(dirname "$0")/../.."
ref=${1:-sprint-1-plan}
commit=$(git rev-parse --short "$ref")
[ -z "$(git status --porcelain)" ] || echo "Note: uncommitted changes are not deployed."

echo "Deploying $ref ($commit)"
git archive "$ref" | ssh surge-aws 'rm -rf /opt/surge/src.new && mkdir /opt/surge/src.new && tar -x -C /opt/surge/src.new'
ssh surge-aws 'bash -s' <<'REMOTE'
set -euo pipefail
cd /opt/surge
rm -rf src && mv src.new src
docker tag surge-prod:latest surge-prod:previous
docker compose build -q app </dev/null
docker compose up -d app </dev/null
for _ in $(seq 1 30); do
  curl -fsS http://127.0.0.1:8095/api/health >/dev/null 2>&1 && { docker image prune -f >/dev/null; echo "Healthy."; exit 0; }
  sleep 2
done
echo "New version is unhealthy; going back to the previous one." >&2
docker compose logs --tail 30 app >&2 </dev/null
docker tag surge-prod:previous surge-prod:latest
docker compose up -d --no-build app </dev/null
exit 1
REMOTE
curl -fsS -m 15 https://app.nutechsolutions.online/api/health >/dev/null
echo "Live: $commit at https://app.nutechsolutions.online"
