"""SMTP sender: real delivery is covered by the Mailpit API tests; these cover failure paths."""

from __future__ import annotations

import logging

import pytest

from app.core.config import Settings
from app.integrations.email.sender import EmailMessage, SmtpEmailSender, send_safely

MESSAGE = EmailMessage(to="ravi@acme.example.com", subject="Hi", text="Hello", html="<p>Hello</p>")


async def test_unreachable_smtp_raises_from_send(settings: Settings) -> None:
    dead = settings.model_copy(update={"smtp_host": "127.0.0.1", "smtp_port": 1})
    with pytest.raises(ConnectionRefusedError):
        await SmtpEmailSender(dead).send(MESSAGE)


async def test_send_safely_swallows_and_logs_without_full_address(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    dead = settings.model_copy(update={"smtp_host": "127.0.0.1", "smtp_port": 1})
    with caplog.at_level(logging.INFO):
        await send_safely(SmtpEmailSender(dead), MESSAGE)  # must not raise
    record = next(r for r in caplog.records if r.getMessage() == "email_send_failed")
    assert record.to_domain == "acme.example.com"  # type: ignore[attr-defined]
    assert "ravi@" not in caplog.text


async def test_disabled_email_sends_nothing(settings: Settings) -> None:
    off = settings.model_copy(
        update={"email_enabled": False, "smtp_host": "127.0.0.1", "smtp_port": 1}
    )
    await SmtpEmailSender(off).send(MESSAGE)  # would raise if it tried to connect
