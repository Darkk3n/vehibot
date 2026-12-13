"""Web chat login, owned by Gerardo (conversation side).

The owner asks the Telegram bot for a one-time code (`/web`) and types it on the page, which
trades it for a session token. Only hashes of codes and tokens are stored, so a table read
can't be turned into a login.
"""

from datetime import datetime
from typing import Protocol

from vehibot.application.ports.context import RequestContext
from vehibot.domain.value_objects.ids import UserId


class WebLoginStore(Protocol):
    def save_code(
        self, code_hash: str, owner_id: UserId, expires_at: datetime, ctx: RequestContext
    ) -> None: ...

    def consume_code(self, code_hash: str, ctx: RequestContext) -> UserId | None:
        """The owner if the code exists, has not expired and was not used; marks it used.
        A code works once even if two requests race."""
        ...

    def save_session(
        self, token_hash: str, owner_id: UserId, expires_at: datetime, ctx: RequestContext
    ) -> None: ...

    def session_owner(self, token_hash: str) -> UserId | None:
        """The owner of a live session, or None if it is unknown or expired."""
        ...
