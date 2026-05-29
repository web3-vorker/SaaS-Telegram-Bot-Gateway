from dataclasses import dataclass
from dotenv import load_dotenv
import json
import os

# Load .env from TG Bot Gateway root (two levels up from this file). If missing, fall back to default loader.
_env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".env"))
if os.path.exists(_env_path):
    load_dotenv(_env_path)
else:
    load_dotenv()

# Если python-dotenv не смог распарсить многострочный BUSINESSES, попробуем извлечь его вручную
_bs_env_val = os.getenv("BUSINESSES")
if (not _bs_env_val or (_bs_env_val.strip().startswith("[") and not _bs_env_val.strip().endswith("]"))) and os.path.exists(_env_path):
    try:
        import re
        with open(_env_path, "r", encoding="utf-8") as f:
            txt = f.read()
        m = re.search(r"BUSINESSES\s*=\s*(\[.*?\])", txt, flags=re.S)
        if m:
            os.environ["BUSINESSES"] = m.group(1).strip()
    except Exception:
        pass


def parse_businesses(value: str) -> dict[str, dict[str, object]]:
    """Parse BUSINESSES env variable into a mapping by bot token."""
    if not value:
        return {}

    try:
        parsed = json.loads(value)
    except Exception:
        return {}

    if not isinstance(parsed, list):
        return {}

    result: dict[str, dict[str, object]] = {}
    for item in parsed:
        if not isinstance(item, dict):
            continue

        bot_token = item.get("bot_token")
        api_key = item.get("api_key")
        owner_tg_id = item.get("owner_tg_id")

        if not bot_token or not api_key:
            continue

        if owner_tg_id is not None:
            try:
                owner_tg_id = int(owner_tg_id)
            except (ValueError, TypeError):
                owner_tg_id = None

        result[str(bot_token)] = {
            "api_key": str(api_key),
            "owner_tg_id": owner_tg_id,
        }

    return result


def parse_token_map(value: str) -> dict[str, str]:
    """Parse token->api_key mapping from environment string."""
    if not value:
        return {}

    value = value.strip()
    if not value:
        return {}

    # Попробуем JSON-формат first
    try:
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items()}
    except Exception:
        pass
    items = [item.strip() for item in value.split(",") if item.strip()]
    result: dict[str, str] = {}
    for item in items:
        if ":" not in item:
            continue
        token, api_key = item.split(":", 1)
        result[token.strip()] = api_key.strip()
    return result


@dataclass
class GatewayConfig:
    api_url: str
    bot_token_map: dict[str, str]
    owner_tg_id_map: dict[str, int | None]
    redis_dsn: str | None
    use_redis_storage: bool
    webhook_host: str
    webhook_port: int
    polling_tokens: list[str]

    @classmethod
    def from_env(cls) -> "GatewayConfig":
        api_url = os.getenv("API_URL", "http://localhost:8000")
        businesses = parse_businesses(os.getenv("BUSINESSES", ""))
        bot_token_map: dict[str, str] = {}
        owner_tg_id_map: dict[str, int | None] = {}

        if businesses:
            for token, data in businesses.items():
                bot_token_map[token] = data["api_key"]
                owner_tg_id_map[token] = data.get("owner_tg_id")
        else:
            bot_token_map = parse_token_map(os.getenv("BOT_TOKEN_MAP", ""))
            if not bot_token_map:
                # Fallback для существующей одноботовой конфигурации
                token = os.getenv("TELEGRAM_BOT_TOKEN")
                api_key = os.getenv("BOT_API_KEY")
                if token and api_key:
                    bot_token_map = {token: api_key}
                    owner_tg_id_map[token] = int(os.getenv("OWNER_TG_ID")) if os.getenv("OWNER_TG_ID") else None

        use_redis_storage = os.getenv("USE_REDIS_STORAGE", "false").lower() in ("1", "true", "yes")
        redis_dsn = os.getenv("REDIS_DSN")
        webhook_host = os.getenv("WEBHOOK_HOST", "0.0.0.0")
        webhook_port = int(os.getenv("WEBHOOK_PORT", "8001"))

        polling_tokens = list(bot_token_map.keys())

        return cls(
            api_url=api_url,
            bot_token_map=bot_token_map,
            owner_tg_id_map=owner_tg_id_map,
            redis_dsn=redis_dsn,
            use_redis_storage=use_redis_storage,
            webhook_host=webhook_host,
            webhook_port=webhook_port,
            polling_tokens=polling_tokens,
        )


gateway_config = GatewayConfig.from_env()
