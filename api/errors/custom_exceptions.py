from typing import Any


class GatewayAPIError(Exception):
	"""Base exception for expected Gateway API errors."""

	status_code = 500
	error_code = "gateway_error"
	default_message = "Gateway API error"

	def __init__(
		self,
		message: str | None = None,
		*,
		details: Any = None,
	) -> None:
		self.message = message or self.default_message
		self.details = details
		super().__init__(self.message)


class BotAlreadyRegisteredError(GatewayAPIError):
	status_code = 409
	error_code = "bot_already_registered"
	default_message = "Telegram bot is already registered"


class BotNotFoundError(GatewayAPIError):
	status_code = 404
	error_code = "bot_not_found"
	default_message = "Telegram bot was not found"


class InvalidBotTokenError(GatewayAPIError):
	status_code = 422
	error_code = "invalid_bot_token"
	default_message = "Telegram bot token is invalid"


class BotInactiveError(GatewayAPIError):
	status_code = 409
	error_code = "bot_inactive"
	default_message = "Telegram bot is inactive"


class BotRegistrationError(GatewayAPIError):
	status_code = 502
	error_code = "bot_registration_failed"
	default_message = "Telegram bot registration failed"


class GatewayAuthorizationError(GatewayAPIError):
	status_code = 401
	error_code = "unauthorized"
	default_message = "Authentication is required"


class GatewayForbiddenError(GatewayAPIError):
	status_code = 403
	error_code = "forbidden"
	default_message = "Access to this resource is forbidden"


class GatewayDatabaseError(GatewayAPIError):
	status_code = 503
	error_code = "database_unavailable"
	default_message = "Gateway database is unavailable"


class ExternalServiceError(GatewayAPIError):
	status_code = 502
	error_code = "external_service_error"
	default_message = "External service request failed"
