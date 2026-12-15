import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError

from app.exceptions.account import (
    AccountAlreadyProvisioned,
    AccountProvisioningUserNotFound,
)
from app.exceptions.auth import (
    EmailAlreadyRegistered,
    InvalidCredentials,
    LoginAccountInactive,
    LoginAttemptsExceeded,
    LoginEmailNotVerified,
    LoginRateLimitUnavailable,
)
from app.exceptions.base import AppError
from app.exceptions.verification import (
    EmailAlreadyVerified,
    VerificationAttemptsExceeded,
    VerificationCodeAlreadyUsed,
    VerificationCodeInvalid,
    VerificationCodeNotFound,
    VerificationResendTooSoon,
    VerificationUnavailable,
    VerificationUserNotFound,
)

logger = logging.getLogger(__name__)

ERROR_MAP: dict[type[Exception], tuple[int, str]] = {
    AccountProvisioningUserNotFound: (404, "User not found"),
    AccountAlreadyProvisioned: (409, "Account already provisioned"),
    EmailAlreadyRegistered: (409, "Email already registered"),
    InvalidCredentials: (401, "Invalid email or password"),
    LoginAccountInactive: (403, "This account is inactive"),
    LoginEmailNotVerified: (403, "Verify your email before logging in"),
    LoginAttemptsExceeded: (
        429,
        "Too many failed login attempts. Try again later.",
    ),
    LoginRateLimitUnavailable: (503, "Login is temporarily unavailable"),
    VerificationCodeNotFound: (400, "Code expired or not found"),
    VerificationCodeInvalid: (400, "Invalid verification code"),
    VerificationCodeAlreadyUsed: (400, "Code expired or not found"),
    VerificationAttemptsExceeded: (429, "Too many attempts"),
    VerificationResendTooSoon: (429, "Please wait before requesting another code"),
    VerificationUserNotFound: (404, "User not found"),
    EmailAlreadyVerified: (409, "Email already verified"),
    VerificationUnavailable: (503, "Service temporarily unavailable"),
}


def _resolve(exc: Exception) -> tuple[int, str] | None:
    for exception_type in type(exc).__mro__:
        mapping = ERROR_MAP.get(exception_type)
        if mapping is not None:
            return mapping
    return None


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        mapping = _resolve(exc)
        if mapping is None:
            logger.error("Unmapped application error", exc_info=exc)
            return JSONResponse(
                status_code=500,
                content={"detail": "Internal server error"},
            )

        status_code, message = mapping
        if status_code >= 500:
            logger.error("Application error", exc_info=exc)

        headers = None
        if isinstance(exc, VerificationResendTooSoon):
            headers = {"Retry-After": str(exc.retry_after)}
        return JSONResponse(
            status_code=status_code,
            content={"detail": message},
            headers=headers,
        )

    @app.exception_handler(RedisError)
    async def handle_redis_error(_request: Request, exc: RedisError) -> JSONResponse:
        logger.error("Redis operation failed", exc_info=exc)
        return JSONResponse(
            status_code=503,
            content={"detail": "Service temporarily unavailable"},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled exception", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )
