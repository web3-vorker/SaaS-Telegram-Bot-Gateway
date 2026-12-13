from dataclasses import dataclass
from dotenv import load_dotenv
import os

# Load .env from TG Bot Gateway root (two levels up from this file). If missing, fall back to default loader.
_env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".env"))
if os.path.exists(_env_path):
    load_dotenv(_env_path)
else:
    load_dotenv()

@dataclass
class GatewayConfig:
    api_url: str
    database_url: str
    redis_dsn: str | None
    analytics_redis_url: str | None
    use_redis_storage: bool
    webhook_host: str
    webhook_port: int
    runtime_host: str
    runtime_port: int
    internal_api_key: str | None
    onboarding_to_gateway_secret: str | None
    webhook_base_url: str | None
    mode: str

    @classmethod
    def from_env(cls) -> "GatewayConfig":
        api_url = os.getenv("API_URL", "http://localhost:8000")
        database_url = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./gateway.db")
        use_redis_storage = os.getenv("USE_REDIS_STORAGE", "false").lower() in ("1", "true", "yes")
        redis_dsn = os.getenv("REDIS_DSN")
        analytics_redis_url = os.getenv("ANALYTICS_REDIS_URL")
        webhook_host = os.getenv("WEBHOOK_HOST", "0.0.0.0")
        webhook_port = int(os.getenv("WEBHOOK_PORT", "8001"))
        runtime_host = os.getenv("RUNTIME_HOST", "127.0.0.1")
        runtime_port = int(os.getenv("RUNTIME_PORT", "8002"))
        internal_api_key = os.getenv("GATEWAY_INTERNAL_API_KEY")
        onboarding_to_gateway_secret = os.getenv("ONBOARDING_TO_GATEWAY_SECRET")
        webhook_base_url = os.getenv("WEBHOOK_BASE_URL")
        mode = os.getenv("MODE", "polling").lower()

        return cls(
            api_url=api_url,
            database_url=database_url,
            redis_dsn=redis_dsn,
            analytics_redis_url=analytics_redis_url,
            use_redis_storage=use_redis_storage,
            webhook_host=webhook_host,
            webhook_port=webhook_port,
            runtime_host=runtime_host,
            runtime_port=runtime_port,
            internal_api_key=internal_api_key,
            onboarding_to_gateway_secret=onboarding_to_gateway_secret,
            webhook_base_url=webhook_base_url,
            mode=mode,
        )


gateway_config = GatewayConfig.from_env()
