import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from api.errors.custom_exceptions import GatewayAPIError
from api.routers.router import bot_router

app = FastAPI(
    title="TG Bot Gateway API",
    version="1.0.0",
)
app.include_router(bot_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def _error_response(
    *,
    status_code: int,
    error_code: str,
    message: str,
    details=None,
) -> JSONResponse:
    content = {
        "error": error_code,
        "message": message,
    }
    if details is not None:
        content["details"] = details
    return JSONResponse(status_code=status_code, content=content)


@app.exception_handler(GatewayAPIError)
async def handle_gateway_error(request: Request, exc: GatewayAPIError) -> JSONResponse:
    return _error_response(
        status_code=exc.status_code,
        error_code=exc.error_code,
        message=exc.message,
        details=exc.details,
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    return _error_response(
        status_code=422,
        error_code="validation_error",
        message="Request validation failed",
        details=exc.errors(),
    )


@app.exception_handler(HTTPException)
async def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:
    return _error_response(
        status_code=exc.status_code,
        error_code="http_error",
        message=str(exc.detail),
    )


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    return _error_response(
        status_code=500,
        error_code="internal_server_error",
        message="Internal server error",
    )


if __name__ == "__main__":
    uvicorn.run("api.main:app", port=8005, reload=True)