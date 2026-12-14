"""Reminders Lambda handler: builds a scheduler context and reports the run's counts."""

from vehibot.application.ports.context import RequestContext
from vehibot.application.use_cases.send_reminders import ReminderRun
from vehibot.domain.value_objects.enums import Source
from vehibot.interfaces.reminders import run_reminders


def test_run_uses_a_scheduler_context_without_actor() -> None:
    seen: list[RequestContext] = []

    def fake_run(ctx: RequestContext) -> ReminderRun:
        seen.append(ctx)
        return ReminderRun(owners_notified=2, items_notified=3, owners_skipped=1)

    result = run_reminders(fake_run, "req-42")

    assert seen == [RequestContext(source=Source.SCHEDULER, request_id="req-42")]
    assert seen[0].actor_label == "scheduler"
    assert result == {
        "ownersNotified": 2,
        "itemsNotified": 3,
        "ownersSkipped": 1,
        "ownersFailed": 0,
    }
