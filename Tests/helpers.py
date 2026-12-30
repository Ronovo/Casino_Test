"""Shared test fixtures: a throwaway database, seeded sessions, stacked shoes, a floor, a seated player and a real
server."""
from __future__ import annotations

import json
import random
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.parse import urlencode

from flask.testing import FlaskClient
from ronovo_portfolio_auth.security_questions import QUESTIONS

from casino.accounts import Accounts
from casino.config import ACHIEVEMENTS_PATH, TABLES_DIR, load_starting_chips
from casino.engine.cards import Shoe
from casino.engine.chips import Chips
from casino.engine.db import Database
from casino.engine.game import Game, Round, TableConfig
from casino.engine.session import Session
from casino.engine.wallet import Wallet
from casino.games import load_games
from casino.web.floor import Floor
from casino.web.server import CasinoApp, create_app, make_server

COOKIE = "casino_session"
PASSWORD = "hunter-22"
SECURITY_BODY = {"question": QUESTIONS[0], "answer": "rex"}
# A blackjack shoe that deals the player 16 against the dealer's 16, with a ten for whoever draws next.
BLACKJACK_16 = ["10S", "9C", "6H", "7D", "10C"]


def table(filename: str, **settings) -> TableConfig:
    """A table from its file, with any settings given here in place of the file's."""
    config = TableConfig.from_file(TABLES_DIR / filename)
    return replace(config, settings={**config.settings, **settings})


def play(game: Game, session: Session, bets: dict, *actions: str) -> Round:
    """Start a round, make the given moves and check that the round ended with them."""
    current = game.start(session, bets)
    for action in actions:
        current.act(action)
    assert current.finished, f"round still waiting for one of {[a['id'] for a in current.actions()]}"
    return current


def serve_in_background(test: unittest.TestCase, app: CasinoApp) -> str:
    """Serve the app on a free port until the test ends, and return its address."""
    server = make_server(app, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return f"http://127.0.0.1:{server.server_address[1]}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Browser:
    """Keeps cookies like a browser, but doesn't follow redirects."""

    def __init__(self, base: str):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()), NoRedirect)

    def request(self, path, method=None, json_body=None, form=None, raw=None, headers=None):
        """Status, headers and body, decoded when it is JSON. Bodies are sent as JSON unless they are a form."""
        data, content_type = raw, "application/json"
        if json_body is not None:
            data = json.dumps(json_body).encode()
        if form is not None:
            data, content_type = urlencode(form).encode(), "application/x-www-form-urlencoded"
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers=headers or {"Content-Type": content_type})
        try:
            response = self.opener.open(req, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read()
        if response.headers.get("Content-Type", "").startswith("application/json"):
            body = json.loads(body)
        return response.status, response.headers, body


class FixedRng(random.Random):
    """Returns a fixed value from randint/choice so number games are deterministic."""

    def __init__(self, value):
        super().__init__(0)
        self.value = value

    def randint(self, a, b):
        return self.value

    def choice(self, seq):
        if self.value not in seq:
            raise ValueError(f"{self.value!r} is not a valid choice")
        return self.value


class DatabaseTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        # On Windows this fails if any connection was left open, which doubles as a leak check.
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "test.db"
        self.db = Database(self.db_path, durable=False)
        self.db.initialize(ACHIEVEMENTS_PATH)
        # Written straight to the table, because hashing a password for every test would slow them all down.
        with self.db.connect() as conn:
            owner_id = conn.execute("INSERT INTO users (username, password_hash) VALUES ('test-owner', 'unused')").lastrowid
        self.owner = Accounts(self.db).get(owner_id)

    def make_session(self, credits: int | None = 1000, cards=None, rng=None,
                     difficulty: str = "Medium", name: str = "Tester") -> Session:
        chips = load_starting_chips(difficulty) if credits is None else Chips.make_change(credits)
        character = self.db.create_character(name, difficulty, chips, self.owner.id)
        session = Session(self.db, character, Wallet.load(self.db, character.id), rng=rng or random.Random(0))
        if cards is not None:
            session.shoe_factory = lambda decks: Shoe.stacked(cards)
        return session

    def unlocked(self, session: Session) -> set[str]:
        return {a.name for a in self.db.achievements(session.character.id) if a.unlocked}

    def open_stakes(self, character_id: int) -> int:
        """The credits on record as sitting on tables for a character's rounds in progress."""
        with self.db.connect() as conn:
            return conn.execute("SELECT COALESCE(SUM(amount), 0) FROM OpenStakes WHERE character_id = ?",
                                (character_id,)).fetchone()[0]


class FloorTestCase(DatabaseTestCase):
    """A floor with seeded randomness, whose shoes a test can stack."""

    def setUp(self):
        super().setUp()
        self.games = self.tables()
        self._stacked = None
        self._fixed = None
        self._shuffler = random.Random(7)
        self.floor = Floor(self.db, self.games, rng_factory=self._rng, shoe_factory=self._shoe)

    def tables(self) -> list[Game]:
        return load_games(TABLES_DIR)

    def _shoe(self, decks: int) -> Shoe:
        return Shoe.stacked(self._stacked) if self._stacked else Shoe.shuffled(decks, self._shuffler)

    def _rng(self) -> random.Random:
        return random.Random(7) if self._fixed is None else FixedRng(self._fixed)

    def stack(self, cards):
        """Every shoe opened from now on deals these cards, in this order."""
        self._stacked = cards

    def fix(self, value):
        """Every character who sits down from now on draws this number or pocket, whatever the table."""
        self._fixed = value


class AppTestCase(FloorTestCase):
    """A CasinoApp on that floor with one logged-in, seated player, whose browser is self.player."""

    def setUp(self):
        super().setUp()
        self.app = CasinoApp(self.db, self.games, self.floor)
        self.flask = create_app(self.app)
        self.player = self.signup("Ronovo", "Ronovo Ronove", "Medium")
        self.character_id = self.call("GET", "session")["character"]

    def visitor(self) -> FlaskClient:
        """A browser that isn't logged in."""
        return self.flask.test_client()

    def signup(self, username, character, difficulty) -> FlaskClient:
        browser = self.visitor()
        self.call("POST", "register", {"username": username, "password": PASSWORD, **SECURITY_BODY}, browser)
        self.call("POST", "characters", {"name": character, "difficulty": difficulty}, browser)
        return browser

    def same_browser(self, flask) -> FlaskClient:
        """The seated player's browser, talking to another server or on another thread."""
        browser = flask.test_client()
        browser.set_cookie(COOKIE, self.player.get_cookie(COOKIE).value)
        return browser

    def restarted(self) -> FlaskClient:
        """The seated player's browser after the server restarts."""
        return self.same_browser(create_app(CasinoApp(self.db, self.games)))

    def call(self, method, path, data=None, browser=None, status=200):
        """The reply to an API request, from the seated player unless another browser is given."""
        reply = (browser or self.player).open(f"/api/{path}", method=method, json=data or {})
        self.assertEqual(reply.status_code, status, reply.get_data(as_text=True))
        return reply.get_json()

    def sit(self, key, **call):
        return self.call("GET", f"tables/{key}", **call)

    def start(self, key, bets, **call):
        return self.call("POST", f"tables/{key}/start", {"bets": bets}, **call)

    def act(self, key, action, **call):
        return self.call("POST", f"tables/{key}/act", {"action": action}, **call)

    def credits(self) -> int:
        """What the seated player's rack is worth."""
        return self.call("GET", "cashier")["player"]["credits"]
