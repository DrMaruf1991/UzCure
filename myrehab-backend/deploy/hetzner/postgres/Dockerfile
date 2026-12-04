# Postgres 16 with pgvector (the same major version and extension as Azure's
# myrehab-pg) plus pgBackRest, so WAL archiving runs inside the server process
# and backups need no second container with access to the data directory.
FROM pgvector/pgvector:pg16

RUN apt-get update \
 && apt-get install -y --no-install-recommends pgbackrest \
 && rm -rf /var/lib/apt/lists/* \
 && install -d -o postgres -g postgres -m 0750 /var/lib/pgbackrest /var/log/pgbackrest /tmp/pgbackrest
