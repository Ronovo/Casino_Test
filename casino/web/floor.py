"""The casino floor: the tables, and the seats of the characters playing at them."""
from __future__ import annotations

import random
import threading
import time
from typing import Callable, Sequence

from casino.engine.cards import Shoe
from casino.engine.db import Character, Database
from casino.engine.game import Game
from casino.engine.session import Session
from casino.engine.wallet import Wallet
from casino.web.seat import Seat

# A seat with no round in progress is let go after this long unused; the next request seats the character again.
SEAT_IDLE_SECONDS = 60 * 60


class Floor:
    def __init__(self, db: Database, games: Sequence[Game],
                 rng_factory: Callable[[], random.Random] = random.SystemRandom,
                 shoe_factory: Callable[[int], Shoe] | None = None):
        self.db = db
        self.games = {game.table.key: game for game in games}
        self.cheapest = min((game.min_buy_in for game in games), default=1)
        self._rng_factory = rng_factory
        self._shoe_factory = shoe_factory
        self._seats: dict[int, Seat] = {}
        self._lock = threading.Lock()

    def new_session(self, character: Character) -> Session:
        return Session(self.db, character, Wallet.load(self.db, character.id), rng=self._rng_factory(),
                       shoe_factory=self._shoe_factory)

    def seat(self, character: Character) -> Seat:
        with self._lock:
            now = time.monotonic()
            for character_id, idle in list(self._seats.items()):
                if not idle.in_play and now - idle.last_used > SEAT_IDLE_SECONDS:
                    del self._seats[character_id]
            seat = self._seats.get(character.id)
            if seat is None:
                seat = self._seats[character.id] = Seat(self, character)
            seat.last_used = now
            return seat
