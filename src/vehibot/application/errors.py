class ApplicationError(Exception):
    """Base for errors raised through the ports. Messages never contain sensitive values."""


class NotFoundError(ApplicationError):
    """The item doesn't exist, is soft-deleted, or belongs to another owner.

    All three get the same answer on purpose, so callers can't probe other owners' data.
    """


class VersionConflictError(ApplicationError):
    """Optimistic locking: the item changed since it was read. Re-read and retry."""


class AlreadyExistsError(ApplicationError):
    """A create would overwrite an existing item."""
