import ssl
from email.message import EmailMessage
from pathlib import Path

import aiosmtplib
from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.core.config import Settings, setting

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


class MailDeliveryError(Exception):
    pass


jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "jinja"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


class MailService:
    def __init__(self, settings: Settings = setting) -> None:
        self.settings = settings
        self._validate_settings()

    def _validate_settings(self) -> None:
        if (
            not self.settings.smtp_user
            or not self.settings.smtp_password.get_secret_value()
        ):
            raise ValueError("SMTP_USER and SMTP_PASSWORD must be configured")

    async def send_verification_code(self, to_email: str, code: str) -> None:
        """Send a verification code email."""
        try:
            html_content = jinja_env.get_template("verification_email.html").render(
                code=code
            )

            message = EmailMessage()
            message["From"] = f"CORE <{self.settings.smtp_user}>"
            message["To"] = to_email
            message["Subject"] = "Your CORE Verification Code"
            message.set_content("Your verification code is: " + code)
            message.add_alternative(html_content, subtype="html")

            context_obj = ssl.create_default_context()
            async with aiosmtplib.SMTP(
                hostname=self.settings.smtp_host,
                port=self.settings.smtp_port,
                start_tls=True,
                tls_context=context_obj,
            ) as smtp:
                await smtp.login(
                    self.settings.smtp_user,
                    self.settings.smtp_password.get_secret_value(),
                )
                await smtp.send_message(message)
        except (ValueError, aiosmtplib.SMTPException, OSError) as exc:
            raise MailDeliveryError("Unable to deliver verification email") from exc