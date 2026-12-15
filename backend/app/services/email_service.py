"""Outbound email delivery for 6-digit login passcodes.

Supports:
1. Brevo Transactional HTTPS API (`SPENDING_BREVO_API_KEY`) — works on Railway Free/Hobby (port 443), no custom domain required.
2. Resend HTTPS API (`SPENDING_RESEND_API_KEY`) — works on Railway Free/Hobby (port 443).
3. Standard SMTP (`SPENDING_SMTP_HOST`, STARTTLS 587 / SSL 465) — works on Railway Pro+ or self-hosted servers.
4. Non-production console fallback (`SPENDING_ALLOW_CONSOLE_OTP=true`).
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

import httpx

from app.config import settings

logger = logging.getLogger("spendledger.email")


class EmailDeliveryError(RuntimeError):
    """Raised when an outbound login passcode email cannot be delivered."""


def _render_otp_content(code: str, ttl_minutes: int) -> tuple[str, str, str]:
    subject = f"{code} is your SpendLedger login code"
    plain = (
        f"Your SpendLedger one-time login code is:\n\n"
        f"{code}\n\n"
        f"This code expires in {ttl_minutes} minutes and can only be used once.\n"
        f"If you did not request this code, you can safely ignore this email.\n"
    )
    html = f"""<!doctype html>
<html>
  <body style="margin:0;padding:24px;background:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0f172a;">
    <div style="max-width:440px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:16px;padding:28px;">
      <div style="font-size:18px;font-weight:700;letter-spacing:-0.02em;margin-bottom:8px;">SpendLedger</div>
      <p style="margin:0 0 18px;font-size:14px;color:#475569;line-height:1.5;">
        Enter this one-time passcode to sign in to your SpendLedger account:
      </p>
      <div style="background:#f1f5f9;border:1px solid #cbd5e1;border-radius:12px;padding:18px;text-align:center;font-size:32px;font-weight:700;letter-spacing:0.28em;font-variant-numeric:tabular-nums;color:#0f172a;margin-bottom:18px;">
        {code}
      </div>
      <p style="margin:0;font-size:12px;color:#64748b;line-height:1.5;">
        This code expires in {ttl_minutes} minutes and can only be used once. If you didn&apos;t request this email, you can ignore it.
      </p>
    </div>
  </body>
</html>
"""
    return subject, plain, html


def _send_via_brevo(
    to_email: str,
    subject: str,
    plain: str,
    html: str,
    http_client: httpx.Client | None = None,
) -> None:
    payload = {
        "sender": {
            "name": settings.resolved_from_name,
            "email": settings.resolved_from_email,
        },
        "to": [{"email": to_email}],
        "subject": subject,
        "textContent": plain,
        "htmlContent": html,
    }
    headers = {
        "api-key": settings.brevo_api_key.strip(),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    try:
        if http_client is not None:
            resp = http_client.post(
                "https://api.brevo.com/v3/smtp/email",
                headers=headers,
                json=payload,
                timeout=15.0,
            )
        else:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    "https://api.brevo.com/v3/smtp/email",
                    headers=headers,
                    json=payload,
                )
        if resp.status_code >= 400:
            detail = ""
            try:
                body = resp.json()
                detail = str(body.get("message") or body.get("code") or "")
            except Exception:
                detail = resp.text[:160]
            logger.error("Brevo API failed (%s): %s", resp.status_code, detail)
            raise EmailDeliveryError(
                f"Brevo email delivery failed ({resp.status_code}). {detail}".strip()
            )
    except EmailDeliveryError:
        raise
    except Exception as exc:
        logger.error("Brevo request error for %s: %s", to_email, exc)
        raise EmailDeliveryError("Unable to reach Brevo email API right now.") from exc


def _send_via_resend(
    to_email: str,
    subject: str,
    plain: str,
    html: str,
    http_client: httpx.Client | None = None,
) -> None:
    from_email = settings.email_from.strip() or settings.smtp_from_email.strip() or "onboarding@resend.dev"
    from_name = settings.resolved_from_name
    payload = {
        "from": f"{from_name} <{from_email}>",
        "to": [to_email],
        "subject": subject,
        "text": plain,
        "html": html,
    }
    headers = {
        "Authorization": f"Bearer {settings.resend_api_key.strip()}",
        "Content-Type": "application/json",
    }
    try:
        if http_client is not None:
            resp = http_client.post(
                "https://api.resend.com/emails",
                headers=headers,
                json=payload,
                timeout=15.0,
            )
        else:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    "https://api.resend.com/emails",
                    headers=headers,
                    json=payload,
                )
        if resp.status_code >= 400:
            detail = ""
            try:
                body = resp.json()
                detail = str(body.get("message") or body.get("name") or "")
            except Exception:
                detail = resp.text[:160]
            logger.error("Resend API failed (%s): %s", resp.status_code, detail)
            raise EmailDeliveryError(
                f"Resend email delivery failed ({resp.status_code}). {detail}".strip()
            )
    except EmailDeliveryError:
        raise
    except Exception as exc:
        logger.error("Resend request error for %s: %s", to_email, exc)
        raise EmailDeliveryError("Unable to reach Resend email API right now.") from exc


def _send_via_smtp(to_email: str, subject: str, plain: str, html: str) -> None:
    from_email = (
        settings.smtp_from_email.strip()
        or settings.email_from.strip()
        or settings.smtp_username.strip()
    )
    from_name = settings.resolved_from_name

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"{from_name} <{from_email}>"
    msg["To"] = to_email
    msg.set_content(plain)
    msg.add_alternative(html, subtype="html")

    host = settings.smtp_host.strip()
    port = int(settings.smtp_port)
    username = settings.smtp_username.strip()
    password = settings.smtp_password
    context = ssl.create_default_context()

    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=15, context=context) as server:
                if username:
                    server.login(username, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.ehlo()
                if settings.smtp_use_tls:
                    server.starttls(context=context)
                    server.ehlo()
                if username:
                    server.login(username, password)
                server.send_message(msg)
    except Exception as exc:
        logger.error("SMTP delivery failed for %s: %s", to_email, exc)
        raise EmailDeliveryError(
            "Unable to send login email via SMTP. Note: Railway Hobby blocks outbound SMTP ports 25/465/587 — use Brevo or Resend HTTPS API on Railway Hobby."
        ) from exc


def send_login_passcode(
    to_email: str,
    code: str,
    ttl_minutes: int,
    http_client: httpx.Client | None = None,
) -> str:
    """Deliver a 6-digit login passcode via Brevo HTTPS, Resend HTTPS, SMTP, or dev console.

    Returns the channel used: `'brevo'`, `'resend'`, `'smtp'`, or `'console'`.
    """
    subject, plain, html = _render_otp_content(code=code, ttl_minutes=ttl_minutes)

    if settings.brevo_configured:
        _send_via_brevo(to_email, subject, plain, html, http_client=http_client)
        return "brevo"

    if settings.resend_configured:
        _send_via_resend(to_email, subject, plain, html, http_client=http_client)
        return "resend"

    if settings.smtp_configured:
        _send_via_smtp(to_email, subject, plain, html)
        return "smtp"

    if settings.console_otp_allowed:
        print(
            f"[SpendLedger Dev OTP] email={to_email} code={code} expires_in={ttl_minutes}m",
            flush=True,
        )
        return "console"

    raise EmailDeliveryError(
        "Outbound email is not configured on the server. "
        "Set SPENDING_BREVO_API_KEY (recommended for Railway Hobby), SPENDING_RESEND_API_KEY, or SPENDING_SMTP_HOST."
    )
