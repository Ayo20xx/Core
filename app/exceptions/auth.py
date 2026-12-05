class EmailException(Exception):
    pass


class InvalidRefreshToken(Exception):
    pass


class RefreshTokenReuseDetected(InvalidRefreshToken):
    pass
