#!/usr/bin/env bash
# One Let's Encrypt certificate for uzcure.com and *.uzcure.com, proven through
# Cloudflare DNS (DNS-01), so it exists before any traffic points at this host
# and covers every current and future subdomain. certbot's own timer renews it;
# the deploy hook copies it where nginx reads it and reloads nginx.
#
# Needs /srv/myrehab/env/cloudflare.ini (0600): dns_cloudflare_api_token = <token>
# with Zone:DNS:Edit on uzcure.com only.
set -euo pipefail
CREDS=/srv/myrehab/env/cloudflare.ini
[[ -f $CREDS ]] || { echo "missing $CREDS" >&2; exit 1; }
chmod 0600 "$CREDS"

export DEBIAN_FRONTEND=noninteractive
dpkg -s certbot python3-certbot-dns-cloudflare >/dev/null 2>&1 || \
  apt-get install -y -qq certbot python3-certbot-dns-cloudflare >/dev/null

install -d -m 0755 /etc/letsencrypt/renewal-hooks/deploy
cat > /etc/letsencrypt/renewal-hooks/deploy/myrehab-nginx.sh <<'HOOK'
#!/bin/sh
# Copies the renewed certificate to the path nginx reads, then reloads it.
set -e
src=/etc/letsencrypt/live/uzcure.com
dst=/srv/myrehab/tls/uzcure
install -d -m 0700 "$dst"
install -m 0644 "$src/fullchain.pem" "$dst/fullchain.pem.new"
install -m 0600 "$src/privkey.pem" "$dst/privkey.pem.new"
mv "$dst/fullchain.pem.new" "$dst/fullchain.pem"
mv "$dst/privkey.pem.new" "$dst/privkey.pem"
docker exec myrehab-edge-nginx-1 nginx -s reload 2>/dev/null || true
HOOK
chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/myrehab-nginx.sh

if [[ ! -d /etc/letsencrypt/live/uzcure.com ]]; then
  certbot certonly --non-interactive --agree-tos --register-unsafely-without-email \
    --dns-cloudflare --dns-cloudflare-credentials "$CREDS" \
    --dns-cloudflare-propagation-seconds 30 \
    --cert-name uzcure.com -d uzcure.com -d '*.uzcure.com' --key-type ecdsa
fi
RENEWED_LINEAGE=/etc/letsencrypt/live/uzcure.com /etc/letsencrypt/renewal-hooks/deploy/myrehab-nginx.sh
systemctl enable --now certbot.timer >/dev/null 2>&1 || true
openssl x509 -in /srv/myrehab/tls/uzcure/fullchain.pem -noout -subject -enddate -ext subjectAltName | tr '\n' ' '; echo
