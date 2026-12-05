import json

import pytest
from fastapi.responses import JSONResponse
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
async def test_refresh_token_errors_share_the_same_response_path(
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

    response = await auth.refresh_access_token(
        object(),
        Response(),
        "refresh-token",
    )

    assert isinstance(response, JSONResponse)
    assert response.status_code == 401
    assert json.loads(response.body) == {"detail": detail}
    cookie_header = response.headers["set-cookie"].lower()
    assert "max-age=0" in cookie_header
    assert "path=/api/v1/auth" in cookie_header
