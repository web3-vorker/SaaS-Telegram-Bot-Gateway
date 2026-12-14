import pytest

from bot.handlers import client as client_handlers
from scripts.load_test_gateway import run_load_test


@pytest.mark.asyncio
async def test_synthetic_load_runs_updates_through_gateway_dispatcher():
    result = await run_load_test(
        bots=2,
        rps=20,
        duration=0.1,
        batch_size=4,
        max_inflight=8,
    )

    assert result["bots"] == 2
    assert result["submitted"] == result["target_updates"]
    assert result["processed"] == result["target_updates"]
    assert result["errors"] == 0
    assert result["achieved_updates_per_second"] > 0


@pytest.mark.asyncio
async def test_synthetic_load_rejects_empty_bot_pool():
    with pytest.raises(ValueError, match="must be positive"):
        await run_load_test(bots=0, rps=1, duration=0.1)


@pytest.mark.asyncio
async def test_catalog_scenario_calls_backend_through_real_handler(monkeypatch):
    requests = []

    async def fake_api_request(method, endpoint, data=None, params=None):
        requests.append((method, endpoint))
        return [
            {
                "id": 1,
                "name": "Load test service",
                "price": 100,
                "duration_minutes": 30,
            }
        ]

    monkeypatch.setattr(client_handlers, "api_request", fake_api_request)

    result = await run_load_test(
        bots=2,
        rps=20,
        duration=0.1,
        batch_size=4,
        max_inflight=8,
        scenario="catalog",
        api_key="test-key",
    )

    assert result["processed"] == result["target_updates"]
    assert result["backend_requests"] == result["target_updates"]
    assert result["backend_errors"] == 0
    assert requests == [("GET", "/api/v1/services/")] * result["target_updates"]
