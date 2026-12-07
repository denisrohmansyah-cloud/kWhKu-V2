from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, get_current_user, resolve_customer_scope
from app.core.config import Settings, get_settings
from app.db.postgres import get_db
from app.models.alarm_relay import AlarmState
from app.models.customer_device import Customer
from app.schemas.alarm_relay import AlarmConfigPayload
from app.services.alarm_service import AlarmService

router = APIRouter(prefix="/alarms", tags=["Alarms"])


@router.get("")
def list_alarms(
    customer_id: str | None = Query(default=None),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    scoped = resolve_customer_scope(user, customer_id)
    q = db.query(Customer).filter(Customer.active.is_(True))
    if scoped:
        q = q.filter(Customer.customer_id == scoped)
    customers = q.order_by(Customer.customer_id.asc()).all()

    svc = AlarmService(settings)
    rows = []
    for c in customers:
        cfg = svc.serialize_config(svc.get_or_create_config(db, c.customer_id))
        st = db.query(AlarmState).filter(AlarmState.customer_id == c.customer_id).first()
        rows.append(
            {
                "customerId": c.customer_id,
                "customerName": c.name,
                "config": cfg,
                "activeAlerts": st.active_alerts if st else {},
                "lastReminderAt": st.last_reminder_at.isoformat() if (st and st.last_reminder_at) else None,
            }
        )
    return {"ok": True, "rows": rows, "count": len(rows)}


@router.get("/config/{customer_id}")
def get_alarm_config(
    customer_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    cid = resolve_customer_scope(user, customer_id) or customer_id
    cust = db.query(Customer).filter(Customer.customer_id == cid, Customer.active.is_(True)).first()
    if not cust:
        raise HTTPException(status_code=404, detail="Pelanggan tidak ditemukan.")
    svc = AlarmService(settings)
    cfg = svc.serialize_config(svc.get_or_create_config(db, cid))
    return {"ok": True, "customerId": cid, "config": cfg}


@router.put("/config/{customer_id}")
def save_alarm_config(
    customer_id: str,
    payload: AlarmConfigPayload,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    cid = resolve_customer_scope(user, customer_id) or customer_id
    cust = db.query(Customer).filter(Customer.customer_id == cid, Customer.active.is_(True)).first()
    if not cust:
        raise HTTPException(status_code=404, detail="Pelanggan tidak ditemukan atau tidak aktif.")
    svc = AlarmService(settings)
    saved = svc.save_config(db, cid, payload, actor=user.username)
    return {
        "ok": True,
        "customerId": cid,
        "config": saved,
        "message": "Konfigurasi alarm tersimpan dan flag interlock relay disinkronkan.",
    }
