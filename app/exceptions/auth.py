from app.exceptions.base import AppError


class EmailAlreadyRegistered(AppError):
    pass


class InvalidRefreshToken(Exception):
    def __init__(self, message: str = "Refresh token is invalid or expired") -> None:
        super().__init__(message)


class RefreshTokenReuseDetected(InvalidRefreshToken):
    def __init__(self) -> None:
        super().__init__("Refresh token reuse detected; this session was revoked")


class InvalidCredentials(AppError):
    pass


class LoginEmailNotVerified(AppError):
    pass


class LoginAccountInactive(AppError):
    pass


class LoginAttemptsExceeded(AppError):
    pass


class LoginRateLimitUnavailable(AppError):
    pass
