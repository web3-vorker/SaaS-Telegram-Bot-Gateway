import asyncio
import os
import secrets

from fastapi import APIRouter, Body, Depends, HTTPException, Header
import httpx

from api.schemas.bot_registry import BotRegistrySchema
from bot.config.gateway_config import gateway_config
from bot.db.session import SessionDep
from bot.services.bot_registry import BotRegistryService

bot_router = APIRouter()

async def api_key_validator(x_api_key: str = Header(...)):
    onboarding_gateway_secret = gateway_config.onboarding_to_gateway_secret

    if not onboarding_gateway_secret:
        raise RuntimeError("ONBOARDING_TO_GATEWAY_SECRET is not set")
    
    if not secrets.compare_digest(x_api_key, onboarding_gateway_secret):
        raise HTTPException(status_code=401, detail="Sorry, but you need a valid API key to use this resource")


@bot_router.post("/internals/bots/registry")
async def register_bot(
  data: BotRegistrySchema,
  session: SessionDep,
  _: None = Depends(api_key_validator)
) -> dict:

  bot_service = BotRegistryService(session)

  record = await bot_service.register(
    bot_token=data.bot_token,
    api_key=data.api_key,
    owner_tg_id=data.owner_tg_id,
    timezone_offset_hours=data.timezone_offset_hours,
  )

  runtime_url = os.getenv("GATEWAY_RUNTIME_URL", "http://127.0.0.1:8002").rstrip("/")
  runtime_key = os.getenv("GATEWAY_INTERNAL_API_KEY")
  runtime_started = False
  runtime_error = None

  for attempt in range(3):
    try:
      async with httpx.AsyncClient(timeout=httpx.Timeout(10)) as client:
        response = await client.post(
          f"{runtime_url}/internal/runtime/bots/{record.bot_tg_id}/start",
          headers={"X-Gateway-Internal-Key": runtime_key or ""},
        )
        response.raise_for_status()
        runtime_started = True
        runtime_error = None
        break
    except (httpx.RequestError, httpx.HTTPStatusError) as exc:
      runtime_error = str(exc)
      if attempt < 2:
        await asyncio.sleep(2 ** attempt)

  if not runtime_started:
    await bot_service.mark_runtime_error(record.bot_tg_id, runtime_error or "Runtime start failed")

  return {
    "success": True,
    "message": "The bot has been successfully registered",
    "bot_tg_id": record.bot_tg_id,
    "runtime_started": runtime_started,
    "runtime_error": runtime_error,
  }


@bot_router.delete("/internals/bots/deactivate")
async def deactivate_bot(
  session: SessionDep,
  bot_token: str = Body(..., embed=True),

  _: None = Depends(api_key_validator)
) -> dict:
  bot_service = BotRegistryService(session)

  return await bot_service.deactivate_bot(bot_token)


@bot_router.get("/internals/bots")
async def get_active_bots(
    session: SessionDep,
    _: None = Depends(api_key_validator)
  ) -> list[BotRegistrySchema]:
  bot_service = BotRegistryService(session)

  return await bot_service.get_active_bots()