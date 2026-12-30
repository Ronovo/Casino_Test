"""Bets, outcomes and settlement: the single path by which winnings reach a wallet."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from casino.engine.chips import fmt_credits

if TYPE_CHECKING:
    from casino.engine.wallet import Wallet


class Outcome(Enum):
    WIN = "win"
    LOSE = "lose"
    PUSH = "push"


class BetError(ValueError):
    """A bet or move the table can't accept. The message is shown to the player."""


@dataclass
class Bet:
    name: str
    amount: int
    selection: Any = None

    @property
    def label(self) -> str:
        return self.name if self.selection is None else f"{self.name} ({self.selection})"


@dataclass(frozen=True)
class Spot:
    """A place on the felt that takes chips. Each credit staked there takes `takes` credits from the rack (an Ante
    also buys a Blind) and needs `holds` more left in it (for a Play bet). The player puts chips only on a spot
    that is `placed`: the table fills the others itself, or isn't taking bets there this round."""
    key: str
    name: str
    pays: float | None = None
    minimum: int = 1
    takes: int = 1
    holds: int = 0
    placed: bool = True

    def bet(self, amount: int) -> Bet:
        return Bet(self.name, amount)

    def view(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "pays": None if self.pays is None else format_ratio(self.pays),
                "takes": self.takes, "holds": self.holds, "placed": self.placed}


def by_key(spots: Iterable[Spot]) -> dict[str, Spot]:
    return {spot.key: spot for spot in spots}


def is_whole(value: Any) -> bool:
    """An int from the client's JSON. true and false are ints to Python, so they are refused."""
    return isinstance(value, int) and not isinstance(value, bool)


def read_stake(value: Any, label: str, minimum: int = 1, maximum: int | None = None) -> int:
    """Validate a stake sent by a client."""
    if not is_whole(value):
        raise BetError(f"{label}: the stake must be a whole number of credits.")
    if value < max(minimum, 1):
        raise BetError(f"{label}: the minimum stake is {fmt_credits(max(minimum, 1))}.")
    if maximum is not None and value > maximum:
        raise BetError(f"{label}: the maximum stake is {fmt_credits(maximum)}.")
    return value


def read_stakes(data: Mapping[str, Any], spots: Mapping[str, Spot], maximum: int | None) -> dict[str, int]:
    """The stakes a client sent as {spot: amount}. A spot the player can't put chips on is refused, and so is a
    request with no chips on any spot. A stake that is missing or 0 is no bet on that spot."""
    stakes = {}
    for key, value in data.items():
        spot = spots.get(key)
        if spot is None or not spot.placed:
            raise BetError("That bet isn't on the table.")
        if value is None or (is_whole(value) and value == 0):
            continue
        stakes[key] = read_stake(value, spot.name, spot.minimum, maximum)
    if not stakes:
        raise BetError("Place at least one bet first.")
    return stakes


def format_ratio(ratio: float) -> str:
    fraction = Fraction(str(ratio)).limit_denominator(100)
    return f"{fraction.numerator:,}:{fraction.denominator:,}"


def ratio_in_words(ratio: float) -> str:
    """A payout the way a felt prints it: 3 to 2."""
    return format_ratio(ratio).replace(":", " to ")


def payout(amount: int, outcome: Outcome, ratio: float = 1) -> int:
    """Credits handed back for a bet: stake plus winnings (rounded down), the stake alone, or nothing."""
    if outcome is Outcome.WIN:
        return amount + int(amount * Fraction(str(ratio)))
    if outcome is Outcome.PUSH:
        return amount
    return 0


@dataclass(frozen=True)
class Settlement:
    bet: Bet
    outcome: Outcome
    ratio: float
    returned: int

    @property
    def net(self) -> int:
        return self.returned - self.bet.amount

    def as_dict(self) -> dict[str, Any]:
        # A losing bet that still hands credits back is a surrender.
        result = "surrender" if self.outcome is Outcome.LOSE and self.returned else self.outcome.value
        return {"label": self.bet.label, "amount": self.bet.amount, "result": result,
                "ratio": format_ratio(self.ratio) if self.outcome is Outcome.WIN else None,
                "returned": self.returned, "net": self.net}


def settle(wallet: "Wallet", bet: Bet, outcome: Outcome, ratio: float = 1, returned: int | None = None) -> Settlement:
    """Pay a bet into the wallet. `returned` overrides the normal payout (e.g. surrender returns half)."""
    if returned is None:
        returned = payout(bet.amount, outcome, ratio)
    wallet.deposit(returned)
    return Settlement(bet, outcome, ratio, returned)
