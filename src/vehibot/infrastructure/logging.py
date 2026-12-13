"""AppLogger on the Powertools Logger."""

from aws_lambda_powertools import Logger


class PowertoolsAppLogger:
    """Fields set to None are left out of the record."""

    def __init__(self, logger: Logger) -> None:
        self._logger = logger

    @staticmethod
    def _extra(fields: dict[str, object]) -> dict[str, object]:
        return {k: v for k, v in fields.items() if v is not None}

    def debug(self, message: str, **fields: object) -> None:
        self._logger.debug(message, extra=self._extra(fields))

    def info(self, message: str, **fields: object) -> None:
        self._logger.info(message, extra=self._extra(fields))

    def warning(self, message: str, **fields: object) -> None:
        self._logger.warning(message, extra=self._extra(fields))

    def error(self, message: str, **fields: object) -> None:
        self._logger.error(message, extra=self._extra(fields))
