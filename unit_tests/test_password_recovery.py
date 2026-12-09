from unittest.mock import patch

import pytest

from app.core.config import settings
from app.services.password_recovery import (
    create_recovery_secret,
    email_provider_configured,
    recovery_token_digest,
    send_recovery_email,
)


def test_recovery_secret_is_random_and_only_digest_is_stored():
    first, first_digest = create_recovery_secret()
    second, second_digest = create_recovery_secret()
    assert len(first) >= 40
    assert first != second
    assert first_digest == recovery_token_digest(first)
    assert first_digest != first
    assert second_digest != second


def test_recovery_email_fails_closed_without_provider_configuration(monkeypatch):
    monkeypatch.setattr(settings, "email_smtp_host", "")
    monkeypatch.setattr(settings, "email_from_address", "")
    assert email_provider_configured() is False
    with patch("app.services.password_recovery.smtplib.SMTP") as smtp:
        with pytest.raises(RuntimeError, match="not configured"):
            send_recovery_email("person@example.invalid", "one-time-token")
        smtp.assert_not_called()
