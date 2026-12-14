import hashlib
import logging

class StructuredLoggerAdapter(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        extra = kwargs.get("extra", {})
        extra.update({
            key: value
            for key, value in list(kwargs.items())
            if key not in {"exc_info", "stack_info", "stacklevel", "extra"}
        })
        kwargs["extra"] = extra
        for key in list(extra.keys()):
            kwargs.pop(key, None)
        return msg, kwargs


def token_fingerprint(token: str) -> str:
    """Возвращает короткий безопасный хеш токена для логов вместо самого токена."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:8]


# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

logger = StructuredLoggerAdapter(logging.getLogger(__name__), {})