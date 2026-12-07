from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import decode_access_token, safe_equal, verify_secret
from app.db.influx import InfluxBackendProtocol, get_influx_service
from app.db.postgres import get_db
from app.models.customer_device import Customer, Device
from app.models.user import Permission, Role, RolePermission, User

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class CurrentUser:
    username: str
    name: str
    role: str
    customer_id: str
    permissions: list[str]


def get_influx(settings: Settings = Depends(get_settings)) -> InfluxBackendProtocol:
    return get_influx_service(settings)


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CurrentUser:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Autentikasi diperlukan. Sertakan Bearer token.",
        )
    try:
        payload = decode_access_token(credentials.credentials, settings)
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesi berakhir. Silakan masuk kembali.",
        )
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesi tidak valid. Silakan masuk kembali.",
        )

    username = str(payload.get("sub") or "")
    user = db.query(User).filter(User.username == username, User.active.is_(True)).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Akun tidak aktif atau sesi tidak valid.",
        )

    role_obj = db.query(Role).filter(Role.id == user.role_id).first()
    role_name = role_obj.name.upper() if role_obj else "PELANGGAN"

    if role_name == "PELANGGAN":
        cust = (
            db.query(Customer)
            .filter(Customer.customer_id == user.customer_id, Customer.active.is_(True))
            .first()
        )
        if not cust:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Akun pelanggan tidak aktif atau tidak ditemukan.",
            )

    perms = [
        p.code
        for p in db.query(Permission)
        .join(RolePermission, Permission.id == RolePermission.permission_id)
        .filter(RolePermission.role_id == user.role_id)
        .all()
    ]
    return CurrentUser(
        username=user.username,
        name=user.full_name,
        role=role_name,
        customer_id="" if role_name == "ADMIN" else (user.customer_id or ""),
        permissions=perms,
    )


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Akses admin diperlukan.",
        )
    return user


def resolve_customer_scope(user: CurrentUser, requested_customer_id: str | None) -> str | None:
    if user.role == "ADMIN":
        return requested_customer_id.strip() if requested_customer_id else None
    if requested_customer_id and requested_customer_id.strip() != user.customer_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tidak memiliki akses ke data pelanggan ini.",
        )
    return user.customer_id


def authenticate_device(
    *,
    db: Session,
    settings: Settings,
    customer_id: str,
    device_id: str,
    header_key: str | None,
    body_key: str | None = None,
) -> tuple[Customer, Device]:
    supplied = (header_key or body_key or "").strip()
    if not supplied:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized device")

    customer = (
        db.query(Customer)
        .filter(Customer.customer_id == customer_id, Customer.active.is_(True))
        .first()
    )
    device = (
        db.query(Device)
        .filter(
            Device.device_id == device_id,
            Device.customer_id == customer_id,
            Device.active.is_(True),
        )
        .first()
    )
    if not customer or not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown device/customer")

    per_device_ok = bool(device.api_key_hash) and verify_secret(supplied, device.api_key_hash)
    global_key = settings.device_global_api_key.strip()
    global_ok = (
        bool(global_key)
        and not global_key.startswith("CHANGE_ME")
        and not global_key.startswith("REPLACE_")
        and safe_equal(supplied, global_key)
    )
    if not (per_device_ok or global_ok):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized device")

    return customer, device


def require_analytics_or_admin(
    x_analytics_key: Annotated[str | None, Header(alias="X-Analytics-Key")] = None,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> str:
    if x_analytics_key:
        ak = settings.analytics_api_key.strip()
        if ak and not ak.startswith("CHANGE_ME") and safe_equal(x_analytics_key.strip(), ak):
            return "ANALYTICS_SERVICE"
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid analytics key")

    user = get_current_user(credentials, db, settings)
    if user.role not in ("ADMIN", "ANALYTICS"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Akses analytics/admin diperlukan.")
    return user.username
