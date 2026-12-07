#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

if [[ -f ".env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi

TS="$(date +%Y%m%d_%H%M%S)"
BACKUP_DIR="${ROOT_DIR}/backups"
mkdir -p "$BACKUP_DIR"

PG_USER="${POSTGRES_USER:-kwhku_app}"
PG_DB="${POSTGRES_DB:-kwhku}"
INFLUX_TOKEN="${INFLUXDB_TOKEN:?INFLUXDB_TOKEN must be set in environment or .env}"

echo "[backup] Dumping PostgreSQL database '$PG_DB'..."
docker compose exec -T postgres pg_dump -U "$PG_USER" -d "$PG_DB" -Fc > "${BACKUP_DIR}/postgres_${TS}.dump"

echo "[backup] Backing up InfluxDB 2 OSS..."
INFLUX_CID="$(docker compose ps -q influxdb)"
docker compose exec -T influxdb influx backup "/tmp/influx_backup_${TS}" --token "$INFLUX_TOKEN"
docker cp "${INFLUX_CID}:/tmp/influx_backup_${TS}" "${BACKUP_DIR}/influx_${TS}"
docker compose exec -T influxdb rm -rf "/tmp/influx_backup_${TS}"

echo "[backup] Completed:"
echo "  - ${BACKUP_DIR}/postgres_${TS}.dump"
echo "  - ${BACKUP_DIR}/influx_${TS}"
