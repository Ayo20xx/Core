import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import HTTPException
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.responses import Response

from app.api.v1 import auth
from app.exceptions.auth import InvalidCredentials, LoginAccountInactive
from app.exceptions.base import AppError
from app.exceptions.verification import (
    VerificationAttemptsExceeded,
    VerificationCodeInvalid,
    VerificationCodeNotFound,
    VerificationError,
    VerificationUnavailable,
)
from app.schemas.auth import (
    LoginRequest,
    VerificationCodeCreate,
    VerificationEmailRequest,
)
from app.schemas.user import UsersCreate
from app.services import auth_service, login_rate_limiter, verification_service
from app.services.mail_service import MailDeliveryError


class FakeRedis:
    def __init__(self):
        self.values: dict[str, str] = {}
        self.expirations: dict[str, int] = {}
        self.expired: set[str] = set()
        self.lock = asyncio.Lock()
        self.fail = False

    def _check(self):
        if self.fail:
            raise RedisConnectionError("Redis unavailable")

    async def setex(self, key: str, seconds: int, value: str):
        self._check()
        self.values[key] = value
        self.expirations[key] = seconds
        self.expired.discard(key)

    async def get(self, key: str):
        self._check()
        if key in self.expired:
            return None
        return self.values.get(key)

    async def getdel(self, key: str):
        self._check()
        async with self.lock:
            return self.values.pop(key, None)

    async def incr(self, key: str):
        self._check()
        self.values[key] = str(int(self.values.get(key, "0")) + 1)
        return int(self.values[key])

    async def expire(self, key: str, seconds: int, nx: bool = False):
        self._check()
        if not nx or key not in self.expirations:
            self.expirations[key] = seconds

    async def delete(self, *keys: str):
        self._check()
        for key in keys:
            self.values.pop(key, None)
            self.expirations.pop(key, None)
            self.expired.discard(key)


class FakeSession:
    def __init__(self):
        self.commits = 0

    def add(self, _item):
        pass

    async def commit(self):
        self.commits += 1

    async def refresh(self, _item):
        pass


class FakeRepository:
    def __init__(self, user):
        self.user = user

    async def get_by_email(self, _session, email: str):
        return self.user if self.user is not None and self.user.email == email else None

    async def verify_email(self, _session, email: str):
        user = await self.get_by_email(_session, email)
        if user is not None:
            user.email_verified_at = datetime.now(UTC)
        return user


class FakeMail:
    codes: list[str] = []
    fail = False

    async def send_verification_code(self, _email: str, code: str):
        if self.fail:
            raise MailDeliveryError("Unable to deliver verification email")
        self.codes.append(code)


def make_user():
    return SimpleNamespace(
        id="895548c7-779a-4db4-bcb1-2dbd73f0c050",
        email="customer@example.com",
        first_name="Test",
        last_name="Customer",
        password_hash=PasswordHasher().hash("correct horse battery staple"),
        email_verified_at=None,
        is_active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


@pytest.fixture
def verification_setup(monkeypatch):
    redis = FakeRedis()
    session = FakeSession()
    user = make_user()
    FakeMail.codes = []
    FakeMail.fail = False
    monkeypatch.setattr(verification_service, "MailService", FakeMail)
    monkeypatch.setattr(
        verification_service,
        "UserRepository",
        lambda: FakeRepository(user),
    )
    return redis, session, user


@pytest.mark.asyncio
async def test_register_and_verify_successfully(monkeypatch, verification_setup):
    redis, session, user = verification_setup
    monkeypatch.setattr(auth, "AuthService", lambda: SimpleNamespace(
        register=_return_user(user)
    ))

    result = await auth.register(session, SimpleNamespace(email=user.email), redis)

    assert result.email == user.email
    assert len(FakeMail.codes) == 1
    code = FakeMail.codes[0]
    assert len(code) == 6 and code.isascii() and code.isdecimal()
    stored_code = await redis.get(f"verification:code:{user.email}")
    assert stored_code == verification_service.verification_code_digest(code)
    assert stored_code != code
    assert (
        redis.expirations[f"verification:code:{user.email}"]
        == verification_service.CODE_TTL_SECONDS
    )

    verified = await auth.verify_code(
        session,
        VerificationCodeCreate(email=user.email, code=code),
        redis,
    )
    assert verified.email_verified_at is not None
    assert session.commits == 1
    assert await redis.get(f"verification:code:{user.email}") is None


def _return_user(user):
    async def register(_session, _body):
        return user

    return register


@pytest.mark.asyncio
async def test_expired_code_is_rejected(verification_setup):
    redis, session, user = verification_setup
    key = f"verification:code:{user.email}"
    await redis.setex(
        key,
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest("123456"),
    )
    redis.expired.add(key)

    with pytest.raises(VerificationCodeNotFound):
        await auth.verify_code(
            session,
            VerificationCodeCreate(email=user.email, code="123456"),
            redis,
        )


@pytest.mark.asyncio
async def test_wrong_code_locks_when_attempt_limit_is_reached(verification_setup):
    redis, session, user = verification_setup
    await redis.setex(
        f"verification:code:{user.email}",
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest("123456"),
    )

    for _ in range(2):
        with pytest.raises(VerificationCodeInvalid):
            await auth.verify_code(
                session,
                VerificationCodeCreate(email=user.email, code="000000"),
                redis,
            )

    with pytest.raises(VerificationAttemptsExceeded):
        await auth.verify_code(
            session,
            VerificationCodeCreate(email=user.email, code="000000"),
            redis,
        )
    assert await redis.get(f"verification:code:{user.email}") is None


@pytest.mark.asyncio
async def test_used_code_cannot_be_replayed(verification_setup):
    redis, session, user = verification_setup
    code = "012345"
    await redis.setex(
        f"verification:code:{user.email}",
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest(code),
    )
    payload = VerificationCodeCreate(email=user.email, code=code)

    await auth.verify_code(session, payload, redis)
    with pytest.raises(VerificationCodeNotFound):
        await auth.verify_code(session, payload, redis)


@pytest.mark.asyncio
async def test_resend_invalidates_previous_code(verification_setup):
    redis, session, user = verification_setup
    old_code = "111111"
    await redis.setex(
        f"verification:code:{user.email}",
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest(old_code),
    )

    result = await auth.resend_verification_code(
        session,
        SimpleNamespace(email=user.email),
        redis,
    )

    assert result["detail"] == (
        "If an account exists for this email, a new verification code has been sent."
    )
    new_code = FakeMail.codes[-1]
    assert new_code != old_code
    with pytest.raises(VerificationCodeInvalid):
        await auth.verify_code(
            session,
            VerificationCodeCreate(email=user.email, code=old_code),
            redis,
        )
    await auth.verify_code(
        session,
        VerificationCodeCreate(email=user.email, code=new_code),
        redis,
    )


@pytest.mark.asyncio
async def test_concurrent_verification_only_succeeds_once(verification_setup):
    redis, session, user = verification_setup
    code = "123456"
    await redis.setex(
        f"verification:code:{user.email}",
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest(code),
    )
    payload = VerificationCodeCreate(email=user.email, code=code)

    outcomes = await asyncio.gather(
        auth.verify_code(session, payload, redis),
        auth.verify_code(session, payload, redis),
        return_exceptions=True,
    )
    assert sum(not isinstance(outcome, Exception) for outcome in outcomes) == 1
    assert sum(isinstance(outcome, VerificationError) for outcome in outcomes) == 1


@pytest.mark.asyncio
async def test_smtp_failure_does_not_fail_registration(monkeypatch, verification_setup):
    redis, session, user = verification_setup
    FakeMail.fail = True
    monkeypatch.setattr(auth, "AuthService", lambda: SimpleNamespace(
        register=_return_user(user)
    ))

    result = await auth.register(session, SimpleNamespace(email=user.email), redis)

    assert result.email == user.email
    assert result.email_verified_at is None
    assert await redis.get(f"verification:code:{user.email}") is None


@pytest.mark.asyncio
async def test_redis_outage_returns_service_unavailable(verification_setup):
    redis, session, user = verification_setup
    redis.fail = True

    with pytest.raises(VerificationUnavailable):
        await auth.verify_code(
            session,
            VerificationCodeCreate(email=user.email, code="123456"),
            redis,
        )


def test_verification_code_requires_six_ascii_digits():
    for code in ("12345", "1234567", "12a456", "１２３４５６"):
        with pytest.raises(ValidationError):
            VerificationCodeCreate(email="customer@example.com", code=code)


def test_email_is_normalized_by_every_request_schema():
    email = "CUSTOMER@EXAMPLE.COM"
    expected = "customer@example.com"

    assert UsersCreate(
        email=email,
        first_name="Test",
        last_name="Customer",
        password="correct horse battery staple",
    ).email == expected
    assert LoginRequest(email=email, password="password").email == expected
    assert VerificationCodeCreate(email=email, code="123456").email == expected
    assert VerificationEmailRequest(email=email).email == expected


def test_login_device_name_is_normalized_and_limited():
    assert (
        LoginRequest(
            email="customer@example.com",
            password="password",
            device_name="  laptop  ",
        ).device_name
        == "laptop"
    )
    assert (
        LoginRequest(
            email="customer@example.com",
            password="password",
            device_name="   ",
        ).device_name
        is None
    )
    with pytest.raises(ValidationError):
        LoginRequest(
            email="customer@example.com",
            password="password",
            device_name="x" * 101,
        )


@pytest.mark.asyncio
async def test_login_rate_limits_failed_passwords(monkeypatch, verification_setup):
    _redis, session, user = verification_setup
    monkeypatch.setattr(
        auth,
        "AuthService",
        lambda redis: auth_service.AuthService(
            repository=FakeRepository(user),
            redis=redis,
        ),
    )

    def reject_password(_password: str, _password_hash: str):
        raise VerifyMismatchError

    monkeypatch.setattr(auth_service, "verify_password_hash", reject_password)
    request = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.10"),
        headers={"user-agent": "test"},
    )
    body = LoginRequest(
        email=user.email,
        password="wrong-password",
    )

    for _ in range(login_rate_limiter.LOGIN_EMAIL_FAILURE_LIMIT):
        with pytest.raises(HTTPException) as error:
            await auth.login(session, body, request, Response(), _redis)
        assert error.value.status_code == 401

    with pytest.raises(HTTPException) as error:
        await auth.login(session, body, request, Response(), _redis)
    assert error.value.status_code == 429


@pytest.mark.asyncio
async def test_unknown_email_checks_dummy_password_hash(
    monkeypatch: pytest.MonkeyPatch,
    verification_setup,
) -> None:
    redis, session, _user = verification_setup
    verified_hashes = []

    def reject_password(_password: str, password_hash: str) -> bool:
        verified_hashes.append(password_hash)
        raise VerifyMismatchError

    monkeypatch.setattr(auth_service, "verify_password_hash", reject_password)
    service = auth_service.AuthService(
        repository=FakeRepository(None),
        redis=redis,
    )

    with pytest.raises(InvalidCredentials):
        await service.authenticate(
            session,
            "unknown@example.com",
            "incorrect-password",
            "203.0.113.10",
        )

    assert verified_hashes == [service._DUMMY_PASSWORD_HASH]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("verified", "active", "expected_detail"),
    (
        (False, True, "Verify your email before logging in"),
        (True, False, "This account is inactive"),
    ),
)
async def test_login_maps_account_state_errors(
    monkeypatch: pytest.MonkeyPatch,
    verification_setup,
    verified: bool,
    active: bool,
    expected_detail: str,
) -> None:
    redis, session, user = verification_setup
    if verified:
        user.email_verified_at = datetime.now(UTC)
    user.is_active = active

    monkeypatch.setattr(auth_service, "verify_password_hash", lambda *_args: True)
    monkeypatch.setattr(
        auth,
        "AuthService",
        lambda redis: auth_service.AuthService(
            repository=FakeRepository(user),
            redis=redis,
        ),
    )
    request = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.10"),
        headers={"user-agent": "test"},
    )

    if active:
        with pytest.raises(HTTPException) as error:
            await auth.login(
                session,
                LoginRequest(email=user.email, password="correct-password"),
                request,
                Response(),
                redis,
            )
        assert error.value.status_code == 403
        assert error.value.detail == expected_detail
    else:
        with pytest.raises(LoginAccountInactive) as error:
            await auth.login(
                session,
                LoginRequest(email=user.email, password="correct-password"),
                request,
                Response(),
                redis,
            )
        assert isinstance(error.value, AppError)
