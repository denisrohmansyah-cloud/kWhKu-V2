from typing import Literal
from pydantic import BaseModel, Field, model_validator


class AlarmConfigPayload(BaseModel):
    alarmEnabled: bool = True
    alarmDeviceOfflineEnabled: bool = True
    buzzerEnabled: bool = True
    alarmVoltageMinEnabled: bool = True
    alarmVoltageMaxEnabled: bool = True
    alarmCurrentMaxEnabled: bool = True
    alarmPowerMaxEnabled: bool = True
    alarmFrequencyMinEnabled: bool = True
    alarmFrequencyMaxEnabled: bool = True
    alarmPowerFactorMinEnabled: bool = True
    alarmTemperatureMaxEnabled: bool = True
    alarmHumidityMinEnabled: bool = True
    alarmHumidityMaxEnabled: bool = True

    minVoltageV: float = Field(default=198.0, ge=0.0, le=300.0)
    maxVoltageV: float = Field(default=231.0, ge=0.0, le=300.0)
    maxCurrentA: float = Field(default=4.0, ge=0.001, le=1000.0)
    maxPowerW: float = Field(default=800.0, ge=0.0, le=10_000_000.0)
    minFrequencyHz: float = Field(default=49.5, ge=0.0, le=1000.0)
    maxFrequencyHz: float = Field(default=50.5, ge=0.0, le=1000.0)
    minPowerFactor: float = Field(default=0.85, ge=0.0, le=1.0)
    maxTemperatureC: float = Field(default=30.0, ge=0.0, le=50.0)
    minHumidityPct: float = Field(default=40.0, ge=0.0, le=100.0)
    maxHumidityPct: float = Field(default=70.0, ge=0.0, le=100.0)

    reminderEnabled: bool = True
    reminderIntervalMinutes: int = Field(default=30, ge=5, le=1440)

    @model_validator(mode="after")
    def validate_bounds(self):
        if self.minVoltageV >= self.maxVoltageV:
            raise ValueError("minVoltageV harus lebih kecil dari maxVoltageV")
        if self.minFrequencyHz >= self.maxFrequencyHz:
            raise ValueError("minFrequencyHz harus lebih kecil dari maxFrequencyHz")
        if self.minHumidityPct >= self.maxHumidityPct:
            raise ValueError("minHumidityPct harus lebih kecil dari maxHumidityPct")
        return self


class RelayConfigPayload(BaseModel):
    enabled: bool = False
    mode: Literal["MANUAL", "AUTO"] = "MANUAL"
    autoRecover: bool = True
    recoverStableSeconds: int = Field(default=60, ge=10, le=600)

    alarmVoltageMinEnabled: bool = False
    alarmVoltageMaxEnabled: bool = False
    alarmCurrentMaxEnabled: bool = False
    alarmPowerMaxEnabled: bool = False
    alarmFrequencyMinEnabled: bool = False
    alarmFrequencyMaxEnabled: bool = False
    alarmPowerFactorMinEnabled: bool = False
    alarmTemperatureMaxEnabled: bool = False
    alarmHumidityMinEnabled: bool = False
    alarmHumidityMaxEnabled: bool = False

    @model_validator(mode="after")
    def validate_auto_flags(self):
        if self.mode == "AUTO":
            flags = [
                self.alarmVoltageMinEnabled,
                self.alarmVoltageMaxEnabled,
                self.alarmCurrentMaxEnabled,
                self.alarmPowerMaxEnabled,
                self.alarmFrequencyMinEnabled,
                self.alarmFrequencyMaxEnabled,
                self.alarmPowerFactorMinEnabled,
                self.alarmTemperatureMaxEnabled,
                self.alarmHumidityMinEnabled,
                self.alarmHumidityMaxEnabled,
            ]
            if not any(flags):
                raise ValueError("Mode AUTO memerlukan minimal satu parameter alarm aktif.")
        return self


class RelayCommandCreate(BaseModel):
    customerId: str | None = None
    mode: Literal["MANUAL", "AUTO_RESET"] = "MANUAL"
    desiredState: Literal["ON", "OFF"]


class DeviceRelayBaseRequest(BaseModel):
    apiKey: str | None = None
    customerId: str = Field(..., min_length=1, max_length=32)
    deviceId: str = Field(..., min_length=1, max_length=64)


class DeviceRelayAckRequest(DeviceRelayBaseRequest):
    commandId: str = Field(..., min_length=1, max_length=64)
    outputState: str = Field(..., max_length=16)
    detail: str = Field(default="", max_length=255)
    decisionState: str = Field(default="UNKNOWN", max_length=16)
    decisionReason: str = Field(default="", max_length=255)
    voltageV: float | None = None
    currentA: float | None = None
    powerW: float | None = None
    energyKwh: float | None = None
    frequencyHz: float | None = None
    powerFactor: float | None = None
    temperatureC: float | None = None
    humidityPct: float | None = None


class DeviceRelayStatusRequest(DeviceRelayBaseRequest):
    outputState: str = Field(..., max_length=16)
    detail: str = Field(default="", max_length=255)
    decisionState: str = Field(default="UNKNOWN", max_length=16)
    decisionReason: str = Field(default="", max_length=255)
    voltageV: float | None = None
    currentA: float | None = None
    powerW: float | None = None
    energyKwh: float | None = None
    frequencyHz: float | None = None
    powerFactor: float | None = None
    temperatureC: float | None = None
    humidityPct: float | None = None
