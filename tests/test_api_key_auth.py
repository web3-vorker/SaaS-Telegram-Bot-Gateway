import pytest
from fastapi import HTTPException

from api.routers.router import api_key_validator
from bot.config.gateway_config import gateway_config


@pytest.mark.asyncio
async def test_api_key_validator_accepts_billing_service_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gateway_config, "billing_service_key", "shared-test-key")

    assert await api_key_validator(x_api_key="shared-test-key") is None


@pytest.mark.asyncio
async def test_api_key_validator_rejects_incorrect_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gateway_config, "billing_service_key", "shared-test-key")

    with pytest.raises(HTTPException) as exc_info:
        await api_key_validator(x_api_key="wrong-test-key")

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_api_key_validator_fails_when_billing_service_key_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gateway_config, "billing_service_key", None)

    with pytest.raises(RuntimeError, match="BILLING_SERVICE_KEY is not set"):
        await api_key_validator(x_api_key="any-test-key")
