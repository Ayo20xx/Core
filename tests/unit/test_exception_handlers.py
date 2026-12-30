import gc
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from redis.exceptions import RedisError

from app.api.deps import get_session
from app.api.v1 import auth
from app.core.redis import get_redis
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
from app.exceptions.handlers import ERROR_MAP, _resolve, register_exception_handlers
from app.exceptions.verification import (
    EmailAlreadyVerified,
    VerificationAttemptsExceeded,
    VerificationCodeAlreadyUsed,
    VerificationCodeInvalid,
    VerificationCodeNotFound,
    VerificationError,
    VerificationResendTooSoon,
    VerificationUnavailable,
    VerificationUserNotFound,
)

MAPPED_ERRORS = (
    (AccountAlreadyProvisioned, 409, "Account already provisioned"),
    (EmailAlreadyRegistered, 409, "Email already registered"),
    (InvalidCredentials, 401, "Invalid email or password"),
    (LoginAccountInactive, 403, "This account is inactive"),
    (LoginEmailNotVerified, 403, "Verify your email before logging in"),
    (
        LoginAttemptsExceeded,
        429,
        "Too many failed login attempts. Try again later.",
    ),
    (LoginRateLimitUnavailable, 503, "Login is temporarily unavailable"),
    (VerificationCodeNotFound, 400, "Code expired or not found"),
    (VerificationCodeInvalid, 400, "Invalid verification code"),
    (VerificationCodeAlreadyUsed, 400, "Code expired or not found"),
    (VerificationAttemptsExceeded, 429, "Too many attempts"),
    (VerificationUserNotFound, 404, "User not found"),
    (EmailAlreadyVerified, 409, "Email already verified"),
    (VerificationUnavailable, 503, "Service temporarily unavailable"),
)


async def _response_for_error(error: Exception) -> httpx.Response:
    app = FastAPI()
    register_exception_handlers(app)

    async def raise_error() -> None:
        raise error

    app.add_api_route("/error", raise_error)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        return await client.get("/error")


@pytest.mark.asyncio
@pytest.mark.parametrize(("error_type", "status", "detail"), MAPPED_ERRORS)
async def test_mapped_errors_return_expected_http_response(
    error_type: type[Exception],
    status: int,
    detail: str,
) -> None:
    response = await _response_for_error(error_type())

    assert response.status_code == status
    assert response.json() == {"detail": detail}


@pytest.mark.asyncio
async def test_resend_too_soon_returns_retry_after_header() -> None:
    response = await _response_for_error(VerificationResendTooSoon(37))

    assert response.status_code == 429
    assert response.json() == {
        "detail": "Please wait before requesting another code"
    }
    assert response.headers["Retry-After"] == "37"


@pytest.mark.asyncio
async def test_raw_redis_error_returns_generic_service_unavailable() -> None:
    response = await _response_for_error(RedisError("private connection detail"))

    assert response.status_code == 503
    assert response.json() == {"detail": "Service temporarily unavailable"}


def _all_subclasses(base: type[Exception]) -> set[type[Exception]]:
    subclasses = set(base.__subclasses__())
    for subclass in tuple(subclasses):
        subclasses.update(_all_subclasses(subclass))
    return subclasses


def test_every_concrete_app_error_resolves_to_a_mapping() -> None:
    marker_bases = {
        AppError,
        VerificationError,
        AccountProvisioningUserNotFound,
    }
    for error_type in _all_subclasses(AppError) - marker_bases:
        error = (
            VerificationResendTooSoon(1)
            if error_type is VerificationResendTooSoon
            else error_type()
        )
        assert _resolve(error) is not None, error_type.__name__
        assert error_type in ERROR_MAP or any(
            parent in ERROR_MAP for parent in error_type.__mro__[1:]
        )


@pytest.mark.asyncio
async def test_unmapped_app_error_returns_generic_internal_error() -> None:
    class UnmappedAppError(AppError):
        pass

    try:
        response = await _response_for_error(UnmappedAppError())
    finally:
        del UnmappedAppError
        gc.collect()

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}


@pytest.mark.asyncio
async def test_provisioning_user_not_found_returns_generic_internal_error() -> None:
    response = await _response_for_error(AccountProvisioningUserNotFound())

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}


@pytest.mark.asyncio
async def test_unexpected_error_returns_generic_internal_error() -> None:
    response = await _response_for_error(RuntimeError("private exception detail"))

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("email", "failure"),
    (
        ("existing@example.com", None),
        ("unknown@example.com", VerificationUserNotFound),
        ("verified@example.com", EmailAlreadyVerified),
    ),
)
async def test_resend_response_does_not_disclose_account_state(
    monkeypatch: pytest.MonkeyPatch,
    email: str,
    failure: type[Exception] | None,
) -> None:
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(auth.router, prefix="/api/v1")

    async def override_session() -> AsyncIterator[object]:
        yield object()

    def override_redis() -> object:
        return object()

    class FakeVerificationService:
        def __init__(self, _redis: object) -> None:
            pass

        async def resend(self, _session: object, requested_email: str) -> None:
            if requested_email == email and failure is not None:
                raise failure

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_redis] = override_redis
    monkeypatch.setattr(auth, "VerificationService", FakeVerificationService)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            response = await client.post(
                "/api/v1/auth/verify/resend",
                json={"email": email},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 202
    assert response.json() == {
        "detail": (
            "If an account exists for this email, a new verification code "
            "has been sent."
        )
    }
