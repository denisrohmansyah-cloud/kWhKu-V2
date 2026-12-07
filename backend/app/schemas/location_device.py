from typing import Literal
from pydantic import BaseModel, Field, field_validator


class LocationCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=32)
    name: str = Field(..., min_length=2, max_length=120)
    category: str = Field(default="Rumah Tangga", min_length=2, max_length=64)
    address: str | None = None
    timezone: str = Field(default="Asia/Jakarta", max_length=64)


class LocationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    category: str | None = Field(default=None, min_length=2, max_length=64)
    address: str | None = None
    timezone: str | None = Field(default=None, max_length=64)
    active: bool | None = None


class DeviceCreate(BaseModel):
    deviceId: str = Field(..., min_length=2, max_length=64)
    customerId: str = Field(..., min_length=2, max_length=32)
    locationId: str | None = None
    name: str | None = Field(default=None, max_length=120)
    hardwareType: str = Field(default="ESP32+PZEM004T+DHT11", max_length=64)
    firmwareVersion: str | None = Field(default=None, max_length=32)
    generateApiKey: bool = False


class DeviceUpdate(BaseModel):
    customerId: str | None = Field(default=None, max_length=32)
    locationId: str | None = None
    name: str | None = Field(default=None, max_length=120)
    firmwareVersion: str | None = Field(default=None, max_length=32)
    active: bool | None = None
    rotateApiKey: bool = False


class CustomerCreate(BaseModel):
    customerId: str = Field(..., pattern=r"^PLG-[A-Za-z0-9-]{2,20}$")
    name: str = Field(..., min_length=1, max_length=120)
    meterId: str = Field(..., min_length=1, max_length=64)
    locationId: str | None = None
    mode: Literal["PRABAYAR", "PASCABAYAR"] = "PASCABAYAR"
    tariffRpPerKwh: float = Field(..., gt=0, le=100000)
    powerVa: int = Field(default=1300, gt=0, le=1000000)
    tokenBalanceRp: float = Field(default=0.0, ge=0)
    monthlyTargetRp: float = Field(default=0.0, ge=0)

    @field_validator("customerId", mode="before")
    @classmethod
    def upper_id(cls, v: str) -> str:
        return str(v or "").strip().upper()


class CustomerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    meterId: str | None = Field(default=None, min_length=1, max_length=64)
    locationId: str | None = None
    mode: Literal["PRABAYAR", "PASCABAYAR"] | None = None
    tariffRpPerKwh: float | None = Field(default=None, gt=0, le=100000)
    powerVa: int | None = Field(default=None, gt=0, le=1000000)
    monthlyTargetRp: float | None = Field(default=None, ge=0)
    active: bool | None = None


class TokenAddRequest(BaseModel):
    amountRp: float = Field(..., gt=0, le=10_000_000)
    note: str = Field(default="Penambahan saldo internal", max_length=255)


class PowerRequestCreate(BaseModel):
    requestedPowerVa: int
    reason: str = Field(..., min_length=5, max_length=500)

    @field_validator("requestedPowerVa")
    @classmethod
    def check_allowed_va(cls, v: int) -> int:
        allowed = {900, 1300, 2200, 3500, 5500, 6600, 7700, 10600}
        if v not in allowed:
            raise ValueError(f"requestedPowerVa harus salah satu dari {sorted(allowed)}")
        return v


class PowerRequestReview(BaseModel):
    decision: Literal["DISETUJUI", "DITOLAK"]
    chosenTariffRpPerKwh: float | None = Field(default=None, gt=0, le=100000)
