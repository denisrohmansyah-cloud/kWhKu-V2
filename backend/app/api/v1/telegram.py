from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, get_current_user, get_influx
from app.core.config import Settings, get_settings
from app.core.security import safe_equal
from app.db.influx import InfluxBackendProtocol
from app.db.postgres import get_db
from app.services.relay_service import RelayService
from app.services.telegram_service import TelegramService

router = APIRouter(prefix="/telegram", tags=["Telegram"])


@router.post("/webhook")
def telegram_webhook(
    update: dict[str, Any] = Body(...),
    kwhku_secret: str | None = Query(default=None),
    x_telegram_secret: Annotated[
        str | None, Header(alias="X-Telegram-Bot-Api-Secret-Token")
    ] = None,
    db: Session = Depends(get_db),
    influx: InfluxBackendProtocol = Depends(get_influx),
    settings: Settings = Depends(get_settings),
):
    expected = settings.telegram_webhook_secret.strip()
    supplied = (x_telegram_secret or kwhku_secret or "").strip()
    if not expected or expected.startswith("CHANGE_ME") or not safe_equal(expected, supplied):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized webhook")

    tg = TelegramService(settings)
    relay = RelayService(settings)
    return tg.process_webhook_update(db, update, relay, influx)


@router.get("/link-status")
def get_telegram_link_status(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    if user.role == "ADMIN":
        raise HTTPException(status_code=400, detail="Fitur ini khusus pelanggan.")
    return TelegramService(settings).get_link_status(db, user.customer_id)


@router.post("/link-code")
def create_telegram_link_code(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    if user.role == "ADMIN":
        raise HTTPException(status_code=400, detail="Pengaitan Telegram hanya tersedia untuk akun pelanggan.")
    return TelegramService(settings).create_link_code(db, user.customer_id, user.username)


@router.delete("/link")
def unlink_telegram(
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    if user.role == "ADMIN":
        raise HTTPException(status_code=400, detail="Fitur ini khusus pelanggan.")
    return TelegramService(settings).unlink(db, user.customer_id)
