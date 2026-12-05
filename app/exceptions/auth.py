class EmailException(Exception):
    pass


class InvalidRefreshToken(Exception):
    pass


class RefreshTokenReuseDetected(InvalidRefreshToken):
    pass


class InvalidCredentials(Exception):
    pass


class LoginEmailNotVerified(Exception):
    pass


class LoginAccountInactive(Exception):
    pass


class LoginAttemptsExceeded(Exception):
    pass


class LoginRateLimitUnavailable(Exception):
    pass
