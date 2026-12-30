"""Game and Round base classes plus table configuration: a scenario is a Game type plus a TableConfig."""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, ClassVar, Collection, Iterable, Mapping

from casino.engine.bets import BetError, Settlement, Spot, format_ratio, read_stakes
from casino.engine.session import Session


@dataclass(frozen=True)
class TableConfig:
    key: str
    game: str
    title: str
    order: int = 100
    min_bet: int = 1
    max_bet: int | None = None
    description: str = ""
    settings: dict[str, Any] = field(default_factory=dict)
    paytable: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableConfig":
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Unknown table config keys: {', '.join(sorted(unknown))}")
        return cls(**data)

    @classmethod
    def from_file(cls, path: str | Path) -> "TableConfig":
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


def check_keys(what: str, given: Collection[str], known: Collection[str], complete: bool = True) -> None:
    """Stop on a table file that gives a key its game doesn't know or, when the game needs every one, leaves one
    out. A game reads its table with no defaults, so the file is the only place a rule is set."""
    unknown, missing = sorted(set(given) - set(known)), sorted(set(known) - set(given))
    if unknown:
        raise ValueError(f"unknown {what} '{unknown[0]}'")
    if complete and missing:
        raise ValueError(f"missing {what} '{missing[0]}'")


def pay_rows(rows: Iterable[tuple[str, float]]) -> list[list[str]]:
    return [[label, format_ratio(ratio)] for label, ratio in rows]


def pay_section(title: str | None, rows: Iterable[Iterable[str]]) -> dict[str, Any]:
    return {"title": title, "rows": [list(row) for row in rows]}


class Round(ABC):
    """One round at a table, from the stakes going down to the last bet being settled. A bet or move it refuses
    with BetError leaves the round and the rack exactly as they were: check first, then change."""

    def __init__(self, game: "Game", session: Session, stake: int):
        self.game = game
        self.session = session
        self.settlements: list[Settlement] = []
        self.notes: list[str] = []
        self.finished = False
        # Credits taken from the wallet for this round so far.
        self.staked = 0
        self.take(stake)

    @property
    def open_stake(self) -> int:
        """Chips still on the table: what comes back if the round is interrupted."""
        return self.staked - sum(s.bet.amount for s in self.settlements)

    def take(self, amount: int) -> None:
        """Moves chips from the rack onto the table: the opening bets, or a double, split or Play bet later."""
        if not self.session.wallet.can_afford(amount):
            raise BetError("You don't have enough chips to cover that.")
        self.session.wallet.withdraw(amount)
        self.staked += amount

    @abstractmethod
    def table_view(self) -> dict[str, Any]:
        """What the player can see on the table right now."""

    def actions(self) -> list[dict[str, str]]:
        """Moves open to the player, as {"id", "label"}. Rounds with no decisions have none."""
        return []

    def perform(self, action: str) -> None:
        """Apply one of the moves listed by actions().

        Games with decisions override both. Games without any keep this default, which act() never reaches,
        because it refuses every move that actions() does not list.
        """
        raise NotImplementedError

    def act(self, action: Any) -> None:
        if self.finished:
            raise BetError("This round is over.")
        if action not in [item["id"] for item in self.actions()]:
            raise BetError("That move isn't available right now.")
        self.perform(action)

    @property
    def net(self) -> int:
        return sum(s.net for s in self.settlements)

    def finish(self, settlements: Iterable[Settlement], notes: Iterable[str] = ()) -> None:
        """End the round with its last settlements and notes, after any it made on the way."""
        self.settlements += settlements
        self.notes += notes
        self.finished = True
        self.session.finish_round(self.game.game_key, self.net)

    def view(self) -> dict[str, Any]:
        view = {"finished": self.finished, "actions": [] if self.finished else self.actions(), **self.table_view()}
        if self.finished:
            view["result"] = {"net": self.net, "notes": self.notes,
                              "settlements": [s.as_dict() for s in self.settlements]}
        return view


class Game(ABC):
    game_key: ClassVar[str]
    display_name: ClassVar[str]
    # What a table of this game gives under "settings" and "paytable" in its file: every one of these, no others.
    setting_names: ClassVar[tuple[str, ...]] = ()
    payout_names: ClassVar[tuple[str, ...]] = ()
    # The spots on the felt, by key. Empty for a game whose spots change from round to round.
    spots: Mapping[str, Spot] = {}

    def __init__(self, table: TableConfig):
        check_keys("setting", table.settings, self.setting_names)
        check_keys("payout", table.paytable, self.payout_names)
        self.table = table

    @property
    def title(self) -> str:
        return self.table.title

    @property
    def min_buy_in(self) -> int:
        return self.table.min_bet

    @abstractmethod
    def rules_pages(self) -> list[list[str]]:
        """How-to-play text, one list of lines per page."""

    @abstractmethod
    def paytable(self) -> list[dict[str, Any]]:
        """This table's payouts as pay_section() blocks."""

    @abstractmethod
    def start(self, session: Session, data: Mapping[str, Any]) -> Round:
        """Validate the bets in `data`, take the stakes and begin a round. Raises BetError on a bad bet."""

    def layout(self) -> dict[str, Any]:
        """Fixed details a client needs to draw this table's betting area: its spots, and the lines printed on its
        felt."""
        return {"spots": [spot.view() for spot in self.spots.values()]}

    def read_stakes(self, data: Mapping[str, Any], spots: Mapping[str, Spot] | None = None) -> dict[str, int]:
        """The stakes in `data`, on this table's spots or on the ones given."""
        return read_stakes(data, self.spots if spots is None else spots, self.table.max_bet)

    def betting_view(self, session: Session) -> dict[str, Any]:
        """Details that change from round to round and are shown before betting."""
        return {}

    def leave(self, session: Session) -> None:
        """The player got up from the table without having bet since sitting down."""

    def summary(self) -> dict[str, Any]:
        table = self.table
        return {"key": table.key, "game": self.game_key, "title": table.title,
                "description": table.description, "min_bet": table.min_bet, "max_bet": table.max_bet,
                "min_buy_in": self.min_buy_in}

    def info(self) -> dict[str, Any]:
        return {**self.summary(), "rules": self.rules_pages(), "paytable": self.paytable(), "layout": self.layout()}
