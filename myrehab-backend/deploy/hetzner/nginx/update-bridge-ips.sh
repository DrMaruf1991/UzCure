#!/usr/bin/env bash
# Writes /srv/myrehab/status/nginx/azure-bridge-realip.conf: the mobile bridge's
# possible outbound addresses (Azure App Service myrehab-mobile-api), trusted to
# name the client in X-Forwarded-For on mobile-api.uzcure.com only.
#
#   az webapp show -g rg-myrehab -n myrehab-mobile-api --query possibleOutboundIpAddresses -o tsv \
#     | ssh root@HOST 'bash /srv/myrehab/infra/nginx/update-bridge-ips.sh'
#
# Re-run it whenever the bridge moves to another App Service plan: its outbound
# addresses change with the plan.
set -euo pipefail
OUT=/srv/myrehab/status/nginx/azure-bridge-realip.conf
mkdir -p "$(dirname "$OUT")"
ips=$(tr ',' '\n' | tr -d ' \r' | grep -E '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' | sort -u)
[[ -n $ips ]] || { echo "no addresses on stdin" >&2; exit 1; }
{
  echo "# Generated $(date -u +%FT%TZ): myrehab-mobile-api possible outbound addresses."
  for ip in $ips; do echo "set_real_ip_from $ip;"; done
  echo "real_ip_header X-Forwarded-For;"
  echo "real_ip_recursive on;"
} > "$OUT.new"
mv "$OUT.new" "$OUT"
docker exec myrehab-edge-nginx-1 nginx -t -q && docker exec myrehab-edge-nginx-1 nginx -s reload
echo "trusting $(grep -c set_real_ip_from "$OUT") bridge addresses"
