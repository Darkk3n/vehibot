"""Human check and button replies (M1).

`HumanCheckStore` is Francisco's side (DynamoDB). `InteractiveChannel` and `ButtonPress` are
Gerardo's side (Telegram inline keyboards and `callback_query` updates). Both are agreed here
before either is built.

Items (see docs/data-model.md):
- `CHANNEL#telegram#<telegramId>` / `CHALLENGE`: `answerHash`, `expiresAt`, `wrongAnswers`,
  `blockedUntil`; TTL at `HumanChallenge.stored_until` (10 min; 1 h more after a wrong
  answer, so the count survives an expiry; until the block ends while blocked).
- `CHANNEL#telegram#<telegramId>` / `VERIFIED`: TTL 24 h. Registration needs it.

The Telegram id is in the key only. It is never logged and never written to audit fields;
`createdBy` is the source (`telegram`), because there is no owner yet.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from vehibot.application.ports.context import RequestContext
from vehibot.domain.entities.human_check import HumanChallenge

CALLBACK_DATA_MAX_BYTES = 64  # Telegram's limit for callback_data
CHOICE_LABEL_MAX_CHARS = 32  # buttons sit in one row: keep labels short (an emoji)


class HumanCheckStore(Protocol):
    def get_challenge(self, telegram_id: int) -> HumanChallenge | None:
        """The stored challenge, or None if there is none or its TTL has passed (TTL deletion
        can lag, so implementations also check the time on read)."""
        ...

    def save_challenge(
        self, challenge: HumanChallenge, expected_version: int | None, ctx: RequestContext
    ) -> HumanChallenge:
        """`expected_version=None` creates it; an item whose TTL has passed counts as absent.
        Otherwise replaces it with the version check, raising `VersionConflictError` when
        another request changed it first (two taps racing). Returns it with the new version."""
        ...

    def mark_verified(self, telegram_id: int, expires_at: datetime, ctx: RequestContext) -> None:
        """Record that the check passed, until `expires_at`. Idempotent."""
        ...

    def is_verified(self, telegram_id: int) -> bool:
        """True while a passed check has not expired."""
        ...


@dataclass(frozen=True, slots=True)
class Choice:
    """One inline button. `data` comes back in the button press; it is opaque to Telegram."""

    label: str
    data: str

    def __post_init__(self) -> None:
        if not self.label.strip() or len(self.label) > CHOICE_LABEL_MAX_CHARS:
            raise ValueError(f"Choice label must have 1 to {CHOICE_LABEL_MAX_CHARS} characters")
        if not 1 <= len(self.data.encode()) <= CALLBACK_DATA_MAX_BYTES:
            raise ValueError(f"Choice data must be 1 to {CALLBACK_DATA_MAX_BYTES} bytes")


@dataclass(frozen=True, slots=True)
class ButtonPress:
    """A `callback_query` from a private chat, as the engine receives it.

    `sender_id` is the Telegram user id (never logged). `data` is untrusted: it is whatever the
    client sent, so it is only ever compared against stored hashes.
    """

    callback_id: str
    chat_id: int
    sender_id: int
    message_id: int
    data: str


class InteractiveChannel(Protocol):
    """Implemented in infrastructure/telegram next to `ChatChannel`. The web chat has no
    buttons: it needs no human check (its login code comes from a registered owner)."""

    def send_choices(self, chat_id: int, text: str, choices: Sequence[Choice]) -> None:
        """Send `text` with one row of inline buttons, in the given order."""
        ...

    def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        """Stop the button's loading spinner; `text` shows as a short toast."""
        ...

    def edit_text(self, chat_id: int, message_id: int, text: str) -> None:
        """Replace a sent message's text and remove its buttons (so a challenge can't be
        answered twice from the same message)."""
        ...
