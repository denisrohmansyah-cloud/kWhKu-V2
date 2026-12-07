from datetime import datetime, timezone
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, get_current_user, require_admin
from app.db.postgres import get_db
from app.models.customer_device import Customer, PowerRequest
from app.schemas.location_device import PowerRequestCreate, PowerRequestReview
from app.services.energy_service import tariff_for_power_va

router = APIRouter(prefix="/power-requests", tags=["Power Requests"])


@router.get("")
def list_power_requests(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(PowerRequest)
    if user.role != "ADMIN":
        q = q.filter(PowerRequest.customer_id == user.customer_id)
    rows = q.order_by(PowerRequest.created_at.desc()).all()
    names = {c.customer_id: c.name for c in db.query(Customer).all()}
    return {
        "ok": True,
        "rows": [
            {
                "requestId": r.request_id,
                "createdAt": r.created_at.isoformat(),
                "customerId": r.customer_id,
                "name": names.get(r.customer_id, r.customer_id),
                "currentPowerVa": r.current_power_va,
                "requestedPowerVa": r.requested_power_va,
                "reason": r.reason,
                "status": r.status,
                "reviewedAt": r.reviewed_at.isoformat() if r.reviewed_at else None,
                "reviewedBy": r.reviewed_by,
                "tariffRpPerKwh": float(r.approved_tariff_rp_per_kwh)
                if r.approved_tariff_rp_per_kwh is not None
                else None,
            }
            for r in rows
        ],
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def submit_power_request(
    payload: PowerRequestCreate,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "PELANGGAN":
        raise HTTPException(status_code=403, detail="Pengajuan hanya tersedia untuk akun pelanggan.")
    customer = db.query(Customer).filter(Customer.customer_id == user.customer_id).first()
    if not customer:
        raise HTTPException(status_code=404, detail="Data pelanggan tidak ditemukan.")
    pending = (
        db.query(PowerRequest)
        .filter(PowerRequest.customer_id == user.customer_id, PowerRequest.status == "MENUNGGU")
        .first()
    )
    if pending:
        raise HTTPException(status_code=409, detail="Masih ada pengajuan yang menunggu keputusan Admin.")
    if payload.requestedPowerVa <= customer.power_va:
        raise HTTPException(
            status_code=400,
            detail="Daya yang diajukan harus lebih tinggi dari daya saat ini.",
        )
    req_id = f"DAYA-{uuid.uuid4().hex[:8].upper()}"
    db.add(
        PowerRequest(
            request_id=req_id,
            customer_id=customer.customer_id,
            current_power_va=customer.power_va,
            requested_power_va=payload.requestedPowerVa,
            reason=payload.reason.strip(),
            status="MENUNGGU",
        )
    )
    db.commit()
    return {"ok": True, "requestId": req_id, "message": "Pengajuan penambahan daya berhasil dikirim."}


@router.post("/{request_id}/review")
def review_power_request(
    request_id: str,
    payload: PowerRequestReview,
    admin: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    req = db.query(PowerRequest).filter(PowerRequest.request_id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Pengajuan tidak ditemukan.")
    if req.status != "MENUNGGU":
        raise HTTPException(status_code=409, detail="Pengajuan sudah diproses.")

    now = datetime.now(timezone.utc)
    if payload.decision == "DISETUJUI":
        tariff = payload.chosenTariffRpPerKwh or tariff_for_power_va(req.requested_power_va)
        cust = db.query(Customer).filter(Customer.customer_id == req.customer_id).first()
        if not cust:
            raise HTTPException(status_code=404, detail="Pelanggan tidak ditemukan.")
        cust.power_va = req.requested_power_va
        cust.tariff_rp_per_kwh = tariff
        req.approved_tariff_rp_per_kwh = tariff

    req.status = payload.decision
    req.reviewed_by = admin.username
    req.reviewed_at = now
    db.commit()
    msg = (
        "Pengajuan disetujui; daya dan tarif telah diperbarui."
        if payload.decision == "DISETUJUI"
        else "Pengajuan ditolak."
    )
    return {"ok": True, "message": msg}
