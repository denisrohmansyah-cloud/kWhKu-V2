from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query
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
from app.models.customer_device import Customer
from app.schemas.alarm_relay import (
    DeviceRelayAckRequest,
    DeviceRelayBaseRequest,
    DeviceRelayStatusRequest,
    RelayCommandCreate,
    RelayConfigPayload,
)
from app.services.relay_service import RelayService
from app.services.telegram_service import TelegramService

router = APIRouter(prefix="/relay", tags=["Relay Control"])


@router.get("/status")
def get_relay_status(
    customer_id: str | None = Query(default=None),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    scoped = resolve_customer_scope(user, customer_id)
    svc = RelayService(settings)
    rows = svc.get_relay_status(db, target_customer_id=scoped)
    return {"ok": True, "rows": rows}


@router.get("/history")
def get_relay_history(
    customer_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    scoped = resolve_customer_scope(user, customer_id)
    svc = RelayService(settings)
    rows = svc.get_relay_history(db, target_customer_id=scoped, limit=limit)
    return {"ok": True, "rows": rows, "total": len(rows), "limit": limit}


@router.put("/config/{customer_id}")
def save_relay_config(
    customer_id: str,
    payload: RelayConfigPayload,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    cid = resolve_customer_scope(user, customer_id) or customer_id
    cust = db.query(Customer).filter(Customer.customer_id == cid, Customer.active.is_(True)).first()
    if not cust:
        raise HTTPException(status_code=404, detail="Pelanggan tidak ditemukan atau tidak aktif.")
    svc = RelayService(settings)
    cfg = svc.save_config(db, cid, payload, actor=user.username)
    return {
        "ok": True,
        "config": cfg,
        "message": "Konfigurasi relay tersimpan. Menunggu ESP32 mengambil konfigurasi.",
    }


@router.post("/command")
def send_relay_command(
    payload: RelayCommandCreate,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    target_cid = resolve_customer_scope(user, payload.customerId)
    if not target_cid:
        raise HTTPException(status_code=400, detail="customerId wajib diisi.")
    svc = RelayService(settings)
    res = svc.queue_command(
        db,
        customer_id=target_cid,
        mode=payload.mode,
        desired_state=payload.desiredState,
        actor=user.username,
        from_telegram=False,
    )
    if not res.get("ok"):
        code = 409 if res.get("status") == "PENDING" else 400
        raise HTTPException(status_code=code, detail=res.get("message", "Perintah relay ditolak."))
    return res


@router.post("/device/poll")
def device_relay_poll(
    payload: DeviceRelayBaseRequest,
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
    db: Session = Depends(get_db),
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
    svc = RelayService(settings)
    return svc.device_poll(db, customer.customer_id, device.device_id)


@router.post("/device/ack")
def device_relay_ack(
    payload: DeviceRelayAckRequest,
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
    settings: Settings = Depends(get_settings),
):
    _customer, device = authenticate_device(
        db=db,
        settings=settings,
        customer_id=payload.customerId.strip(),
        device_id=payload.deviceId.strip(),
        header_key=x_device_key,
        body_key=payload.apiKey,
    )
    svc = RelayService(settings)
    tg = TelegramService(settings)
    res = svc.device_ack(db, influx, tg, device, payload)
    return res


@router.post("/device/status")
def device_relay_status(
    payload: DeviceRelayStatusRequest,
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
    settings: Settings = Depends(get_settings),
):
    _customer, device = authenticate_device(
        db=db,
        settings=settings,
        customer_id=payload.customerId.strip(),
        device_id=payload.deviceId.strip(),
        header_key=x_device_key,
        body_key=payload.apiKey,
    )
    svc = RelayService(settings)
    return svc.device_status(db, influx, device, payload)
