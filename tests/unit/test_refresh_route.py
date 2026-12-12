import pytest
from fastapi import HTTPException
from starlette.responses import Response

from app.api.v1 import auth
from app.exceptions.auth import InvalidRefreshToken, RefreshTokenReuseDetected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "detail"),
    (
        (InvalidRefreshToken(), "Refresh token is invalid or expired"),
        (
            RefreshTokenReuseDetected(),
            "Refresh token reuse detected; this session was revoked",
        ),
    ),
)
async def test_refresh_token_errors_raise_unauthorized_and_clear_cookie(
    monkeypatch: pytest.MonkeyPatch,
    error: InvalidRefreshToken,
    detail: str,
) -> None:
    class FakeSessionService:
        async def rotate_refresh_token(
            self,
            _db: object,
            _raw_token: str,
        ) -> None:
            raise error

    monkeypatch.setattr(auth, "SessionService", FakeSessionService)
    response = Response()

    with pytest.raises(HTTPException) as raised:
        await auth.refresh_access_token(object(), response, "refresh-token")

    assert raised.value.status_code == 401
    assert raised.value.detail == detail
    cookie_header = response.headers["set-cookie"].lower()
    assert "max-age=0" in cookie_header
    assert "path=/api/v1/auth" in cookie_header
