from app.exceptions.base import AppError


class AccountProvisioningUserNotFound(AppError):
    pass


class AccountAlreadyProvisioned(AppError):
    pass
