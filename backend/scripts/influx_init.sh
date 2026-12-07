#!/bin/sh
set -e

ORG="${DOCKER_INFLUXDB_INIT_ORG:-kwhku}"
TOKEN="${DOCKER_INFLUXDB_INIT_ADMIN_TOKEN}"

create_bucket_if_missing() {
  BUCKET_NAME="$1"
  RETENTION="$2"
  if influx bucket list --org "$ORG" --token "$TOKEN" --name "$BUCKET_NAME" >/dev/null 2>&1; then
    echo "[influx_init] Bucket '$BUCKET_NAME' already exists."
  else
    influx bucket create \
      --org "$ORG" \
      --token "$TOKEN" \
      --name "$BUCKET_NAME" \
      --retention "$RETENTION"
    echo "[influx_init] Bucket '$BUCKET_NAME' created (retention=$RETENTION)."
  fi
}

create_bucket_if_missing "${INFLUXDB_BUCKET_ENVIRONMENT:-kwhku_environment}" "180d"
create_bucket_if_missing "${INFLUXDB_BUCKET_DEVICE_STATUS:-kwhku_device_status}" "90d"
create_bucket_if_missing "${INFLUXDB_BUCKET_ANOMALY:-kwhku_anomaly}" "365d"
