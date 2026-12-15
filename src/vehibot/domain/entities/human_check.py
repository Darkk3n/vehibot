"""Human check for new Telegram users (M1).

Before registration, the bot sends a question with 4 emoji buttons and the person taps the
right one. It guards the model's cost against scripted accounts: nothing reaches the engine
until the check passes.

Pure rules: no clock, no randomness, no I/O. The use case picks the target emoji, shuffles the
buttons and gives each one a random token; this module only decides what an answer does.
Only the hash of the right button's token is stored, so a table read doesn't reveal it.
"""

import hashlib
import hmac
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum

from vehibot.domain.entities._checks import check_version
from vehibot.domain.errors import DomainError

CHALLENGE_TTL = timedelta(minutes=10)
BLOCK_TTL = timedelta(hours=1)
VERIFIED_TTL = timedelta(hours=24)
MAX_WRONG_ANSWERS = 3
CHOICE_COUNT = 4

_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


def hash_answer(token: str) -> str:
    """The stored form of a button token (sha256, hex)."""
    return hashlib.sha256(token.encode()).hexdigest()


class AnswerOutcome(StrEnum):
    PASSED = "passed"
    WRONG = "wrong"  # a new challenge follows; the wrong-answer count carries over
    BLOCKED = "blocked"  # this answer was the last allowed, or the sender is already blocked
    EXPIRED = "expired"  # too late, or a button from an older challenge


def _aware(value: datetime, label: str) -> None:
    if value.tzinfo is None:
        raise DomainError(f"{label} must be timezone-aware")


@dataclass(frozen=True, slots=True)
class HumanChallenge:
    """The pending check for one Telegram account, before it has an owner.

    `telegram_id` and `answer_hash` are left out of `repr`: the first is never logged and the
    second must not help anyone answer.
    """

    telegram_id: int = field(repr=False)
    answer_hash: str = field(repr=False)
    expires_at: datetime
    wrong_answers: int = 0
    blocked_until: datetime | None = None
    version: int = 0

    def __post_init__(self) -> None:
        if isinstance(self.telegram_id, bool) or not isinstance(self.telegram_id, int):
            raise DomainError("Telegram id must be an integer")
        if self.telegram_id <= 0:
            raise DomainError("Telegram id must be positive")
        if not _SHA256_HEX.fullmatch(self.answer_hash):
            raise DomainError("Answer hash must be a sha256 hex digest")
        _aware(self.expires_at, "Expiry")
        if self.blocked_until is not None:
            _aware(self.blocked_until, "Block end")
        if not 0 <= self.wrong_answers <= MAX_WRONG_ANSWERS:
            raise DomainError(f"Wrong answers must be 0 to {MAX_WRONG_ANSWERS}")
        if (self.wrong_answers == MAX_WRONG_ANSWERS) != (self.blocked_until is not None):
            raise DomainError("A challenge is blocked exactly when it reached the wrong answers")
        check_version(self.version)

    def is_blocked(self, now: datetime) -> bool:
        return self.blocked_until is not None and now < self.blocked_until

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at

    @property
    def stored_until(self) -> datetime:
        """When the item may be removed (its TTL). After a wrong answer it is kept for
        `BLOCK_TTL` past the expiry, so waiting out a challenge doesn't reset the count;
        while blocked, until the block ends."""
        if self.blocked_until is not None:
            return max(self.blocked_until, self.expires_at)
        if self.wrong_answers:
            return self.expires_at + BLOCK_TTL
        return self.expires_at

    def answer(self, token_hash: str, now: datetime) -> tuple[AnswerOutcome, "HumanChallenge"]:
        """Apply one button press. Returns the outcome and the challenge to store.

        A wrong answer is counted; the caller then issues a new challenge (new target and
        order), so trying every button of one challenge doesn't work. The third wrong answer
        blocks new challenges for `BLOCK_TTL`. `token_hash` is `hash_answer` of the pressed
        button's data; anything that isn't a sha256 hex digest counts as wrong.
        """
        if self.is_blocked(now):
            return AnswerOutcome.BLOCKED, self
        if self.is_expired(now):
            return AnswerOutcome.EXPIRED, self
        if _SHA256_HEX.fullmatch(token_hash) and hmac.compare_digest(token_hash, self.answer_hash):
            return AnswerOutcome.PASSED, self
        wrong = self.wrong_answers + 1
        if wrong >= MAX_WRONG_ANSWERS:
            return AnswerOutcome.BLOCKED, replace(
                self, wrong_answers=wrong, blocked_until=now + BLOCK_TTL
            )
        return AnswerOutcome.WRONG, replace(self, wrong_answers=wrong)


def issue_challenge(
    telegram_id: int,
    answer_hash: str,
    now: datetime,
    previous: HumanChallenge | None = None,
) -> HumanChallenge:
    """A new challenge for the sender, replacing `previous` (same stored item, same version).

    The wrong-answer count carries over while the previous challenge is stored (see
    `stored_until`), so neither asking for a new challenge nor letting one expire resets it.
    A block that has ended starts from zero. Raises `DomainError` while the sender is blocked.
    """
    _aware(now, "Now")
    wrong = 0
    version = 0
    if previous is not None:
        if previous.telegram_id != telegram_id:
            raise DomainError("Previous challenge belongs to another sender")
        if previous.is_blocked(now):
            raise DomainError("Sender is blocked from new challenges")
        version = previous.version
        if previous.blocked_until is None and now < previous.stored_until:
            wrong = previous.wrong_answers
    return HumanChallenge(
        telegram_id=telegram_id,
        answer_hash=answer_hash,
        expires_at=now + CHALLENGE_TTL,
        wrong_answers=wrong,
        version=version,
    )
