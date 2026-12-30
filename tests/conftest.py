from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import close_redis
from app.core.security import hash_password
from app.db.session import SessionLocal, engine
from app.main import app
from app.models.user import User

TEST_PASSWORD = "correct horse battery staple"


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    async with engine.connect() as connection:
        outer_transaction = await connection.begin()
        async with AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        ) as session:
            try:
                yield session
            finally:
                await session.rollback()
        await outer_transaction.rollback()
    await engine.dispose()


@dataclass(frozen=True)
class UserCredentials:
    id: UUID
    email: str
    password: str


@pytest_asyncio.fixture
async def create_test_user() -> AsyncIterator[
    Callable[[bool], Awaitable[UserCredentials]]
]:
    user_ids: list[UUID] = []

    async def create_user(verified: bool) -> UserCredentials:
        email = f"{uuid4().hex}@example.com"
        async with SessionLocal() as session:
            user = User(
                email=email,
                first_name="Test",
                last_name="Customer",
                password_hash=hash_password(TEST_PASSWORD),
                email_verified_at=datetime.now(UTC) if verified else None,
            )
            session.add(user)
            await session.commit()
            user_ids.append(user.id)
            return UserCredentials(
                id=user.id,
                email=user.email,
                password=TEST_PASSWORD,
            )

    try:
        yield create_user
    finally:
        try:
            async with SessionLocal() as session:
                for user_id in user_ids:
                    user = await session.get(User, user_id)
                    if user is not None:
                        await session.delete(user)
                await session.commit()
        finally:
            await engine.dispose()


@pytest_asyncio.fixture
async def verified_user(create_test_user) -> UserCredentials:
    return await create_test_user(verified=True)


@pytest_asyncio.fixture
async def unverified_user(create_test_user) -> UserCredentials:
    return await create_test_user(verified=False)


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            yield test_client
    finally:
        await close_redis()
