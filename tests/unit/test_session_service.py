from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.auth_session import RefreshToken, UserSession
from app.models.user import User
from app.services.session_service import (
    SessionService,
    SessionUsability,
    hash_refresh_token,
)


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


def test_issue_token_creates_token_and_links_replacement():
    now = datetime.now(UTC)
    session_row = _make_session(uuid4(), now)
    current_token = RefreshToken(
        id=uuid4(),
        session_id=session_row.id,
        token_hash="a" * 64,
        expires_at=session_row.expires_at,
    )

    raw_token = SessionService._issue_token(session_row, now, current_token)

    issued_token = current_token.replaced_by
    assert issued_token is not None
    assert issued_token in session_row.refresh_tokens
    assert issued_token.session is session_row
    assert issued_token.token_hash == hash_refresh_token(raw_token)
    assert session_row.last_used_at == now


def test_issued_tokens_persist_with_generated_ids_and_replacement_link():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    now = datetime.now(UTC)

    with Session(engine) as db:
        user = _make_user(uuid4())
        db.add(user)
        db.flush()

        session_row = UserSession(
            user_id=user.id,
            expires_at=now + timedelta(days=1),
        )
        first_raw_token = SessionService._issue_token(session_row, now)
        db.add(session_row)
        db.commit()

        current_token = session_row.refresh_tokens[0]
        second_raw_token = SessionService._issue_token(
            session_row,
            now + timedelta(minutes=1),
            replacing_token=current_token,
        )
        db.commit()

        replacement = current_token.replaced_by
        assert first_raw_token != second_raw_token
        assert session_row.id is not None
        assert current_token.session_id == session_row.id
        assert current_token.id is not None
        assert replacement is not None
        assert replacement.id is not None
        assert replacement.session_id == session_row.id
        assert current_token.replaced_by_id == replacement.id

    engine.dispose()
