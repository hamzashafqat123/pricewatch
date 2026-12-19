"""Notifier interface and implementations (log, webhook, SMTP)."""

import asyncio
import logging
import smtplib
from collections.abc import Sequence
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any, Protocol

import httpx

from app.config import Settings

logger = logging.getLogger("pricewatch.alerts")


@dataclass(frozen=True)
class Notification:
    subject: str
    body: str
    payload: dict[str, Any] = field(default_factory=dict)


class Notifier(Protocol):
    async def send(self, notification: Notification) -> None: ...


class NotificationError(Exception):
    pass


class LogNotifier:
    async def send(self, notification: Notification) -> None:
        logger.warning("ALERT  %s | %s", notification.subject, notification.body)


class WebhookNotifier:
    def __init__(self, client: httpx.AsyncClient, url: str):
        self._client = client
        self._url = url

    async def send(self, notification: Notification) -> None:
        response = await self._client.post(
            self._url,
            json={"subject": notification.subject, "body": notification.body, **notification.payload},
        )
        response.raise_for_status()


class SmtpNotifier:
    def __init__(
        self,
        host: str,
        port: int,
        sender: str,
        recipients: Sequence[str],
        username: str | None = None,
        password: str | None = None,
        starttls: bool = True,
    ):
        self._host, self._port = host, port
        self._sender, self._recipients = sender, list(recipients)
        self._username, self._password = username, password
        self._starttls = starttls

    async def send(self, notification: Notification) -> None:
        await asyncio.to_thread(self._send_sync, notification)

    def _send_sync(self, notification: Notification) -> None:
        message = EmailMessage()
        message["Subject"] = notification.subject
        message["From"] = self._sender
        message["To"] = ", ".join(self._recipients)
        message.set_content(notification.body)
        with smtplib.SMTP(self._host, self._port, timeout=15) as smtp:
            if self._starttls:
                smtp.starttls()
            if self._username and self._password:
                smtp.login(self._username, self._password)
            smtp.send_message(message)


class CompositeNotifier:
    """Sends to every channel; one failing channel does not stop the others."""

    def __init__(self, notifiers: Sequence[Notifier]):
        self.notifiers = list(notifiers)

    async def send(self, notification: Notification) -> None:
        errors: list[str] = []
        for notifier in self.notifiers:
            try:
                await notifier.send(notification)
            except Exception as exc:  # noqa: BLE001 - collect and report every channel failure
                logger.error("%s failed: %s", type(notifier).__name__, exc)
                errors.append(f"{type(notifier).__name__}: {exc}")
        if errors:
            raise NotificationError("; ".join(errors))


def build_notifier(settings: Settings, client: httpx.AsyncClient) -> CompositeNotifier:
    notifiers: list[Notifier] = [LogNotifier()]
    if settings.webhook_url:
        notifiers.append(WebhookNotifier(client, settings.webhook_url))
    if settings.smtp_host and settings.smtp_from and settings.smtp_to:
        notifiers.append(
            SmtpNotifier(
                host=settings.smtp_host,
                port=settings.smtp_port,
                sender=settings.smtp_from,
                recipients=[r.strip() for r in settings.smtp_to.split(",") if r.strip()],
                username=settings.smtp_username,
                password=settings.smtp_password,
                starttls=settings.smtp_starttls,
            )
        )
    return CompositeNotifier(notifiers)
