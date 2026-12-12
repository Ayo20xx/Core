from app.exceptions.base import AppError


class VerificationError(AppError):
    pass


class VerificationCodeNotFound(VerificationError):
    pass


class VerificationCodeInvalid(VerificationError):
    pass


class VerificationCodeAlreadyUsed(VerificationError):
    pass


class VerificationAttemptsExceeded(VerificationError):
    pass


class VerificationUserNotFound(VerificationError):
    pass


class EmailAlreadyVerified(VerificationError):
    pass


class VerificationUnavailable(VerificationError):
    pass


class VerificationEmailUnavailable(VerificationUnavailable):
    pass


class VerificationResendTooSoon(VerificationError):
    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after
        super().__init__(f"Resend available in {retry_after}s")
