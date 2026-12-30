"""Full rounds played through each game's start/act interface with stacked shoes and fixed numbers."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from casino.config import TABLES_DIR
from casino.engine.bets import BetError
from casino.engine.cards import Shoe
from casino.engine.game import Round, TableConfig
from casino.games import load_games
from casino.games.baccarat import BaccaratGame
from casino.games.blackjack import BlackjackGame
from casino.games.gtn import GuessTheNumberGame
from casino.games.poker import UltimateHoldemGame
from casino.games.roulette import RouletteGame
from Tests.helpers import BLACKJACK_16, DatabaseTestCase, FixedRng, play, table


class RegistryTests(unittest.TestCase):
    def test_every_table_loads_with_a_unique_key(self):
        games = load_games(TABLES_DIR)
        self.assertEqual(len({g.table.key for g in games}), len(games))
        for game in games:
            info = game.info()
            self.assertTrue(info["rules"])
            self.assertTrue(info["paytable"])

    def test_unknown_table_keys_and_game_types_are_refused(self):
        with self.assertRaisesRegex(ValueError, "Unknown table config keys: bogus"):
            TableConfig.from_dict({"key": "x", "game": "blackjack", "title": "X", "bogus": 1})
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "craps.json").write_text(json.dumps({"key": "craps", "game": "craps", "title": "Craps"}),
                                                  encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unknown game type 'craps'"):
                load_games(tmp)

    def test_a_table_file_must_give_every_key_its_game_reads_and_no_others(self):
        cases = (
            ("01_blackjack.json", lambda t: t["settings"].pop("decks"), "missing setting 'decks'"),
            ("01_blackjack.json", lambda t: t["settings"].update(dealer_hit_soft_17=True),
             "unknown setting 'dealer_hit_soft_17'"),
            ("01_blackjack.json", lambda t: t["paytable"].pop("insurance"), "missing payout 'insurance'"),
            ("07_roulette.json", lambda t: t["paytable"].update(split=17), "unknown payout 'split'"),
            ("03_ultimate_holdem.json", lambda t: t["paytable"]["blind"].update(Stright=1),
             "unknown hand in the blind payouts 'Stright'"),
            ("03_ultimate_holdem.json", lambda t: t["paytable"]["trips"].update({"Three of a kind": 3}),
             "unknown hand in the trips payouts 'Three of a kind'"),
            ("03_ultimate_holdem.json", lambda t: t["paytable"]["pairs"].update(Aces=25),
             "unknown pair in the pairs payouts 'Aces'"),
            ("09_horse_racing.json", lambda t: t["settings"]["model"].pop("spread"),
             "missing model setting 'spread'"),
            ("09_horse_racing.json", lambda t: t["settings"]["handicap"].update(max_kg=10),
             "unknown handicap setting 'max_kg'"),
        )
        for filename, change, message in cases:
            contents = json.loads((TABLES_DIR / filename).read_text(encoding="utf-8"))
            change(contents)
            with self.subTest(message=message), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / filename).write_text(json.dumps(contents), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, f"^{filename}: {message}$"):
                    load_games(tmp)


class RoundContractTests(DatabaseTestCase):
    def test_a_round_that_lists_moves_must_implement_perform(self):
        class Forgetful(Round):
            def table_view(self):
                return {}

            def actions(self):
                return [{"id": "hit", "label": "Hit"}]

        current = Forgetful(BlackjackGame(table("01_blackjack.json")), self.make_session(), 0)
        with self.assertRaisesRegex(BetError, "isn't available"):
            current.act("stand")
        with self.assertRaises(NotImplementedError):
            current.act("hit")


class BlackjackGameTests(DatabaseTestCase):
    def play(self, bet, cards, *actions, credits=1000, name="Tester", **settings):
        session = self.make_session(credits=credits, cards=cards, name=name)
        current = play(BlackjackGame(table("01_blackjack.json", **settings)), session, {"bet": bet}, *actions)
        return session, current

    def start(self, bet, cards, credits=1000, name="Tester", **settings):
        session = self.make_session(credits=credits, cards=cards, name=name)
        return session, BlackjackGame(table("01_blackjack.json", **settings)).start(session, {"bet": bet})

    def moves(self, current):
        return [action["id"] for action in current.actions()]

    def results(self, current):
        return [(s["label"], s["result"]) for s in current.view()["result"]["settlements"]]

    def test_the_felt_prints_the_tables_own_rules(self):
        layout = BlackjackGame(table("01_blackjack.json")).layout()
        self.assertEqual(layout["felt"], ["Blackjack pays 3 to 2", "Dealer must hit soft 17 · Insurance pays 2 to 1"])
        self.assertEqual(layout["spots"], [{"key": "bet", "name": "Bet", "pays": "1:1", "takes": 1, "holds": 0,
                                            "placed": True}])
        config = table("01_blackjack.json", dealer_hits_soft_17=False)
        other = BlackjackGame(replace(config, paytable={"win": 1, "natural": 1.2, "insurance": 3})).layout()
        self.assertEqual(other["felt"], ["Blackjack pays 6 to 5", "Dealer must stand on soft 17 · Insurance pays 3 to 1"])

    def test_a_bet_must_be_on_the_one_spot(self):
        game, session = BlackjackGame(table("01_blackjack.json")), self.make_session()
        for bets in ({}, {"bet": 0}, {"bet": 10, "side": 5}, {"hand": 10}):
            with self.subTest(bets=bets), self.assertRaises(BetError):
                game.start(session, bets)
        self.assertEqual(session.wallet.total, 1000)

    def test_the_shoe_holds_the_tables_number_of_decks(self):
        for decks in (6, 1):
            with self.subTest(decks=decks):
                session, asked = self.make_session(name=f"Decks {decks}"), []
                session.shoe_factory = lambda count: asked.append(count) or Shoe.stacked(["10S", "9C", "6H", "7D"])
                BlackjackGame(table("01_blackjack.json", decks=decks)).start(session, {"bet": 10})
                self.assertEqual(asked, [decks])

    def test_the_dealer_draws_to_the_tables_total(self):
        # 19 against a dealer 17: at this table the dealer has to draw again, and makes 21.
        session, current = self.play(10, ["10S", "10C", "9H", "7D", "4C"], "stand", dealer_stands_on=18)
        self.assertEqual((session.wallet.total, len(current.dealer)), (990, 3))

    def test_the_dealer_stands_on_soft_17_where_the_table_says_so(self):
        session, current = self.play(10, ["10S", "6C", "8H", "AD", "4D"], "stand", dealer_hits_soft_17=False)
        self.assertEqual((session.wallet.total, len(current.dealer)), (1010, 2))
        session, current = self.play(10, ["10S", "6C", "8H", "AD", "4D"], "stand", name="Vegas rules")
        self.assertEqual((session.wallet.total, len(current.dealer)), (990, 3))

    def test_a_table_can_take_away_the_double(self):
        _, current = self.start(10, ["5S", "10C", "6H", "7D", "10H"], allow_double=False)
        self.assertEqual(self.moves(current), ["hit", "stand", "surrender"])

    def test_a_table_can_refuse_a_double_after_a_split(self):
        cards = ["8S", "10C", "8H", "7D", "3C", "2D"]
        _, current = self.start(10, cards, double_after_split=False)
        self.assertIn("double", self.moves(current))
        current.act("split")
        self.assertEqual(self.moves(current), ["hit", "stand"])
        _, allowed = self.start(10, cards, name="Vegas rules")
        allowed.act("split")
        self.assertEqual(self.moves(allowed), ["hit", "stand", "double"])

    def test_a_table_can_take_away_the_split(self):
        _, current = self.start(10, ["8S", "10C", "8H", "7D"], allow_split=False)
        self.assertEqual(self.moves(current), ["hit", "stand", "double", "surrender"])

    def test_a_table_can_take_away_the_surrender(self):
        _, current = self.start(10, ["10S", "10C", "6H", "7D"], allow_surrender=False)
        self.assertEqual(self.moves(current), ["hit", "stand", "double"])

    def test_insurance_pays_what_the_table_says(self):
        config = table("01_blackjack.json")
        game = BlackjackGame(replace(config, paytable={**config.paytable, "insurance": 3}))
        session = self.make_session(cards=["9S", "AH", "9H", "KD"])
        play(game, session, {"bet": 10}, "insurance")
        self.assertEqual(session.wallet.total, 1005)

    def test_natural_pays_3_to_2(self):
        session, _ = self.play(10, ["AS", "9H", "KH", "7D"])
        self.assertEqual(session.wallet.total, 1015)
        self.assertTrue({"Blackjack_21", "Blackjack_Win"} <= self.unlocked(session))

    def test_natural_winnings_round_down(self):
        # 7.5 on a 5 credit bet
        self.assertEqual(self.play(5, ["AS", "9H", "KH", "7D"])[0].wallet.total, 1007)

    def test_both_naturals_push(self):
        session, current = self.play(10, ["AS", "AH", "KH", "KD"], "no_insurance")
        self.assertEqual(session.wallet.total, 1000)
        self.assertEqual(current.notes, ["You and the dealer both have blackjack."])

    def test_dealer_natural_with_a_ten_up_ends_the_round_at_once(self):
        session, current = self.play(10, ["9S", "KD", "9H", "AH"])
        self.assertEqual(session.wallet.total, 990)
        self.assertEqual(current.notes, ["The dealer has blackjack."])

    def test_stand_and_dealer_busts(self):
        session, _ = self.play(10, BLACKJACK_16, "stand")
        self.assertEqual(session.wallet.total, 1010)
        self.assertEqual(self.db.get_stats(session.character.id)["blackjack"]["wins"], 1)

    def test_double_down_pays_on_doubled_stake_only(self):
        # 11 doubles into 21 against 17: 20 staked, pays 1:1 -> +20
        session, _ = self.play(10, ["5S", "10C", "6H", "7D", "10H"], "double")
        self.assertEqual(session.wallet.total, 1020)
        self.assertIn("Blackjack_Double_Win", self.unlocked(session))

    def test_player_bust_skips_dealer(self):
        session, current = self.play(10, ["10S", "10C", "6H", "7D", "10H"], "hit")
        self.assertEqual(session.wallet.total, 990)
        self.assertEqual(len(current.dealer), 2)

    def test_split_plays_two_hands(self):
        # 8+3=11 stands and loses to 17; 8+10=18 stands and wins -> net 0
        session, _ = self.play(10, ["8S", "10C", "8H", "7D", "3C", "10D"], "split", "stand", "stand")
        self.assertEqual(session.wallet.total, 1000)
        self.assertIn("Blackjack_Split", self.unlocked(session))

    def test_any_two_ten_value_cards_split(self):
        # K+5=15 and Q+8=18 both stand; the dealer's 16 draws a ten and busts -> +20
        session, current = self.play(10, ["KS", "7C", "QH", "9D", "5C", "8D", "10D"], "split", "stand", "stand")
        self.assertEqual(session.wallet.total, 1020)
        self.assertEqual([hand["name"] for hand in current.view()["hands"]], ["Hand 1", "Hand 2"])

    def test_resplit_up_to_four_hands_and_the_new_hand_plays_next(self):
        session, current = self.start(10, ["8S", "7C", "8H", "9D", "8C", "8D", "3C", "2D", "4H", "8C", "10D"])
        current.act("split")
        current.act("split")
        hands = current.view()["hands"]
        self.assertEqual([hand["name"] for hand in hands], ["Hand 1", "Hand 2", "Hand 3"])
        self.assertEqual([hand["label"] for hand in hands], ["11", "10", "16"])
        self.assertTrue(hands[0]["active"])
        current.act("stand")
        current.act("stand")
        self.assertIn("split", [action["id"] for action in current.actions()])
        current.act("split")
        self.assertEqual(len(current.hands), 4)
        self.assertEqual(current.view()["hands"][3]["cards"], [{"rank": "8", "suit": "D"}, {"rank": "8", "suit": "C"}])
        current.act("stand")
        self.assertNotIn("split", [action["id"] for action in current.actions()])
        with self.assertRaises(BetError):
            current.act("split")
        current.act("stand")
        self.assertTrue(current.finished)
        self.assertEqual(current.staked, 40)
        self.assertEqual(session.wallet.total, 1040)
        self.assertEqual([hand["name"] for hand in current.view()["hands"]], ["Hand 1", "Hand 2", "Hand 3", "Hand 4"])

    def test_surrender_returns_half(self):
        self.assertEqual(self.play(10, ["10S", "10C", "6H", "7D"], "surrender")[0].wallet.total, 995)

    def test_surrender_is_only_for_an_unsplit_hand(self):
        _, current = self.start(10, ["8S", "10C", "8H", "7D", "3C", "2D"])
        current.act("split")
        self.assertNotIn("surrender", [action["id"] for action in current.actions()])

    def test_double_not_offered_when_unaffordable(self):
        _, current = self.start(10, ["10S", "10C", "6H", "7D"], credits=10)
        self.assertNotIn("double", [action["id"] for action in current.actions()])
        with self.assertRaises(BetError):
            current.act("double")

    def test_hole_card_is_hidden_until_the_round_ends(self):
        _, current = self.start(10, BLACKJACK_16)
        self.assertEqual(current.view()["dealer"]["cards"], [{"rank": "9", "suit": "C"}, None])
        self.assertEqual(current.view()["insurance"], 0)
        current.act("stand")
        self.assertNotIn(None, current.view()["dealer"]["cards"])

    def test_insurance_pays_2_to_1_when_the_dealer_has_blackjack(self):
        # 5 insured wins 10, the 10 bet loses: the round is a wash
        session, current = self.play(10, ["9S", "AH", "9H", "KD"], "insurance")
        self.assertEqual(session.wallet.total, 1000)
        self.assertEqual(current.staked, 15)
        self.assertEqual(self.results(current), [("Insurance", "win"), ("Hand", "lose")])
        self.assertEqual(current.notes, ["The dealer has blackjack."])
        self.assertEqual(current.view()["insurance"], 5)

    def test_insurance_loses_and_play_goes_on_without_dealer_blackjack(self):
        session, current = self.start(10, ["10S", "AH", "9H", "7D"])
        self.assertEqual([action["id"] for action in current.actions()], ["insurance", "no_insurance"])
        current.act("insurance")
        self.assertEqual(session.wallet.total, 985)
        self.assertEqual(current.view()["insurance"], 5)
        # The lost premium is settled, so only the hand's 10 would come back if the round were interrupted.
        self.assertEqual((current.staked, current.open_stake), (15, 10))
        self.assertEqual([action["id"] for action in current.actions()], ["hit", "stand", "double", "surrender"])
        current.act("stand")
        # Dealer's soft 18 stands; 19 wins 10 and the insurance is gone -> +5
        self.assertEqual(session.wallet.total, 1005)
        self.assertEqual(self.results(current), [("Insurance", "lose"), ("Hand", "win")])
        self.assertEqual(current.notes[0], "Dealer doesn't have blackjack.")

    def test_even_money_pays_the_natural_1_to_1_whatever_the_hole_card(self):
        for hole in ("7D", "KD"):
            with self.subTest(hole=hole):
                session = self.make_session(cards=["AS", "AH", "KH", hole], name=hole)
                current = BlackjackGame(table("01_blackjack.json")).start(session, {"bet": 5})
                self.assertEqual([action["label"] for action in current.actions()], ["Even money", "No thanks"])
                current.act("even_money")
                self.assertEqual(session.wallet.total, 1005)
                self.assertEqual((current.staked, current.open_stake), (5, 0))
                self.assertEqual(self.results(current), [("Hand", "win")])
                self.assertEqual(current.notes, ["Blackjack! You take even money."])
                self.assertEqual(current.view()["insurance"], 0)
                self.assertIn("Blackjack_21", self.unlocked(session))

    def test_even_money_needs_no_spare_chips(self):
        _, current = self.start(1, ["AS", "AH", "KH", "KD"], credits=1)
        self.assertEqual([action["id"] for action in current.actions()], ["even_money", "no_insurance"])

    def test_declining_insurance_then_dealer_blackjack_loses_the_bet(self):
        session, current = self.play(10, ["9S", "AH", "9H", "KD"], "no_insurance")
        self.assertEqual(session.wallet.total, 990)
        self.assertEqual(current.staked, 10)
        self.assertEqual(self.results(current), [("Hand", "lose")])


class PokerGameTests(DatabaseTestCase):
    def play(self, bets, cards, *actions, credits=10_000):
        session = self.make_session(credits=credits, cards=cards)
        play(UltimateHoldemGame(table("03_ultimate_holdem.json")), session, bets, *actions)
        return session

    def test_the_layout_says_what_each_spot_takes_and_what_the_felt_prints(self):
        game = UltimateHoldemGame(table("03_ultimate_holdem.json"))
        layout = game.layout()
        spots = {spot["key"]: spot for spot in layout["spots"]}
        self.assertEqual(list(spots), ["trips", "ante", "blind", "play", "pairs"])
        self.assertEqual(spots["ante"], {"key": "ante", "name": "Ante", "pays": "1:1", "takes": 2, "holds": 1,
                                         "placed": True})
        self.assertEqual([spots[key]["placed"] for key in spots], [True, True, False, False, True])
        self.assertEqual(layout["felt"], ["Dealer qualifies with a pair or better",
                                          "Raise early for a bigger Play bet: 4x · 3x · 2x · 1x"])
        self.assertEqual(game.min_buy_in, 3)

    def test_only_the_spots_the_player_places_take_a_stake(self):
        game, session = UltimateHoldemGame(table("03_ultimate_holdem.json")), self.make_session()
        for bets, message in (({"trips": 5}, "Place an Ante first"), ({"ante": 10, "blind": 10}, "isn't on the table"),
                              ({"ante": 10, "play": 40}, "isn't on the table"), ({"ante": 334}, "Keep chips back"),
                              ({"ante": 10, "bonus": 5}, "isn't on the table")):
            with self.subTest(bets=bets), self.assertRaisesRegex(BetError, message):
                game.start(session, bets)
        self.assertEqual(session.wallet.total, 1000)

    def test_royal_flush_pays_blind_and_trips(self):
        # Dealer doesn't qualify: Ante pushes, Play +40, Blind 500:1 +5000, Trips 50:1 +250
        cards = ["AS", "KS", "2D", "3C", "QS", "JS", "10S", "7H", "4D"]
        session = self.play({"ante": 10, "trips": 5}, cards, "play4")
        self.assertEqual(session.wallet.total, 10_000 + 5_290)
        self.assertTrue({"Poker_Win", "Poker_Trips", "Poker_Royal", "Poker_Push_Dealer"} <= self.unlocked(session))

    def test_raise_is_actually_charged_when_losing(self):
        # Dealer's aces qualify and beat the player: Ante, Blind and the 4x Play all lose
        cards = ["2H", "7C", "AS", "AD", "KD", "9S", "4C", "JH", "3S"]
        self.assertEqual(self.play({"ante": 10}, cards, "play4").wallet.total, 10_000 - 60)

    def test_fold_loses_ante_and_blind(self):
        cards = ["2H", "7C", "AS", "AD", "KD", "9S", "4C", "JH", "3S"]
        session = self.play({"ante": 10}, cards, "check", "check", "fold")
        self.assertEqual(session.wallet.total, 10_000 - 20)
        self.assertIn("Poker_Lose_Walk2", self.unlocked(session))

    def test_non_qualifying_dealer_still_beats_play_and_blind(self):
        cards = ["2H", "3C", "AS", "KD", "9S", "8D", "6C", "JH", "4S"]
        self.assertEqual(self.play({"ante": 10}, cards, "check", "check", "play1").wallet.total, 10_000 - 20)

    def test_pocket_pair_pays_pairs_bonus(self):
        # Queens beat ace-high: Ante push, Play +40, Blind push, Pairs 8:1 +40
        cards = ["QH", "QD", "2C", "7S", "AS", "9D", "5C", "3H", "JC"]
        self.assertEqual(self.play({"ante": 10, "pairs": 5}, cards, "play4").wallet.total, 10_000 + 80)

    def test_a_pairs_bet_without_a_pair_loses(self):
        cards = ["2H", "7C", "AS", "AD", "KD", "9S", "4C", "JH", "3S"]
        self.assertEqual(self.play({"ante": 10, "pairs": 5}, cards, "play4").wallet.total, 10_000 - 65)

    def test_pocket_tens_pay_pairs_bonus(self):
        cards = ["10H", "10D", "2C", "7S", "AS", "9D", "5C", "3H", "JC"]
        self.assertEqual(self.play({"ante": 10, "pairs": 5}, cards, "play4").wallet.total, 10_000 + 40 + 25)

    def test_tie_pushes_everything(self):
        cards = ["2H", "3D", "2S", "3H", "AS", "AH", "AD", "AC", "KS"]
        session = self.play({"ante": 10}, cards, "play4")
        self.assertEqual(session.wallet.total, 10_000)
        self.assertIn("Poker_Push_Tie", self.unlocked(session))

    def test_side_bets_do_not_carry_over_to_the_next_hand(self):
        cards = ["2H", "7C", "AS", "AD", "KD", "9S", "4C", "JH", "3S"]
        session = self.make_session(credits=10_000, cards=cards)
        game = UltimateHoldemGame(table("03_ultimate_holdem.json"))
        play(game, session, {"ante": 10, "trips": 5}, "play4")
        play(game, session, {"ante": 10}, "play4")
        self.assertEqual(session.wallet.total, 10_000 - 65 - 60)

    def test_leaving_before_dealing_costs_nothing(self):
        session = self.make_session(credits=10_000)
        UltimateHoldemGame(table("03_ultimate_holdem.json")).leave(session)
        self.assertEqual(session.wallet.total, 10_000)
        self.assertIn("Poker_Lose_Walk1", self.unlocked(session))

    def test_dealer_and_unseen_board_cards_stay_hidden(self):
        cards = ["2H", "7C", "AS", "AD", "KD", "9S", "4C", "JH", "3S"]
        session = self.make_session(credits=10_000, cards=cards)
        current = UltimateHoldemGame(table("03_ultimate_holdem.json")).start(session, {"ante": 10})
        view = current.view()
        self.assertEqual(view["dealer"], [None, None])
        self.assertEqual(view["board"], [None] * 5)
        current.act("check")
        self.assertEqual(current.view()["board"][3:], [None, None])
        self.assertIsNotNone(current.view()["board"][2])


class BaccaratGameTests(DatabaseTestCase):
    def play(self, bets, cards):
        session = self.make_session(cards=cards)
        play(BaccaratGame(table("05_baccarat.json")), session, bets)
        return session

    def test_player_natural_wins(self):
        self.assertEqual(self.play({"player": 10}, ["9S", "2H", "KH", "3D"]).wallet.total, 1010)

    def test_tie_pays_tie_bet_and_pushes_player_bet(self):
        session = self.play({"player": 10, "tie": 10}, ["9S", "9H", "KH", "KD"])
        self.assertEqual(session.wallet.total, 1080)
        self.assertIn("Baccarat_Tie", self.unlocked(session))

    def test_dragon7_needs_main_bet_and_pushes_banker(self):
        cards = ["2S", "2D", "3H", "2H", "5C", "3S"]
        session = self.make_session(cards=cards)
        game = BaccaratGame(table("05_baccarat.json"))
        with self.assertRaisesRegex(BetError, "Bonus bets need a Player or Banker bet too."):
            game.start(session, {"dragon7": 10})
        self.assertEqual(session.wallet.total, 1000)
        play(game, session, {"dragon7": 10, "banker": 10})
        self.assertEqual(session.wallet.total, 1400)
        self.assertIn("Baccarat_Dragon7", self.unlocked(session))

    def test_the_layout_lists_the_five_spots_with_what_they_pay(self):
        spots = BaccaratGame(table("05_baccarat.json")).layout()["spots"]
        self.assertEqual([(spot["key"], spot["name"], spot["pays"]) for spot in spots],
                         [("player", "Player", "1:1"), ("banker", "Banker", "1:1"), ("tie", "Tie", "8:1"),
                          ("dragon7", "Dragon 7 bonus", "40:1"), ("panda8", "Panda 8 bonus", "25:1")])

    def test_a_spot_that_is_not_on_the_table_is_refused(self):
        session = self.make_session()
        with self.assertRaisesRegex(BetError, "isn't on the table"):
            BaccaratGame(table("05_baccarat.json")).start(session, {"player": 10, "dragon": 5})
        self.assertEqual(session.wallet.total, 1000)

    def test_panda8(self):
        self.assertEqual(self.play({"player": 10, "panda8": 10}, ["2S", "KD", "3H", "7C", "3C"]).wallet.total, 1260)

    def test_a_losing_bet_and_a_finished_round(self):
        session = self.make_session(cards=["9S", "2H", "KH", "3D"])
        current = play(BaccaratGame(table("05_baccarat.json")), session, {"banker": 10, "tie": 0})
        self.assertEqual(session.wallet.total, 990)
        self.assertEqual((current.view()["winner"], current.view()["stakes"]), ("player", {"banker": 10}))
        self.assertEqual(current.actions(), [])
        with self.assertRaisesRegex(BetError, "over"):
            current.act("deal")


class GuessTheNumberGameTests(DatabaseTestCase):
    def play(self, difficulty, bets, number, credits=1000):
        session = self.make_session(credits=credits, rng=FixedRng(number))
        play(GuessTheNumberGame(table("06_guess_the_number.json")), session,
             {"difficulty": difficulty, "bets": bets})
        return session

    def test_every_bet_type_on_easy(self):
        bets = {"pick": {"selection": 7, "amount": 10},          # exact 5:1        +50
                "high_low": {"selection": "High", "amount": 10},  # high 1:1         +10
                "even_odd": {"selection": "Even", "amount": 10},  # even loses       -10
                "range": {"selection": 6, "amount": 10},          # range 6-7 2:1    +20
                "lucky": {"selection": [3, 7], "amount": 10}}     # lucky #2 1:1     +10
        session = self.play("Easy", bets, 7)
        self.assertEqual(session.wallet.total, 1080)
        self.assertTrue({"GTN_Win", "GTN_Exact"} <= self.unlocked(session))

    def test_lucky_number_one(self):
        session = self.make_session(rng=FixedRng(3))
        current = play(GuessTheNumberGame(table("06_guess_the_number.json")), session,
                       {"difficulty": "Medium", "bets": {"lucky": {"selection": [3, 8], "amount": 10}}})
        self.assertEqual(current.view()["number"], 3)
        self.assertIn("GTN_Lucky", self.unlocked(session))

    def test_bad_bets_are_refused(self):
        game = GuessTheNumberGame(table("06_guess_the_number.json"))
        session = self.make_session()
        for difficulty, bets, message in (
                ("Nightmare", {}, "Pick a difficulty first"), ("Easy", [], "Place at least one bet first"),
                ("Easy", {}, "Place at least one bet first"), ("Easy", {"pick": 5}, "Place at least one bet first"),
                ("Easy", {"exacta": {"selection": 1, "amount": 5}}, "isn't on the table"),
                ("Easy", {"pick": {"selection": 7, "amount": 101}}, "Pick a Number: the maximum stake is 100 cr"),
                ("Easy", {"high_low": {"selection": "Middle", "amount": 5}}, "High / Low: choose High or Low")):
            with self.subTest(bets=bets), self.assertRaisesRegex(BetError, message):
                game.start(session, {"difficulty": difficulty, "bets": bets})
        self.assertEqual(session.wallet.total, 1000)

    def test_a_spot_with_no_chips_on_it_is_no_bet(self):
        game = GuessTheNumberGame(table("06_guess_the_number.json"))
        session = self.make_session(rng=FixedRng(7))
        current = play(game, session, {"difficulty": "Easy", "bets": {"pick": {"selection": 3, "amount": 0},
                                                                     "high_low": {"selection": "High", "amount": 10}}})
        self.assertEqual([s["label"] for s in current.view()["result"]["settlements"]], ["High / Low (High)"])
        with self.assertRaisesRegex(BetError, "Place at least one bet first"):
            game.start(session, {"difficulty": "Easy", "bets": {"pick": {"selection": 3, "amount": 0}}})

    def test_the_layout_names_the_five_spots(self):
        spots = GuessTheNumberGame(table("06_guess_the_number.json")).layout()["spots"]
        self.assertEqual({spot["key"]: spot["name"] for spot in spots},
                         {"pick": "Pick a Number", "high_low": "High / Low", "even_odd": "Even / Odd", "range": "Range",
                          "lucky": "Lucky Combo"})

    def test_impossible_pays_its_real_odds(self):
        session = self.play("Impossible", {"pick": {"selection": 12_345_678, "amount": 1}}, 12_345_678)
        self.assertEqual(session.wallet.total, 1000 + 50_000_000)
        self.assertTrue({"GTN_Impossible", "Money_1000000"} <= self.unlocked(session))


class RouletteGameTests(DatabaseTestCase):
    def play(self, bets, pocket, credits=1000):
        session = self.make_session(credits=credits, rng=FixedRng(pocket))
        return session, play(RouletteGame(table("07_roulette.json")), session, bets)

    def test_the_board_has_a_spot_for_every_pocket_and_every_outside_bet(self):
        layout = RouletteGame(table("07_roulette.json")).layout()
        spots = {spot["key"]: spot for spot in layout["spots"]}
        outside = ["red", "black", "odd", "even", "low", "high", "dozen1", "dozen2", "dozen3", "column1", "column2",
                   "column3"]
        self.assertEqual(list(spots), [*layout["wheel"], *outside])
        self.assertEqual(len(spots), 50)
        self.assertEqual(spots["17"], {"key": "17", "name": "17", "pays": "35:1", "takes": 1, "holds": 0,
                                       "placed": True, "color": "black"})
        self.assertEqual([spots[key]["color"] for key in ("0", "00", "3", "red", "black")],
                         ["green", "green", "red", None, None])
        self.assertEqual([spots[key]["name"] for key in outside],
                         ["Red", "Black", "Odd", "Even", "1 to 18", "19 to 36", "1st 12", "2nd 12", "3rd 12", "2 to 1",
                          "2 to 1", "2 to 1"])

    def test_straight_red_and_column(self):
        session, current = self.play({"17": 10, "red": 10, "column2": 10}, "17")
        self.assertEqual(session.wallet.total, 1000 + 350 - 10 + 20)
        self.assertEqual([s.bet.label for s in current.settlements], ["Straight up (17)", "Red/Black (Red)", "Column (2)"])
        self.assertIn("Roulette_Straight", self.unlocked(session))

    def test_a_spot_takes_the_table_maximum_and_no_more(self):
        game = RouletteGame(table("07_roulette.json"))
        session = self.make_session(credits=100_000, rng=FixedRng("17"))
        with self.assertRaisesRegex(BetError, "Black: the maximum stake is 5,000 cr"):
            game.start(session, {"black": game.table.max_bet + 1})
        self.assertEqual(session.wallet.total, 100_000)
        play(game, session, {"black": game.table.max_bet, "17": game.table.max_bet})
        self.assertEqual(session.wallet.total, 100_000 + 5_000 + 175_000)

    def test_a_spot_that_is_not_on_the_board_is_refused(self):
        game, session = RouletteGame(table("07_roulette.json")), self.make_session()
        for bets in ({}, {"37": 5}, {"dozen4": 5}, {"Red": 5}, {"red": 0}, {"red": 5, "purple": 5}):
            with self.subTest(bets=bets), self.assertRaises(BetError):
                game.start(session, bets)
        self.assertEqual(session.wallet.total, 1000)

    def test_double_zero(self):
        session, _ = self.play({"00": 5, "red": 5}, "00")
        self.assertEqual(session.wallet.total, 1000 + 175 - 5)
        self.assertIn("Roulette_Zero", self.unlocked(session))


if __name__ == "__main__":
    unittest.main()
