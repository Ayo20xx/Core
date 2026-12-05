import pytest
from httpx import AsyncClient

from app.api.v1.auth import REFRESH_COOKIE_NAME
from app.db.session import SessionLocal
from app.models.auth_session import UserSession


@pytest.mark.asyncio
async def test_login_rotates_refresh_token_and_detects_reuse(
    client: AsyncClient,
    verified_user,
):
    login = await client.post(
        "/api/v1/auth/login",
        json={
            "email": verified_user.email,
            "password": verified_user.password,
            "device_name": "test browser",
        },
        headers={"user-agent": "CORE auth integration test"},
    )
    assert login.status_code == 200
    assert "access_token" in login.json()
    first_refresh_token = login.cookies.get(REFRESH_COOKIE_NAME)
    assert first_refresh_token
    cookie = login.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "secure" not in cookie
    assert first_refresh_token not in login.text

    first_access_token = login.json()["access_token"]
    sessions = await client.get(
        "/api/v1/auth/sessions",
        headers={"Authorization": f"Bearer {first_access_token}"},
    )
    assert sessions.status_code == 200
    assert len(sessions.json()) == 1
    assert sessions.json()[0]["device_name"] == "test browser"
    assert sessions.json()[0]["user_agent"] == "CORE auth integration test"
    session_id = sessions.json()[0]["id"]

    rotated = await client.post("/api/v1/auth/refresh")
    assert rotated.status_code == 200
    second_refresh_token = rotated.cookies.get(REFRESH_COOKIE_NAME)
    assert second_refresh_token
    assert second_refresh_token != first_refresh_token
    second_access_token = rotated.json()["access_token"]

    replay = await client.post(
        "/api/v1/auth/refresh",
        headers={"Cookie": f"{REFRESH_COOKIE_NAME}={first_refresh_token}"},
    )
    assert replay.status_code == 401
    assert "reuse detected" in replay.json()["detail"]

    revoked_access = await client.get(
        "/api/v1/auth/sessions",
        headers={"Authorization": f"Bearer {second_access_token}"},
    )
    assert revoked_access.status_code == 401

    async with SessionLocal() as db:
        session_row = await db.get(UserSession, session_id)
        assert session_row is not None
        assert session_row.revoked_at is not None


@pytest.mark.asyncio
async def test_device_sessions_can_be_listed_and_revoked_independently(
    client: AsyncClient,
    verified_user,
):
    browser_login = await client.post(
        "/api/v1/auth/login",
        json={
            "email": verified_user.email,
            "password": verified_user.password,
            "device_name": "browser",
        },
    )
    phone_login = await client.post(
        "/api/v1/auth/login",
        json={
            "email": verified_user.email,
            "password": verified_user.password,
            "device_name": "phone",
        },
    )
    browser_access = browser_login.json()["access_token"]
    phone_access = phone_login.json()["access_token"]
    phone_auth = {"Authorization": f"Bearer {phone_access}"}

    sessions = await client.get("/api/v1/auth/sessions", headers=phone_auth)
    assert sessions.status_code == 200
    assert len(sessions.json()) == 2
    session_ids = {item["device_name"]: item["id"] for item in sessions.json()}
    phone_session = next(
        item for item in sessions.json() if item["device_name"] == "phone"
    )
    assert phone_session["is_current"]

    revoked = await client.delete(
        f"/api/v1/auth/sessions/{session_ids['browser']}",
        headers=phone_auth,
    )
    assert revoked.status_code == 204

    browser_request = await client.get(
        "/api/v1/auth/sessions",
        headers={"Authorization": f"Bearer {browser_access}"},
    )
    assert browser_request.status_code == 401
    phone_request = await client.get(
        "/api/v1/auth/sessions",
        headers=phone_auth,
    )
    assert phone_request.status_code == 200

    logout = await client.post("/api/v1/auth/logout", headers=phone_auth)
    assert logout.status_code == 204
    phone_request = await client.get(
        "/api/v1/auth/sessions",
        headers=phone_auth,
    )
    assert phone_request.status_code == 401


@pytest.mark.asyncio
async def test_login_rejects_unverified_user(client: AsyncClient, unverified_user):
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": unverified_user.email,
            "password": unverified_user.password,
        },
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Verify your email before logging in"
