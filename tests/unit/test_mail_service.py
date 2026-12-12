import ssl

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings, setting
from app.services import mail_service
from app.services.mail_service import MailDeliveryError


class FakeSMTP:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.sent_message = None
        self.login_credentials = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def login(self, username, password):
        self.login_credentials = (username, password)

    async def send_message(self, message):
        self.sent_message = message


@pytest.mark.asyncio
async def test_verification_email_uses_supported_tls_context(monkeypatch):
    settings = make_settings()
    smtp = FakeSMTP()
    monkeypatch.setattr(mail_service.aiosmtplib, "SMTP", lambda **kwargs: _smtp_instance(smtp, kwargs))

    await mail_service.MailService(settings=settings).send_verification_code(
        "customer@example.test",
        "012345",
    )

    assert smtp.kwargs["start_tls"] is True
    assert isinstance(smtp.kwargs["tls_context"], ssl.SSLContext)
    assert "ssl_context" not in smtp.kwargs
    assert smtp.login_credentials == ("sender@example.test", "test-password")
    assert smtp.sent_message["To"] == "customer@example.test"
    html_body = smtp.sent_message.get_body(preferencelist=("html",)).get_content()
    assert "012345" in html_body
    assert "{code}" not in html_body


@pytest.mark.asyncio
async def test_mail_service_wraps_smtp_errors(monkeypatch):
    settings = make_settings()

    class FailingSMTP(FakeSMTP):
        async def send_message(self, _message):
            raise OSError("SMTP unavailable")

    monkeypatch.setattr(
        mail_service.aiosmtplib,
        "SMTP",
        lambda **kwargs: _smtp_instance(FailingSMTP(), kwargs),
    )

    with pytest.raises(MailDeliveryError) as error:
        await mail_service.MailService(settings=settings).send_verification_code(
            "customer@example.test",
            "012345",
        )

    assert isinstance(error.value.__cause__, OSError)


def test_settings_require_smtp_credentials():
    settings_sources = {
        "_env_file": None,
        "_env_prefix": "TEST_",
    }
    required_settings = {
        "app_name": "CORE",
        "environment": "test",
        "database_url": "postgresql+asyncpg://core_user:password@localhost/core_db",
        "jwt_secret_key": SecretStr("x" * 32),
    }
    empty_credentials_settings = required_settings | {
        "smtp_user": "",
        "smtp_password": "",
    }

    with pytest.raises(ValidationError):
        Settings(**settings_sources, **required_settings)

    with pytest.raises(ValidationError):
        Settings(**settings_sources, **empty_credentials_settings)


def make_settings(
    *,
    smtp_user: str = "sender@example.test",
    smtp_password: str = "test-password",
) -> Settings:
    return setting.model_copy(
        update={
            "smtp_host": "smtp.example.test",
            "smtp_port": 587,
            "smtp_user": smtp_user,
            "smtp_password": SecretStr(smtp_password),
        }
    )


def _smtp_instance(smtp, kwargs):
    smtp.kwargs = kwargs
    return smtp
