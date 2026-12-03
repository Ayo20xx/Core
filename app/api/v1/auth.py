from uuid import UUID

from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app.api.deps import CurrentAuthDep, SessionDep
from app.core.config import auth_setting, setting
from app.core.exceptions import EmailException
from app.core.redis import RedisDep
from app.core.security import verify_password_hash
from app.core.tokens import create_access_token
from app.repositories.auth_repository import AuthRepository
from app.schemas.user import (
    LoginRequest,
    TokenResponse,
    UsersCreate,
    UserSessionRead,
    UsersRead,
    VerificationCodeCreate,
    VerificationEmailRequest,
)
from app.services.auth_service import AuthService
from app.services.login_rate_limiter import (
    LoginAttemptsExceeded,
    LoginRateLimiter,
    LoginRateLimitUnavailable,
)
from app.services.session_service import (
    InvalidRefreshToken,
    RefreshTokenReuseDetected,
    SessionService,
)
from app.services.verification_service import (
    EmailAlreadyVerified,
    VerificationAttemptsExceeded,
    VerificationCodeAlreadyUsed,
    VerificationCodeInvalid,
    VerificationCodeNotFound,
    VerificationEmailUnavailable,
    VerificationService,
    VerificationUnavailable,
    VerificationUserNotFound,
)

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE_NAME = "core_refresh_token"
REFRESH_COOKIE_PATH = "/api/v1/auth"


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=setting.ENVIRONMENT.lower() in {"production", "prod"},
        samesite="lax",
        path=REFRESH_COOKIE_PATH,
        max_age=auth_setting.refresh_token_ttl_days * 24 * 60 * 60,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        httponly=True,
        secure=setting.ENVIRONMENT.lower() in {"production", "prod"},
        samesite="lax",
        path=REFRESH_COOKIE_PATH,
    )


@router.post("/register", response_model=UsersRead, status_code=201)
async def register(
    session: SessionDep,
    body: UsersCreate,
    redis: RedisDep,
) -> UsersRead:
    service = AuthService()
    try:
        user = await service.register(session, body)
    except EmailException as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    try:
        await VerificationService(redis).send_code(user.email)
    except VerificationUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Verification is temporarily unavailable. Please request a new code.",
        ) from exc
    except VerificationEmailUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Account created, but the verification email could not be sent. Check SMTP settings and request a new code.",
        ) from exc

    return UsersRead.model_validate(user)


@router.post("/verify", response_model=UsersRead)
async def verify_code(
    session: SessionDep,
    body: VerificationCodeCreate,
    redis: RedisDep,
) -> UsersRead:
    email = str(body.email).strip().lower()
    try:
        user = await VerificationService(redis).verify(session, email, body.code)
    except VerificationCodeNotFound as exc:
        raise HTTPException(status_code=400, detail="Code expired or not found") from exc
    except VerificationCodeAlreadyUsed as exc:
        raise HTTPException(status_code=400, detail="Code expired or already used") from exc
    except VerificationCodeInvalid as exc:
        raise HTTPException(status_code=400, detail="Invalid code") from exc
    except VerificationAttemptsExceeded as exc:
        raise HTTPException(status_code=429, detail="Too many verification attempts") from exc
    except VerificationUserNotFound as exc:
        raise HTTPException(status_code=404, detail="User not found") from exc
    except VerificationUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Verification is temporarily unavailable. Please try again.",
        ) from exc

    return UsersRead.model_validate(user)


@router.post("/verify/resend", status_code=202)
async def resend_verification_code(
    session: SessionDep,
    body: VerificationEmailRequest,
    redis: RedisDep,
) -> dict[str, str]:
    email = str(body.email).strip().lower()
    try:
        await VerificationService(redis).resend(session, email)
    except VerificationUserNotFound as exc:
        raise HTTPException(status_code=404, detail="User not found") from exc
    except EmailAlreadyVerified as exc:
        raise HTTPException(status_code=409, detail="Email is already verified") from exc
    except VerificationUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Verification is temporarily unavailable. Please try again.",
        ) from exc
    except VerificationEmailUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="The verification email could not be sent. Check SMTP settings and try again.",
        ) from exc

    return {"detail": "Verification email sent"}


@router.post("/login", response_model=TokenResponse)
async def login(
    db: SessionDep,
    body: LoginRequest,
    request: Request,
    response: Response,
    redis: RedisDep,
) -> TokenResponse:
    rate_limiter = LoginRateLimiter(redis)
    client_ip = request.client.host if request.client else None
    try:
        await rate_limiter.check(str(body.email), client_ip)
    except LoginAttemptsExceeded as exc:
        raise HTTPException(
            status_code=429,
            detail="Too many failed login attempts. Try again later.",
        ) from exc
    except LoginRateLimitUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Login is temporarily unavailable",
        ) from exc

    user = await AuthRepository().get_by_email(db, email=str(body.email))
    if user is None:
        try:
            await rate_limiter.record_failure(str(body.email), client_ip)
        except LoginRateLimitUnavailable as exc:
            raise HTTPException(
                status_code=503,
                detail="Login is temporarily unavailable",
            ) from exc
        raise HTTPException(status_code=401, detail="Invalid email or password")

    try:
        verify_password_hash(body.password, user.password_hash)
    except VerifyMismatchError as exc:
        try:
            await rate_limiter.record_failure(str(body.email), client_ip)
        except LoginRateLimitUnavailable as redis_exc:
            raise HTTPException(
                status_code=503,
                detail="Login is temporarily unavailable",
            ) from redis_exc
        raise HTTPException(status_code=401, detail="Invalid email or password") from exc

    if user.email_verified_at is None:
        raise HTTPException(status_code=403, detail="Verify your email before logging in")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="This account is inactive")

    try:
        await rate_limiter.reset(str(body.email), client_ip)
    except LoginRateLimitUnavailable as exc:

        raise HTTPException(
            status_code=503,
            detail="Login is temporarily unavailable",
        ) from exc

    user_agent = request.headers.get("user-agent")
    credentials = await SessionService().create_session(
        db,
        user,
        body.device_name.strip() or None if body.device_name else None,
        user_agent[:512] if user_agent else None,
    )
    _set_refresh_cookie(response, credentials.refresh_token)

    return TokenResponse(
        access_token=create_access_token(user.id, credentials.session.id),
        expires_in=auth_setting.access_token_ttl_minutes * 60,
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_access_token(
    db: SessionDep,
    response: Response,
    refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
) -> TokenResponse | JSONResponse:
    if refresh_token is None:
        raise HTTPException(status_code=401, detail="Refresh token is missing")

    try:
        credentials = await SessionService().rotate_refresh_token(db, refresh_token)
    except RefreshTokenReuseDetected:
        error_response = JSONResponse(
            status_code=401,
            content={"detail": "Refresh token reuse detected; this session was revoked"},
        )
        _clear_refresh_cookie(error_response)
        return error_response
    except InvalidRefreshToken:
        error_response = JSONResponse(
            status_code=401,
            content={"detail": "Refresh token is invalid or expired"},
        )
        _clear_refresh_cookie(error_response)
        return error_response

    _set_refresh_cookie(response, credentials.refresh_token)
    return TokenResponse(
        access_token=create_access_token(
            credentials.session.user_id,
            credentials.session.id,
        ),
        expires_in=auth_setting.access_token_ttl_minutes * 60,
    )


@router.post("/logout", status_code=204)
async def logout(
    db: SessionDep,
    current: CurrentAuthDep,
    response: Response,
) -> Response:
    await SessionService().revoke_session(
        db,
        current.session.id,
        current.user.id,
    )
    _clear_refresh_cookie(response)
    response.status_code = 204
    return response


@router.get("/sessions", response_model=list[UserSessionRead])
async def list_user_sessions(
    db: SessionDep,
    current: CurrentAuthDep,
) -> list[UserSessionRead]:
    sessions = await SessionService().list_sessions(db, current.user.id)
    return [
        UserSessionRead.model_validate(item).model_copy(
            update={"is_current": item.id == current.session.id}
        )
        for item in sessions
    ]


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_user_session(
    session_id: UUID,
    db: SessionDep,
    current: CurrentAuthDep,
    response: Response,
) -> Response:
    revoked = await SessionService().revoke_session(
        db,
        session_id,
        current.user.id,
    )
    if not revoked:
        raise HTTPException(status_code=404, detail="Session not found")
    if session_id == current.session.id:
        _clear_refresh_cookie(response)
    response.status_code = 204
    return response
