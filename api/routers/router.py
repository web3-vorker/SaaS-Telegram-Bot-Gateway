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
  billing_service_key = gateway_config.billing_service_key

  if not billing_service_key:
      raise RuntimeError("BILLING_SERVICE_KEY is not set")

  if not secrets.compare_digest(x_api_key, billing_service_key):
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

  return {
    "success": True,
    "message": "The bot has been successfully registered",
    "bot_tg_id": record.bot_tg_id,
    "bot_username": record.bot_username,
    "runtime_started": False,
    "runtime_error": None,
  }


@bot_router.post("/internals/bots/activate")
async def activate_bot(
  session: SessionDep,
  bot_token: str | None = Body(default=None, embed=True),
  bot_tg_id: int | None = Body(default=None, embed=True),
  _: None = Depends(api_key_validator)
) -> dict:
  bot_service = BotRegistryService(session)

  return await bot_service.activate_bot(bot_token, bot_tg_id)


@bot_router.post("/internals/bots/deactivate")
async def deactivate_bot(
  session: SessionDep,
  bot_token: str | None = Body(default=None, embed=True),
  bot_tg_id: int | None = Body(default=None, embed=True),
  _: None = Depends(api_key_validator)
) -> dict:
  bot_service = BotRegistryService(session)

  return await bot_service.deactivate_bot(bot_token, bot_tg_id)


@bot_router.delete("/internals/bots/")
async def delete_bot(
  session: SessionDep,
  bot_token: str | None = Body(default=None, embed=True),
  bot_tg_id: int | None = Body(default=None, embed=True),
  _: None = Depends(api_key_validator)
) -> dict:
  bot_service = BotRegistryService(session)

  return await bot_service.delete_bot(bot_token, bot_tg_id)


@bot_router.get("/internals/bots")
async def get_active_bots(
  session: SessionDep,
  _: None = Depends(api_key_validator)
  ) -> list[BotRegistrySchema]:
  bot_service = BotRegistryService(session)

  return await bot_service.get_active_bots()