# MyRehab on the Hetzner host

One dedicated server runs production and staging: Hetzner, Intel i9-13900
(24 cores), 62 GiB ECC memory, 2 × 1.92 TB NVMe in RAID1, Ubuntu 26.04 LTS,
Helsinki, `157.180.63.174` / `2a01:4f9:3100:4a51::2`. DNS is on Cloudflare.

## Layout

| Path | What |
|---|---|
| `/srv/myrehab/infra` | this directory, copied with rsync (never edited on the host) |
| `/srv/myrehab/env/<env>/` | root-only settings: `stack.env` (images, workers), `app.env`, `mobile.env`, `db.env`, `pgbackrest.conf`, `backup.secret` |
| `/srv/myrehab/data/<env>/` | Postgres, Redis and uploads |
| `/srv/myrehab/backups/<env>/` | pgBackRest repository, nightly dumps, file archives |
| `/srv/myrehab/web/<env>/` | static web releases; `current` is a symlink to the one served |
| `/srv/myrehab/images/` | archives of the images production runs |
| `/srv/myrehab/status/` | backup and deploy status, alerts, `deploys.log` |

Containers: `myrehab-edge-nginx-1` is the only one publishing ports (80, 443).
Each environment (`myrehab-prod`, `myrehab-staging`) has its own `postgres`,
`redis`, `api` (migrations, seeds, scheduler, SMS worker) and `mobile`
(the mobile API; no scheduler, no SMS provider).

| Environment | Web | API | Mobile API |
|---|---|---|---|
| prod | uzcure.com, www.uzcure.com | api.uzcure.com | mobile-api.uzcure.com |
| staging | staging.uzcure.com | api-staging.uzcure.com | mobile-api-staging.uzcure.com |

## Set up a host from scratch

```bash
rsync -a --delete deploy/hetzner/ root@HOST:/srv/myrehab/infra/
ssh root@HOST 'bash /srv/myrehab/infra/bootstrap/setup-host.sh'      # dirs, secrets, network, images
ssh root@HOST 'bash /srv/myrehab/infra/backup/install-units.sh'      # backup schedule
ssh root@HOST 'docker compose -f /srv/myrehab/infra/compose/edge.yml up -d'
```

Then write each environment's `app.env` / `mobile.env` (the application
settings; never commit them) and create the pgBackRest stanza once:
`docker exec -u postgres myrehab-<env>-postgres-1 pgbackrest --stanza=<env> stanza-create`.

## Deploy

Pushing to `main` deploys staging through the self-hosted runner; production is
a manual run of **Deploy to Hetzner** with `environment: prod`, approved in the
`production` environment. By hand, on the host:

```bash
myrehab-deploy backend staging /path/to/checkout <full-sha>   # build, back up, roll out, check
myrehab-deploy web     staging /path/to/checkout <full-sha>   # build, switch, check
myrehab-deploy images  prod myrehab-api:<tag> myrehab-api:<tag>   # pin images already on the host
myrehab-deploy rollback backend prod                           # previous images
myrehab-deploy rollback web prod                               # previous web release
myrehab-deploy status
```

A backend rollout backs up the database first, starts the api (which migrates),
waits for it to be healthy, then the mobile API, and checks both through nginx.
Any failure restores the previous images. A production backend from P1-T13 on is
refused until the signed clinical policy (D1) is configured.

## Backups (on this server)

| When (UTC) | What | Kept |
|---|---|---|
| continuously | WAL archived by pgBackRest (point-in-time recovery) | with its backups |
| Sunday 01:30 | full pgBackRest backup (encrypted) | 4 full backups |
| Mon–Sat 01:30 | differential backup | until its full expires |
| daily 02:15 | `pg_dump` of every database + roles | 14 days |
| daily 02:45 | uploads, settings and this directory | 14 days |
| hourly :50 | freshness check (fails if anything is over 26 h old) | — |
| Sunday 04:00 | restore test into a throwaway server | — |

Staging runs the same at lighter frequency. A failure raises
`myrehab-alert@<unit>`: a critical journal line and a marker in
`/srv/myrehab/status/alerts/`. Check with `systemctl list-timers 'myrehab-*'`
and `cat /srv/myrehab/status/backup-prod-*.json`.

**Everything is on one machine.** RAID1 survives a failed disk, not the loss of
the server. Copy a recent dump off the host regularly:

```bash
rsync -av root@157.180.63.174:/srv/myrehab/backups/prod/dumps/ ~/myrehab-backups/
```

The pgBackRest repository is encrypted with the passphrase in
`/srv/myrehab/env/<env>/backup.secret`; keep a copy of it somewhere safe too.

### Restore

Point in time (to a new data directory, then swap it in with the stack stopped):

```bash
docker compose --env-file /srv/myrehab/env/prod/stack.env -f /srv/myrehab/infra/compose/app.yml stop api mobile postgres
mv /srv/myrehab/data/prod/postgres /srv/myrehab/data/prod/postgres.broken
install -d -o 999 -g 999 -m 0700 /srv/myrehab/data/prod/postgres
docker run --rm -u postgres -v /srv/myrehab/data/prod/postgres:/var/lib/postgresql/data \
  -v /srv/myrehab/backups/prod/pgbackrest:/var/lib/pgbackrest \
  -v /srv/myrehab/env/prod/pgbackrest.conf:/etc/pgbackrest/pgbackrest.conf:ro \
  myrehab-postgres:16-pgbackrest pgbackrest --stanza=prod --type=time "--target=2026-09-14 10:00:00+00" restore
docker compose --env-file /srv/myrehab/env/prod/stack.env -f /srv/myrehab/infra/compose/app.yml up -d
```

From a dump: `pg_restore --clean --if-exists -d myrehab <file>.dump` inside the
postgres container.

## The switchover from Azure (2026-09-14)

Production moved on 2026-09-14. Azure's apps stopped at 06:57 UTC. The final
database copy (`migrate/copy-db.sh`, row counts checked against Azure) went live
at 06:59, and DNS for uzcure.com, www and api moved to this host at 07:00. The
mobile bridge answered at 07:17.

Production runs the images Azure ran, with one recorded fix
(`hotfix/patient-plan-version`): api `myrehab-api:32188c5-p360`, mobile
`myrehab-api:be70c935-direct-p360`. The web app is main `c5c9a861`. Staging runs
the release candidate. The Azure PostgreSQL admin password was rotated after
the copy.

### Mobile bridge

Installed apps call `myrehab-mobile-api.azurewebsites.net`, a name that cannot
move off Azure. That App Service now runs `bridge/` (`mobile-bridge:2` in ACR),
an nginx that forwards to `mobile-api.uzcure.com` with the phone's address.
On this host, `nginx/update-bridge-ips.sh` trusts the bridge's outbound addresses
for that name only. Re-run it if the bridge moves to another App Service plan,
because the addresses change with the plan. Retire the bridge once a mobile
release uses `https://mobile-api.uzcure.com`.

### Rollback, during the fallback week

Azure is intact and stopped: `myrehab-api`, the database `myrehab-pg`
(Key Vault already holds the rotated password) and the static site.

1. Stop writes here: `docker compose --env-file /srv/myrehab/env/prod/stack.env -f /srv/myrehab/infra/compose/app.yml stop api mobile`.
2. If anything was written since the switchover, copy this database back to
   `myrehab-pg` (pg_dump here, then pg_restore there).
3. In Cloudflare, restore the CNAMEs saved in `/srv/myrehab/status/dns-before-switchover.txt`.
4. In Azure, point `myrehab-mobile-api` back to `myrehab-api:be70c935-direct`,
   remove `WEBSITES_PORT=80`, and start `myrehab-api`.

## Chat attachments

Off by default. To turn it on for an environment, set `CHAT_ATTACHMENTS_ENABLED=true`
in both `/srv/myrehab/env/<env>/app.env` and `/srv/myrehab/env/<env>/mobile.env` — the
api and mobile containers are separate processes, each reading only its own file.
Setting it in one and not the other gives a half-working feature: one client uploads
fine, the other gets a 404.

It needs one upload volume shared by both processes, which is already how this host
is configured: both `api` and `mobile` bind-mount `/srv/myrehab/data/<env>/uploads` at
`/app/uploads` (`compose/app.yml`). This is also why the feature never shipped on
Azure, where the api and mobile App Services each had their own ephemeral disk.

Limits: images 10 MB, documents 25 MB, videos 50 MB. Allowed types: jpg, jpeg, png,
webp, pdf, doc, docx, mp4, mov. `nginx.conf` allows 55 MB of request body to cover
multipart overhead. Files are written under
`/srv/myrehab/data/<env>/uploads/chat/<doctor_patient_id>/` with server-generated
names and are already covered by the daily 02:45 file backup.

One thing worth being plain about: the uploads volume holds medical files, and like
the database today, this host's disks are not encrypted at rest (there is no LUKS
layer) — these files sit at the same exposure as the rest of the data.

To check the two `.env` files agree, read `chat_attachments.enabled` back from both
services rather than trusting the files:

```bash
curl -s https://api.uzcure.com/api/public/client-config | jq .chat_attachments.enabled
curl -s https://mobile-api.uzcure.com/api/public/client-config | jq .chat_attachments.enabled
```

A half-flip shows up here as the two values disagreeing (`true`/`false`) rather than
as one client simply 404ing.

## Security

SSH by key only (`/etc/ssh/sshd_config.d/10-myrehab-hardening.conf`), ufw allows
22/80/443, fail2ban guards SSH, unattended security upgrades are on. Postgres and
Redis publish no port. Postgres serves TLS on the internal network too
(production refuses `DB_SSLMODE=disable`); the apps connect as the Azure role
model (`bootstrap/db-roles.sh`), never as the superuser. HTTPS is one Let's
Encrypt certificate for uzcure.com and *.uzcure.com (`bootstrap/certs.sh`),
renewed by `certbot.timer`. Behind Cloudflare, nginx trusts `CF-Connecting-IP` only
from Cloudflare's ranges (`nginx/update-cloudflare-ips.sh`).
