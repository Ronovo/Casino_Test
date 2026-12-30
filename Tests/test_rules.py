import random
import unittest

from casino.engine.bets import (BetError, Outcome, Spot, by_key, format_ratio, payout, ratio_in_words, read_stake,
                                read_stakes)
from casino.engine.cards import RANKS, SUITS, Card, Shoe, ShoeEmpty, parse_cards
from casino.rules import baccarat, blackjack, gtn, poker, roulette


def cards(*texts):
    return parse_cards(texts)


class BetMathTests(unittest.TestCase):
    def test_payouts(self):
        self.assertEqual(payout(10, Outcome.WIN, 1), 20)
        self.assertEqual(payout(10, Outcome.WIN, 1.5), 25)
        self.assertEqual(payout(3, Outcome.WIN, 1.5), 7)  # 4.5 winnings rounds down
        self.assertEqual(payout(10, Outcome.PUSH), 10)
        self.assertEqual(payout(10, Outcome.LOSE, 35), 0)

    def test_format_ratio(self):
        self.assertEqual(format_ratio(1.5), "3:2")
        self.assertEqual(format_ratio(35), "35:1")
        self.assertEqual(format_ratio(50_000_000), "50,000,000:1")
        self.assertEqual((ratio_in_words(1.5), ratio_in_words(2)), ("3 to 2", "2 to 1"))


class ReadStakeTests(unittest.TestCase):
    def test_accepts_whole_credits_inside_the_limits(self):
        self.assertEqual(read_stake(5, "Bet", 5, 100), 5)
        self.assertEqual(read_stake(100, "Bet", 5, 100), 100)
        self.assertEqual(read_stake(7, "Bet"), 7)

    def test_limits_are_enforced(self):
        with self.assertRaisesRegex(BetError, "minimum stake is 5 cr"):
            read_stake(4, "Bet", 5, 100)
        with self.assertRaisesRegex(BetError, "maximum stake is 100 cr"):
            read_stake(101, "Bet", 5, 100)

    def test_rejects_anything_that_is_not_a_positive_whole_number(self):
        for bad in (0, -5, 2.5, 10.0, "10", True, None, [10], {"amount": 10}, float("nan"), float("inf")):
            with self.subTest(value=bad), self.assertRaises(BetError):
                read_stake(bad, "Bet", 1, 100)


class ReadStakesTests(unittest.TestCase):
    SPOTS = by_key((Spot("ante", "Ante", 1, minimum=5, takes=2, holds=1), Spot("blind", "Blind", placed=False),
                    Spot("trips", "Trips")))

    def test_reads_the_stake_on_each_spot_and_leaves_out_the_empty_ones(self):
        self.assertEqual(read_stakes({"ante": 10, "trips": 0}, self.SPOTS, 100), {"ante": 10})
        self.assertEqual(read_stakes({"ante": 10, "trips": None}, self.SPOTS, 100), {"ante": 10})
        self.assertEqual(read_stakes({"trips": 1, "ante": 100}, self.SPOTS, 100), {"trips": 1, "ante": 100})

    def test_refuses_what_the_table_does_not_take(self):
        not_whole = "Trips: the stake must be a whole number of credits."
        for stakes, message in (({}, "Place at least one bet first."), ({"ante": 0}, "Place at least one bet first."),
                                ({"ante": 10, "pairs": 5}, "That bet isn't on the table."),
                                ({"ante": 10, "blind": 10}, "That bet isn't on the table."),
                                ({"ante": 4}, "Ante: the minimum stake is 5 cr."),
                                ({"trips": 101}, "Trips: the maximum stake is 100 cr."),
                                ({"trips": "5"}, not_whole), ({"ante": 10, "trips": False}, not_whole),
                                ({"ante": 10, "trips": 0.0}, not_whole)):
            with self.subTest(stakes=stakes), self.assertRaisesRegex(BetError, f"^{message}$"):
                read_stakes(stakes, self.SPOTS, 100)

    def test_a_spot_is_sent_with_what_it_pays_takes_and_holds(self):
        self.assertEqual(self.SPOTS["ante"].view(), {"key": "ante", "name": "Ante", "pays": "1:1", "takes": 2,
                                                     "holds": 1, "placed": True})
        self.assertEqual(self.SPOTS["blind"].view(), {"key": "blind", "name": "Blind", "pays": None, "takes": 1,
                                                      "holds": 0, "placed": False})

    def test_a_stake_on_a_spot_is_a_bet_under_the_spots_name(self):
        bet = self.SPOTS["trips"].bet(25)
        self.assertEqual((bet.label, bet.amount), ("Trips", 25))


class CardTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(Card.parse("th"), Card("10", "H"))
        self.assertEqual(str(Card.parse("AS")), "A♠")

    def test_invalid_cards_and_an_empty_shoe_are_refused(self):
        with self.assertRaises(ValueError):
            Card("1", "S")
        shoe = Shoe.stacked(["AS"])
        shoe.draw()
        with self.assertRaises(ShoeEmpty):
            shoe.draw()


class BlackjackRuleTests(unittest.TestCase):
    def test_ace_is_one_or_eleven(self):
        self.assertEqual(blackjack.hand_value(cards("AS", "6H")), (17, True))
        self.assertEqual(blackjack.hand_value(cards("AS", "AH", "9D")), (21, True))
        self.assertEqual(blackjack.hand_value(cards("AS", "5H", "KD")), (16, False))
        self.assertEqual(blackjack.hand_value(cards("6S", "5H", "AD")), (12, False))

    def test_natural_and_bust(self):
        self.assertTrue(blackjack.is_natural(cards("AS", "KD")))
        self.assertFalse(blackjack.is_natural(cards("7S", "7D", "7H")))
        self.assertTrue(blackjack.is_bust(cards("KS", "QD", "2H")))

    def test_dealer_draws_to_17(self):
        self.assertTrue(blackjack.dealer_should_hit(cards("10S", "6H"), 17, False))
        self.assertFalse(blackjack.dealer_should_hit(cards("10S", "7H"), 17, False))
        self.assertFalse(blackjack.dealer_should_hit(cards("AS", "6H"), 17, False))
        self.assertTrue(blackjack.dealer_should_hit(cards("AS", "6H"), 17, True))
        self.assertFalse(blackjack.dealer_should_hit(cards("10S", "7H"), 17, True))

    def test_compare_and_split(self):
        self.assertIs(blackjack.compare(cards("10S", "9H"), cards("10D", "8C")), Outcome.WIN)
        self.assertIs(blackjack.compare(cards("10S", "9H", "5D"), cards("10D", "8C", "9S")), Outcome.LOSE)
        self.assertIs(blackjack.compare(cards("10S", "8H"), cards("10D", "8C", "9S")), Outcome.WIN)
        self.assertIs(blackjack.compare(cards("10S", "8H"), cards("9D", "9C")), Outcome.PUSH)
        self.assertTrue(blackjack.can_split(cards("8S", "8H")))
        self.assertTrue(blackjack.can_split(cards("KS", "QH")))
        self.assertFalse(blackjack.can_split(cards("AS", "KH")))
        self.assertFalse(blackjack.can_split(cards("8S", "8H", "8D")))


class PokerRuleTests(unittest.TestCase):
    def rank(self, *texts):
        return poker.best_hand(cards(*texts))

    def test_categories(self):
        expectations = {
            ("AS", "KS", "QS", "JS", "10S"): 10,
            ("9H", "8H", "7H", "6H", "5H"): 9,
            ("AS", "AC", "AD", "AH", "3C"): 8,
            ("QS", "QC", "QH", "AS", "AC"): 7,
            ("2S", "6S", "8S", "JS", "KS"): 6,
            ("10S", "9C", "8D", "7H", "6S"): 5,
            ("AS", "2C", "3D", "4H", "5S"): 5,
            ("AS", "AC", "AD", "9H", "3C"): 4,
            ("AS", "AC", "3D", "3H", "9C"): 3,
            ("AS", "AC", "4D", "7H", "9C"): 2,
            ("AS", "JC", "4D", "7H", "9C"): 1,
        }
        for hand, category in expectations.items():
            with self.subTest(hand=hand):
                self.assertEqual(self.rank(*hand).category, category)

    def test_tiebreakers_use_kickers(self):
        self.assertGreater(self.rank("AS", "AH", "7D", "8C", "9S"), self.rank("2S", "2H", "KD", "QC", "JS"))
        self.assertGreater(self.rank("KS", "KH", "AD", "3C", "2S"), self.rank("KD", "KC", "QD", "3H", "2H"))
        self.assertGreater(self.rank("10S", "JC", "QD", "KH", "AS"), self.rank("9S", "10C", "JD", "QH", "KS"))
        self.assertGreater(self.rank("6S", "2C", "3D", "4H", "5S"), self.rank("AS", "2C", "3D", "4H", "5S"))
        self.assertEqual(self.rank("2S", "3D", "AS", "AH", "AD", "AC", "KS"),
                         self.rank("2H", "3H", "AS", "AH", "AD", "AC", "KS"))

    def test_seven_card_flush_with_six_suited(self):
        best = self.rank("2S", "4S", "6S", "8S", "JS", "KS", "3D")
        self.assertEqual(best.category, 6)
        self.assertEqual(best.tiebreak, (13, 11, 8, 6, 4))

    def test_descriptions(self):
        self.assertEqual(self.rank("KS", "KH", "AD", "3C", "2S").description, "Pair of Kings")
        self.assertEqual(self.rank("QS", "QC", "QH", "5S", "5C").description, "Full House, Queens over 5s")
        self.assertEqual(poker.describe_cards(cards("7S", "7D")), "Pair of 7s")
        self.assertEqual(self.rank("QS", "QC", "QH", "5S", "2C").description, "Three Queens")
        self.assertEqual(self.rank("9S", "8C", "7H", "6S", "5C").description, "Straight, 9 high")
        self.assertEqual(self.rank("2S", "6S", "8S", "JS", "KS").description, "Flush, King high")

    def test_hands_need_five_cards(self):
        with self.assertRaises(ValueError):
            poker.evaluate5(cards("AS", "KS", "QS", "JS"))
        with self.assertRaises(ValueError):
            poker.best_hand(cards("AS", "KS", "QS", "JS"))

    def test_dealer_qualifies_and_pairs_bonus(self):
        self.assertFalse(poker.dealer_qualifies(self.rank("AS", "JC", "4D", "7H", "9C")))
        self.assertTrue(poker.dealer_qualifies(self.rank("2S", "2C", "4D", "7H", "9C")))
        self.assertEqual(poker.pairs_bonus_key(cards("10H", "10D")), "10")
        self.assertEqual(poker.pairs_bonus_key(cards("AH", "AD")), "A")
        self.assertEqual(poker.pairs_bonus_key(cards("7H", "7D")), "2-9")
        self.assertIsNone(poker.pairs_bonus_key(cards("7H", "8D")))
        self.assertEqual({poker.pairs_bonus_key(cards(f"{rank}H", f"{rank}D")) for rank in RANKS},
                         set(poker.PAIRS_BONUS_KEYS))


class ShowdownTests(unittest.TestCase):
    PAY = {"blind": {"Straight": 1, "Flush": 1.5}, "trips": {"Three of a Kind": 3, "Flush": 6},
           "pairs": {"A": 25, "2-9": 3}}
    WIN, LOSE, PUSH = (Outcome.WIN, 1), (Outcome.LOSE, 1), (Outcome.PUSH, 1)
    PAIR = ("9S", "9C", "4D", "7H", "2C")
    ACE_HIGH = ("AS", "JC", "4D", "7H", "9C")
    KING_HIGH = ("KS", "JC", "4D", "7H", "9C")
    FLUSH = ("AS", "JS", "4S", "7S", "9S")
    TRIPS = ("9S", "9C", "9D", "7H", "2C")

    def showdown(self, player, dealer, hole=("7H", "8D"), folded=False):
        return poker.showdown(poker.best_hand(cards(*player)), poker.best_hand(cards(*dealer)), cards(*hole), folded,
                              self.PAY)

    def test_a_win_pays_ante_and_play_and_the_blind_only_from_a_straight_up(self):
        result = self.showdown(self.TRIPS, self.PAIR)
        self.assertEqual((result.verdict, result.dealer_qualifies), ("win", True))
        self.assertEqual(result.bets, {"ante": self.WIN, "play": self.WIN, "blind": self.PUSH,
                                       "trips": (Outcome.WIN, 3), "pairs": self.LOSE})
        self.assertEqual(self.showdown(self.FLUSH, self.PAIR).bets["blind"], (Outcome.WIN, 1.5))
        self.assertEqual(self.showdown(self.FLUSH, self.PAIR).bets["trips"], (Outcome.WIN, 6))

    def test_the_ante_pushes_against_a_dealer_who_does_not_qualify(self):
        won = self.showdown(self.ACE_HIGH, self.KING_HIGH)
        self.assertEqual((won.verdict, won.dealer_qualifies), ("win", False))
        self.assertEqual([won.bets[key] for key in ("ante", "play", "blind")], [self.PUSH, self.WIN, self.PUSH])
        lost = self.showdown(self.KING_HIGH, self.ACE_HIGH)
        self.assertEqual((lost.verdict, lost.dealer_qualifies), ("lose", False))
        self.assertEqual([lost.bets[key] for key in ("ante", "play", "blind")], [self.PUSH, self.LOSE, self.LOSE])

    def test_a_loss_to_a_qualifying_dealer_takes_all_three(self):
        result = self.showdown(self.PAIR, self.TRIPS)
        self.assertEqual([result.bets[key] for key in ("ante", "play", "blind")], [self.LOSE] * 3)

    def test_a_tie_pushes_all_three(self):
        result = self.showdown(self.PAIR, self.PAIR)
        self.assertEqual(result.verdict, "tie")
        self.assertEqual([result.bets[key] for key in ("ante", "play", "blind")], [self.PUSH] * 3)

    def test_a_fold_loses_ante_and_blind_and_has_no_play_bet_but_side_bets_still_stand(self):
        result = self.showdown(self.TRIPS, self.PAIR, hole=("AH", "AD"), folded=True)
        self.assertEqual(result.verdict, "fold")
        self.assertEqual(result.bets, {"ante": self.LOSE, "blind": self.LOSE, "trips": (Outcome.WIN, 3),
                                       "pairs": (Outcome.WIN, 25)})

    def test_pairs_bonus_pays_by_the_starting_pair_and_only_the_pairs_the_table_lists(self):
        self.assertEqual(self.showdown(self.PAIR, self.TRIPS, hole=("7H", "7D")).bets["pairs"], (Outcome.WIN, 3))
        self.assertEqual(self.showdown(self.PAIR, self.TRIPS, hole=("KH", "KD")).bets["pairs"], self.LOSE)
        self.assertEqual(self.showdown(self.PAIR, self.TRIPS, hole=("KH", "QD")).bets["pairs"], self.LOSE)
        self.assertEqual(self.showdown(self.PAIR, self.TRIPS).bets["trips"], self.LOSE)


class BaccaratRuleTests(unittest.TestCase):
    def test_card_values(self):
        self.assertEqual(baccarat.hand_total(cards("AS", "KD")), 1)
        self.assertEqual(baccarat.hand_total(cards("7S", "6D")), 3)
        self.assertEqual(baccarat.hand_total(cards("9S", "9D", "9H")), 7)

    def test_banker_tableau(self):
        self.assertTrue(baccarat.banker_draws(5, None))
        self.assertFalse(baccarat.banker_draws(6, None))
        self.assertTrue(baccarat.banker_draws(2, 8))
        self.assertFalse(baccarat.banker_draws(3, 8))
        self.assertTrue(baccarat.banker_draws(3, 9))
        self.assertTrue(baccarat.banker_draws(4, 2))
        self.assertFalse(baccarat.banker_draws(4, 1))
        self.assertTrue(baccarat.banker_draws(5, 4))
        self.assertFalse(baccarat.banker_draws(5, 3))
        self.assertTrue(baccarat.banker_draws(6, 7))
        self.assertFalse(baccarat.banker_draws(6, 5))
        self.assertFalse(baccarat.banker_draws(7, 0))

    def test_banker_natural_stops_player_drawing(self):
        deck = iter(cards("2S", "9D", "3H", "KC", "5S"))
        coup = baccarat.play_coup(lambda: next(deck))
        self.assertEqual(len(coup.player), 2)
        self.assertEqual(coup.winner, "banker")

    def test_dragon7_and_panda8(self):
        deck = iter(cards("2S", "2D", "3H", "2H", "5C", "3S"))
        coup = baccarat.play_coup(lambda: next(deck))
        self.assertTrue(coup.dragon7)
        deck = iter(cards("2S", "KD", "3H", "7C", "3C"))
        coup = baccarat.play_coup(lambda: next(deck))
        self.assertTrue(coup.panda8)

    def outcomes(self, *dealt):
        deck = iter(cards(*dealt))
        coup = baccarat.play_coup(lambda: next(deck))
        return [baccarat.bet_outcome(bet, coup).value for bet in ("player", "banker", "tie", "dragon7", "panda8")]

    def test_bet_outcomes(self):
        self.assertEqual(self.outcomes("9S", "2H", "KH", "3D"), ["win", "lose", "lose", "lose", "lose"])
        self.assertEqual(self.outcomes("2S", "9D", "3H", "KC"), ["lose", "win", "lose", "lose", "lose"])
        self.assertEqual(self.outcomes("9S", "9H", "KH", "KD"), ["push", "push", "win", "lose", "lose"])
        # EZ rule: the Banker's three-card 7 pays the Dragon 7 and pushes Banker bets.
        self.assertEqual(self.outcomes("2S", "2D", "3H", "2H", "5C", "3S"), ["lose", "push", "lose", "win", "lose"])
        self.assertEqual(self.outcomes("2S", "KD", "3H", "7C", "3C"), ["win", "lose", "lose", "lose", "win"])


class GuessTheNumberRuleTests(unittest.TestCase):
    PAY = {"exact": 5, "close": 2, "high_low": 1, "even_odd": 1, "range": 2, "lucky_1": 3, "lucky_2": 1}
    EASY = gtn.Difficulty("Easy", 10)
    MEDIUM = gtn.Difficulty("Medium", 100)
    IMPOSSIBLE = gtn.Difficulty("Impossible", 100_000_000)

    def test_pick_exact_and_close(self):
        self.assertEqual(gtn.resolve("pick", 4, 4, self.EASY, self.PAY).ratio, 5)
        self.assertEqual(gtn.resolve("pick", 5, 4, self.EASY, self.PAY).ratio, 2)
        self.assertIs(gtn.resolve("pick", 6, 4, self.EASY, self.PAY).outcome, Outcome.LOSE)
        self.assertEqual(gtn.resolve("pick", 58, 50, self.MEDIUM, self.PAY).ratio, 2)
        self.assertEqual(gtn.resolve("pick", 7, 7, self.IMPOSSIBLE, self.PAY).ratio, 50_000_000)

    def test_high_low_even_odd(self):
        self.assertIs(gtn.resolve("high_low", "Low", 5, self.EASY, self.PAY).outcome, Outcome.WIN)
        self.assertIs(gtn.resolve("high_low", "High", 5, self.EASY, self.PAY).outcome, Outcome.LOSE)
        self.assertIs(gtn.resolve("even_odd", "Odd", 7, self.EASY, self.PAY).outcome, Outcome.WIN)

    def test_range_covers_exactly_range_size_numbers(self):
        hits = [n for n in range(1, 101) if gtn.resolve("range", 10, n, self.MEDIUM, self.PAY).outcome is Outcome.WIN]
        self.assertEqual(hits, list(range(10, 30)))
        self.assertEqual(gtn.resolve("range", 10, 12, self.MEDIUM, self.PAY).ratio, 2)

    def test_lucky(self):
        self.assertEqual(gtn.resolve("lucky", (3, 8), 3, self.MEDIUM, self.PAY).ratio, 30)
        self.assertEqual(gtn.resolve("lucky", (3, 8), 8, self.MEDIUM, self.PAY).ratio, 10)
        self.assertIs(gtn.resolve("lucky", (3, 8), 5, self.MEDIUM, self.PAY).outcome, Outcome.LOSE)

    def test_unknown_bet_kinds_are_refused(self):
        with self.assertRaises(ValueError):
            gtn.resolve("exacta", 1, 1, self.EASY, self.PAY)
        with self.assertRaises(ValueError):
            roulette.wins("split", "17", "17")


class RouletteRuleTests(unittest.TestCase):
    def test_wheel(self):
        self.assertEqual(len(roulette.WHEEL), 38)
        self.assertEqual(set(roulette.WHEEL), {str(n) for n in range(37)} | {"00"})

    def test_bets(self):
        self.assertTrue(roulette.wins("straight", "17", "17"))
        self.assertTrue(roulette.wins("red_black", "Black", "17"))
        self.assertTrue(roulette.wins("odd_even", "Odd", "17"))
        self.assertTrue(roulette.wins("low_high", "Low", "17"))
        self.assertTrue(roulette.wins("dozen", 2, "17"))
        self.assertTrue(roulette.wins("column", 2, "17"))
        self.assertTrue(roulette.wins("column", 3, "36"))
        self.assertFalse(roulette.wins("red_black", "Red", "0"))
        self.assertTrue(roulette.wins("straight", "00", "00"))
        self.assertEqual(roulette.color_of("00"), "green")


class OddsTests(unittest.TestCase):
    """Long-run frequencies against published figures, as a check on the drawing rules."""

    def test_baccarat_outcome_frequencies(self):
        rng = random.Random(2024)
        counts = {"player": 0, "banker": 0, "tie": 0, "dragon7": 0, "panda8": 0}
        coups = 60_000
        # A coup takes at most six cards, so six drawn at random from eight decks stand in for a fresh shoe.
        eight_decks = [Card(rank, suit) for rank in RANKS for suit in SUITS] * 8
        for _ in range(coups):
            coup = baccarat.play_coup(iter(rng.sample(eight_decks, 6)).__next__)
            counts[coup.winner] += 1
            counts["dragon7"] += coup.dragon7
            counts["panda8"] += coup.panda8
        expected = {"banker": 0.4586, "player": 0.4462, "tie": 0.0952, "dragon7": 0.0225, "panda8": 0.0345}
        for key, share in expected.items():
            with self.subTest(outcome=key):
                self.assertAlmostEqual(counts[key] / coups, share, delta=0.006)

    def test_roulette_bets_cover_the_right_number_of_pockets(self):
        wheel = roulette.WHEEL
        for kind, selections, pockets in (("red_black", ("Red", "Black"), 18), ("odd_even", ("Odd", "Even"), 18),
                                          ("low_high", ("Low", "High"), 18), ("dozen", (1, 2, 3), 12),
                                          ("column", (1, 2, 3), 12), ("straight", wheel, 1)):
            for selection in selections:
                cover = sum(roulette.wins(kind, selection, pocket) for pocket in wheel)
                self.assertEqual(cover, pockets, (kind, selection))


if __name__ == "__main__":
    unittest.main()
