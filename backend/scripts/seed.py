"""Idempotent database seed for roles, permissions, default admin, demo locations, customers, and devices."""
import os

from sqlalchemy.orm import Session

from app.core.security import hash_secret
from app.db.postgres import SessionLocal
from app.models.alarm_relay import AlarmConfig, RelayConfig
from app.models.customer_device import Customer, Device
from app.models.location import Location
from app.models.settings import AppSetting
from app.models.user import Permission, Role, RolePermission, User

DEFAULT_PERMISSIONS = [
    ("telemetry:write", "Ingest telemetry readings"),
    ("telemetry:read", "Read telemetry latest and history"),
    ("devices:read", "View devices and diagnostics"),
    ("devices:write", "Manage devices"),
    ("locations:read", "View locations"),
    ("locations:write", "Manage locations"),
    ("customers:read", "View customer profiles"),
    ("customers:write", "Manage customer profiles and tokens"),
    ("alarms:read", "View alarm configurations"),
    ("alarms:write", "Update alarm configurations"),
    ("relay:read", "View relay status and history"),
    ("relay:command", "Send relay commands and update relay config"),
    ("anomalies:read", "View anomaly events"),
    ("anomalies:write", "Ingest anomaly events"),
    ("settings:write", "Manage application settings"),
]

ROLE_PERMISSIONS = {
    "ADMIN": [p[0] for p in DEFAULT_PERMISSIONS],
    "PELANGGAN": [
        "telemetry:read",
        "devices:read",
        "locations:read",
        "customers:read",
        "alarms:read",
        "alarms:write",
        "relay:read",
        "relay:command",
        "anomalies:read",
    ],
    "ANALYTICS": [
        "telemetry:read",
        "devices:read",
        "locations:read",
        "anomalies:read",
        "anomalies:write",
    ],
}


def seed_database(db: Session) -> None:
    perms_by_code: dict[str, Permission] = {}
    for code, desc in DEFAULT_PERMISSIONS:
        perm = db.query(Permission).filter(Permission.code == code).first()
        if not perm:
            perm = Permission(code=code, description=desc)
            db.add(perm)
            db.flush()
        perms_by_code[code] = perm

    roles_by_name: dict[str, Role] = {}
    for role_name, perm_codes in ROLE_PERMISSIONS.items():
        role = db.query(Role).filter(Role.name == role_name).first()
        if not role:
            role = Role(name=role_name, description=f"{role_name} role")
            db.add(role)
            db.flush()
        roles_by_name[role_name] = role
        for code in perm_codes:
            p = perms_by_code[code]
            exists = (
                db.query(RolePermission)
                .filter(RolePermission.role_id == role.id, RolePermission.permission_id == p.id)
                .first()
            )
            if not exists:
                db.add(RolePermission(role_id=role.id, permission_id=p.id))

    admin_user = os.getenv("SEED_ADMIN_USERNAME", "admin")
    admin_pin = os.getenv("SEED_ADMIN_PIN", "admin123")
    if not db.query(User).filter(User.username == admin_user).first():
        db.add(
            User(
                username=admin_user,
                pin_hash=hash_secret(admin_pin),
                full_name="Administrator",
                role_id=roles_by_name["ADMIN"].id,
                customer_id=None,
                active=True,
            )
        )

    loc_demo = db.query(Location).filter(Location.code == "LOC-KOST-01").first()
    if not loc_demo:
        loc_demo = Location(
            code="LOC-KOST-01",
            name="Kost Demo kWh-Ku",
            category="Kamar Kost",
            address="Jl. Contoh No. 1, Jakarta",
            timezone="Asia/Jakarta",
            active=True,
        )
        db.add(loc_demo)
        db.flush()

    demo_customers = [
        ("PLG-001", "Pelanggan Demo 900 VA Subsidi", "ESP32-001", "PASCABAYAR", 605.0, 900, 0.0, 200000.0),
        ("PLG-002", "Pelanggan Demo 2200 VA", "ESP32-002", "PASCABAYAR", 1444.70, 2200, 0.0, 250000.0),
        ("PLG-003", "Pelanggan Demo 900 VA RTM", "ESP32-003", "PASCABAYAR", 1352.0, 900, 0.0, 150000.0),
    ]
    for cid, name, dev_id, mode, tariff, va, bal, target in demo_customers:
        if not db.query(Customer).filter(Customer.customer_id == cid).first():
            db.add(
                Customer(
                    customer_id=cid,
                    name=name,
                    location_id=loc_demo.id,
                    mode=mode,
                    tariff_rp_per_kwh=tariff,
                    power_va=va,
                    token_balance_rp=bal,
                    monthly_target_rp=target,
                    active=True,
                )
            )
            db.flush()
        if not db.query(Device).filter(Device.device_id == dev_id).first():
            db.add(
                Device(
                    device_id=dev_id,
                    customer_id=cid,
                    location_id=loc_demo.id,
                    name=f"Meter {name}",
                    active=True,
                )
            )
        if not db.query(User).filter(User.username == cid).first():
            db.add(
                User(
                    username=cid,
                    pin_hash=hash_secret("123456"),
                    full_name=name,
                    role_id=roles_by_name["PELANGGAN"].id,
                    customer_id=cid,
                    active=True,
                )
            )
        if not db.query(AlarmConfig).filter(AlarmConfig.customer_id == cid).first():
            db.add(AlarmConfig(customer_id=cid, updated_by="SYSTEM_DEFAULT"))
        if not db.query(RelayConfig).filter(RelayConfig.customer_id == cid).first():
            db.add(RelayConfig(customer_id=cid, updated_by="SYSTEM_DEFAULT"))

    defaults = [
        ("default_tariff_rp_per_kwh", 1500, "Tarif listrik default (Rp/kWh)"),
        ("device_offline_minutes", 3, "Batas waktu status perangkat offline (menit)"),
        ("relay_heartbeat_stale_seconds", 15, "Batas kedaluwarsa heartbeat relay (detik)"),
    ]
    for key, val, desc in defaults:
        if not db.query(AppSetting).filter(AppSetting.key == key).first():
            db.add(AppSetting(key=key, value=val, description=desc, updated_by="SYSTEM_SEED"))

    db.commit()


if __name__ == "__main__":
    with SessionLocal() as session:
        seed_database(session)
        print("Seed completed successfully.")
