from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, get_current_user, require_admin
from app.db.postgres import get_db
from app.models.customer_device import Customer
from app.models.location import Location
from app.schemas.location_device import LocationCreate, LocationUpdate

router = APIRouter(prefix="/locations", tags=["Locations"])


def _serialize_location(loc: Location) -> dict:
    return {
        "id": loc.id,
        "code": loc.code,
        "name": loc.name,
        "category": loc.category,
        "address": loc.address,
        "timezone": loc.timezone,
        "active": loc.active,
        "createdAt": loc.created_at.isoformat() if loc.created_at else None,
    }


@router.get("")
def list_locations(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role == "ADMIN":
        rows = db.query(Location).order_by(Location.code.asc()).all()
    else:
        cust = db.query(Customer).filter(Customer.customer_id == user.customer_id).first()
        if cust and cust.location_id:
            rows = db.query(Location).filter(Location.id == cust.location_id).all()
        else:
            rows = []
    return {"ok": True, "rows": [_serialize_location(x) for x in rows], "count": len(rows)}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_location(
    payload: LocationCreate,
    _admin: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    code = payload.code.strip().upper()
    if db.query(Location).filter(Location.code == code).first():
        raise HTTPException(status_code=409, detail="Kode lokasi sudah digunakan.")
    loc = Location(
        code=code,
        name=payload.name.strip(),
        category=payload.category.strip(),
        address=payload.address,
        timezone=payload.timezone.strip(),
    )
    db.add(loc)
    db.commit()
    db.refresh(loc)
    return {"ok": True, "location": _serialize_location(loc)}


@router.get("/{location_id}")
def get_location(
    location_id: str,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    loc = db.query(Location).filter(Location.id == location_id).first()
    if not loc:
        raise HTTPException(status_code=404, detail="Lokasi tidak ditemukan.")
    if user.role != "ADMIN":
        cust = db.query(Customer).filter(Customer.customer_id == user.customer_id).first()
        if not cust or cust.location_id != loc.id:
            raise HTTPException(status_code=403, detail="Tidak memiliki akses ke lokasi ini.")
    return {"ok": True, "location": _serialize_location(loc)}


@router.patch("/{location_id}")
def update_location(
    location_id: str,
    payload: LocationUpdate,
    _admin: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    loc = db.query(Location).filter(Location.id == location_id).first()
    if not loc:
        raise HTTPException(status_code=404, detail="Lokasi tidak ditemukan.")
    if payload.name is not None:
        loc.name = payload.name.strip()
    if payload.category is not None:
        loc.category = payload.category.strip()
    if payload.address is not None:
        loc.address = payload.address
    if payload.timezone is not None:
        loc.timezone = payload.timezone.strip()
    if payload.active is not None:
        loc.active = payload.active
    db.commit()
    db.refresh(loc)
    return {"ok": True, "location": _serialize_location(loc)}
