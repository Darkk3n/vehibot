from dataclasses import dataclass

from vehibot.domain.value_objects.enums import Source
from vehibot.domain.value_objects.ids import UserId


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Who is acting and through which request. Built by the handler from the authenticated
    message, never by the model, and passed to every port call that writes or reveals data.

    `actor` is None only for automated work (source = scheduler) and before registration.
    """

    source: Source
    request_id: str
    actor: UserId | None = None
    update_id: int | None = None

    @property
    def actor_label(self) -> str:
        """Value for `createdBy`/`updatedBy` and audit entries."""
        return str(self.actor) if self.actor is not None else self.source.value
