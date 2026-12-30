"""Poker hand evaluation with full tie-breaking, plus Ultimate Texas Hold'em helpers."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations
from typing import Mapping, Sequence

from casino.engine.bets import Outcome
from casino.engine.cards import RANK_NAMES, RANKS, Card

CATEGORY_NAMES = {
    1: "High Card", 2: "Pair", 3: "Two Pair", 4: "Three of a Kind", 5: "Straight",
    6: "Flush", 7: "Full House", 8: "Four of a Kind", 9: "Straight Flush", 10: "Royal Flush",
}
VALUE_NAMES = {value: RANK_NAMES.get(rank, rank) for value, rank in zip(range(2, 15), RANKS)}
# The weakest hand the dealer qualifies with.
QUALIFYING_CATEGORY = 2


def _plural(value: int) -> str:
    return VALUE_NAMES[value] + "s"


@dataclass(frozen=True, order=True)
class HandRank:
    category: int
    tiebreak: tuple[int, ...]
    cards: tuple[Card, ...] = field(compare=False, default=())

    @property
    def name(self) -> str:
        return CATEGORY_NAMES[self.category]

    @property
    def description(self) -> str:
        top = self.tiebreak[0] if self.tiebreak else 0
        match self.category:
            case 1:
                return f"High Card, {VALUE_NAMES[top]}"
            case 2:
                return f"Pair of {_plural(top)}"
            case 3:
                return f"Two Pair, {_plural(top)} and {_plural(self.tiebreak[1])}"
            case 4:
                return f"Three {_plural(top)}"
            case 5 | 9:
                return f"{self.name}, {VALUE_NAMES[top]} high"
            case 6:
                return f"Flush, {VALUE_NAMES[top]} high"
            case 7:
                return f"Full House, {_plural(top)} over {_plural(self.tiebreak[1])}"
            case 8:
                return f"Four {_plural(top)}"
            case _:
                return "Royal Flush"


def _straight_high(values: Sequence[int]) -> int | None:
    unique = sorted(set(values), reverse=True)
    if len(unique) != 5:
        return None
    if unique[0] - unique[4] == 4:
        return unique[0]
    if unique == [14, 5, 4, 3, 2]:
        return 5
    return None


def evaluate5(cards: Sequence[Card]) -> HandRank:
    if len(cards) != 5:
        raise ValueError("evaluate5 needs exactly five cards")
    values = [card.value for card in cards]
    counts = Counter(values)
    # Group by (how many, value), biggest groups first: e.g. full house -> (trips value, pair value)
    groups = sorted(counts.items(), key=lambda item: (item[1], item[0]), reverse=True)
    ordered = tuple(value for value, _ in groups)
    shape = [count for _, count in groups]
    flush = len({card.suit for card in cards}) == 1
    straight_high = _straight_high(values)
    hand = tuple(cards)

    if flush and straight_high:
        return HandRank(10 if straight_high == 14 else 9, (straight_high,), hand)
    if shape[0] == 4:
        return HandRank(8, ordered, hand)
    if shape == [3, 2]:
        return HandRank(7, ordered, hand)
    if flush:
        return HandRank(6, tuple(sorted(values, reverse=True)), hand)
    if straight_high:
        return HandRank(5, (straight_high,), hand)
    if shape[0] == 3:
        return HandRank(4, ordered, hand)
    if shape[:2] == [2, 2]:
        return HandRank(3, ordered, hand)
    if shape[0] == 2:
        return HandRank(2, ordered, hand)
    return HandRank(1, tuple(sorted(values, reverse=True)), hand)


def best_hand(cards: Sequence[Card]) -> HandRank:
    """Best five-card hand from five to seven cards."""
    if len(cards) < 5:
        raise ValueError("best_hand needs at least five cards")
    return max(evaluate5(combo) for combo in combinations(cards, 5))


def describe_cards(cards: Sequence[Card]) -> str:
    """Friendly description for any number of cards (before the board is out, that is just the two hole cards)."""
    if len(cards) >= 5:
        return best_hand(cards).description
    counts = Counter(card.value for card in cards)
    value, count = max(counts.items(), key=lambda item: (item[1], item[0]))
    return f"Pair of {_plural(value)}" if count >= 2 else f"High Card, {VALUE_NAMES[value]}"


def dealer_qualifies(rank: HandRank) -> bool:
    return rank.category >= QUALIFYING_CATEGORY


PAIRS_BONUS_KEYS = ("A", "K", "Q", "J", "10", "2-9")


def pairs_bonus_key(hole_cards: Sequence[Card]) -> str | None:
    """Paytable key for the Pairs Bonus, one of PAIRS_BONUS_KEYS: the pair's rank for tens and up, '2-9' for lower
    pairs."""
    first, second = hole_cards
    if first.rank != second.rank:
        return None
    return first.rank if first.value >= 10 else "2-9"


@dataclass(frozen=True)
class Showdown:
    # "fold", "win", "lose" or "tie", from the player's side.
    verdict: str
    dealer_qualifies: bool
    # Each bet's outcome and the ratio a win is paid at, in the order the dealer settles them.
    bets: dict[str, tuple[Outcome, float]]


def showdown(player: HandRank, dealer: HandRank, hole_cards: Sequence[Card], folded: bool,
             pay: Mapping[str, Mapping[str, float]]) -> Showdown:
    """Settle Ultimate Texas Hold'em: Ante, Play and Blind against the dealer, Trips and Pairs Bonus on the player's
    own cards. `pay` is the table's "blind", "trips" and "pairs" payouts. A folded hand has no Play bet."""
    qualifies = dealer_qualifies(dealer)
    win, lose, push = (Outcome.WIN, 1), (Outcome.LOSE, 1), (Outcome.PUSH, 1)
    if folded:
        verdict, bets = "fold", {"ante": lose, "blind": lose}
    elif player > dealer:
        blind = pay["blind"].get(player.name)
        verdict = "win"
        bets = {"ante": win if qualifies else push, "play": win, "blind": (Outcome.WIN, blind) if blind else push}
    elif player < dealer:
        verdict, bets = "lose", {"ante": lose if qualifies else push, "play": lose, "blind": lose}
    else:
        verdict, bets = "tie", {"ante": push, "play": push, "blind": push}
    pair = pairs_bonus_key(hole_cards)
    for key, ratio in (("trips", pay["trips"].get(player.name)), ("pairs", pay["pairs"].get(pair) if pair else None)):
        bets[key] = (Outcome.WIN, ratio) if ratio else lose
    return Showdown(verdict, qualifies, bets)
