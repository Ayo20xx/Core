from app.exceptions.base import AppError


class EmailException(Exception):
    pass


class InvalidRefreshToken(Exception):
    def __init__(self, message: str = "Refresh token is invalid or expired") -> None:
        super().__init__(message)


class RefreshTokenReuseDetected(InvalidRefreshToken):
    def __init__(self) -> None:
        super().__init__("Refresh token reuse detected; this session was revoked")


class InvalidCredentials(Exception):
    pass


class LoginEmailNotVerified(Exception):
    pass


class LoginAccountInactive(AppError):
    pass


class LoginAttemptsExceeded(Exception):
    pass


class LoginRateLimitUnavailable(Exception):
    pass
