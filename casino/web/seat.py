"""A seat on the casino floor: every request one seated character can make, independent of HTTP."""
from __future__ import annotations

import functools
import threading
from typing import TYPE_CHECKING, Any, Callable, Mapping

import casino.cashier
from casino.config import load_starting_chips
from casino.engine.bets import BetError
from casino.engine.chips import fmt_credits
from casino.engine.db import Character
from casino.engine.game import Game, Round
from casino.engine.session import Session
from casino.games import GAME_TYPES

if TYPE_CHECKING:
    from casino.web.floor import Floor

GAME_NAMES = {game_type.game_key: game_type.display_name for game_type in GAME_TYPES.values()}


class NoSuchTable(Exception):
    """The request names a table that isn't on the floor. The message is shown to the player."""


class NotNow(Exception):
    """The request doesn't fit where the character's round at the table stands. The message is shown to the player."""


def request(work: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Makes a Seat method one of its requests, run by Seat._run. The method returns what its reply adds to the
    player's chips, unlocks and notices."""

    @functools.wraps(work)
    def run(seat: "Seat", *args: Any) -> dict[str, Any]:
        return seat._run(lambda: work(seat, *args))

    return run


class Seat:
    """One character's place on the floor: their rack, their rounds in progress and the notices waiting for them.

    Each request takes the seat's lock, so a character's requests run one at a time, and is one database
    transaction. A refused request changes nothing. One that fails unexpectedly empties the seat: the character
    sits down again on their next request, which ends every round they had in progress and hands back the stakes
    on record for them."""

    def __init__(self, floor: "Floor", character: Character):
        self._floor = floor
        self._character = character
        self._lock = threading.Lock()
        # None until the character sits down, and again after a request fails.
        self._session: Session | None = None
        self._rounds: dict[str, Round] = {}
        # Tables this character has started a round at since sitting down there.
        self._played: set[str] = set()
        self._notices: list[str] = []
        self.last_used = 0.0

    @property
    def in_play(self) -> bool:
        return bool(self._rounds)

    def _run(self, work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        with self._lock:
            if self._session is None:
                self._sit_down()
            session = self._session
            try:
                with self._floor.db.transaction():
                    body = work()
            except (BetError, NoSuchTable, NotNow):
                session.wallet.reload()
                raise
            except BaseException:
                self._session, self._rounds, self._played = None, {}, set()
                raise
            notices, self._notices = self._notices, []
            player = {"name": self._character.name, "difficulty": self._character.difficulty,
                      "credits": session.wallet.total, "chips": session.wallet.chips.as_dict(),
                      "broke": self._broke()}
            return {"player": player, "achievements": session.pop_achievements(), "notices": notices, **body}

    def _sit_down(self) -> None:
        """Start a sitting from what the database holds. Stakes still on record belong to rounds that are gone,
        because the server stopped or a request failed, so they go back into the rack."""
        db, character = self._floor.db, self._character
        with db.transaction():
            session = self._floor.new_session(character)
            refund = db.take_open_stakes(character.id)
            session.wallet.deposit(refund)
        self._session = session
        if refund:
            self._notices.append(f"A round was interrupted. Your {fmt_credits(refund)} stake has been returned.")

    def _game(self, key: str) -> Game:
        if key not in self._floor.games:
            raise NoSuchTable("There is no such table.")
        return self._floor.games[key]

    def _broke(self) -> bool:
        return not self._rounds and self._session.wallet.total < self._floor.cheapest

    # ------------------------------------------------------------------ tables
    @request
    def lobby(self) -> dict[str, Any]:
        return {"tables": [{**game.summary(), "in_progress": key in self._rounds}
                           for key, game in self._floor.games.items()]}

    @request
    def table(self, key: str) -> dict[str, Any]:
        game = self._game(key)
        current = self._rounds.get(key)
        return {"table": game.info(), "betting": game.betting_view(self._session),
                "round": current.view() if current else None}

    @request
    def start(self, key: str, bets: Any) -> dict[str, Any]:
        game = self._game(key)
        if key in self._rounds:
            raise NotNow("Finish the round you have in progress first.")
        if not isinstance(bets, Mapping):
            raise BetError("Bets must be sent as an object.")
        current = game.start(self._session, bets)
        self._played.add(key)
        return self._keep(key, game, current)

    @request
    def act(self, key: str, action: Any) -> dict[str, Any]:
        game = self._game(key)
        current = self._rounds.get(key)
        if current is None:
            raise NotNow("You have no round in progress at this table.")
        current.act(action)
        return self._keep(key, game, current)

    def _keep(self, key: str, game: Game, current: Round) -> dict[str, Any]:
        """Keep a round that is still going, with its open stake on record, and let go of one that has finished."""
        self._floor.db.set_open_stake(self._character.id, key, current.open_stake)
        if current.finished:
            self._rounds.pop(key, None)
        else:
            self._rounds[key] = current
        return {"round": current.view(), "betting": game.betting_view(self._session)}

    @request
    def leave(self, key: str) -> dict[str, Any]:
        game = self._game(key)
        if key not in self._rounds and key not in self._played:
            game.leave(self._session)
        self._played.discard(key)
        return {}

    # ------------------------------------------------------------------ character
    @request
    def profile(self) -> dict[str, Any]:
        db, character = self._floor.db, self._character
        stats = [{"game": GAME_NAMES.get(key, key.title()), **row} for key, row in db.get_stats(character.id).items()]
        categories: dict[str, list[dict[str, Any]]] = {}
        for achievement in db.achievements(character.id):
            shown = {"unlocked": achievement.unlocked}
            if achievement.unlocked:
                shown.update(display_name=achievement.display_name, description=achievement.description,
                             date_unlocked=achievement.date_unlocked)
            categories.setdefault(achievement.category, []).append(shown)
        return {"stats": stats,
                "categories": [{"category": category, "items": items} for category, items in categories.items()]}

    @request
    def start_over(self) -> dict[str, Any]:
        if not self._broke():
            raise BetError("Starting over is only for players who can't afford any table.")
        self._session.wallet.reset(load_starting_chips(self._character.difficulty))
        return {}

    # ------------------------------------------------------------------ cashier
    @request
    def cashier(self) -> dict[str, Any]:
        return {"options": casino.cashier.options(self._session.wallet.chips)}

    @request
    def exchange(self, data: Mapping[str, Any]) -> dict[str, Any]:
        casino.cashier.exchange(self._session.wallet, data)
        return {"options": casino.cashier.options(self._session.wallet.chips)}
