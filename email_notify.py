"""SMTP obavijesti (stdlib). Konfiguracija isključivo iz okoline — bez lozinki u repou.

Za slanje (npr. Gmail): uključi SMTP i generiraj **app password**.

Okolina::

    NETWATCH_SMTP_HOST      (npr. smtp.gmail.com) — ako je prazno, email je isključen
    NETWATCH_SMTP_PORT      (587 STARTTLS ili 465 SSL; zadano 587)
    NETWATCH_SMTP_USER
    NETWATCH_SMTP_PASSWORD
    NETWATCH_EMAIL_FROM
    NETWATCH_EMAIL_TO       zarezom odvojene adrese
    NETWATCH_SMTP_SSL       1 za SMTP_SSL (port 465); inače STARTTLS na 587
    NETWATCH_EMAIL_OUTAGE   1 šalje na OUTAGE_START i OUTAGE_END
    NETWATCH_EMAIL_DIGEST_HOURS  npr. 24 za dnevni sažetak; 0 ili prazno = isključeno
"""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any, Mapping, Sequence

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmailConfig:
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    mail_from: str
    recipients: tuple[str, ...]
    smtp_ssl: bool
    notify_outage: bool
    digest_hours: float


def load_email_config() -> EmailConfig | None:
    host = (os.environ.get("NETWATCH_SMTP_HOST") or "").strip()
    if not host:
        return None
    port_s = (os.environ.get("NETWATCH_SMTP_PORT") or "587").strip()
    try:
        port = int(port_s)
    except ValueError:
        port = 587
    user = (os.environ.get("NETWATCH_SMTP_USER") or "").strip()
    password = (os.environ.get("NETWATCH_SMTP_PASSWORD") or "").strip()
    mfrom = (os.environ.get("NETWATCH_EMAIL_FROM") or user).strip()
    to_raw = (os.environ.get("NETWATCH_EMAIL_TO") or "").strip()
    if not to_raw or not mfrom:
        logger.warning("NETWATCH_EMAIL_TO / NETWATCH_EMAIL_FROM missing; email disabled")
        return None
    recipients = tuple(x.strip() for x in to_raw.split(",") if x.strip())
    if not recipients:
        return None
    ssl_flag = (os.environ.get("NETWATCH_SMTP_SSL") or "").lower() in ("1", "true", "yes")
    outage_flag = (os.environ.get("NETWATCH_EMAIL_OUTAGE") or "1").lower() in ("1", "true", "yes")
    digest_s = (os.environ.get("NETWATCH_EMAIL_DIGEST_HOURS") or "0").strip()
    try:
        digest_hours = max(0.0, float(digest_s))
    except ValueError:
        digest_hours = 0.0
    return EmailConfig(
        smtp_host=host,
        smtp_port=port,
        smtp_user=user,
        smtp_password=password,
        mail_from=mfrom,
        recipients=recipients,
        smtp_ssl=ssl_flag,
        notify_outage=outage_flag,
        digest_hours=digest_hours,
    )


def _send_message(cfg: EmailConfig, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg.mail_from
    msg["To"] = ", ".join(cfg.recipients)
    msg.set_content(body)

    if cfg.smtp_ssl:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, context=context) as smtp:
            if cfg.smtp_user:
                smtp.login(cfg.smtp_user, cfg.smtp_password)
            smtp.send_message(msg)
        return

    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=30) as smtp:
        smtp.ehlo()
        context = ssl.create_default_context()
        smtp.starttls(context=context)
        smtp.ehlo()
        if cfg.smtp_user:
            smtp.login(cfg.smtp_user, cfg.smtp_password)
        smtp.send_message(msg)


def send_outage_notification(cfg: EmailConfig, event: Mapping[str, Any]) -> None:
    if not cfg.notify_outage:
        return
    et = str(event.get("event_type", ""))
    target = str(event.get("target", ""))
    ts = str(event.get("timestamp", ""))
    subject = f"[netwatch] {et} — {target}"
    lines = [
        f"Događaj: {et}",
        f"Cilj: {target}",
        f"Vrijeme: {ts}",
    ]
    if event.get("duration_seconds") is not None:
        lines.append(f"Trajanje (s): {event['duration_seconds']}")
    body = "\n".join(lines) + "\n"
    try:
        _send_message(cfg, subject, body)
    except Exception:
        logger.exception("SMTP send failed for outage mail")


def build_digest_body(storage: Any, target_names: Sequence[str]) -> str:
    """Tekstualni sažetak za periodični mail (koristi Storage metode)."""
    names = list(target_names)
    lines = [
        f"Netwatch — sažetak ({datetime.now(timezone.utc).isoformat()} UTC)",
        "",
        "Stanje (zadnji ping po cilju):",
    ]
    try:
        for row in storage.get_status_snapshot(names):
            lc = row.get("last_change") or "—"
            lines.append(f"  • {row['target']}: {row['state']}  (zadnji uzorak: {lc})")
    except Exception as exc:
        lines.append(f"  (greška pri čitanju statusa: {exc})")

    lines.extend(["", "Zadnjih do 15 outage zapisa u bazi:"])
    try:
        ev = storage.get_last_events(15)
        if not ev:
            lines.append("  (nema)")
        else:
            for e in ev:
                dur = e.get("duration_seconds")
                ds = f"  trajanje_s={dur}" if dur is not None else ""
                lines.append(f"  • {e.get('timestamp')}  {e.get('target')}  {e.get('event_type')}{ds}")
    except Exception as exc:
        lines.append(f"  (greška: {exc})")

    return "\n".join(lines) + "\n"


def send_digest(cfg: EmailConfig, storage: Any, target_names: Sequence[str]) -> None:
    body = build_digest_body(storage, target_names)
    subject = "[netwatch] periodični sažetak stanja"
    try:
        _send_message(cfg, subject, body)
    except Exception:
        logger.exception("SMTP send failed for digest mail")
