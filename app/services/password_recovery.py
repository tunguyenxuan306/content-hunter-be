import hashlib
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import urlencode

from ..core.config import settings


def create_recovery_secret() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return token, digest


def recovery_token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def email_provider_configured() -> bool:
    return bool(settings.email_smtp_host and settings.email_from_address and settings.email_smtp_starttls)


def send_recovery_email(recipient: str, token: str, locale: str = "en") -> None:
    if not email_provider_configured():
        raise RuntimeError("Email provider is not configured")
    base = settings.frontend_base_url.rstrip("/")
    locale = "vi" if locale == "vi" else "en"
    link = f"{base}/{locale}/reset-password#{urlencode({'token': token})}"
    message = EmailMessage()
    message["Subject"] = "Reset your Content Hunter password"
    message["From"] = settings.email_from_address
    message["To"] = recipient
    message.set_content(
        "A password reset was requested for this Content Hunter account.\n\n"
        f"Use this one-time link within 30 minutes: {link}\n\n"
        "If you did not request this, ignore this email."
    )
    context = ssl.create_default_context()
    with smtplib.SMTP(settings.email_smtp_host, settings.email_smtp_port, timeout=10) as client:
        client.starttls(context=context)
        if settings.email_smtp_username:
            client.login(settings.email_smtp_username, settings.email_smtp_password)
        client.send_message(message)
