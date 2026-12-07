from datetime import datetime, timezone
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import (
    CurrentUser,
    get_current_user,
    get_influx,
    require_analytics_or_admin,
    resolve_customer_scope,
)
from app.db.influx import InfluxBackendProtocol
from app.db.postgres import get_db
from app.models.anomaly import AnomalyRecord
from app.models.customer_device import Customer, Device
from app.schemas.anomaly_telegram_settings import AnomalyCreateRequest

router = APIRouter(prefix="/anomalies", tags=["Anomalies"])


def _serialize_anomaly(a: AnomalyRecord) -> dict:
    return {
        "id": a.id,
        "customerId": a.customer_id,
        "deviceId": a.device_id,
        "locationId": a.location_id,
        "detectedAt": a.detected_at.isoformat(),
        "anomalyType": a.anomaly_type,
        "severity": a.severity,
        "score": a.score,
        "metricName": a.metric_name,
        "metricValue": a.metric_value,
        "expectedRange": a.expected_range,
        "modelVersion": a.model_version,
        "description": a.description,
        "acknowledged": a.acknowledged,
        "acknowledgedBy": a.acknowledged_by,
        "acknowledgedAt": a.acknowledged_at.isoformat() if a.acknowledged_at else None,
    }


@router.get("")
def list_anomalies(
    customer_id: str | None = Query(default=None),
    device_id: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    acknowledged: bool | None = Query(default=None),
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    scoped = resolve_customer_scope(user, customer_id)
    q = db.query(AnomalyRecord)
    if scoped:
        q = q.filter(AnomalyRecord.customer_id == scoped)
    if device_id:
        q = q.filter(AnomalyRecord.device_id == device_id)
    if severity:
        q = q.filter(AnomalyRecord.severity == severity.upper())
    if acknowledged is not None:
        q = q.filter(AnomalyRecord.acknowledged.is_(acknowledged))
    if start:
        q = q.filter(AnomalyRecord.detected_at >= start)
    if end:
        q = q.filter(AnomalyRecord.detected_at <= end)

    rows = [_serialize_anomaly(a) for a in q.order_by(AnomalyRecord.detected_at.desc()).limit(limit).all()]
    return {"ok": True, "rows": rows, "count": len(rows)}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_anomaly(
    payload: AnomalyCreateRequest,
    _actor: str = Depends(require_analytics_or_admin),
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
):
    cust = db.query(Customer).filter(Customer.customer_id == payload.customerId.strip()).first()
    dev = (
        db.query(Device)
        .filter(
            Device.device_id == payload.deviceId.strip(),
            Device.customer_id == payload.customerId.strip(),
        )
        .first()
    )
    if not cust or not dev:
        raise HTTPException(status_code=404, detail="Device/customer tidak ditemukan.")

    detected_at = payload.detectedAt or datetime.now(timezone.utc)
    if detected_at.tzinfo is None:
        detected_at = detected_at.replace(tzinfo=timezone.utc)

    anomaly_id = str(uuid.uuid4())
    location_id = dev.location_id or cust.location_id
    record = AnomalyRecord(
        id=anomaly_id,
        device_id=dev.device_id,
        customer_id=cust.customer_id,
        location_id=location_id,
        detected_at=detected_at,
        anomaly_type=payload.anomalyType.strip(),
        severity=payload.severity,
        score=payload.score,
        metric_name=payload.metricName,
        metric_value=payload.metricValue,
        expected_range=payload.expectedRange,
        model_version=payload.modelVersion,
        description=payload.description,
    )
    db.add(record)
    db.commit()
    db.refresh(record)

    influx.write_anomaly(
        anomaly_id=anomaly_id,
        customer_id=cust.customer_id,
        device_id=dev.device_id,
        location_id=location_id,
        detected_at=detected_at,
        anomaly_type=record.anomaly_type,
        severity=record.severity,
        score=record.score,
        metric_name=record.metric_name,
        metric_value=record.metric_value,
        model_version=record.model_version,
        description=record.description,
    )
    return {"ok": True, "anomaly": _serialize_anomaly(record)}


@router.patch("/{anomaly_id}/acknowledge")
def acknowledge_anomaly(
    anomaly_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    record = db.query(AnomalyRecord).filter(AnomalyRecord.id == anomaly_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Anomali tidak ditemukan.")
    resolve_customer_scope(user, record.customer_id)
    record.acknowledged = True
    record.acknowledged_by = user.username
    record.acknowledged_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(record)
    return {"ok": True, "anomaly": _serialize_anomaly(record)}
