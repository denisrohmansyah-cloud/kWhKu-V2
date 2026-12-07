from datetime import datetime, timedelta, timezone
import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, get_current_user, get_influx, require_admin, resolve_customer_scope
from app.core.config import Settings, get_settings
from app.core.security import hash_secret
from app.db.influx import InfluxBackendProtocol
from app.db.postgres import get_db
from app.models.alarm_relay import AlarmConfig, RelayConfig
from app.models.customer_device import BillingResetPeriod, Customer, Device, TokenLedger
from app.models.user import Role, User
from app.schemas.location_device import CustomerCreate, CustomerUpdate, TokenAddRequest
from app.services.energy_service import (
    apply_reset_baseline,
    daily_usage,
    energy_between,
    estimate_daily_cost,
)

router = APIRouter(prefix="/customers", tags=["Customers & Energy"])


def _gen_token_code() -> str:
    digits = "".join(str(secrets.randbelow(10)) for _ in range(20))
    return "-".join(digits[i : i + 4] for i in range(0, 20, 4))


def _serialize_customer(c: Customer, meter_id: str = "") -> dict[str, Any]:
    return {
        "customerId": c.customer_id,
        "name": c.name,
        "meterId": meter_id,
        "locationId": c.location_id,
        "mode": c.mode,
        "tariffRpPerKwh": float(c.tariff_rp_per_kwh),
        "powerVa": c.power_va,
        "tokenBalanceRp": float(c.token_balance_rp),
        "monthlyTargetRp": float(c.monthly_target_rp),
        "active": c.active,
    }


def _build_dashboard_payload(
    *,
    db: Session,
    influx: InfluxBackendProtocol,
    settings: Settings,
    user: CurrentUser,
    target_customer_id: str | None = None,
) -> dict[str, Any]:
    scoped = resolve_customer_scope(user, target_customer_id)
    q = db.query(Customer).filter(Customer.active.is_(True))
    if scoped:
        q = q.filter(Customer.customer_id == scoped)
    selected = q.order_by(Customer.customer_id.asc()).all()

    now = datetime.now(timezone.utc)
    local_now = now.astimezone(settings.tz)
    month_start = datetime(local_now.year, local_now.month, 1, tzinfo=settings.tz)
    query_start = now - timedelta(days=62)

    result_customers = []
    recent_readings = []
    daily_rows: list[dict[str, Any]] = []

    for c in selected:
        device = db.query(Device).filter(Device.customer_id == c.customer_id, Device.active.is_(True)).first()
        meter_id = device.device_id if device else ""

        rs = influx.query_electrical(customer_id=c.customer_id, start=query_start, limit=20000)
        reset_row = (
            db.query(BillingResetPeriod)
            .filter(BillingResetPeriod.customer_id == c.customer_id)
            .order_by(BillingResetPeriod.reset_at.desc())
            .first()
        )
        calc_readings = apply_reset_baseline(
            rs,
            c.customer_id,
            reset_row.reset_at if reset_row else None,
            reset_row.baseline_energy_kwh if reset_row else None,
        )
        latest = rs[0] if rs else None
        energy_month = energy_between(
            calc_readings, month_start.timestamp() * 1000.0, now.timestamp() * 1000.0
        )
        tariff = float(c.tariff_rp_per_kwh or settings.default_tariff_rp_per_kwh)
        cost_month = energy_month * tariff

        online = False
        latest_out = None
        if latest:
            ts = latest["timestamp"]
            ts_dt = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
            if ts_dt.tzinfo is None:
                ts_dt = ts_dt.replace(tzinfo=timezone.utc)
            online = (now - ts_dt).total_seconds() <= settings.device_offline_minutes * 60
            latest_out = {
                "timestamp": ts_dt.isoformat(),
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

        mode = c.mode.upper()
        balance = float(c.token_balance_rp or 0.0)
        daily_cost = estimate_daily_cost(calc_readings, tariff, now=now)
        est_days = (balance / daily_cost) if (mode == "PRABAYAR" and daily_cost > 0) else None

        result_customers.append(
            {
                "customerId": c.customer_id,
                "name": c.name,
                "meterId": meter_id,
                "locationId": c.location_id,
                "mode": mode,
                "tariffRpPerKwh": tariff,
                "powerVa": c.power_va,
                "monthlyTargetRp": float(c.monthly_target_rp or 0.0),
                "energyMonthKwh": energy_month,
                "costMonthRp": cost_month,
                "latest": latest_out,
                "online": online,
                "tokenBalanceRp": balance,
                "estimatedDaysLeft": est_days,
                "dailyCostRp": daily_cost,
                "active": c.active,
            }
        )

        for r in rs[:100]:
            ts = r["timestamp"]
            ts_str = ts.isoformat() if isinstance(ts, datetime) else str(ts)
            recent_readings.append(
                {
                    "timestamp": ts_str,
                    "customerId": r["customerId"],
                    "meterId": r["deviceId"],
                    "voltageV": r["voltageV"],
                    "currentA": r["currentA"],
                    "powerW": r["powerW"],
                    "energyKwh": r["energyKwh"],
                    "frequencyHz": r["frequencyHz"],
                    "powerFactor": r["powerFactor"],
                    "source": r.get("source", "ESP32"),
                }
            )
        daily_rows.extend(daily_usage(calc_readings, tariff, c.customer_id, tz_name=settings.app_timezone))

    recent_readings.sort(key=lambda r: r["timestamp"], reverse=True)
    return {
        "ok": True,
        "role": user.role,
        "customers": result_customers,
        "readings": recent_readings[:100],
        "daily": daily_rows,
        "serverTime": now.isoformat(),
    }


@router.get("/dashboard")
def get_dashboard_all(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
    settings: Settings = Depends(get_settings),
):
    return _build_dashboard_payload(db=db, influx=influx, settings=settings, user=user)


@router.get("/{customer_id}/dashboard")
def get_dashboard_customer(
    customer_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
    settings: Settings = Depends(get_settings),
):
    return _build_dashboard_payload(
        db=db, influx=influx, settings=settings, user=user, target_customer_id=customer_id
    )


@router.get("")
def list_customers(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(Customer)
    if user.role != "ADMIN":
        q = q.filter(Customer.customer_id == user.customer_id)
    customers = q.order_by(Customer.customer_id.asc()).all()
    rows = []
    for c in customers:
        dev = db.query(Device).filter(Device.customer_id == c.customer_id, Device.active.is_(True)).first()
        rows.append(_serialize_customer(c, dev.device_id if dev else ""))
    return {"ok": True, "rows": rows, "count": len(rows)}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_customer(
    payload: CustomerCreate,
    _admin: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cid = payload.customerId
    if db.query(Customer).filter(Customer.customer_id == cid).first():
        raise HTTPException(status_code=409, detail="ID pelanggan sudah digunakan.")
    if db.query(Device).filter(Device.device_id == payload.meterId.strip()).first():
        raise HTTPException(status_code=409, detail="ID meter/device sudah digunakan.")

    role_cust = db.query(Role).filter(Role.name == "PELANGGAN").first()
    if role_cust is None:
        role_cust = Role(name="PELANGGAN", description="Customer role")
        db.add(role_cust)
        db.flush()

    customer = Customer(
        customer_id=cid,
        name=payload.name.strip(),
        location_id=payload.locationId,
        mode=payload.mode,
        tariff_rp_per_kwh=payload.tariffRpPerKwh,
        power_va=payload.powerVa,
        token_balance_rp=payload.tokenBalanceRp,
        monthly_target_rp=payload.monthlyTargetRp,
        active=True,
    )
    db.add(customer)

    device = Device(
        device_id=payload.meterId.strip(),
        customer_id=cid,
        location_id=payload.locationId,
        name=f"Meter {payload.name.strip()}",
        active=True,
    )
    db.add(device)

    temp_pin = f"{secrets.randbelow(900000) + 100000}"
    db.add(
        User(
            username=cid,
            pin_hash=hash_secret(temp_pin),
            full_name=payload.name.strip(),
            role_id=role_cust.id,
            customer_id=cid,
            active=True,
        )
    )
    db.add(AlarmConfig(customer_id=cid, updated_by="SYSTEM_DEFAULT"))
    db.add(RelayConfig(customer_id=cid, updated_by="SYSTEM_DEFAULT"))
    db.commit()

    return {
        "ok": True,
        "customerId": cid,
        "temporaryPin": temp_pin,
        "message": "Pelanggan dibuat. Bagikan PIN sementara secara aman dan minta pengguna menggantinya.",
    }


@router.patch("/{customer_id}")
def update_customer(
    customer_id: str,
    payload: CustomerUpdate,
    _admin: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cid = customer_id.strip().upper()
    cust = db.query(Customer).filter(Customer.customer_id == cid).first()
    if not cust:
        raise HTTPException(status_code=404, detail="Pelanggan tidak ditemukan.")

    if payload.name is not None:
        cust.name = payload.name.strip()
    if payload.locationId is not None:
        cust.location_id = payload.locationId
    if payload.mode is not None:
        cust.mode = payload.mode
    if payload.tariffRpPerKwh is not None:
        cust.tariff_rp_per_kwh = payload.tariffRpPerKwh
    if payload.powerVa is not None:
        cust.power_va = payload.powerVa
    if payload.monthlyTargetRp is not None:
        cust.monthly_target_rp = payload.monthlyTargetRp
    if payload.active is not None:
        cust.active = payload.active

    if payload.meterId is not None:
        new_meter = payload.meterId.strip()
        dev = db.query(Device).filter(Device.customer_id == cid).first()
        if dev and dev.device_id != new_meter:
            if db.query(Device).filter(Device.device_id == new_meter).first():
                raise HTTPException(status_code=409, detail="ID meter baru sudah terdaftar.")
            dev.device_id = new_meter

    db.commit()
    return {"ok": True, "customerId": cid, "message": "Data pelanggan berhasil diperbarui."}


@router.post("/{customer_id}/reset-period")
def reset_calculation_period(
    customer_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
):
    cid = resolve_customer_scope(user, customer_id) or customer_id
    latest_list = influx.query_latest_electrical(customer_id=cid)
    if not latest_list:
        raise HTTPException(
            status_code=400,
            detail="Belum ada pembacaan energi. Reset periode belum dapat dibuat.",
        )
    baseline_kwh = float(latest_list[0]["energyKwh"])
    reset_at = datetime.now(timezone.utc)
    db.add(
        BillingResetPeriod(
            customer_id=cid,
            reset_at=reset_at,
            baseline_energy_kwh=baseline_kwh,
        )
    )
    db.commit()
    return {
        "ok": True,
        "resetAt": reset_at.isoformat(),
        "baselineEnergyKwh": baseline_kwh,
        "message": "Periode perhitungan baru dimulai. Counter sensor dan riwayat mentah tidak diubah.",
    }


@router.get("/{customer_id}/energy-summary")
def get_energy_summary(
    customer_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
    settings: Settings = Depends(get_settings),
):
    cid = resolve_customer_scope(user, customer_id) or customer_id
    cust = db.query(Customer).filter(Customer.customer_id == cid).first()
    if not cust:
        raise HTTPException(status_code=404, detail="Pelanggan tidak ditemukan.")

    now = datetime.now(timezone.utc)
    local_now = now.astimezone(settings.tz)
    month_start = datetime(local_now.year, local_now.month, 1, tzinfo=settings.tz)
    rs = influx.query_electrical(customer_id=cid, start=now - timedelta(days=62), limit=20000)
    reset_row = (
        db.query(BillingResetPeriod)
        .filter(BillingResetPeriod.customer_id == cid)
        .order_by(BillingResetPeriod.reset_at.desc())
        .first()
    )
    calc_readings = apply_reset_baseline(
        rs,
        cid,
        reset_row.reset_at if reset_row else None,
        reset_row.baseline_energy_kwh if reset_row else None,
    )
    tariff = float(cust.tariff_rp_per_kwh or settings.default_tariff_rp_per_kwh)
    energy_month = energy_between(
        calc_readings, month_start.timestamp() * 1000.0, now.timestamp() * 1000.0
    )
    daily_cost = estimate_daily_cost(calc_readings, tariff, now=now)
    return {
        "ok": True,
        "customerId": cid,
        "tariffRpPerKwh": tariff,
        "energyMonthKwh": energy_month,
        "costMonthRp": energy_month * tariff,
        "dailyCostRp": daily_cost,
        "daily": daily_usage(calc_readings, tariff, cid, tz_name=settings.app_timezone),
    }


@router.get("/{customer_id}/tokens")
def list_customer_tokens(
    customer_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cid = resolve_customer_scope(user, customer_id) or customer_id
    cust = db.query(Customer).filter(Customer.customer_id == cid).first()
    rows = (
        db.query(TokenLedger)
        .filter(TokenLedger.customer_id == cid)
        .order_by(TokenLedger.created_at.desc())
        .limit(200)
        .all()
    )
    return {
        "ok": True,
        "rows": [
            {
                "createdAt": r.created_at.isoformat(),
                "customerId": r.customer_id,
                "name": cust.name if cust else r.customer_id,
                "amountRp": float(r.amount_rp),
                "balanceAfterRp": float(r.balance_after_rp),
                "tokenCode": r.token_code,
                "note": r.note or "",
            }
            for r in rows
        ],
    }


@router.post("/{customer_id}/tokens", status_code=status.HTTP_201_CREATED)
def add_token_balance(
    customer_id: str,
    payload: TokenAddRequest,
    admin: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    cid = customer_id.strip().upper()
    cust = db.query(Customer).filter(Customer.customer_id == cid).first()
    if not cust:
        raise HTTPException(status_code=404, detail="Pelanggan tidak ditemukan.")
    if cust.mode.upper() != "PRABAYAR":
        raise HTTPException(status_code=400, detail="Saldo token hanya untuk pelanggan prabayar.")

    new_balance = float(cust.token_balance_rp or 0.0) + payload.amountRp
    cust.token_balance_rp = new_balance
    code = _gen_token_code()
    db.add(
        TokenLedger(
            customer_id=cid,
            amount_rp=payload.amountRp,
            balance_after_rp=new_balance,
            token_code=code,
            note=payload.note,
            created_by=admin.username,
        )
    )
    db.commit()
    return {
        "ok": True,
        "balanceRp": new_balance,
        "tokenCode": code,
        "message": "Saldo internal berhasil diperbarui. Ini bukan penerbitan token PLN resmi.",
    }
