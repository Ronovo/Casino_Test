"""The replies the client draws, kept in Tests/fixtures for the JS tests to read in place of made-up ones.

Each file holds the replies to a set of rounds played through the API with stacked shoes and fixed numbers. A file
that no longer matches what the server sends fails here. CASINO_FIXTURES=1 rewrites the files, and the JS tests then
show whether the client still draws the new replies.
"""
import json
import os
from pathlib import Path
from unittest import mock

from casino.engine.chips import Chips
from Tests.helpers import PASSWORD, SECURITY_BODY, AppTestCase

FIXTURES = Path(__file__).parent / "fixtures"
REWRITE = os.environ.get("CASINO_FIXTURES")
PORTFOLIO_OFF = {"PORTFOLIO_SSO_URL": "", "PORTFOLIO_SSO_PUBLIC_KEY": ""}
UNLOCKED_ON = "2026-10-30 12:00:00"
# The race whose card and result are kept: by then horses have a run of form and the stewards have stepped in.
RACE_KEPT = 7
BLACKJACK_19 = ["10S", "9C", "9H", "8D"]
BACCARAT_TIE = ["2S", "2H", "4H", "3D", "AC"]


class FixtureTests(AppTestCase):
    maxDiff = None

    def setUp(self):
        env = mock.patch.dict(os.environ, PORTFOLIO_OFF)
        env.start()
        self.addCleanup(env.stop)
        super().setUp()

    def check(self, name, replies):
        path = FIXTURES / f"{name}.json"
        if REWRITE:
            path.write_text(json.dumps(replies, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), replies,
                         f"{path.name} is not what the server sends now. Rewrite the fixtures with CASINO_FIXTURES=1 "
                         "and run the JS tests.")

    def test_session(self):
        newcomer = self.visitor()
        registered = self.call("POST", "register", {"username": "Newcomer", "password": PASSWORD, **SECURITY_BODY},
                               newcomer)
        self.check("session", {"visitor": self.call("GET", "session", browser=self.visitor()),
                               "account": registered, "seated": self.call("GET", "session")})

    def test_lobby(self):
        replies = {"fresh": self.call("GET", "lobby")}
        self.stack(BLACKJACK_19)
        self.start("blackjack", {"bet": 10})
        replies["in_play"] = self.call("GET", "lobby")
        replies["interrupted"] = self.call("GET", "lobby", browser=self.restarted())
        self.check("lobby", replies)

    def test_profile(self):
        self.fix("0")
        replies = {"fresh": self.call("GET", "profile")}
        self.stack(BLACKJACK_19)
        self.start("blackjack", {"bet": 10})
        self.act("blackjack", "stand")
        self.start("roulette", {"red": 5})
        self.stack(BACCARAT_TIE)
        self.start("ez_baccarat", {"player": 10})
        replies["played"] = self.call("GET", "profile")
        unlocked = [item for category in replies["played"]["categories"] for item in category["items"]
                    if item["unlocked"]]
        self.assertTrue(unlocked)
        for item in unlocked:
            item["date_unlocked"] = UNLOCKED_ON
        self.assertEqual({row["game"]: row["net_credits"] for row in replies["played"]["stats"]},
                         {"Blackjack": 10, "Roulette": -5, "Baccarat": 0},
                         "the JS profile test needs a game won, a game lost and a game that came out even")
        self.check("profile", replies)

    def test_cashier(self):
        replies = {"open": self.call("GET", "cashier")}
        replies["exchanged"] = self.call("POST", "cashier",
                                         {"action": "break", "color": "Purple", "into": "Black", "count": 1})
        self.check("cashier", replies)

    def test_cashier_with_nothing_to_exchange(self):
        self.db.save_chips(self.character_id, Chips(White=3))
        self.check("cashier_empty", self.call("GET", "cashier"))

    def test_blackjack(self):
        replies = {"seat": self.sit("blackjack")}
        self.stack(BLACKJACK_19)
        replies["playing"] = self.start("blackjack", {"bet": 10})
        replies["finished"] = self.act("blackjack", "stand")

        self.stack(["10S", "AC", "6H", "7D"])
        self.start("blackjack", {"bet": 10})
        replies["insured"] = self.act("blackjack", "insurance")
        self.act("blackjack", "stand")

        self.stack(["8S", "9C", "8H", "7D", "3D", "10H", "10C", "KD"])
        self.start("blackjack", {"bet": 10})
        replies["split"] = self.act("blackjack", "split")
        self.act("blackjack", "double")
        replies["split_finished"] = self.act("blackjack", "stand")
        self.check("blackjack", replies)

    def test_poker(self):
        key = "ultimate_holdem"
        replies = {"seat": self.sit(key)}
        self.stack(["AS", "AD", "3H", "4H", "2C", "7S", "KD", "9D", "5C"])
        replies["playing"] = self.start(key, {"ante": 10})
        replies["flop"] = self.act(key, "check")
        self.act(key, "check")
        self.act(key, "fold")
        self.start(key, {"ante": 10, "trips": 5, "pairs": 5})
        replies["finished"] = self.act(key, "play4")
        self.check("poker", replies)

    def test_baccarat(self):
        key = "ez_baccarat"
        replies = {"seat": self.sit(key)}
        self.stack(BACCARAT_TIE)
        replies["tie"] = self.start(key, {"banker": 10, "tie": 5})
        self.stack(["2S", "2H", "4H", "3D", "3C"])
        replies["banker"] = self.start(key, {"player": 10})
        self.check("baccarat", replies)

    def test_gtn(self):
        key = "guess_the_number"
        self.fix(7)
        replies = {"seat": self.sit(key)}
        replies["finished"] = self.start(key, {"difficulty": "Medium", "bets": {
            "pick": {"selection": 7, "amount": 5}, "high_low": {"selection": "Low", "amount": 5}}})
        self.check("gtn", replies)

    def test_roulette(self):
        self.fix("17")
        replies = {"seat": self.sit("roulette")}
        replies["finished"] = self.start("roulette", {"17": 10, "dozen2": 5, "red": 5})
        self.check("roulette", replies)

    def test_racing(self):
        key = "horse_racing"
        replies = {"seat": self.sit(key)}
        season_length = replies["seat"]["table"]["layout"]["season_length"]
        betting = replies["seat"]["betting"]
        for number in range(1, season_length + 1):
            if number == RACE_KEPT:
                replies["card"] = self.sit(key)
            favorite = betting["runners"][0]["spots"]["win"]["key"]
            reply = self.start(key, {favorite: 5 if number == RACE_KEPT else 1})
            if number == RACE_KEPT:
                replies["finished"] = reply
            betting = reply["betting"]
        replies["season_over"] = reply

        card = replies["card"]["betting"]["runners"]
        spots = [spot for runner in card for spot in runner["spots"].values()]
        self.assertTrue(any(runner["weight"] for runner in card) and not all(spot["placed"] for spot in spots)
                        and replies["finished"]["round"]["result"]["net"] > 0,
                        "the JS racing tests need a card with a horse carrying weight and a bet without a price, "
                        "and a race the favorite wins: keep another race")
        self.assertTrue(replies["season_over"]["round"]["season_over"])
        self.check("racing", replies)
