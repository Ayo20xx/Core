import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from argon2 import PasswordHasher
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.responses import Response

from app.api.deps import get_login_service
from app.api.v1 import auth
from app.exceptions.auth import (
    InvalidCredentials,
    LoginAccountInactive,
    LoginAttemptsExceeded,
    LoginEmailNotVerified,
)
from app.exceptions.base import AppError
from app.exceptions.verification import (
    VerificationAttemptsExceeded,
    VerificationCodeInvalid,
    VerificationCodeNotFound,
    VerificationError,
    VerificationResendTooSoon,
    VerificationUnavailable,
    VerificationUserNotFound,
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

    async def set(self, key: str, value: str, ex: int, nx: bool = False):
        self._check()
        if nx and key in self.values and key not in self.expired:
            return None
        self.values[key] = value
        self.expirations[key] = ex
        self.expired.discard(key)
        return True

    async def ttl(self, key: str):
        self._check()
        if key not in self.values or key in self.expired:
            return -2
        return self.expirations.get(key, -1)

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

    def __bool__(self):
        return False

    async def get_by_email(self, _session, email: str):
        return self.user if self.user is not None and self.user.email == email else None

    async def verify_email(self, _session, email: str):
        user = await self.get_by_email(_session, email)
        if user is not None:
            user.email_verified_at = datetime.now(UTC)
        return user


class FakeMail:
    def __init__(self):
        self.codes: list[str] = []
        self.fail = False

    async def send_verification_code(self, _email: str, code: str):
        if self.fail:
            raise MailDeliveryError("Unable to deliver verification email")
        self.codes.append(code)


class FalseyFakeMail(FakeMail):
    def __bool__(self):
        return False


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
def verification_setup():
    redis = FakeRedis()
    session = FakeSession()
    user = make_user()
    mail = FakeMail()
    service = verification_service.VerificationService(
        redis,
        repository=FakeRepository(user),
        mail_service=mail,
    )
    return redis, session, user, service, mail


@pytest.mark.asyncio
async def test_send_and_verify_code_successfully(verification_setup):
    redis, session, user, service, mail = verification_setup
    await service.send_code(user.email)

    assert len(mail.codes) == 1
    code = mail.codes[0]
    assert len(code) == 6 and code.isascii() and code.isdecimal()
    stored_code = await redis.get(f"verification:code:{user.email}")
    assert stored_code == verification_service.verification_code_digest(code)
    assert stored_code != code
    assert (
        redis.expirations[f"verification:code:{user.email}"]
        == verification_service.CODE_TTL_SECONDS
    )

    verified = await service.verify(session, user.email, code)
    assert verified is user
    assert user.email_verified_at is not None
    assert session.commits == 1
    assert await redis.get(f"verification:code:{user.email}") is None


@pytest.mark.asyncio
async def test_expired_code_is_rejected(verification_setup):
    redis, session, user, service, _mail = verification_setup
    key = f"verification:code:{user.email}"
    await redis.setex(
        key,
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest("123456"),
    )
    redis.expired.add(key)

    with pytest.raises(VerificationCodeNotFound):
        await service.verify(session, user.email, "123456")


@pytest.mark.asyncio
async def test_wrong_code_locks_when_attempt_limit_is_reached(verification_setup):
    redis, session, user, service, _mail = verification_setup
    await redis.setex(
        f"verification:code:{user.email}",
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest("123456"),
    )

    for _ in range(verification_service.MAX_VERIFICATION_ATTEMPTS - 1):
        with pytest.raises(VerificationCodeInvalid):
            await service.verify(session, user.email, "000000")

    with pytest.raises(VerificationAttemptsExceeded):
        await service.verify(session, user.email, "000000")
    assert await redis.get(f"verification:code:{user.email}") is None


@pytest.mark.asyncio
async def test_correct_code_succeeds_on_final_allowed_attempt(verification_setup):
    redis, session, user, service, _mail = verification_setup
    code = "123456"
    await redis.setex(
        f"verification:code:{user.email}",
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest(code),
    )

    for _ in range(verification_service.MAX_VERIFICATION_ATTEMPTS - 1):
        with pytest.raises(VerificationCodeInvalid):
            await service.verify(session, user.email, "000000")

    assert await service.verify(session, user.email, code) is user


@pytest.mark.asyncio
async def test_wrong_code_does_not_reset_attempt_ttl(verification_setup):
    redis, session, user, service, _mail = verification_setup
    attempts_key = f"verification:attempts:{user.email}"
    redis.values[attempts_key] = "0"
    redis.expirations[attempts_key] = 321
    await redis.setex(
        f"verification:code:{user.email}",
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest("123456"),
    )

    with pytest.raises(VerificationCodeInvalid):
        await service.verify(session, user.email, "000000")

    assert redis.expirations[attempts_key] == 321


@pytest.mark.asyncio
async def test_used_code_cannot_be_replayed(verification_setup):
    redis, session, user, service, _mail = verification_setup
    code = "012345"
    await redis.setex(
        f"verification:code:{user.email}",
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest(code),
    )
    await service.verify(session, user.email, code)
    with pytest.raises(VerificationCodeNotFound):
        await service.verify(session, user.email, code)


@pytest.mark.asyncio
async def test_resend_invalidates_previous_code(verification_setup):
    redis, session, user, service, mail = verification_setup
    old_code = "111111"
    await redis.setex(
        f"verification:code:{user.email}",
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest(old_code),
    )

    await service.resend(session, user.email)

    new_code = mail.codes[-1]
    assert new_code != old_code
    with pytest.raises(VerificationCodeInvalid):
        await service.verify(session, user.email, old_code)
    await service.verify(session, user.email, new_code)


@pytest.mark.asyncio
async def test_resend_is_limited_by_cooldown(verification_setup):
    redis, session, user, service, mail = verification_setup

    await service.resend(session, user.email)

    assert redis.expirations[
        f"verification:cooldown:{user.email}"
    ] == verification_service.RESEND_COOLDOWN_SECONDS
    with pytest.raises(VerificationResendTooSoon) as error:
        await service.resend(session, user.email)

    assert error.value.retry_after == verification_service.RESEND_COOLDOWN_SECONDS
    assert len(mail.codes) == 1


@pytest.mark.asyncio
async def test_resend_cooldown_is_consistent_for_unknown_email(verification_setup):
    redis, session, _user, _service, mail = verification_setup
    unknown_email = "unknown@example.com"
    service = verification_service.VerificationService(
        redis,
        repository=FakeRepository(None),
        mail_service=mail,
    )

    with pytest.raises(VerificationUserNotFound):
        await service.resend(session, unknown_email)
    with pytest.raises(VerificationResendTooSoon) as error:
        await service.resend(session, unknown_email)

    assert error.value.retry_after == verification_service.RESEND_COOLDOWN_SECONDS
    assert not mail.codes


@pytest.mark.asyncio
async def test_concurrent_verification_only_succeeds_once(verification_setup):
    redis, session, user, service, _mail = verification_setup
    code = "123456"
    await redis.setex(
        f"verification:code:{user.email}",
        verification_service.CODE_TTL_SECONDS,
        verification_service.verification_code_digest(code),
    )
    outcomes = await asyncio.gather(
        service.verify(session, user.email, code),
        service.verify(session, user.email, code),
        return_exceptions=True,
    )
    assert sum(not isinstance(outcome, Exception) for outcome in outcomes) == 1
    assert sum(isinstance(outcome, VerificationError) for outcome in outcomes) == 1


@pytest.mark.asyncio
async def test_registration_verification_delivery_is_best_effort(verification_setup):
    redis, _session, user, service, mail = verification_setup
    mail.fail = True

    await service.send_registration_code(user.email)

    assert await redis.get(f"verification:code:{user.email}") is None


@pytest.mark.asyncio
async def test_redis_outage_returns_service_unavailable(verification_setup):
    redis, session, user, service, _mail = verification_setup
    redis.fail = True

    with pytest.raises(VerificationUnavailable):
        await service.verify(session, user.email, "123456")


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


def test_auth_service_preserves_falsey_repository():
    repository = FakeRepository(None)

    service = auth_service.AuthService(repository=repository)

    assert service.repository is repository


@pytest.mark.asyncio
async def test_registration_email_is_sent_only_after_commit(monkeypatch):
    events = []

    class FakeAuthService:
        async def register(self, _session, _body):
            events.append("committed")
            return make_user()

    class FakeVerificationService:
        def __init__(self, _redis):
            pass

        async def send_registration_code(self, email):
            events.append(("email", email))

    monkeypatch.setattr(auth, "AuthService", FakeAuthService)
    monkeypatch.setattr(auth, "VerificationService", FakeVerificationService)
    body = UsersCreate(
        email="customer@example.com",
        first_name="Test",
        last_name="Customer",
        password="correct horse battery staple",
    )

    result = await auth.register(object(), body, FakeRedis())

    assert events == ["committed", ("email", "customer@example.com")]
    assert result.email == "customer@example.com"


@pytest.mark.asyncio
async def test_registration_email_is_not_sent_when_register_fails(monkeypatch):
    events = []

    class FakeAuthService:
        async def register(self, _session, _body):
            events.append("failed")
            raise RuntimeError("registration failed")

    class FakeVerificationService:
        def __init__(self, _redis):
            pass

        async def send_registration_code(self, _email):
            events.append("email")

    monkeypatch.setattr(auth, "AuthService", FakeAuthService)
    monkeypatch.setattr(auth, "VerificationService", FakeVerificationService)
    body = UsersCreate(
        email="customer@example.com",
        first_name="Test",
        last_name="Customer",
        password="correct horse battery staple",
    )

    with pytest.raises(RuntimeError, match="registration failed"):
        await auth.register(object(), body, FakeRedis())

    assert events == ["failed"]


def test_verification_service_preserves_falsey_mail_service(verification_setup):
    redis, _session, _user, _verification, _mail = verification_setup
    mail_service = FalseyFakeMail()
    repository = FakeRepository(None)

    service = verification_service.VerificationService(
        redis,
        repository=repository,
        mail_service=mail_service,
    )

    assert service.repository is repository
    assert service.mail_service is mail_service


def test_login_service_dependency_uses_injected_redis(verification_setup):
    redis, _session, _user, _verification, _mail = verification_setup

    service = get_login_service(redis)

    assert service.login_rate_limiter.redis is redis


@pytest.mark.asyncio
async def test_login_rate_limits_failed_passwords(monkeypatch, verification_setup):
    _redis, session, user, _verification, _mail = verification_setup
    login_service = auth_service.LoginService(
        repository=FakeRepository(user),
        redis=_redis,
    )

    def reject_password(_password: str, _password_hash: str) -> bool:
        return False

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
        with pytest.raises(InvalidCredentials):
            await auth.login(session, body, request, Response(), login_service)

    with pytest.raises(LoginAttemptsExceeded):
        await auth.login(session, body, request, Response(), login_service)


@pytest.mark.asyncio
async def test_revoke_user_session_returns_no_content(monkeypatch):
    class FakeSessionService:
        async def revoke_session(self, *_args):
            return True

    monkeypatch.setattr(auth, "SessionService", FakeSessionService)
    response = Response()

    result = await auth.revoke_user_session(
        "session-id",
        object(),
        SimpleNamespace(
            session=SimpleNamespace(id="different-session"),
            user=SimpleNamespace(id="user-id"),
        ),
        response,
    )

    assert result is response
    assert response.status_code == 204


@pytest.mark.asyncio
async def test_logout_returns_no_content(monkeypatch):
    class FakeSessionService:
        async def revoke_session(self, *_args):
            return True

    monkeypatch.setattr(auth, "SessionService", FakeSessionService)
    response = Response()

    result = await auth.logout(
        object(),
        SimpleNamespace(
            session=SimpleNamespace(id="session-id"),
            user=SimpleNamespace(id="user-id"),
        ),
        response,
    )

    assert result is response
    assert response.status_code == 204


@pytest.mark.asyncio
async def test_unknown_email_checks_dummy_password_hash(
    monkeypatch: pytest.MonkeyPatch,
    verification_setup,
) -> None:
    redis, session, _user, _verification, _mail = verification_setup
    verified_hashes = []

    def reject_password(_password: str, password_hash: str) -> bool:
        verified_hashes.append(password_hash)
        return False

    monkeypatch.setattr(auth_service, "verify_password_hash", reject_password)
    service = auth_service.LoginService(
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
    ("verified", "active"),
    (
        (False, True),
        (True, False),
    ),
)
async def test_login_maps_account_state_errors(
    monkeypatch: pytest.MonkeyPatch,
    verification_setup,
    verified: bool,
    active: bool,
) -> None:
    redis, session, user, _verification, _mail = verification_setup
    if verified:
        user.email_verified_at = datetime.now(UTC)
    user.is_active = active

    monkeypatch.setattr(auth_service, "verify_password_hash", lambda *_args: True)
    login_service = auth_service.LoginService(
        repository=FakeRepository(user),
        redis=redis,
    )
    request = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.10"),
        headers={"user-agent": "test"},
    )

    if active:
        with pytest.raises(LoginEmailNotVerified):
            await auth.login(
                session,
                LoginRequest(email=user.email, password="correct-password"),
                request,
                Response(),
                login_service,
            )
    else:
        with pytest.raises(LoginAccountInactive) as error:
            await auth.login(
                session,
                LoginRequest(email=user.email, password="correct-password"),
                request,
                Response(),
                login_service,
            )
        assert isinstance(error.value, AppError)
