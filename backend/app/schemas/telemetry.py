from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class TelemetryIngestRequest(BaseModel):
    apiKey: str | None = Field(default=None, description="Fallback API key for legacy firmware")
    customerId: str = Field(..., min_length=1, max_length=32)
    deviceId: str = Field(..., min_length=1, max_length=64)
    timestamp: datetime | str | None = None
    voltageV: float = Field(default=0.0, ge=0.0, le=300.0)
    currentA: float = Field(default=0.0, ge=0.0, le=1000.0)
    powerW: float = Field(default=0.0, ge=0.0, le=1e7)
    energyKwh: float = Field(..., ge=0.0, le=1e9)
    frequencyHz: float = Field(default=0.0, ge=0.0, le=1000.0)
    powerFactor: float = Field(default=0.0, ge=0.0, le=1.0)
    temperatureC: float | None = None
    humidityPct: float | None = None
    source: str = Field(default="ESP32", max_length=64)


class TelemetryIngestResponse(BaseModel):
    ok: bool = True
    message: str = "Reading saved"
    customerId: str
    deviceId: str
    timestamp: str
    receivedAt: str
    environmentSaved: bool = False
    counterDropDetected: bool = False


class LcdDashboardRequest(BaseModel):
    apiKey: str | None = None
    customerId: str = Field(..., min_length=1, max_length=32)
    deviceId: str = Field(..., min_length=1, max_length=64)


class TelemetryReadingOut(BaseModel):
    timestamp: str
    customerId: str
    deviceId: str
    locationId: str | None = None
    voltageV: float
    currentA: float
    powerW: float
    energyKwh: float
    frequencyHz: float
    powerFactor: float
    source: str = "ESP32"


class EnvironmentReadingOut(BaseModel):
    timestamp: str
    customerId: str
    deviceId: str
    locationId: str | None = None
    temperatureC: float
    humidityPct: float


class TelemetryHistoryResponse(BaseModel):
    ok: bool = True
    rows: list[TelemetryReadingOut]
    count: int


class TelemetryLatestResponse(BaseModel):
    ok: bool = True
    rows: list[dict[str, Any]]
