from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_influx
from app.core.config import Settings, get_settings
from app.db.influx import InfluxBackendProtocol
from app.db.postgres import check_postgres_health, get_db

router = APIRouter(tags=["Health"])


@router.get("/health")
def health_check(
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
    settings: Settings = Depends(get_settings),
):
    pg_ok = check_postgres_health(db)
    influx_ok = influx.ping()
    return {
        "ok": pg_ok,
        "service": settings.app_name,
        "version": settings.app_version,
        "postgres": "ok" if pg_ok else "error",
        "influxdb": "ok" if influx_ok else "unavailable",
        "time": datetime.now(timezone.utc).isoformat(),
    }
