from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.auth_session import RefreshToken, UserSession
from app.models.user import User
from app.services.session_service import (
    ActiveSession,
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


class _SessionRepository:
    def __init__(
        self,
        session_row: UserSession | None = None,
        sessions: list[UserSession] | None = None,
    ) -> None:
        self.session_row = session_row
        self.sessions = sessions or []

    def __bool__(self) -> bool:
        return False

    async def get_session(self, _db, _session_id):
        return self.session_row

    async def list_user_sessions(self, _db, _user_id):
        return self.sessions


class _UserRepository:
    def __init__(self, user: User | None) -> None:
        self.user = user

    def __bool__(self) -> bool:
        return False

    async def get(self, _db, _user_id):
        return self.user


class _AsyncSession:
    def __init__(self) -> None:
        self.commits = 0

    async def commit(self) -> None:
        self.commits += 1


def test_session_service_preserves_falsey_repositories() -> None:
    repository = _SessionRepository()
    user_repository = _UserRepository(None)

    service = SessionService(repository, user_repository)

    assert service.repository is repository
    assert service.user_repository is user_repository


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


@pytest.mark.asyncio
async def test_get_active_session_commits_when_last_used_is_refreshed() -> None:
    now = datetime.now(UTC)
    user_id = uuid4()
    session_row = _make_session(user_id, now - timedelta(minutes=6))
    user = _make_user(user_id)
    db = _AsyncSession()
    service = SessionService(_SessionRepository(session_row), _UserRepository(user))

    result = await service.get_active_session(db, session_row.id, user_id, now)

    assert isinstance(result, ActiveSession)
    assert session_row.last_used_at == now
    assert db.commits == 1


@pytest.mark.asyncio
async def test_get_active_session_does_not_commit_when_last_used_is_recent() -> None:
    now = datetime.now(UTC)
    user_id = uuid4()
    session_row = _make_session(user_id, now)
    user = _make_user(user_id)
    db = _AsyncSession()
    service = SessionService(_SessionRepository(session_row), _UserRepository(user))

    result = await service.get_active_session(db, session_row.id, user_id, now)

    assert isinstance(result, ActiveSession)
    assert db.commits == 0


@pytest.mark.asyncio
async def test_list_sessions_does_not_commit() -> None:
    user_id = uuid4()
    sessions = [_make_session(user_id, datetime.now(UTC))]
    db = _AsyncSession()
    service = SessionService(_SessionRepository(sessions=sessions))

    result = await service.list_sessions(db, user_id)

    assert result == sessions
    assert db.commits == 0


def test_issue_token_does_not_touch_session_last_used():
    now = datetime.now(UTC)
    session_row = _make_session(uuid4(), now)
    current_token = RefreshToken(
        id=uuid4(),
        session_id=session_row.id,
        token_hash="a" * 64,
        expires_at=session_row.expires_at,
    )

    raw_token = SessionService._issue_token(
        session_row,
        current_token,
    )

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
        first_raw_token = SessionService._issue_token(session_row)
        db.add(session_row)
        db.commit()

        current_token = session_row.refresh_tokens[0]
        second_raw_token = SessionService._issue_token(
            session_row,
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
