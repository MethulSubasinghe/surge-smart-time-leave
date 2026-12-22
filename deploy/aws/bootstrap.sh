#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 EC2 host (run as the ubuntu user with sudo).
set -euo pipefail

sudo apt-get update -q </dev/null
sudo apt-get install -yq docker.io docker-compose-v2 </dev/null
sudo usermod -aG docker "$USER"

# 2 GB swap: a t4g.small has 2 GB RAM and the frontend build needs headroom.
if ! swapon --show | grep -q /swapfile; then
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
fi

sudo mkdir -p /opt/surge/cloudflared
sudo chown -R "$USER":"$USER" /opt/surge
chmod 700 /opt/surge/cloudflared
echo "Bootstrap done. Log out and back in so the docker group applies."
