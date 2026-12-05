from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth_session import RefreshToken, UserSession
from app.repositories.session_repository import SessionRepository


class RecordingSession:
    def __init__(self) -> None:
        self.added: list[object] = []
        self.flush_count = 0

    def add(self, instance: object) -> None:
        self.added.append(instance)

    async def flush(self) -> None:
        self.flush_count += 1


@pytest.mark.asyncio
async def test_user_agent_is_truncated_before_persistence() -> None:
    now = datetime.now(UTC)
    session_row = UserSession(
        id=uuid4(),
        user_id=uuid4(),
        device_name="browser",
        user_agent="x" * 600,
        created_at=now,
        last_used_at=now,
        expires_at=now + timedelta(days=1),
    )
    token_row = RefreshToken(
        id=uuid4(),
        session_id=session_row.id,
        token_hash="a" * 64,
        created_at=now,
        expires_at=session_row.expires_at,
    )
    session_row.refresh_tokens.append(token_row)
    session = RecordingSession()

    await SessionRepository().add_session(
        cast(AsyncSession, session),
        session_row,
    )

    assert session_row.user_agent == "x" * 512
    assert session.added == [session_row]
    assert session_row.refresh_tokens == [token_row]
    assert session.flush_count == 0
