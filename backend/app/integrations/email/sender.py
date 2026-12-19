"""Email delivery.

``SmtpEmailSender`` talks to any SMTP server: Mailpit in development, an SMTP relay such as
AWS SES in production. Sending never runs inside the request/response critical path: the API
schedules it as a background task (moved to Celery workers in Phase 5), and failures are logged
with the recipient's domain only.
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage as MimeMessage
from email.utils import formatdate, make_msgid
from typing import Protocol

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class EmailMessage:
    to: str
    subject: str
    text: str
    html: str | None = None


class EmailSender(Protocol):
    async def send(self, message: EmailMessage) -> None: ...


class SmtpEmailSender:
    def __init__(self, settings: Settings) -> None:
        self._s = settings

    def _build(self, message: EmailMessage) -> MimeMessage:
        mime = MimeMessage()
        mime["From"] = self._s.email_from
        mime["To"] = message.to
        mime["Subject"] = message.subject
        mime["Date"] = formatdate(localtime=False)
        mime["Message-ID"] = make_msgid(domain="callmind")
        mime.set_content(message.text)
        if message.html:
            mime.add_alternative(message.html, subtype="html")
        return mime

    def _send_sync(self, message: EmailMessage) -> None:
        s = self._s
        mime = self._build(message)
        context = ssl.create_default_context()
        smtp: smtplib.SMTP
        if s.smtp_use_ssl:
            smtp = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=10, context=context)
        else:
            smtp = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10)
        with smtp:
            if s.smtp_starttls and not s.smtp_use_ssl:
                smtp.starttls(context=context)
            if s.smtp_username and s.smtp_password:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(mime)

    async def send(self, message: EmailMessage) -> None:
        if not self._s.email_enabled:
            logger.info("email_disabled", extra={"subject": message.subject})
            return
        await asyncio.to_thread(self._send_sync, message)


async def send_safely(sender: EmailSender, message: EmailMessage) -> None:
    """Background-task wrapper: never raises; logs without the full address."""
    try:
        await sender.send(message)
        logger.info("email_sent", extra={"to_domain": message.to.rsplit("@", 1)[-1]})
    except Exception:
        logger.exception("email_send_failed", extra={"to_domain": message.to.rsplit("@", 1)[-1]})
