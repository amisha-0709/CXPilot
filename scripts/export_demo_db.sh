#!/usr/bin/env bash
# Snapshot the local database for deployment (deploy/data/cxpilot.dump, git-ignored).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p deploy/data
pg_dump -h "${PGHOST:-/var/run/postgresql}" -d "${PGDATABASE:-cxpilot}" -Fc -Z 6 --no-owner --no-privileges -f deploy/data/cxpilot.dump
ls -lh deploy/data/cxpilot.dump
