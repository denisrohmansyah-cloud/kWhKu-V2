from fastapi import APIRouter

from app.api.v1 import (
    alarms,
    anomalies,
    auth,
    customers,
    devices,
    health,
    locations,
    power_requests,
    relay,
    settings,
    telemetry,
    telegram,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(telemetry.router)
api_router.include_router(devices.router)
api_router.include_router(locations.router)
api_router.include_router(customers.router)
api_router.include_router(power_requests.router)
api_router.include_router(alarms.router)
api_router.include_router(relay.router)
api_router.include_router(anomalies.router)
api_router.include_router(telegram.router)
api_router.include_router(settings.router)
