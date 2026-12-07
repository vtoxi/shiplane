#!/usr/bin/env bash
# Oracle free ARM (Ubuntu): Coolify + Ollama + Open WebUI + n8n + Uptime Kuma
set -euo pipefail

# 1. Coolify (also installs Docker). UI on :8000
curl -fsSL https://cdn.coollabs.io/coolify/install.sh | sudo bash

# 2. Apps as one compose stack. Ollama has no auth -> localhost only.
sudo mkdir -p /opt/stack && cd /opt/stack
sudo tee docker-compose.yml >/dev/null <<'EOF'
services:
  ollama:
    image: ollama/ollama
    restart: unless-stopped
    ports: ["127.0.0.1:11434:11434"]
    volumes: [ollama:/root/.ollama]
  open-webui:
    image: ghcr.io/open-webui/open-webui:main
    restart: unless-stopped
    ports: ["3000:8080"]
    environment: [OLLAMA_BASE_URL=http://ollama:11434]
    volumes: [openwebui:/app/backend/data]
    depends_on: [ollama]
  n8n:
    image: docker.n8n.io/n8nio/n8n
    restart: unless-stopped
    ports: ["5678:5678"]
    environment:
      - N8N_SECURE_COOKIE=false   # ponytail: plain http; drop once behind HTTPS domain
      - GENERIC_TIMEZONE=Asia/Karachi
    volumes: [n8n:/home/node/.n8n]
  uptime-kuma:
    image: louislam/uptime-kuma:1
    restart: unless-stopped
    ports: ["3001:3001"]
    volumes: [kuma:/app/data]
volumes: {ollama: {}, openwebui: {}, n8n: {}, kuma: {}}
EOF
sudo docker compose up -d

# 3. A small model that runs OK on 4 ARM cores (CPU only)
sudo docker compose exec -T ollama ollama pull llama3.2:3b

# 4. Oracle Ubuntu images block ports in iptables by default
for p in 80 443 8000 6001 6002 3000 3001 5678; do
  sudo iptables -I INPUT 6 -p tcp --dport $p -j ACCEPT
done
sudo netfilter-persistent save || sudo apt-get install -y iptables-persistent

IP=$(curl -s ifconfig.me)
echo "Coolify:    http://$IP:8000"
echo "Open WebUI: http://$IP:3000"
echo "n8n:        http://$IP:5678"
echo "Uptime:     http://$IP:3001"
