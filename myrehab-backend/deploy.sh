#!/bin/bash
# deploy.sh — MyRehab backend deployment script
# Ishlatish:
#   ./deploy.sh           — birinchi deploy (SSL sertifikat olinadi)
#   ./deploy.sh --renew   — SSL sertifikatni yangilash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

DOMAIN="api.uzcure.com"
EMAIL="admin@uzcure.com"   # <-- o'z emailingizni kiriting
CERT_PATH="/etc/letsencrypt/live/$DOMAIN/fullchain.pem"
PG_CERT_DIR="/etc/myrehab/postgres-certs"
PG_CERT_FILE="$PG_CERT_DIR/server.crt"
PG_KEY_FILE="$PG_CERT_DIR/server.key"

# ── Tekshiruvlar ────────────────────────────────────────────
if ! command -v docker >/dev/null 2>&1; then
  echo "XATO: Docker topilmadi. Avval Docker o'rnating."
  exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "XATO: Docker Compose topilmadi."
  exit 1
fi

if [ ! -f ".env" ]; then
  echo "XATO: .env fayli topilmadi."
  echo "  Yaratish: cp .env.example .env && nano .env"
  exit 1
fi

# ── SSL yangilash rejimi ─────────────────────────────────────
if [ "${1:-}" = "--renew" ]; then
  echo "SSL sertifikat yangilanmoqda (webroot)..."
  docker run --rm \
    -v /etc/letsencrypt:/etc/letsencrypt \
    -v /var/www/certbot:/var/www/certbot \
    certbot/certbot renew --webroot -w /var/www/certbot --quiet
  docker compose -f production.yml exec nginx nginx -s reload
  echo "SSL yangilandi va nginx qayta yuklandi."
  exit 0
fi

# ── Postgres TLS cert tekshiruvi (DB_SSLMODE=require) ─────────────────────
if [ ! -f "$PG_CERT_FILE" ] || [ ! -f "$PG_KEY_FILE" ]; then
  echo "XATO: Postgres TLS cert fayllari topilmadi."
  echo "  Kerakli fayllar:"
  echo "   - $PG_CERT_FILE"
  echo "   - $PG_KEY_FILE"
  exit 1
fi

# ── Birinchi marta SSL sertifikat olish ─────────────────────
if [ ! -f "$CERT_PATH" ]; then
  echo "SSL sertifikat topilmadi. Let's Encrypt dan olinmoqda..."
  echo "DIQQAT: $DOMAIN domenining DNS 80-porti ushbu serverga yo'naltirilgan bo'lishi kerak!"
  echo ""
  mkdir -p /etc/letsencrypt /var/www/certbot
  docker run --rm \
    -p 80:80 \
    -v /etc/letsencrypt:/etc/letsencrypt \
    -v /var/www/certbot:/var/www/certbot \
    certbot/certbot certonly \
      --standalone \
      --domain "$DOMAIN" \
      --email "$EMAIL" \
      --agree-tos \
      --no-eff-email
  echo "SSL sertifikat muvaffaqiyatli olindi!"
  echo ""
fi

# ── Deploy ───────────────────────────────────────────────────
# A stop never cuts an admitted plan generation (register RC-1, RC-027): the backend
# runs start.sh, whose gunicorn drains running generations for its graceful timeout.
# The one implementation checks this checkout's start.sh against production.yml's
# backend stop budget, then stops the stack with that budget before rebuilding.
say() { echo "$*"; }
die() { echo "XATO: $*" >&2; exit 1; }
compose_stack() { docker compose -f production.yml "$@"; }
source "$SCRIPT_DIR/deploy/hetzner/deploy/stop-budget.sh"
check_stop_budget backend "$(graceful_timeout_of < start.sh)" ./start.sh
echo "Eski konteynerlar to'xtatilmoqda, build va ishga tushirilmoqda..."
stack_redeploy backend

echo "Backend health tekshirilmoqda (/health)..."
MAX_ATTEMPTS=${HEALTHCHECK_ATTEMPTS:-60}
SLEEP_SECONDS=${HEALTHCHECK_SLEEP_SECONDS:-2}
READY=0

for ((i=1; i<=MAX_ATTEMPTS; i++)); do
  if docker compose -f production.yml exec -T backend curl -fsS "http://localhost:8000/health" >/dev/null 2>&1; then
    READY=1
    echo "Backend healthy bo'ldi (urinish: $i/$MAX_ATTEMPTS)."
    break
  fi
  echo "  [$i/$MAX_ATTEMPTS] backend hali ready emas, kutilyapti..."
  sleep "$SLEEP_SECONDS"
done

if [ "$READY" -ne 1 ]; then
  echo "XATO: backend /health timeout ichida ready bo'lmadi."
  echo "Tekshirish: docker compose -f production.yml logs --tail=200 backend"
  exit 1
fi

echo ""
echo "Xizmatlar holati:"
docker compose -f production.yml ps

echo ""
echo "Deploy tugadi!  https://$DOMAIN"
echo ""
echo "Foydali buyruqlar:"
echo "  Loglar:      docker compose -f production.yml logs -f backend"
echo "  To'xtatish:  docker compose -f production.yml down --timeout $(stop_budget_seconds backend)"
echo "  SSL yangilash: ./deploy.sh --renew"
