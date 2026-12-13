class DomainError(ValueError):
    """A value or rule from the domain was violated. Messages never contain sensitive values."""
