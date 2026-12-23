#!/usr/bin/env bash
# Deploy reg-hunt to one Linux server with k3s (a small Kubernetes).
#
# Usage, from the repo root, in Git Bash:
#   deploy/aws/deploy.sh ubuntu@<server-ip> path/to/key.pem
#
# Safe to run again: each step skips work that is already done.
# The server needs: Ubuntu, an x86_64 CPU (images are built on this PC), 4 GB RAM,
# 30 GB disk, and ports 22 and 80 open to your IP only.
# To send the Anthropic key for paid hunts, add SEND_API_KEY=1 before the command.
set -euo pipefail

host=${1:?usage: deploy/aws/deploy.sh user@host [key.pem]}
key=${2:-}
ssh_cmd=(ssh -o StrictHostKeyChecking=accept-new)
[ -n "$key" ] && ssh_cmd+=(-i "$key")
remote() { "${ssh_cmd[@]}" "$host" "$@"; }
kubectl() { echo "sudo kubectl $*"; }

cd "$(dirname "$0")/../.."

echo "== 1. Install k3s (first time only)"
remote 'command -v k3s >/dev/null || curl -sfL https://get.k3s.io | sh -'

echo "== 2. Copy the dataset and the eval runs (small)"
tar -czf - data/dataset runs | remote \
  'sudo mkdir -p /srv/reg-hunt/data/hunter && sudo tar -xzf - -C /srv/reg-hunt && sudo chown -R 10001:10001 /srv/reg-hunt'

echo "== 3. Build the images here and load them into k3s"
docker compose -f deploy/compose.yaml build
docker save reg-hunt/hunter:local reg-hunt/knowledge:local reg-hunt/dashboard:local | gzip | remote 'gunzip | sudo ctr images import -'

echo "== 4. Apply the Kubernetes files"
tar -czf - deploy/k8s | remote \
  "sudo rm -rf /srv/reg-hunt/k8s && sudo mkdir -p /srv/reg-hunt/k8s && sudo tar -xzf - -C /srv/reg-hunt/k8s && $(kubectl apply -k /srv/reg-hunt/k8s/deploy/k8s)"

if [ "${SEND_API_KEY:-0}" = 1 ]; then
  echo "== 5. Store the Anthropic key as a Kubernetes secret"
  grep '^ANTHROPIC_API_KEY=' .env | remote \
    "$(kubectl -n reg-hunt create secret generic anthropic --from-env-file=/dev/stdin --dry-run=client -o yaml) | $(kubectl apply -f -)"
else
  echo "== 5. No API key sent: only the free methods will run"
fi

echo "== 6. Clone the kernel history on the server (first time only, about 2.5 GB)"
remote "[ -d /srv/reg-hunt/data/linux/.git ] || { $(kubectl apply -f /srv/reg-hunt/k8s/deploy/k8s/kernel-fetch-job.yaml) && $(kubectl -n reg-hunt wait --for=condition=complete job/kernel-fetch --timeout=90m); }"

echo "== 7. Restart with the new images and data"
remote "$(kubectl -n reg-hunt rollout restart deploy) && $(kubectl -n reg-hunt rollout status deploy --timeout=5m) && $(kubectl -n reg-hunt get pods)"

echo "Done. Open http://${host#*@}/"
