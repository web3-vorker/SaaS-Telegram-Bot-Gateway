import asyncio
import aiohttp
from bot.utils.logger import logger

# Конфигурация
from bot.config.config import bot_config
from bot.utils.context import current_api_key

API_KEY = bot_config.api_key
API_URL = bot_config.api_url


class SubscriptionInactiveError(Exception):
    """Исключение для неактивной подписки"""
    def __init__(self, message: str, business_id: int = None):
        self.message = message
        self.business_id = business_id
        super().__init__(self.message)


async def api_request(method: str, endpoint: str, data: dict = None, params: dict = None, api_key: str | None = None):
    """
    Выполняет запрос к API с улучшенной обработкой ошибок.
    
    Args:
        method: HTTP метод (GET, POST, DELETE)
        endpoint: API endpoint
        data: Данные для отправки
        params: Query параметры
        api_key: Ключ для конкретного бота/бизнеса
        
    Returns:
        JSON ответ от API
        
    Raises:
        SubscriptionInactiveError: Когда подписка бизнеса неактивна
        Exception: При других ошибках сети, таймауте или ошибках API
    """
    api_key = api_key or current_api_key.get() or API_KEY
    # Не добавляем заголовок, если api_key отсутствует; приводим к str, чтобы aiohttp не падал
    if api_key is None:
        headers = {}
    else:
        headers = {"X-API-Key": str(api_key)}
    url = f"{API_URL}{endpoint}"
    
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            try:
                if method == "GET":
                    async with session.get(url, headers=headers, params=(params or data)) as response:
                        if response.status == 429:
                            logger.warning(f"Rate limit exceeded for {endpoint}")
                            raise Exception("RATE_LIMIT")
                        if response.status == 401:
                            logger.error(f"Unauthorized request to {endpoint}")
                            raise Exception("UNAUTHORIZED")
                        if response.status == 404:
                            logger.warning(f"Resource not found: {endpoint}")
                            raise Exception("NOT_FOUND")
                        if response.status >= 500:
                            logger.error(f"Server error {response.status} for {endpoint}")
                            raise Exception(f"SERVER_ERROR: {response.status}")
                        if response.status == 403:
                            try:
                                error_data = await response.json()
                                # Проверяем структуру: {"detail": {"error": ...}} или {"error": ...}
                                if isinstance(error_data, dict):
                                    detail = error_data.get("detail", error_data)
                                    if isinstance(detail, dict) and detail.get("error") == "subscription_inactive":
                                        logger.warning(f"Subscription inactive for {endpoint}")
                                        business_id = detail.get("business_id")
                                        raise SubscriptionInactiveError(
                                            detail.get("message", "Подписка неактивна"),
                                            business_id=business_id
                                        )
                            except SubscriptionInactiveError:
                                raise
                            except (ValueError, aiohttp.ContentTypeError):
                                pass
                            error_text = await response.text()
                            logger.warning(f"Forbidden access to {endpoint}: {error_text}")
                            raise Exception("FORBIDDEN")
                        if response.status != 200:
                            error_text = await response.text()
                            logger.error(f"API error {response.status} for {endpoint}: {error_text}")
                            raise Exception(f"API_ERROR: {response.status}")
                        return await response.json()
                        
                elif method == "POST":
                    async with session.post(url, headers=headers, json=data, params=params) as response:
                        if response.status == 429:
                            logger.warning(f"Rate limit exceeded for {endpoint}")
                            raise Exception("RATE_LIMIT")
                        if response.status == 409:
                            logger.warning(f"Appointment limit reached for {endpoint}")
                            raise Exception("APPOINTMENT_LIMIT_REACHED")
                        if response.status == 401:
                            logger.error(f"Unauthorized request to {endpoint}")
                            raise Exception("UNAUTHORIZED")
                        if response.status == 404:
                            logger.warning(f"Resource not found: {endpoint}")
                            raise Exception("NOT_FOUND")
                        if response.status >= 500:
                            logger.error(f"Server error {response.status} for {endpoint}")
                            raise Exception(f"SERVER_ERROR: {response.status}")
                        if response.status == 403:
                            try:
                                error_data = await response.json()
                                # Проверяем структуру: {"detail": {"error": ...}} или {"error": ...}
                                if isinstance(error_data, dict):
                                    detail = error_data.get("detail", error_data)
                                    if isinstance(detail, dict) and detail.get("error") == "subscription_inactive":
                                        logger.warning(f"Subscription inactive for {endpoint}")
                                        business_id = detail.get("business_id")
                                        raise SubscriptionInactiveError(
                                            detail.get("message", "Подписка неактивна"),
                                            business_id=business_id
                                        )
                            except SubscriptionInactiveError:
                                raise
                            except (ValueError, aiohttp.ContentTypeError):
                                pass
                            error_text = await response.text()
                            logger.warning(f"Forbidden access to {endpoint}: {error_text}")
                            raise Exception("FORBIDDEN")
                        if response.status != 200:
                            error_text = await response.text()
                            logger.error(f"API error {response.status} for {endpoint}: {error_text}")
                            raise Exception(f"API_ERROR: {response.status}")
                        return await response.json()
                        
                elif method == "DELETE":
                    async with session.delete(url, headers=headers) as response:
                        if response.status == 429:
                            logger.warning(f"Rate limit exceeded for {endpoint}")
                            raise Exception("RATE_LIMIT")
                        if response.status == 401:
                            logger.error(f"Unauthorized request to {endpoint}")
                            raise Exception("UNAUTHORIZED")
                        if response.status == 404:
                            logger.warning(f"Resource not found: {endpoint}")
                            raise Exception("NOT_FOUND")
                        if response.status >= 500:
                            logger.error(f"Server error {response.status} for {endpoint}")
                            raise Exception(f"SERVER_ERROR: {response.status}")
                        if response.status == 403:
                            try:
                                error_data = await response.json()
                                # Проверяем структуру: {"detail": {"error": ...}} или {"error": ...}
                                if isinstance(error_data, dict):
                                    detail = error_data.get("detail", error_data)
                                    if isinstance(detail, dict) and detail.get("error") == "subscription_inactive":
                                        logger.warning(f"Subscription inactive for {endpoint}")
                                        business_id = detail.get("business_id")
                                        raise SubscriptionInactiveError(
                                            detail.get("message", "Подписка неактивна"),
                                            business_id=business_id
                                        )
                            except SubscriptionInactiveError:
                                raise
                            except (ValueError, aiohttp.ContentTypeError):
                                pass
                            error_text = await response.text()
                            logger.warning(f"Forbidden access to {endpoint}: {error_text}")
                            raise Exception("FORBIDDEN")
                        if response.status != 200:
                            error_text = await response.text()
                            logger.error(f"API error {response.status} for {endpoint}: {error_text}")
                            raise Exception(f"API_ERROR: {response.status}")
                        return await response.json()
                        
            except asyncio.TimeoutError:
                logger.error(f"Timeout error for {method} {endpoint}")
                raise Exception("TIMEOUT")
            except aiohttp.ClientConnectorError as e:
                logger.error(f"Connection error for {method} {endpoint}: {str(e)}")
                raise Exception(f"CONNECTION_ERROR: {str(e)}")
            except aiohttp.ClientError as e:
                logger.error(f"Client error for {method} {endpoint}: {str(e)}")
                raise Exception(f"CLIENT_ERROR: {str(e)}")
                
    except SubscriptionInactiveError:
        # Пробрасываем исключение о неактивной подписке дальше
        raise
    except Exception as e:
        # Если это уже наше исключение, пробрасываем дальше
        if str(e).startswith(("RATE_LIMIT", "UNAUTHORIZED", "NOT_FOUND", "SERVER_ERROR", "API_ERROR", "TIMEOUT", "CONNECTION_ERROR", "CLIENT_ERROR")):
            raise
        # Неожиданная ошибка
        logger.error(f"Unexpected error in api_request for {method} {endpoint}: {str(e)}")
        raise Exception(f"UNEXPECTED_ERROR: {str(e)}")


async def get_client_profile(user_id: int, first_name: str) -> dict:
    """Получить или создать профиль клиента"""
    return await api_request(
        "POST",
        "/api/v1/clients/get-or-create/",
        params={"tg_id": user_id, "client_name": first_name}
    )
