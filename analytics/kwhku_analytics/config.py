from dataclasses import dataclass
import os


@dataclass(frozen=True)
class AnalyticsConfig:
    api_base_url: str
    analytics_api_key: str
    bearer_token: str
    timeout_seconds: float = 10.0

    @classmethod
    def from_env(cls) -> "AnalyticsConfig":
        return cls(
            api_base_url=os.getenv("KWHKU_API_BASE_URL", "http://localhost:8000").rstrip("/"),
            analytics_api_key=os.getenv("ANALYTICS_API_KEY", ""),
            bearer_token=os.getenv("KWHKU_BEARER_TOKEN", ""),
            timeout_seconds=float(os.getenv("ANALYTICS_HTTP_TIMEOUT", "10.0")),
        )
