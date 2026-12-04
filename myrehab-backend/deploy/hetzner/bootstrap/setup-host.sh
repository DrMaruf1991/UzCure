#!/usr/bin/env bash
# Prepares /srv/myrehab on the Hetzner host. Idempotent: re-running keeps every
# existing secret and changes nothing that is already in place. Prints no secret.
#
#   bash /srv/myrehab/infra/bootstrap/setup-host.sh
set -euo pipefail
ROOT=/srv/myrehab
INFRA=$ROOT/infra
PG_UID=999   # the postgres user inside the pgvector/postgres image

install -d -m 0755 $ROOT $ROOT/data $ROOT/web $ROOT/images $ROOT/status
install -d -m 0700 $ROOT/env $ROOT/backups $ROOT/status/alerts

gen() { openssl rand -base64 48 | tr -d '/+=\n' | cut -c1-40; }
# mkd <uid:gid> <mode> <dir>: the container users have no host account, so own by number.
mkd() { install -d -m "$2" "$3"; chown "$1" "$3"; }

for ENV in prod staging; do
  install -d -m 0700 $ROOT/env/$ENV
  install -d -m 0755 $ROOT/data/$ENV $ROOT/web/$ENV/releases
  mkd $PG_UID:$PG_UID 0700 $ROOT/data/$ENV/postgres
  mkd 999:1000 0770 $ROOT/data/$ENV/redis
  mkd 10001:10001 0750 $ROOT/data/$ENV/uploads   # appuser in the api image
  install -d -m 0700 $ROOT/backups/$ENV $ROOT/backups/$ENV/dumps $ROOT/backups/$ENV/files
  mkd $PG_UID:$PG_UID 0700 $ROOT/backups/$ENV/pgbackrest

  db=$ROOT/env/$ENV/db.env
  if [[ ! -f $db ]]; then
    dbname=$([[ $ENV == prod ]] && echo myrehab || echo myrehab_staging)
    printf 'POSTGRES_USER=postgres\nPOSTGRES_PASSWORD=%s\nPOSTGRES_DB=%s\n' "$(gen)" "$dbname" > $db
    chmod 0600 $db
  fi

  secret=$ROOT/env/$ENV/backup.secret
  [[ -f $secret ]] || { gen > $secret; chmod 0600 $secret; }

  # Postgres TLS for the internal network (clients use sslmode=require).
  tls=$ROOT/env/$ENV/pg-tls
  if [[ ! -f $tls/server.key ]]; then
    install -d -m 0700 "$tls"
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=myrehab-$ENV-postgres" \
      -keyout "$tls/server.key" -out "$tls/server.crt" 2>/dev/null
    chown -R $PG_UID:$PG_UID "$tls"; chmod 0600 "$tls/server.key"; chmod 0644 "$tls/server.crt"
  fi

  conf=$ROOT/env/$ENV/pgbackrest.conf
  sed -e "s|__CIPHER_PASS__|$(cat $secret)|" -e "s|__STANZA__|$ENV|" -e "s|__PGUSER__|postgres|" \
    $INFRA/backup/pgbackrest.conf.template > $conf.new
  chown $PG_UID:$PG_UID $conf.new; chmod 0600 $conf.new; mv $conf.new $conf
done

chmod 0755 $INFRA/backup/myrehab-backup
ln -sf $INFRA/backup/myrehab-backup /usr/local/sbin/myrehab-backup

# TLS: until a real certificate is installed (Cloudflare origin or Let's Encrypt),
# a self-signed one for every name lets nginx start. Never overwrites a real one.
install -d -m 0755 $ROOT/acme $ROOT/tls
install -d -m 0700 $ROOT/tls/uzcure
if [[ ! -f $ROOT/tls/uzcure/fullchain.pem ]]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=uzcure.com" \
    -addext "subjectAltName=DNS:uzcure.com,DNS:*.uzcure.com" \
    -keyout $ROOT/tls/uzcure/privkey.pem -out $ROOT/tls/uzcure/fullchain.pem 2>/dev/null
  chmod 0600 $ROOT/tls/uzcure/privkey.pem
fi
bash $INFRA/nginx/update-cloudflare-ips.sh >/dev/null

docker network inspect myrehab-edge >/dev/null 2>&1 || docker network create myrehab-edge >/dev/null
docker build -q -t myrehab-postgres:16-pgbackrest $INFRA/postgres >/dev/null
echo "host ready: $(ls $ROOT/env | tr '\n' ' ')"
