#!/usr/bin/env bash
# Writes /srv/myrehab/status/nginx/cloudflare-realip.conf from Cloudflare's
# published ranges, so nginx takes the client address from CF-Connecting-IP only
# when the request really came through Cloudflare. Keeps the old file if either
# download fails. Run at setup and weekly.
set -euo pipefail
OUT=/srv/myrehab/status/nginx/cloudflare-realip.conf
mkdir -p "$(dirname "$OUT")"
v4=$(curl -fsS --max-time 20 https://www.cloudflare.com/ips-v4) || { echo "keeping $OUT"; exit 0; }
v6=$(curl -fsS --max-time 20 https://www.cloudflare.com/ips-v6) || { echo "keeping $OUT"; exit 0; }
{
  echo "# Generated $(date -u +%FT%TZ) from cloudflare.com/ips-v4 and ips-v6."
  for r in $v4 $v6; do echo "set_real_ip_from $r;"; done
  echo "real_ip_header CF-Connecting-IP;"
} > "$OUT.new"
mv "$OUT.new" "$OUT"
docker exec myrehab-edge-nginx-1 nginx -s reload 2>/dev/null || true
echo "wrote $(grep -c set_real_ip_from "$OUT") ranges"
