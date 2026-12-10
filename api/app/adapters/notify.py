"""Outbound notifications (Telegram) for errors and items waiting for approval. Test mode: only in-Studio notifications."""
import httpx

from .. import db
from .base import is_live, secret


def send(title: str, body: str = "", level: str = "info", link: str | None = None) -> None:
    db.notify(title, body, level, link)
    if is_live("telegram") and secret("TELEGRAM_BOT_TOKEN"):
        try:
            httpx.post(f"https://api.telegram.org/bot{secret('TELEGRAM_BOT_TOKEN')}/sendMessage",
                       json={"chat_id": secret("TELEGRAM_CHAT_ID"), "text": f"{title}\n{body}"[:4000]}, timeout=15)
        except httpx.HTTPError:
            pass
