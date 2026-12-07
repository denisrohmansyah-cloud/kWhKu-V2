from functools import lru_cache
from zoneinfo import ZoneInfo
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "kWh-Ku API"
    app_version: str = "2.0.0"
    app_env: str = "development"
    app_debug: bool = False
    app_timezone: str = "Asia/Jakarta"
    cors_origins: str = "http://localhost:3000,http://localhost:5500"

    jwt_secret_key: str = Field(default="dev-only-insecure-secret-change-in-env")
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 360

    device_global_api_key: str = Field(default="")
    analytics_api_key: str = Field(default="")

    database_url: str = Field(default="sqlite:///./kwhku_dev.db")

    influxdb_url: str = "http://localhost:8086"
    influxdb_org: str = "kwhku"
    influxdb_token: str = ""
    influxdb_bucket_electrical: str = "kwhku_electrical"
    influxdb_bucket_environment: str = "kwhku_environment"
    influxdb_bucket_device_status: str = "kwhku_device_status"
    influxdb_bucket_anomaly: str = "kwhku_anomaly"

    telegram_bot_token: str = ""
    telegram_bot_username: str = "kWhKuMonitoringBot"
    telegram_chat_ids: str = ""
    telegram_webhook_secret: str = ""

    default_tariff_rp_per_kwh: float = 1500.0
    device_offline_minutes: int = 3
    relay_heartbeat_stale_seconds: int = 15
    relay_command_expire_seconds: int = 120
    enable_background_scheduler: bool = True

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.app_timezone)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def telegram_global_chat_ids(self) -> list[str]:
        return [c.strip() for c in self.telegram_chat_ids.split(",") if c.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
