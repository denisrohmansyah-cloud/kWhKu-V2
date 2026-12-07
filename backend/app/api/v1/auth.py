from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, get_current_user
from app.core.config import Settings, get_settings
from app.core.security import create_access_token, hash_secret, verify_secret
from app.db.postgres import get_db
from app.models.customer_device import Customer
from app.models.user import Permission, Role, RolePermission, User
from app.schemas.auth import ChangePinRequest, LoginRequest, LoginResponse, UserMeResponse

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    username = payload.username.strip()
    user = db.query(User).filter(User.username == username, User.active.is_(True)).first()
    now = datetime.now(timezone.utc)

    if user and user.locked_until:
        locked_until = (
            user.locked_until
            if user.locked_until.tzinfo
            else user.locked_until.replace(tzinfo=timezone.utc)
        )
        if now < locked_until:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Terlalu banyak percobaan login. Coba lagi sekitar 15 menit.",
            )
        user.locked_until = None
        user.failed_login_attempts = 0

    if not user or not verify_secret(payload.pin, user.pin_hash):
        if user:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= 5:
                user.locked_until = now + timedelta(minutes=15)
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Username/ID atau PIN tidak valid.",
        )

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    db.commit()

    role_obj = db.query(Role).filter(Role.id == user.role_id).first()
    role_name = role_obj.name.upper() if role_obj else "PELANGGAN"
    customer_id = ""
    display_name = user.full_name

    if role_name == "PELANGGAN":
        cust = (
            db.query(Customer)
            .filter(Customer.customer_id == user.customer_id, Customer.active.is_(True))
            .first()
        )
        if not cust:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Akun pelanggan tidak aktif atau tidak ditemukan.",
            )
        customer_id = cust.customer_id
        display_name = cust.name

    perms = [
        p.code
        for p in db.query(Permission)
        .join(RolePermission, Permission.id == RolePermission.permission_id)
        .filter(RolePermission.role_id == user.role_id)
        .all()
    ]
    token = create_access_token(
        subject=user.username,
        role=role_name,
        customer_id=customer_id,
        permissions=perms,
        settings=settings,
    )
    return LoginResponse(
        ok=True,
        accessToken=token,
        expiresInSeconds=settings.jwt_expire_minutes * 60,
        role=role_name,
        username=user.username,
        name=display_name,
        customerId=customer_id,
    )


@router.get("/me", response_model=UserMeResponse)
def get_me(user: CurrentUser = Depends(get_current_user)):
    return UserMeResponse(
        ok=True,
        username=user.username,
        name=user.name,
        role=user.role,
        customerId=user.customer_id,
        permissions=user.permissions,
    )


@router.post("/change-pin")
def change_pin(
    payload: ChangePinRequest,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    db_user = db.query(User).filter(User.username == user.username, User.active.is_(True)).first()
    if not db_user or not verify_secret(payload.currentPin, db_user.pin_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="PIN saat ini tidak sesuai.",
        )
    db_user.pin_hash = hash_secret(payload.newPin)
    db.commit()
    return {"ok": True, "message": "PIN berhasil diperbarui."}
