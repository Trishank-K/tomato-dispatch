#!/bin/bash
# Compute Engine, Debian 12. The instance needs no Google API service account.
set -euo pipefail
umask 077
exec 9>/run/tomato-setup.lock
flock -n 9 || exit 0
exec > >(tee -a /var/log/tomato-setup.log) 2>&1
trap 'echo "Tomato setup failed at line $LINENO" >&2' ERR
metadata() {
  curl -fsS --retry 4 -H 'Metadata-Flavor: Google' \
    "http://metadata.google.internal/computeMetadata/v1/instance/attributes/$1"
}

root=/opt/tomato
mkdir -p "$root"
cd "$root"
host=$(metadata tomato-domain)
alt=$(metadata tomato-alternate)
digest=$(metadata tomato-sha256)
[[ "$alt" =~ ^[a-z0-9][a-z0-9.-]*[a-z0-9]$ ]]
[[ "$host" =~ ^[a-z0-9][a-z0-9.-]*[a-z0-9]$ && "$digest" =~ ^[0-9a-f]{64}$ ]]
if ! command -v docker >/dev/null; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get -o Acquire::Retries=4 update -qq
  apt-get -o Acquire::Retries=4 install -y -qq docker.io openssl ca-certificates
fi
systemctl enable --now docker
opts=(--restart unless-stopped --network tomato-net --log-opt max-size=10m --log-opt max-file=3)
docker network inspect tomato-net >/dev/null 2>&1 || docker network create tomato-net
configure_proxy() {
  cat > Caddyfile.next <<EOF
$alt, $host {
  @studio path /studio/* /lab/state /lab/orders
  encode @studio gzip
  request_body {
    max_size 1MB
  }
  reverse_proxy tomato-api:8000 {
    flush_interval -1
    # Retire pooled connections before Uvicorn's five-second idle timeout.
    transport http {
      keepalive 2s
    }
  }
}
EOF
  if cmp -s Caddyfile.next Caddyfile; then
    return
  fi
  docker run --rm -v "$root/Caddyfile.next:/etc/caddy/Caddyfile:ro" caddy:2-alpine caddy validate --config /etc/caddy/Caddyfile
  # Preserve the inode mounted into the running container.
  cat Caddyfile.next > Caddyfile
  if [[ $1 == reload ]]; then
    docker exec tomato-proxy caddy reload --config /etc/caddy/Caddyfile
    echo "Tomato proxy configuration reloaded"
  fi
}
deploy_api() {
  # Split one base64 stream to stay under the metadata value size limit.
  { metadata tomato-source; metadata tomato-source-tail; } | base64 -d > source.tar.gz
  echo "$digest  source.tar.gz" | sha256sum --check
  mkdir -p "release-$digest"
  (umask 022 && tar xzf source.tar.gz -C "release-$digest")
  if [[ ! -s server.env ]]; then
    {
      printf 'JWT_SECRET=%s\n' "$(openssl rand -hex 48)"
      printf 'ENABLE_EVAL=true\nWEBHOOK_SECRET=whsec_aiopen_r2_test\n'
      printf 'SUPPORT_MODEL=qwen3:0.6b\nOLLAMA_SIDECAR=1\n'
    } > server.env.new
    mv server.env.new server.env
  fi
  docker build --tag "tomato:$digest" "release-$digest"
  docker pull caddy:2-alpine
  configure_proxy install
  for name in tomato-api tomato-proxy; do
    if docker container inspect "$name" >/dev/null 2>&1; then
      docker rm -f "$name"
    fi
  done
  # Caddy replaces incoming forwarding headers. Only trust the private Docker network.
  local proxy_net
  proxy_net=$(docker network inspect tomato-net --format '{{(index .IPAM.Config 0).Subnet}}')
  docker run -d --name tomato-api "${opts[@]}" --env-file server.env \
    -e FORWARDED_ALLOW_IPS="${proxy_net:?missing proxy network}" \
    -v tomato-data:/data "tomato:$digest"
  docker run -d --name tomato-proxy "${opts[@]}" -p 80:80 -p 443:443 \
    -v "$root/Caddyfile:/etc/caddy/Caddyfile:ro" -v tomato-certs:/data caddy:2-alpine
  echo "Tomato API and HTTPS proxy started"
}
if [[ ! -f deployed || $(cat deployed) != "$digest $host $alt" ]] ||
   ! docker container inspect tomato-api tomato-proxy >/dev/null 2>&1; then
  deploy_api
else
  docker start tomato-api tomato-proxy
  # Report upstream failures without emitting URLs, request bodies or headers.
  docker logs --since 30m tomato-proxy 2>&1 | grep '"status":502' | \
    grep -Eo 'connection reset by peer|broken pipe|EOF|connection refused|i/o timeout' | \
    sort | uniq -c || true
  configure_proxy reload
fi
for i in {1..40}; do
  if docker exec tomato-api python -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=3)' 2>/dev/null; then
    echo "Tomato API healthy"
    break
  fi
  sleep 2
done
docker exec tomato-api python -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=3)'
echo "$digest $host $alt" > deployed
# Model setup is independent of API readiness. No host port exposes Ollama.
if docker container inspect ollama >/dev/null 2>&1 &&
   ! docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' ollama | grep -qx 'OLLAMA_KEEP_ALIVE=-1'; then
  docker rm -f ollama
fi
if ! docker container inspect ollama >/dev/null 2>&1; then
  docker run -d --name ollama "${opts[@]}" --cpus 1 --memory 3g \
    -e OLLAMA_KEEP_ALIVE=-1 -v tomato-models:/root/.ollama ollama/ollama:latest
else
  docker start ollama
fi
for i in {1..5}; do
  if docker exec ollama ollama show qwen3:0.6b >/dev/null 2>&1 ||
     docker exec ollama ollama pull qwen3:0.6b > model-pull.log 2>&1; then
    if docker exec -i tomato-api .venv/bin/python - <<'PY'
import asyncio, json, urllib.request
from tomato.assistant import choose

body = {"model": "qwen3:0.6b", "messages": [], "stream": False,
        "keep_alive": -1, "options": {"num_ctx": 2048}}
with urllib.request.urlopen("http://ollama:11434/api/chat", json.dumps(body).encode(), timeout=90) as r:
    assert json.load(r)["done"]
for _ in range(3):
    if asyncio.run(choose("Where is my order?", "location")) == ("location", "ollama"):
        break
else:
    raise RuntimeError("Model tool selection not ready")
PY
    then
      echo "Tomato model ready and preloaded"
      exit 0
    fi
  fi
  sleep 10
done
echo "Model unavailable. Support continues with the local classifier." >&2
