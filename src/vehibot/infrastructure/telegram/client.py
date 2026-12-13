"""ChatChannel for Telegram (Bot API sendMessage). Standard library only.

The bot token is read from SSM by the handler and passed in; it never appears in logs or
error messages (the request URL contains it, so errors are re-raised without the URL).
"""

import html
import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

API_BASE = "https://api.telegram.org"
MAX_MESSAGE_CHARS = 4096
TIMEOUT_SECONDS = 10

_BOLD = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)


class TelegramError(RuntimeError):
    """Sending failed. The message carries the HTTP status only, never the URL or token."""


def to_telegram_html(text: str) -> str:
    """Escape everything, then turn the model's **bold** into <b>. Safe for parse_mode=HTML."""
    return _BOLD.sub(r"<b>\1</b>", html.escape(text, quote=False))


def split_message(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Split on paragraph or line breaks so each piece fits Telegram's limit."""
    chunks: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = max(rest.rfind("\n\n", 0, limit), rest.rfind("\n", 0, limit))
        cut = cut if cut > 0 else limit
        chunks.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip("\n")
    if rest.strip():
        chunks.append(rest)
    return chunks


def _default_post(url: str, payload: dict[str, Any]) -> None:
    request = urllib.request.Request(  # noqa: S310 - fixed https host
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS):  # noqa: S310
            pass
    except urllib.error.HTTPError as exc:
        raise TelegramError(f"sendMessage failed with HTTP {exc.code}") from None
    except urllib.error.URLError:
        raise TelegramError("sendMessage failed: network error") from None


class TelegramChannel:
    def __init__(
        self, token: str, post: Callable[[str, dict[str, Any]], None] = _default_post
    ) -> None:
        self._url = f"{API_BASE}/bot{token}/sendMessage"
        self._post = post

    def send_text(self, chat_id: int, text: str) -> None:
        for chunk in split_message(text):
            self._post(
                self._url,
                {
                    "chat_id": chat_id,
                    "text": to_telegram_html(chunk),
                    "parse_mode": "HTML",
                    "link_preview_options": {"is_disabled": True},
                },
            )
