"""Roulette on the American (double zero) wheel."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, NamedTuple

from casino.engine.bets import Bet, Outcome, Spot, format_ratio, ratio_in_words, settle
from casino.engine.game import Game, Round, TableConfig, pay_rows, pay_section
from casino.engine.session import Session
from casino.rules import roulette as rules


class BetKind(NamedTuple):
    """`selections` holds what a bet of this kind can be on, each with the name printed on its spot."""
    name: str
    paytable_line: str
    selections: dict[Any, str]


BET_KINDS = {
    "straight": BetKind("Straight up", "Straight up: a single number", {pocket: pocket for pocket in rules.WHEEL}),
    "red_black": BetKind("Red/Black", "Red or Black", {"Red": "Red", "Black": "Black"}),
    "odd_even": BetKind("Odd/Even", "Odd or Even", {"Odd": "Odd", "Even": "Even"}),
    "low_high": BetKind("Low/High", "Low (1-18) or High (19-36)", {"Low": "1 to 18", "High": "19 to 36"}),
    "dozen": BetKind("Dozen", "Dozen: 1st 12, 2nd 12 or 3rd 12", {1: "1st 12", 2: "2nd 12", 3: "3rd 12"}),
    # A column's box is printed with what it pays.
    "column": BetKind("Column", "Column: a '2 to 1' box", {1: "", 2: "", 3: ""}),
}


@dataclass(frozen=True, kw_only=True)
class BoardSpot(Spot):
    kind: str
    selection: str | int

    def bet(self, amount: int) -> Bet:
        return Bet(BET_KINDS[self.kind].name, amount, self.selection)

    def view(self) -> dict[str, Any]:
        """A pocket's spot carries its color. The outside spots have none."""
        return {**super().view(), "color": rules.color_of(self.key) if self.kind == "straight" else None}


def board(table: TableConfig) -> dict[str, BoardSpot]:
    """Every spot on the board. A pocket's key is the pocket; the others are named for what they cover: red, low,
    dozen2, column3."""
    spots = {}
    for kind, bet_kind in BET_KINDS.items():
        pays = table.paytable[kind]
        for selection, name in bet_kind.selections.items():
            key = f"{kind}{selection}" if isinstance(selection, int) else selection.lower()
            spots[key] = BoardSpot(key, name or ratio_in_words(pays), pays, table.min_bet, kind=kind,
                                   selection=selection)
    return spots


class RouletteRound(Round):
    def __init__(self, game: "RouletteGame", session: Session, placed: list[tuple[BoardSpot, Bet]]):
        super().__init__(game, session, sum(bet.amount for _, bet in placed))
        self.pocket = session.rng.choice(rules.WHEEL)
        settlements = []
        for spot, bet in placed:
            won = rules.wins(spot.kind, spot.selection, self.pocket)
            settlements.append(settle(session.wallet, bet, Outcome.WIN if won else Outcome.LOSE, spot.pays))
            if won:
                session.unlock("Roulette_Win")
                if spot.kind == "straight":
                    session.unlock("Roulette_Zero" if self.pocket in ("0", "00") else "Roulette_Straight")
        self.finish(settlements, [f"The ball lands on {self.pocket} {rules.color_of(self.pocket)}."])

    def table_view(self) -> dict[str, Any]:
        return {"pocket": self.pocket, "color": rules.color_of(self.pocket)}


class RouletteGame(Game):
    game_key = "roulette"
    display_name = "Roulette"
    payout_names = tuple(BET_KINDS)

    def __init__(self, table: TableConfig):
        super().__init__(table)
        self.spots = board(table)

    def rules_pages(self) -> list[list[str]]:
        pay = self.table.paytable
        return [
            [f"The wheel has {len(rules.WHEEL)} pockets: 1-36 in red and black, plus 0 and 00 in green.",
             "Place any number of bets, then spin. Every bet on the winning pocket pays.",
             "The green zero pockets only pay straight-up bets on that zero. Every other bet loses."],
            ["Click a number to bet on it straight up. The boxes around the numbers are the outside bets.",
             "Red, Black, Odd, Even, 1 to 18 and 19 to 36 each cover half of the numbers 1-36.",
             f"1st 12, 2nd 12 and 3rd 12 are the dozens: 1-12, 13-24 and 25-36. A dozen pays "
             f"{format_ratio(pay['dozen'])}.",
             f"The three '2 to 1' boxes at the end of the rows are column bets. Each covers the 12 numbers in its "
             f"row and pays {format_ratio(pay['column'])}, which is what the box says."],
        ]

    def paytable(self) -> list[dict[str, Any]]:
        pay = self.table.paytable
        return [pay_section(None, pay_rows((bet_kind.paytable_line, pay[kind]) for kind, bet_kind in BET_KINDS.items()))]

    def layout(self) -> dict[str, Any]:
        return {"wheel": list(rules.WHEEL), **super().layout()}

    def start(self, session: Session, data: Mapping[str, Any]) -> RouletteRound:
        stakes = self.read_stakes(data)
        return RouletteRound(self, session, [(self.spots[key], self.spots[key].bet(amount))
                                             for key, amount in stakes.items()])
