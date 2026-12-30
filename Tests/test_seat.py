"""A character's seat on the floor: what a refusal and a failure leave behind, and when a seat is let go."""
import random
from unittest import mock

from casino.engine.bets import Bet, BetError, Outcome, read_stake, settle
from casino.engine.chips import Chips
from casino.engine.game import Game, Round, TableConfig
from casino.web.floor import Floor
from casino.web.seat import NotNow
from Tests.helpers import BLACKJACK_16, FloorTestCase

HOLDEM = ["2H", "7C", "AS", "AD", "KD", "9S", "4C", "JH", "3S"]


class TrapRound(Round):
    def __init__(self, game: "TrapGame", session, stake: int):
        super().__init__(game, session, stake)
        self.bet = Bet("Bet", stake)
        game.spring("start")

    def table_view(self):
        return {"bet": self.bet.amount}

    def actions(self):
        return [{"id": "win", "label": "Win"}]

    def perform(self, action):
        self.session.unlock("Blackjack_Win")
        self.finish([settle(self.session.wallet, self.bet, Outcome.WIN)])
        self.game.spring("move")


class TrapGame(Game):
    """A table whose round holds the stake until the player takes a 1:1 win. Set `trap` to "start" or "move" and
    that step fails after it has moved the chips."""
    game_key = "trap"
    display_name = "Trap"
    trap = None

    def rules_pages(self):
        return []

    def paytable(self):
        return []

    def start(self, session, data):
        return TrapRound(self, session, read_stake(data.get("bet"), "Bet"))

    def spring(self, moment: str) -> None:
        if self.trap == moment:
            raise RuntimeError("the table collapsed")


class SeatTests(FloorTestCase):
    REFUSED = {
        "blackjack": [{}, {"bet": 0}, {"bet": 2.5}, {"bet": 5000}, {"bet": 10, "side": 5}],
        "ultimate_holdem": [{}, {"ante": 0}, {"ante": 400}, {"ante": 10, "blind": 10}],
        "ez_baccarat": [{}, {"dragon7": 5}, {"player": 2000}, {"player": 10, "dragon": 5}],
        "guess_the_number": [{}, {"difficulty": "Easy", "bets": {}},
                             {"difficulty": "Easy", "bets": {"pick": {"selection": 11, "amount": 5}}},
                             {"difficulty": "Easy", "bets": {"exacta": {"selection": 1, "amount": 5}}}],
        "roulette": [{}, {"dozen4": 5}, {"17": 2000}, {"red": 5, "purple": 5}],
        "horse_racing": [{}, {"pegasus:win": 5}, {"midnight_ledger:exacta": 5}, {"midnight_ledger:win": 2000}],
        "trap": [{}, {"bet": 0}, {"bet": 2000}],
    }

    def tables(self):
        self.trap = TrapGame(TableConfig("trap", "trap", "Trap"))
        return [*super().tables(), self.trap]

    def setUp(self):
        super().setUp()
        self.character = self.db.create_character("Tester", "Medium", Chips.make_change(1000), self.owner.id)
        self.seat = self.floor.seat(self.character)

    def collapse(self, moment, request, *args):
        """Make a request that the trap table fails part way through."""
        self.trap.trap = moment
        with self.assertRaisesRegex(RuntimeError, "collapsed"):
            request(*args)
        self.trap.trap = None

    def unlocked(self):
        return {a.name for a in self.db.achievements(self.character.id) if a.unlocked}

    def in_progress(self, body):
        return [table["key"] for table in body["tables"] if table["in_progress"]]

    def test_an_unlock_from_a_request_that_failed_is_not_kept_or_announced(self):
        self.seat.start("trap", {"bet": 100})
        self.collapse("move", self.seat.act, "trap", "win")
        body = self.seat.lobby()
        self.assertEqual((body["player"]["credits"], body["achievements"]), (1000, []))
        self.assertEqual(self.unlocked(), set())
        self.assertEqual(self.db.get_stats(self.character.id), {})

        self.seat.start("trap", {"bet": 100})
        body = self.seat.act("trap", "win")
        self.assertEqual([a["display_name"] for a in body["achievements"]], ["Baby's First Win"])
        self.assertEqual(self.unlocked(), {"Blackjack_Win"})
        self.assertEqual(body["player"]["credits"], 1100)

    def test_a_start_that_fails_part_way_keeps_the_chips(self):
        self.collapse("start", self.seat.start, "trap", {"bet": 10})
        body = self.seat.lobby()
        self.assertEqual((body["player"]["credits"], body["notices"], self.in_progress(body)), (1000, [], []))
        self.assertEqual(self.db.load_chips(self.character.id).total, 1000)

    def test_a_failure_ends_the_rounds_at_every_table_and_returns_each_stake_once(self):
        self.stack(BLACKJACK_16)
        self.seat.start("blackjack", {"bet": 100})
        self.seat.start("trap", {"bet": 50})
        self.assertEqual(self.in_progress(self.seat.lobby()), ["blackjack", "trap"])
        self.collapse("move", self.seat.act, "trap", "win")
        self.assertEqual(self.db.load_chips(self.character.id).total, 850)
        self.assertEqual(self.open_stakes(self.character.id), 150)

        body = self.seat.lobby()
        self.assertEqual((body["player"]["credits"], self.in_progress(body)), (1000, []))
        self.assertEqual(len(body["notices"]), 1)
        self.assertIn("150 cr", body["notices"][0])
        with self.assertRaises(NotNow):
            self.seat.act("blackjack", "stand")

        self.seat.start("blackjack", {"bet": 10})
        self.assertEqual(self.seat.act("blackjack", "stand")["player"]["credits"], 1010)
        restarted = Floor(self.db, self.games).seat(self.character).lobby()
        self.assertEqual((restarted["player"]["credits"], restarted["notices"]), (1010, []))

    def test_a_lost_insurance_bet_is_not_handed_back(self):
        self.stack(["10S", "AH", "9H", "7D"])
        self.seat.start("blackjack", {"bet": 100})
        self.assertEqual(self.seat.act("blackjack", "insurance")["player"]["credits"], 850)
        self.collapse("start", self.seat.start, "trap", {"bet": 10})
        body = self.seat.lobby()
        self.assertEqual(body["player"]["credits"], 950)
        self.assertIn("100 cr", body["notices"][0])

    def test_a_refused_bet_leaves_the_chips_where_they_were(self):
        self.assertEqual(set(self.REFUSED), set(self.floor.games))
        for key, refused in self.REFUSED.items():
            for bets in refused:
                with self.subTest(table=key, bets=bets), self.assertRaises(BetError):
                    self.seat.start(key, bets)
        body = self.seat.lobby()
        self.assertEqual((body["player"]["credits"], self.in_progress(body)), (1000, []))
        self.assertEqual(self.db.load_chips(self.character.id).total, 1000)
        self.assertEqual(self.open_stakes(self.character.id), 0)
        self.assertEqual(self.db.get_stats(self.character.id), {})

    def test_a_refused_move_leaves_the_round_as_it_was(self):
        for key, cards, bets in (("blackjack", BLACKJACK_16, {"bet": 10}), ("ultimate_holdem", HOLDEM, {"ante": 10}),
                                 ("trap", None, {"bet": 10})):
            with self.subTest(table=key):
                self.stack(cards)
                self.seat.start(key, bets)
                before, on_record = self.seat.table(key), self.open_stakes(self.character.id)
                self.assertFalse(before["round"]["finished"])
                for move in ("fly", None, ["hit"], {"id": "hit"}):
                    with self.assertRaises(BetError):
                        self.seat.act(key, move)
                self.assertEqual(self.seat.table(key), before)
                self.assertEqual(self.open_stakes(self.character.id), on_record)
                self.assertEqual(self.db.load_chips(self.character.id).total, before["player"]["credits"])

    def test_idle_seats_are_let_go_unless_a_round_is_in_progress(self):
        with mock.patch("casino.web.floor.SEAT_IDLE_SECONDS", -1):
            idle = self.floor.seat(self.character)
            self.assertIsNot(idle, self.seat)
            idle.start("trap", {"bet": 10})
            self.assertIs(self.floor.seat(self.character), idle)

    def test_live_tables_do_not_use_a_predictable_generator(self):
        session = Floor(self.db, self.games).new_session(self.character)
        self.assertIsInstance(session.rng, random.SystemRandom)
