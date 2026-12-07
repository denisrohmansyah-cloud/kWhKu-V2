from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class AnomalyCreateRequest(BaseModel):
    customerId: str = Field(..., min_length=1, max_length=32)
    deviceId: str = Field(..., min_length=1, max_length=64)
    detectedAt: datetime | None = None
    anomalyType: str = Field(..., min_length=2, max_length=64)
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "MEDIUM"
    score: float = Field(..., ge=0.0)
    metricName: str | None = Field(default=None, max_length=64)
    metricValue: float | None = None
    expectedRange: str | None = Field(default=None, max_length=64)
    modelVersion: str = Field(default="v1", max_length=32)
    description: str | None = Field(default=None, max_length=1000)


class SettingUpdateRequest(BaseModel):
    value: Any
    description: str | None = Field(default=None, max_length=255)
