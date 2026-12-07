#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <timestamp_YYYYMMDD_HHMMSS>"
  exit 1
fi

TS="$1"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

if [[ -f ".env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi

BACKUP_DIR="${ROOT_DIR}/backups"
PG_DUMP="${BACKUP_DIR}/postgres_${TS}.dump"
INFLUX_DIR="${BACKUP_DIR}/influx_${TS}"

if [[ ! -f "$PG_DUMP" ]]; then
  echo "Missing PostgreSQL dump: $PG_DUMP"
  exit 1
fi
if [[ ! -d "$INFLUX_DIR" ]]; then
  echo "Missing InfluxDB backup directory: $INFLUX_DIR"
  exit 1
fi

PG_USER="${POSTGRES_USER:-kwhku_app}"
PG_DB="${POSTGRES_DB:-kwhku}"
INFLUX_TOKEN="${INFLUXDB_TOKEN:?INFLUXDB_TOKEN must be set in environment or .env}"

echo "[restore] Restoring PostgreSQL from $PG_DUMP..."
docker compose exec -T postgres pg_restore -U "$PG_USER" -d "$PG_DB" --clean --if-exists < "$PG_DUMP"

echo "[restore] Restoring InfluxDB from $INFLUX_DIR..."
INFLUX_CID="$(docker compose ps -q influxdb)"
docker cp "$INFLUX_DIR" "${INFLUX_CID}:/tmp/influx_restore_${TS}"
docker compose exec -T influxdb influx restore "/tmp/influx_restore_${TS}" --token "$INFLUX_TOKEN" --full
docker compose exec -T influxdb rm -rf "/tmp/influx_restore_${TS}"

echo "[restore] Restore completed for timestamp $TS."
