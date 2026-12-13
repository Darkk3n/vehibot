from typing import Any

from vehibot.infrastructure.telegram.client import (
    TelegramChannel,
    split_message,
    to_telegram_html,
)


def test_html_is_escaped_and_bold_converted() -> None:
    assert to_telegram_html("**Vocho** <script> & 5 > 3") == (
        "<b>Vocho</b> &lt;script&gt; &amp; 5 &gt; 3"
    )


def test_long_messages_split_on_line_breaks() -> None:
    text = "a" * 30 + "\n" + "b" * 30
    assert split_message(text, limit=40) == ["a" * 30, "b" * 30]
    assert split_message("c" * 90, limit=40) == ["c" * 40, "c" * 40, "c" * 10]
    assert split_message("") == []


def test_send_text_posts_html_per_chunk() -> None:
    sent: list[tuple[str, dict[str, Any]]] = []
    channel = TelegramChannel("123:SECRET", post=lambda url, body: sent.append((url, body)))
    channel.send_text(42, "**Listo**")
    url, body = sent[0]
    assert url == "https://api.telegram.org/bot123:SECRET/sendMessage"
    assert body["chat_id"] == 42 and body["text"] == "<b>Listo</b>"
    assert body["parse_mode"] == "HTML"
