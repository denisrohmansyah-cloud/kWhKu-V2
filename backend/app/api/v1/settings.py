from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, get_current_user, require_admin
from app.db.postgres import get_db
from app.models.settings import AppSetting
from app.schemas.anomaly_telegram_settings import SettingUpdateRequest

router = APIRouter(prefix="/settings", tags=["Settings"])


@router.get("")
def list_settings(
    _user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.query(AppSetting).order_by(AppSetting.key.asc()).all()
    return {
        "ok": True,
        "rows": [
            {
                "key": r.key,
                "value": r.value,
                "description": r.description,
                "updatedBy": r.updated_by,
                "updatedAt": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ],
    }


@router.put("/{key}")
def upsert_setting(
    key: str,
    payload: SettingUpdateRequest,
    admin: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
):
    clean_key = key.strip()
    row = db.query(AppSetting).filter(AppSetting.key == clean_key).first()
    now = datetime.now(timezone.utc)
    if row is None:
        row = AppSetting(
            key=clean_key,
            value=payload.value,
            description=payload.description,
            updated_by=admin.username,
            updated_at=now,
        )
        db.add(row)
    else:
        row.value = payload.value
        if payload.description is not None:
            row.description = payload.description
        row.updated_by = admin.username
        row.updated_at = now
    db.commit()
    db.refresh(row)
    return {
        "ok": True,
        "setting": {
            "key": row.key,
            "value": row.value,
            "description": row.description,
            "updatedBy": row.updated_by,
            "updatedAt": row.updated_at.isoformat(),
        },
    }
