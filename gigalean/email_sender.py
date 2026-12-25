"""Transactional outbound email delivery for GigaLean (Resend HTTPS API).

Uses Python's standard library (`urllib.request`) so it adds zero external dependencies and
works reliably on cloud hosts (such as GCP) where outbound SMTP port 25 is blocked.
"""

from __future__ import annotations

import html
import json
import os
import urllib.error
import urllib.request
from typing import Any

RESEND_API_URL = "https://api.resend.com/emails"
DEFAULT_EMAIL_FROM = "GigaLean <noreply@gigalean.org>"


class EmailDeliveryError(RuntimeError):
    """Raised when an outbound transactional email fails to send."""


def _resend_api_key() -> str:
    return (
        os.environ.get("RESEND_API_KEY")
        or os.environ.get("GIGALEAN_RESEND_API_KEY")
        or ""
    ).strip()


def is_email_delivery_configured() -> bool:
    """Return True when an outbound transactional email provider key is configured."""
    return bool(_resend_api_key())


def email_from_address() -> str:
    return (os.environ.get("GIGALEAN_EMAIL_FROM") or DEFAULT_EMAIL_FROM).strip() or DEFAULT_EMAIL_FROM


def send_email(
    *,
    to_email: str,
    subject: str,
    text: str,
    html_body: str | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Send a single transactional email via Resend's HTTPS API."""
    api_key = _resend_api_key()
    if not api_key:
        raise EmailDeliveryError("Outbound email delivery is not configured.")

    payload: dict[str, Any] = {
        "from": email_from_address(),
        "to": [to_email],
        "subject": subject,
        "text": text,
    }
    if html_body:
        payload["html"] = html_body

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        RESEND_API_URL,
        data=data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "GigaLean/1.2 (+https://gigalean.org)",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {"status": resp.status}
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            body = json.loads(exc.read().decode("utf-8", errors="replace"))
            detail = str(body.get("message") or body.get("name") or "")
        except Exception:
            detail = f"HTTP {exc.code}"
        raise EmailDeliveryError(f"Email provider rejected request ({exc.code}): {detail}".strip()) from exc
    except Exception as exc:
        raise EmailDeliveryError(f"Email delivery failed: {type(exc).__name__}") from exc


def send_backup_verification_email(
    to_email: str,
    *,
    handle: str,
    code: str,
    email_id: str,
) -> dict[str, Any]:
    """Send a 24-hour backup email verification code to `to_email`."""
    safe_handle = html.escape(handle)
    safe_code = html.escape(code)
    safe_ref = html.escape(email_id)
    subject = f"GigaLean verification code for @{handle}"
    text = (
        f"Hi @{handle},\n\n"
        f"Use the verification code below to confirm this backup email on GigaLean (https://gigalean.org):\n\n"
        f"  {code}\n\n"
        f"Reference: {email_id}\n"
        f"This code expires in 24 hours.\n\n"
        f"If you did not add this backup email on GigaLean, you can safely ignore this message.\n"
    )
    html_body = (
        "<div style=\"font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;"
        "max-width:520px;margin:0 auto;color:#111827;line-height:1.5;\">"
        f"<h2 style=\"margin:0 0 12px;font-size:18px;\">Verify your GigaLean backup email</h2>"
        f"<p style=\"margin:0 0 16px;\">Enter this code in the <strong>Backup emails</strong> dialog for "
        f"<strong>@{safe_handle}</strong> on <a href=\"https://gigalean.org\">gigalean.org</a>:</p>"
        f"<div style=\"background:#f3f4f6;border:1px solid #d1d5db;border-radius:8px;padding:14px 16px;"
        f"font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:18px;letter-spacing:0.04em;"
        f"text-align:center;font-weight:600;color:#111827;margin:0 0 16px;\">{safe_code}</div>"
        f"<p style=\"margin:0 0 8px;font-size:13px;color:#4b5563;\">This code expires in 24 hours. "
        f"Reference: <code>{safe_ref}</code></p>"
        "<p style=\"margin:16px 0 0;font-size:12px;color:#6b7280;\">"
        "If you did not request this, you can safely ignore this email.</p>"
        "</div>"
    )
    return send_email(to_email=to_email, subject=subject, text=text, html_body=html_body)
