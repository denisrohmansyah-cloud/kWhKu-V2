from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import (
    CurrentUser,
    authenticate_device,
    get_current_user,
    get_influx,
    resolve_customer_scope,
)
from app.core.config import Settings, get_settings
from app.db.influx import InfluxBackendProtocol
from app.db.postgres import get_db
from app.models.customer_device import BillingResetPeriod, Customer, Device
from app.schemas.telemetry import (
    LcdDashboardRequest,
    TelemetryHistoryResponse,
    TelemetryIngestRequest,
    TelemetryIngestResponse,
    TelemetryLatestResponse,
)
from app.services.energy_service import apply_reset_baseline, energy_between
from app.services.telegram_service import TelegramService
from app.services.telemetry_service import TelemetryService

router = APIRouter(prefix="/telemetry", tags=["Telemetry"])


def _serialize_ts(val: Any) -> str:
    if isinstance(val, datetime):
        return (val if val.tzinfo else val.replace(tzinfo=timezone.utc)).isoformat()
    return str(val or "")


@router.post("", response_model=TelemetryIngestResponse, status_code=status.HTTP_201_CREATED)
def ingest_telemetry(
    payload: TelemetryIngestRequest,
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
    settings: Settings = Depends(get_settings),
):
    customer, device = authenticate_device(
        db=db,
        settings=settings,
        customer_id=payload.customerId.strip(),
        device_id=payload.deviceId.strip(),
        header_key=x_device_key,
        body_key=payload.apiKey,
    )
    svc = TelemetryService(settings)
    tg = TelegramService(settings)
    try:
        res = svc.ingest(db, influx, tg, customer, device, payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return TelemetryIngestResponse(**res)


@router.get("/latest", response_model=TelemetryLatestResponse)
def get_latest_telemetry(
    customer_id: str | None = Query(default=None),
    device_id: str | None = Query(default=None),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
    settings: Settings = Depends(get_settings),
):
    scoped_customer = resolve_customer_scope(user, customer_id)
    electrical = influx.query_latest_electrical(customer_id=scoped_customer, device_id=device_id)
    env_rows = influx.query_latest_environment(customer_id=scoped_customer, device_id=device_id)
    env_by_dev = {r["deviceId"]: r for r in env_rows}

    dev_q = db.query(Device).filter(Device.active.is_(True))
    if scoped_customer:
        dev_q = dev_q.filter(Device.customer_id == scoped_customer)
    if device_id:
        dev_q = dev_q.filter(Device.device_id == device_id)
    devices = {d.device_id: d for d in dev_q.all()}

    now = datetime.now(timezone.utc)
    rows = []
    for r in electrical:
        d = devices.get(r["deviceId"])
        ts = r["timestamp"]
        ts_dt = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
        if ts_dt.tzinfo is None:
            ts_dt = ts_dt.replace(tzinfo=timezone.utc)
        online = (now - ts_dt).total_seconds() <= settings.device_offline_minutes * 60
        env = env_by_dev.get(r["deviceId"])
        rows.append(
            {
                "timestamp": ts_dt.isoformat(),
                "customerId": r["customerId"],
                "deviceId": r["deviceId"],
                "locationId": r.get("locationId") or (d.location_id if d else None),
                "voltageV": r["voltageV"],
                "currentA": r["currentA"],
                "powerW": r["powerW"],
                "energyKwh": r["energyKwh"],
                "frequencyHz": r["frequencyHz"],
                "powerFactor": r["powerFactor"],
                "temperatureC": env["temperatureC"] if env else None,
                "humidityPct": env["humidityPct"] if env else None,
                "online": online,
                "status": d.status if d else ("ONLINE" if online else "OFFLINE"),
                "source": r.get("source", "ESP32"),
            }
        )
    return TelemetryLatestResponse(ok=True, rows=rows)


@router.get("/history", response_model=TelemetryHistoryResponse)
def get_telemetry_history(
    customer_id: str | None = Query(default=None),
    device_id: str | None = Query(default=None),
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=1000),
    user: CurrentUser = Depends(get_current_user),
    influx: InfluxBackendProtocol = Depends(get_influx),
):
    scoped_customer = resolve_customer_scope(user, customer_id)
    rows = influx.query_electrical(
        customer_id=scoped_customer,
        device_id=device_id,
        start=start,
        end=end,
        limit=limit,
    )
    formatted = [
        {
            "timestamp": _serialize_ts(r["timestamp"]),
            "customerId": r["customerId"],
            "deviceId": r["deviceId"],
            "locationId": r.get("locationId"),
            "voltageV": r["voltageV"],
            "currentA": r["currentA"],
            "powerW": r["powerW"],
            "energyKwh": r["energyKwh"],
            "frequencyHz": r["frequencyHz"],
            "powerFactor": r["powerFactor"],
            "source": r.get("source", "ESP32"),
        }
        for r in rows
    ]
    return TelemetryHistoryResponse(ok=True, rows=formatted, count=len(formatted))


@router.get("/temperature")
def get_temperature_history(
    customer_id: str | None = Query(default=None),
    device_id: str | None = Query(default=None),
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: CurrentUser = Depends(get_current_user),
    influx: InfluxBackendProtocol = Depends(get_influx),
):
    scoped_customer = resolve_customer_scope(user, customer_id)
    rows = influx.query_environment(
        customer_id=scoped_customer,
        device_id=device_id,
        start=start,
        end=end,
        limit=limit,
    )
    formatted = [
        {
            "timestamp": _serialize_ts(r["timestamp"]),
            "customerId": r["customerId"],
            "deviceId": r["deviceId"],
            "locationId": r.get("locationId"),
            "temperatureC": r["temperatureC"],
            "humidityPct": r["humidityPct"],
        }
        for r in rows
    ]
    return {"ok": True, "rows": formatted, "count": len(formatted)}


@router.post("/lcd-dashboard")
def get_device_lcd_dashboard(
    payload: LcdDashboardRequest,
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
    settings: Settings = Depends(get_settings),
):
    customer, device = authenticate_device(
        db=db,
        settings=settings,
        customer_id=payload.customerId.strip(),
        device_id=payload.deviceId.strip(),
        header_key=x_device_key,
        body_key=payload.apiKey,
    )
    now = datetime.now(timezone.utc)
    local_now = now.astimezone(settings.tz)
    month_start = datetime(local_now.year, local_now.month, 1, tzinfo=settings.tz)

    all_readings = influx.query_electrical(
        customer_id=customer.customer_id,
        device_id=device.device_id,
        start=month_start.astimezone(timezone.utc),
        limit=50000,
    )
    latest = all_readings[0] if all_readings else None

    reset_row = (
        db.query(BillingResetPeriod)
        .filter(BillingResetPeriod.customer_id == customer.customer_id)
        .order_by(BillingResetPeriod.reset_at.desc())
        .first()
    )
    calc_readings = apply_reset_baseline(
        all_readings,
        customer.customer_id,
        reset_row.reset_at if reset_row else None,
        reset_row.baseline_energy_kwh if reset_row else None,
    )
    energy_month = energy_between(
        calc_readings, month_start.timestamp() * 1000.0, now.timestamp() * 1000.0
    )
    tariff = float(customer.tariff_rp_per_kwh or settings.default_tariff_rp_per_kwh)
    cost_month = energy_month * tariff

    temps = influx.query_latest_environment(
        customer_id=customer.customer_id,
        device_id=device.device_id,
    )
    latest_temp = temps[0] if temps else None

    online = False
    if latest:
        ts = latest["timestamp"]
        ts_dt = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
        if ts_dt.tzinfo is None:
            ts_dt = ts_dt.replace(tzinfo=timezone.utc)
        online = (now - ts_dt).total_seconds() <= settings.device_offline_minutes * 60

    return {
        "ok": True,
        "customerId": customer.customer_id,
        "deviceId": device.device_id,
        "tariffRpPerKwh": tariff,
        "energyMonthKwh": energy_month,
        "costMonthRp": cost_month,
        "latest": {
            "timestamp": _serialize_ts(latest["timestamp"]),
            "customerId": latest["customerId"],
            "meterId": latest["deviceId"],
            "voltageV": latest["voltageV"],
            "currentA": latest["currentA"],
            "powerW": latest["powerW"],
            "energyKwh": latest["energyKwh"],
            "frequencyHz": latest["frequencyHz"],
            "powerFactor": latest["powerFactor"],
            "source": latest.get("source", "ESP32"),
        }
        if latest
        else None,
        "temperature": {
            "temperatureC": latest_temp["temperatureC"],
            "humidityPct": latest_temp["humidityPct"],
            "timestamp": _serialize_ts(latest_temp["timestamp"]),
        }
        if latest_temp
        else None,
        "online": online,
        "serverTime": now.isoformat(),
    }
