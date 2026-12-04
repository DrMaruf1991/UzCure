#!/usr/bin/env bash
# Installs the systemd units that run myrehab-backup on a schedule (UTC).
# A failed run starts myrehab-alert@<unit>, which logs at critical priority and
# leaves a marker under /srv/myrehab/status/alerts/ until the next success.
set -euo pipefail
U=/etc/systemd/system
BIN=/srv/myrehab/infra/backup/myrehab-backup

cat > $U/myrehab-backup@.service <<EOF
[Unit]
Description=MyRehab backup %I
After=docker.service
Requires=docker.service
OnFailure=myrehab-alert@%n.service

[Service]
Type=oneshot
ExecStart=$BIN %I
ExecStartPost=/bin/sh -c 'rm -f /srv/myrehab/status/alerts/myrehab-backup@%i.service'
Nice=10
IOSchedulingClass=best-effort
IOSchedulingPriority=7
EOF

cat > $U/myrehab-alert@.service <<'EOF'
[Unit]
Description=MyRehab alert for %I

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'mkdir -p /srv/myrehab/status/alerts && date -u +%%FT%%TZ > "/srv/myrehab/status/alerts/%I" && logger -p crit -t myrehab-alert "FAILED: %I (journalctl -u %I)"'
EOF

# instance        calendar (UTC)
while read -r inst cal; do
  [[ -z $inst || $inst == \#* ]] && continue
  name=myrehab-backup-${inst/:/-}
  cat > $U/$name.timer <<EOF
[Unit]
Description=MyRehab backup schedule $inst

[Timer]
OnCalendar=$cal
Persistent=true
RandomizedDelaySec=120
Unit=myrehab-backup@$inst.service

[Install]
WantedBy=timers.target
EOF
  systemctl enable "$name.timer" >/dev/null 2>&1
done <<'TABLE'
prod:full          Sun *-*-* 01:30:00 UTC
prod:diff          Mon..Sat *-*-* 01:30:00 UTC
prod:dump          *-*-* 02:15:00 UTC
prod:files         *-*-* 02:45:00 UTC
prod:check         *-*-* *:50:00 UTC
prod:restore-test  Sun *-*-* 04:00:00 UTC
staging:full       Sun *-*-* 00:30:00 UTC
staging:diff       Mon..Sat *-*-* 00:30:00 UTC
staging:dump       *-*-* 00:50:00 UTC
staging:check      *-*-* 00/6:55:00 UTC
TABLE

systemctl daemon-reload
systemctl restart timers.target 2>/dev/null || true
for t in $(systemctl list-unit-files 'myrehab-backup-*.timer' --no-legend | awk '{print $1}'); do
  systemctl start "$t"
done
systemctl list-timers 'myrehab-backup-*' --no-pager
