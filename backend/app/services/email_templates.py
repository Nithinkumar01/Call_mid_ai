"""Transactional email content. All user-supplied values are HTML-escaped."""

from __future__ import annotations

from html import escape
from urllib.parse import urlencode

from app.integrations.email.sender import EmailMessage


def _html(title: str, intro: str, link: str, cta: str, footer: str) -> str:
    return f"""<!doctype html><html><body style="font-family:Arial,sans-serif;color:#0f172a">
<h2 style="margin:0 0 12px">{escape(title)}</h2>
<p>{intro}</p>
<p><a href="{escape(link, quote=True)}" style="display:inline-block;background:#4f46e5;color:#fff;
padding:10px 16px;border-radius:6px;text-decoration:none">{escape(cta)}</a></p>
<p style="color:#475569;font-size:13px">Or paste this link into your browser:<br>{escape(link)}</p>
<p style="color:#64748b;font-size:12px">{escape(footer)}</p>
</body></html>"""


def password_reset_email(
    *, to: str, name: str, base_url: str, token: str, ttl_minutes: int
) -> EmailMessage:
    link = f"{base_url}/reset-password?{urlencode({'token': token})}"
    footer = (
        f"This link expires in {ttl_minutes} minutes and can be used once. "
        "If you did not request it, ignore this email — your password is unchanged."
    )
    return EmailMessage(
        to=to,
        subject="Reset your CallMind AI password",
        text=f"Hi {name},\n\nUse this link to set a new password:\n{link}\n\n{footer}\n",
        html=_html(
            "Reset your password",
            f"Hi {escape(name)}, we received a request to reset your CallMind AI password.",
            link,
            "Set a new password",
            footer,
        ),
    )


def invitation_email(
    *,
    to: str,
    name: str,
    organization: str,
    inviter: str,
    base_url: str,
    token: str,
    ttl_hours: int,
) -> EmailMessage:
    link = f"{base_url}/accept-invite?{urlencode({'token': token})}"
    footer = (
        f"This invitation expires in {ttl_hours} hours. "
        "If you were not expecting it, you can ignore this email."
    )
    return EmailMessage(
        to=to,
        subject=f"You've been invited to {organization} on CallMind AI",
        text=(
            f"Hi {name},\n\n{inviter} invited you to join {organization} on CallMind AI.\n"
            f"Accept the invitation and choose a password:\n{link}\n\n{footer}\n"
        ),
        html=_html(
            f"Join {organization} on CallMind AI",
            f"Hi {escape(name)}, {escape(inviter)} invited you to join "
            f"<strong>{escape(organization)}</strong>.",
            link,
            "Accept invitation",
            footer,
        ),
    )
