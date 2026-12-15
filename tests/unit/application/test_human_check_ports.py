"""The M1 port contract: the fakes behave the way the ports promise."""

from datetime import timedelta

import pytest
from app_fakes import CTX, FakeClock, FakeHumanCheckStore, FakeInteractiveChannel

from vehibot.application.errors import AlreadyExistsError, VersionConflictError
from vehibot.application.ports.human_check import (
    Choice,
    HumanCheckStore,
    InteractiveChannel,
)
from vehibot.domain.entities.human_check import (
    VERIFIED_TTL,
    hash_answer,
    issue_challenge,
)

TG = 123456789
NOW = FakeClock().now()


def test_fakes_answer_like_the_ports() -> None:
    store: HumanCheckStore = FakeHumanCheckStore()
    channel: InteractiveChannel = FakeInteractiveChannel()
    assert store.get_challenge(TG) is None
    channel.send_choices(TG, "toca el 🚗", [Choice("🚗", "hc:a"), Choice("🚲", "hc:b")])


def test_store_create_then_replace_with_version() -> None:
    store = FakeHumanCheckStore()
    first = store.save_challenge(issue_challenge(TG, hash_answer("a"), NOW), None, CTX)
    assert first.version == 1
    with pytest.raises(AlreadyExistsError):
        store.save_challenge(issue_challenge(TG, hash_answer("b"), NOW), None, CTX)
    second = store.save_challenge(
        issue_challenge(TG, hash_answer("b"), NOW, first), first.version, CTX
    )
    assert second.version == 2
    with pytest.raises(VersionConflictError):
        store.save_challenge(issue_challenge(TG, hash_answer("c"), NOW, first), 1, CTX)


def test_expired_challenge_reads_as_absent_and_can_be_created_again() -> None:
    store = FakeHumanCheckStore()
    old = issue_challenge(TG, hash_answer("a"), NOW - timedelta(minutes=11))
    store.challenges[TG] = old
    assert store.get_challenge(TG) is None
    assert store.save_challenge(issue_challenge(TG, hash_answer("b"), NOW), None, CTX).version == 1


def test_verified_expires() -> None:
    store = FakeHumanCheckStore()
    assert not store.is_verified(TG)
    store.mark_verified(TG, NOW + VERIFIED_TTL, CTX)
    assert store.is_verified(TG)
    store.mark_verified(TG, NOW, CTX)
    assert not store.is_verified(TG)


@pytest.mark.parametrize(
    ("label", "data"),
    [(" ", "hc:a"), ("x" * 33, "hc:a"), ("🚗", ""), ("🚗", "x" * 65), ("🚗", "é" * 33)],
)
def test_choice_limits(label: str, data: str) -> None:
    with pytest.raises(ValueError):
        Choice(label, data)


def test_choice_accepts_64_bytes() -> None:
    assert Choice("🚗", "x" * 64).data == "x" * 64
