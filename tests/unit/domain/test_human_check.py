from datetime import UTC, datetime, timedelta

import pytest

from vehibot.domain.entities.human_check import (
    BLOCK_TTL,
    CHALLENGE_TTL,
    MAX_WRONG_ANSWERS,
    AnswerOutcome,
    HumanChallenge,
    hash_answer,
    issue_challenge,
)
from vehibot.domain.errors import DomainError

NOW = datetime(2026, 12, 15, 18, 0, tzinfo=UTC)
TG = 123456789
RIGHT = hash_answer("tok-right")
WRONG = hash_answer("tok-wrong")


def challenge(**overrides: object) -> HumanChallenge:
    fields: dict[str, object] = {
        "telegram_id": TG,
        "answer_hash": RIGHT,
        "expires_at": NOW + CHALLENGE_TTL,
    }
    fields.update(overrides)
    return HumanChallenge(**fields)  # type: ignore[arg-type]


def test_hash_answer_is_sha256_hex() -> None:
    assert len(RIGHT) == 64
    assert RIGHT != WRONG
    assert hash_answer("tok-right") == RIGHT


def test_repr_hides_telegram_id_and_answer() -> None:
    text = repr(challenge())
    assert str(TG) not in text
    assert RIGHT not in text


@pytest.mark.parametrize(
    "overrides",
    [
        {"telegram_id": 0},
        {"telegram_id": True},
        {"answer_hash": "not-a-hash"},
        {"answer_hash": RIGHT.upper()},
        {"expires_at": NOW.replace(tzinfo=None)},
        {"blocked_until": NOW.replace(tzinfo=None)},
        {"wrong_answers": -1},
        {"wrong_answers": MAX_WRONG_ANSWERS + 1},
        {"version": -1},
        {"wrong_answers": MAX_WRONG_ANSWERS},
        {"blocked_until": NOW + BLOCK_TTL},
    ],
)
def test_invalid_challenge(overrides: dict[str, object]) -> None:
    with pytest.raises(DomainError):
        challenge(**overrides)


def test_right_answer_passes() -> None:
    outcome, after = challenge().answer(RIGHT, NOW)
    assert outcome is AnswerOutcome.PASSED
    assert after == challenge()


@pytest.mark.parametrize("pressed", ["é", "", "tok-right", RIGHT.upper()])
def test_anything_but_a_digest_is_a_wrong_answer(pressed: str) -> None:
    outcome, after = challenge().answer(pressed, NOW)
    assert outcome is AnswerOutcome.WRONG
    assert after.wrong_answers == 1


def test_wrong_answer_is_counted() -> None:
    outcome, after = challenge().answer(WRONG, NOW)
    assert outcome is AnswerOutcome.WRONG
    assert after.wrong_answers == 1
    assert after.blocked_until is None


def test_third_wrong_answer_blocks_for_an_hour() -> None:
    outcome, after = challenge(wrong_answers=MAX_WRONG_ANSWERS - 1).answer(WRONG, NOW)
    assert outcome is AnswerOutcome.BLOCKED
    assert after.wrong_answers == MAX_WRONG_ANSWERS
    assert after.blocked_until == NOW + BLOCK_TTL
    assert after.stored_until == NOW + BLOCK_TTL


def test_blocked_sender_cannot_pass_even_with_the_right_answer() -> None:
    blocked = challenge(wrong_answers=MAX_WRONG_ANSWERS, blocked_until=NOW + BLOCK_TTL)
    outcome, after = blocked.answer(RIGHT, NOW + timedelta(minutes=5))
    assert outcome is AnswerOutcome.BLOCKED
    assert after is blocked


def test_expired_challenge_is_not_answered() -> None:
    outcome, after = challenge().answer(RIGHT, NOW + CHALLENGE_TTL)
    assert outcome is AnswerOutcome.EXPIRED
    assert after == challenge()


def test_stored_until_is_the_expiry_when_not_blocked() -> None:
    assert challenge().stored_until == NOW + CHALLENGE_TTL


def test_issue_first_challenge() -> None:
    new = issue_challenge(TG, RIGHT, NOW)
    assert new.expires_at == NOW + CHALLENGE_TTL
    assert new.wrong_answers == 0
    assert new.version == 0


def test_reissue_keeps_wrong_answers_and_version() -> None:
    previous = challenge(wrong_answers=2, version=4)
    new = issue_challenge(TG, WRONG, NOW + timedelta(minutes=1), previous)
    assert new.answer_hash == WRONG
    assert new.wrong_answers == 2
    assert new.version == 4
    assert new.expires_at == NOW + timedelta(minutes=1) + CHALLENGE_TTL


def test_waiting_out_a_challenge_keeps_the_count() -> None:
    previous = challenge(wrong_answers=2, version=4)
    assert previous.stored_until == NOW + CHALLENGE_TTL + BLOCK_TTL
    new = issue_challenge(TG, WRONG, NOW + CHALLENGE_TTL, previous)
    assert new.wrong_answers == 2
    assert new.version == 4


def test_count_resets_once_the_item_is_no_longer_stored() -> None:
    previous = challenge(wrong_answers=2, version=4)
    new = issue_challenge(TG, WRONG, previous.stored_until, previous)
    assert new.wrong_answers == 0


def test_reissue_while_blocked_is_refused() -> None:
    blocked = challenge(wrong_answers=MAX_WRONG_ANSWERS, blocked_until=NOW + BLOCK_TTL)
    with pytest.raises(DomainError):
        issue_challenge(TG, WRONG, NOW + timedelta(minutes=30), blocked)


def test_reissue_after_block_ends_starts_from_zero() -> None:
    blocked = challenge(wrong_answers=MAX_WRONG_ANSWERS, blocked_until=NOW + BLOCK_TTL)
    new = issue_challenge(TG, WRONG, NOW + BLOCK_TTL, blocked)
    assert new.wrong_answers == 0
    assert new.blocked_until is None


def test_reissue_for_another_sender_is_refused() -> None:
    with pytest.raises(DomainError):
        issue_challenge(TG + 1, WRONG, NOW, challenge())


def test_new_challenge_after_wrong_answer_resists_trying_every_button() -> None:
    """Each wrong answer brings a new challenge, so elimination over one set of buttons fails:
    three wrong taps in a row block, whichever challenge they were on."""
    current = issue_challenge(TG, RIGHT, NOW)
    for tap in range(MAX_WRONG_ANSWERS):
        outcome, current = current.answer(WRONG, NOW)
        if tap < MAX_WRONG_ANSWERS - 1:
            assert outcome is AnswerOutcome.WRONG
            current = issue_challenge(TG, hash_answer(f"tok-{tap}"), NOW, current)
    assert outcome is AnswerOutcome.BLOCKED
    assert current.is_blocked(NOW)
