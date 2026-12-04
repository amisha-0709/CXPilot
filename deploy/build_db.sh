#!/usr/bin/env bash
# Build time: create the Postgres cluster in $PGDATA and restore the demo snapshot into it.
set -euo pipefail
mkdir -p deploy/data
dump=deploy/data/cxpilot.dump
if [ ! -s "$dump" ]; then
  url="${1:-}"
  [ -n "$url" ] || { echo "no deploy/data/cxpilot.dump and no DB_DUMP_URL" >&2; exit 1; }
  echo "downloading database snapshot"
  curl -fL --retry 3 -o "$dump" "$url"
fi
initdb -D "$PGDATA" -U user --auth=trust -E UTF8 >/dev/null
# Containers often have a tiny /dev/shm: keep Postgres' dynamic shared memory in files instead.
echo "dynamic_shared_memory_type = mmap" >> "$PGDATA/postgresql.conf"
echo "max_wal_size = 256MB" >> "$PGDATA/postgresql.conf"  # keeps the baked data directory small
pg_ctl -D "$PGDATA" -o "-k /tmp -c listen_addresses='' -c maintenance_work_mem=1GB -c max_parallel_maintenance_workers=2" -w start
createdb -h /tmp -U user cxpilot
pg_restore -h /tmp -U user -d cxpilot --no-owner --no-privileges -j 2 "$dump"
psql -h /tmp -U user -d cxpilot -c "VACUUM ANALYZE" -c "CHECKPOINT" >/dev/null
psql -h /tmp -U user -d cxpilot -Atc "select 'restored: ' || count(*) || ' reviews' from reviews"
pg_ctl -D "$PGDATA" -m fast -w stop
