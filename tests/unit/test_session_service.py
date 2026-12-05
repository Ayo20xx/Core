from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.models.auth_session import UserSession
from app.models.user import User
from app.services.session_service import SessionService, SessionUsability


def _make_session(
    user_id: UUID,
    now: datetime,
    *,
    revoked_at: datetime | None = None,
    expires_at: datetime | None = None,
) -> UserSession:
    return UserSession(
        id=uuid4(),
        user_id=user_id,
        device_name=None,
        user_agent=None,
        created_at=now,
        last_used_at=now,
        expires_at=expires_at or now + timedelta(hours=1),
        revoked_at=revoked_at,
    )


def _make_user(
    user_id: UUID,
    *,
    is_active: bool = True,
    verified: bool = True,
) -> User:
    now = datetime.now(UTC)
    return User(
        id=user_id,
        email="customer@example.com",
        first_name="Test",
        last_name="Customer",
        password_hash="password-hash",
        email_verified_at=now if verified else None,
        is_active=is_active,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.parametrize(
    (
        "owner_matches",
        "revoked",
        "expired",
        "user_exists",
        "is_active",
        "verified",
        "expected",
    ),
    (
        (True, False, False, True, True, True, SessionUsability.ACTIVE),
        (False, False, False, True, True, True, SessionUsability.SESSION_INVALID),
        (True, True, False, True, True, True, SessionUsability.SESSION_INVALID),
        (True, False, True, True, True, True, SessionUsability.SESSION_INVALID),
        (True, False, False, False, True, True, SessionUsability.USER_INVALID),
        (True, False, False, True, False, True, SessionUsability.USER_INVALID),
        (True, False, False, True, True, False, SessionUsability.USER_INVALID),
    ),
)
def test_session_usability_is_centralized(
    owner_matches: bool,
    revoked: bool,
    expired: bool,
    user_exists: bool,
    is_active: bool,
    verified: bool,
    expected: SessionUsability,
) -> None:
    now = datetime.now(UTC)
    user_id = uuid4()
    session_user_id = user_id if owner_matches else uuid4()
    session_row = _make_session(
        session_user_id,
        now,
        revoked_at=now if revoked else None,
        expires_at=now if expired else now + timedelta(hours=1),
    )
    user = (
        _make_user(user_id, is_active=is_active, verified=verified)
        if user_exists
        else None
    )

    result = SessionService._session_usability(session_row, user, user_id, now)

    assert result is expected
