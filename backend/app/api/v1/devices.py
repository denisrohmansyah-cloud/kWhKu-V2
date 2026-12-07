from datetime import datetime, timezone
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import (
    CurrentUser,
    authenticate_device,
    get_current_user,
    require_admin,
    resolve_customer_scope,
)
from app.core.config import Settings, get_settings
from app.core.security import hash_secret
from app.db.postgres import get_db
from app.models.alarm_relay import ConnectionLog, IncidentLog
from app.models.customer_device import Customer, Device
from app.schemas.location_device import DeviceCreate, DeviceUpdate
from app.services.alarm_service import AlarmService
from app.services.relay_service import RelayService

router = APIRouter(prefix="/devices", tags=["Devices"])


def _serialize_device(d: Device) -> dict:
    return {
        "deviceId": d.device_id,
        "customerId": d.customer_id,
        "locationId": d.location_id,
        "name": d.name,
        "hardwareType": d.hardware_type,
        "firmwareVersion": d.firmware_version,
        "status": d.status,
        "lastSeenAt": d.last_seen_at.isoformat() if d.last_seen_at else None,
        "lastStatusChangeAt": d.last_status_change_at.isoformat() if d.last_status_change_at else None,
        "active": d.active,
        "hasDedicatedApiKey": bool(d.api_key_hash),
    }


@router.get("")
def list_devices(
    customer_id: str | None = Query(default=None),
    location_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    scoped_customer = resolve_customer_scope(user, customer_id)
    q = db.query(Device)
    if scoped_customer:
        q = q.filter(Device.customer_id == scoped_customer)
    if location_id:
        q = q.filter(Device.location_id == location_id)
    if status_filter:
        q = q.filter(Device.status == status_filter.upper())
    rows = [_serialize_device(d) for d in q.order_by(Device.device_id.asc()).all()]
    return {"ok": True, "rows": rows, "count": len(rows)}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_device(
    payload: DeviceCreate,
    _admin: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if db.query(Device).filter(Device.device_id == payload.deviceId.strip()).first():
        raise HTTPException(status_code=409, detail="Device ID sudah terdaftar.")
    cust = db.query(Customer).filter(Customer.customer_id == payload.customerId.strip()).first()
    if not cust:
        raise HTTPException(status_code=404, detail="Pelanggan tidak ditemukan.")

    raw_key = None
    key_hash = None
    if payload.generateApiKey:
        raw_key = f"kwh_{secrets.token_urlsafe(32)}"
        key_hash = hash_secret(raw_key)

    device = Device(
        device_id=payload.deviceId.strip(),
        customer_id=cust.customer_id,
        location_id=payload.locationId or cust.location_id,
        name=payload.name or payload.deviceId.strip(),
        hardware_type=payload.hardwareType,
        firmware_version=payload.firmwareVersion,
        api_key_hash=key_hash,
    )
    db.add(device)
    db.commit()
    db.refresh(device)

    out = _serialize_device(device)
    if raw_key:
        out["deviceApiKey"] = raw_key
    return {"ok": True, "device": out}


@router.get("/{device_id}")
def get_device(
    device_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Perangkat tidak ditemukan.")
    resolve_customer_scope(user, device.customer_id)
    return {"ok": True, "device": _serialize_device(device)}


@router.patch("/{device_id}")
def update_device(
    device_id: str,
    payload: DeviceUpdate,
    _admin: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Perangkat tidak ditemukan.")
    if payload.customerId is not None:
        cust = db.query(Customer).filter(Customer.customer_id == payload.customerId).first()
        if not cust:
            raise HTTPException(status_code=404, detail="Pelanggan tujuan tidak ditemukan.")
        device.customer_id = cust.customer_id
    if payload.locationId is not None:
        device.location_id = payload.locationId
    if payload.name is not None:
        device.name = payload.name
    if payload.firmwareVersion is not None:
        device.firmware_version = payload.firmwareVersion
    if payload.active is not None:
        device.active = payload.active

    raw_key = None
    if payload.rotateApiKey:
        raw_key = f"kwh_{secrets.token_urlsafe(32)}"
        device.api_key_hash = hash_secret(raw_key)

    db.commit()
    db.refresh(device)
    out = _serialize_device(device)
    if raw_key:
        out["deviceApiKey"] = raw_key
    return {"ok": True, "device": out}


@router.get("/{device_id}/config")
def get_device_config(
    device_id: str,
    customer_id: str | None = Query(default=None),
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    device = db.query(Device).filter(Device.device_id == device_id, Device.active.is_(True)).first()
    if not device:
        raise HTTPException(status_code=404, detail="Unknown device/customer")
    target_cust = customer_id or device.customer_id
    customer, device = authenticate_device(
        db=db,
        settings=settings,
        customer_id=target_cust,
        device_id=device_id,
        header_key=x_device_key,
    )
    alarm_svc = AlarmService(settings)
    relay_svc = RelayService(settings)
    alarm_cfg = alarm_svc.serialize_config(alarm_svc.get_or_create_config(db, customer.customer_id))
    relay_cfg = relay_svc.serialize_config(db, customer.customer_id)
    return {
        "ok": True,
        "customerId": customer.customer_id,
        "deviceId": device.device_id,
        "config": alarm_cfg,
        "relayConfig": relay_cfg,
        "serverTime": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/{device_id}/connections")
def get_device_connections(
    device_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Perangkat tidak ditemukan.")
    resolve_customer_scope(user, device.customer_id)
    rows = (
        db.query(ConnectionLog)
        .filter(ConnectionLog.device_id == device_id)
        .order_by(ConnectionLog.timestamp.desc())
        .limit(limit)
        .all()
    )
    return {
        "ok": True,
        "rows": [
            {
                "timestamp": r.timestamp.isoformat(),
                "customerId": r.customer_id,
                "deviceId": r.device_id,
                "status": r.status,
                "lastReceivedAt": r.last_received_at.isoformat() if r.last_received_at else "",
                "details": r.details,
            }
            for r in rows
        ],
    }


@router.get("/{device_id}/incidents")
def get_device_incidents(
    device_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Perangkat tidak ditemukan.")
    resolve_customer_scope(user, device.customer_id)
    rows = (
        db.query(IncidentLog)
        .filter(IncidentLog.device_id == device_id)
        .order_by(IncidentLog.timestamp.desc())
        .limit(limit)
        .all()
    )
    return {
        "ok": True,
        "rows": [
            {
                "timestamp": r.timestamp.isoformat(),
                "customerId": r.customer_id,
                "deviceId": r.device_id,
                "eventType": r.event_type,
                "severity": r.severity,
                "message": r.message,
                "resolvedAt": r.resolved_at.isoformat() if r.resolved_at else "",
            }
            for r in rows
        ],
    }
