import io
import json

from aws_lambda_powertools import Logger

from vehibot.infrastructure.logging import PowertoolsAppLogger


def test_app_logger_drops_none_fields() -> None:
    stream = io.StringIO()
    PowertoolsAppLogger(Logger(service="vehibot-test", stream=stream)).info(
        "done", action="x", userId=None
    )
    record = json.loads(stream.getvalue())
    assert record["action"] == "x"
    assert "userId" not in record
