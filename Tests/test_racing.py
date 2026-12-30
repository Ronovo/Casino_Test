"""Horse racing: the odds maths, bet settlement, the 40-race season and steward handicapping."""
import json
import random
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from casino.config import HORSES_PATH
from casino.engine.bets import BetError
from casino.games.racing import HorseRacingGame
from casino.rules import racing as rules
from casino.rules.racing import Conditions, HandicapRules, Horse, Model, Record, Season
from Tests.helpers import DatabaseTestCase, play, table

STRENGTHS = [88.0, 85.0, 84.0, 82.0, 80.0, 79.0, 77.0, 74.0]
MODEL = Model(spread=5.0, aptitude=4.0, weight_cost=0.5)
HANDICAP = HandicapRules(window=8, hot_wins=2, penalty_lb=6, relief_lb=1, max_lb=30)


class RiggedRandom(random.Random):
    """Hands out scripted values from random() so a chosen horse gets the luck; everything else stays seeded."""

    def __init__(self, seed=0):
        super().__init__(seed)
        self.script = []

    def favor(self, runners, winner, second=None, third=None, fourth=None):
        luck = [0.05] * runners
        for runner, share in ((winner, 1e-9), (second, 1e-7), (third, 1e-5), (fourth, 1e-3)):
            if runner is not None:
                luck[runner] = 1 - share
        self.script += luck

    def random(self):
        return self.script.pop(0) if self.script else super().random()

    def getrandbits(self, k):
        # Defined so choice() and randint() draw bits directly instead of eating the scripted random() values.
        return super().getrandbits(k)


class OddsMathTests(unittest.TestCase):
    def test_probabilities_are_consistent(self):
        chances = rules.finish_probabilities(STRENGTHS, 5.0)
        for kind, total in (("win", 1), ("place", 2), ("show", 3)):
            self.assertAlmostEqual(sum(chance[kind] for chance in chances), total, places=9)
        for chance in chances:
            self.assertLess(chance["win"], chance["place"])
            self.assertLess(chance["place"], chance["show"])
        wins = [chance["win"] for chance in chances]
        self.assertEqual(wins, sorted(wins, reverse=True))

    def test_simulated_races_match_the_exact_probabilities(self):
        rng = random.Random(7)
        races = 40_000
        seen = [{"win": 0, "place": 0, "show": 0} for _ in STRENGTHS]
        for _ in range(races):
            order = rules.finishing_order(rules.run_race(STRENGTHS, 5.0, rng))
            for place, runner in enumerate(order[:3], 1):
                for kind, places in rules.BET_PLACES.items():
                    seen[runner][kind] += place <= places
        for runner, chance in enumerate(rules.finish_probabilities(STRENGTHS, 5.0)):
            for kind in rules.BET_PLACES:
                with self.subTest(runner=runner, kind=kind):
                    self.assertAlmostEqual(seen[runner][kind] / races, chance[kind], delta=0.008)

    def test_equal_horses_have_equal_chances(self):
        for chance in rules.finish_probabilities([80.0] * 8, 5.0):
            self.assertAlmostEqual(chance["win"], 1 / 8)
            self.assertAlmostEqual(chance["place"], 2 / 8)
            self.assertAlmostEqual(chance["show"], 3 / 8)

    def test_no_price_ever_favors_the_player(self):
        for margin in (0.0, 0.15, 0.3):
            for step in range(1, 1000):
                probability = step / 1000
                price = rules.offered_odds(probability, margin)
                if price is None:
                    continue
                with self.subTest(probability=probability, margin=margin):
                    self.assertIn(price, rules.ODDS_LADDER)
                    self.assertLessEqual(probability * (1 + price), 1 - margin + 1e-9)

    def test_near_certainties_are_not_priced_and_longshots_are_capped(self):
        self.assertIsNone(rules.offered_odds(0.9, 0.15))
        self.assertEqual(rules.offered_odds(0.0001, 0.15), 99)
        self.assertEqual(rules.offered_odds(0.5, 0.15), 0.6)

    def test_a_race_needs_three_runners(self):
        with self.assertRaises(ValueError):
            rules.finish_probabilities([80.0, 81.0], 5.0)


class StrengthTests(unittest.TestCase):
    def test_trip_ground_and_weight_move_the_rating(self):
        model = MODEL
        stayer = Horse("s", "Stayer", 80, 1.0, 0.0, "closer", "#000")
        mudder = Horse("m", "Mudder", 80, 0.0, 1.0, "closer", "#000")
        self.assertEqual(rules.strength(stayer, Conditions(8, "Good"), 0, model), 80)
        self.assertGreater(rules.strength(stayer, Conditions(12, "Good"), 0, model),
                           rules.strength(stayer, Conditions(5, "Good"), 0, model))
        self.assertGreater(rules.strength(mudder, Conditions(8, "Heavy"), 0, model),
                           rules.strength(mudder, Conditions(8, "Firm"), 0, model))
        self.assertEqual(rules.strength(stayer, Conditions(8, "Good"), 10, model),
                         rules.strength(stayer, Conditions(8, "Good"), 0, model) - 10 * model.weight_cost)

    def test_times_follow_the_finishing_order(self):
        scores = rules.run_race(STRENGTHS, 5.0, random.Random(3))
        times = rules.race_times(scores, Conditions(8, "Good"))
        order = rules.finishing_order(scores)
        self.assertEqual([times[runner] for runner in order], sorted(times))
        self.assertEqual(rules.lengths_behind(scores)[order[0]], 0)
        self.assertGreater(rules.race_times(scores, Conditions(8, "Heavy"))[0], times[0])


class HandicapRuleTests(unittest.TestCase):
    RULES = HANDICAP

    def test_a_first_win_is_free(self):
        self.assertEqual(rules.review_weight(0, [1], self.RULES), 0)
        self.assertEqual(rules.review_weight(0, [4, 2, 5, 3, 6, 7, 2, 1], self.RULES), 0)

    def test_winning_again_inside_the_window_is_too_much(self):
        self.assertEqual(rules.review_weight(0, [1, 1], self.RULES), 6)
        self.assertEqual(rules.review_weight(6, [1, 4, 5, 2, 3, 6, 7, 1], self.RULES), 12)

    def test_only_the_review_window_counts(self):
        self.assertEqual(rules.review_weight(6, [1, 4, 5, 2, 3, 6, 7, 8, 1], self.RULES), 6)

    def test_weight_goes_on_for_winning_not_for_having_won(self):
        # Two recent wins, but today's second place is not a reason to add more.
        self.assertEqual(rules.review_weight(6, [1, 1, 2], self.RULES), 6)

    def test_weight_comes_off_one_unplaced_run_at_a_time_but_never_below_zero(self):
        self.assertEqual(rules.review_weight(6, [1, 1, 4], self.RULES), 5)
        self.assertEqual(rules.review_weight(6, [1, 1, 3], self.RULES), 6)
        self.assertEqual(rules.review_weight(0, [5, 6, 7], self.RULES), 0)

    def test_weight_is_capped(self):
        self.assertEqual(rules.review_weight(28, [1, 1, 1, 1], self.RULES), 30)
        self.assertEqual(rules.review_weight(30, [1, 1, 1, 1], self.RULES), 30)

    def test_no_runs_no_change(self):
        self.assertEqual(rules.review_weight(4, [], self.RULES), 4)


class SeasonTests(unittest.TestCase):
    """A season on its own: no table, no bets and no database."""

    def setUp(self):
        self.rules = HorseRacingGame(table("09_horse_racing.json")).season_rules
        self.horses = self.rules.horses
        self.rng = RiggedRandom(1)

    def season(self, **rules_changed):
        return Season(replace(self.rules, **rules_changed), 1, Conditions(8, "Good"))

    def race(self, season, *placed):
        self.rng.favor(len(self.horses), *placed)
        return season.run(self.rng)

    def table(self, season):
        return [horse.name for horse, _ in season.standings()]

    def test_a_season_starts_level(self):
        season = Season.start(self.rules, self.rng)
        self.assertEqual((season.number, season.race, season.champion), (1, 0, None))
        self.assertIn(season.conditions.distance, rules.DISTANCES)
        self.assertIn(season.conditions.going, rules.GOING)
        self.assertTrue(all(season.record(horse) == Record() for horse in self.horses))
        self.assertEqual(self.table(season), sorted(horse.name for horse in self.horses))

    def test_a_race_goes_into_the_records(self):
        season = self.season()
        result, following = self.race(season, 4, 1, 0, 7)
        self.assertIs(following, season)
        self.assertEqual((result.season, result.number, result.conditions), (1, 1, Conditions(8, "Good")))
        self.assertEqual(season.race, 1)
        self.assertEqual([run.horse for run in result.runs], list(self.horses))
        self.assertEqual(sorted(run.position for run in result.runs), list(range(1, 9)))
        self.assertEqual([result.runs[runner].position for runner in (4, 1, 0, 7)], [1, 2, 3, 4])
        self.assertEqual(season.record(self.horses[4]), Record(starts=1, firsts=1, points=10, recent=(1,)))
        self.assertEqual(season.record(self.horses[1]), Record(starts=1, seconds=1, points=5, recent=(2,)))
        self.assertEqual(season.record(self.horses[0]), Record(starts=1, thirds=1, points=3, recent=(3,)))
        self.assertEqual(season.record(self.horses[7]), Record(starts=1, points=1, recent=(4,)))
        last = next(run for run in result.runs if run.position == 8)
        self.assertEqual(season.record(last.horse), Record(starts=1, recent=(8,)))
        self.assertEqual(result.standings, season.standings())
        self.assertEqual([horse for horse, _ in result.standings[:4]], [self.horses[runner] for runner in (4, 1, 0, 7)])
        self.assertIsNone(result.champion)

    def test_a_run_tells_how_far_behind_the_winner_each_horse_finished(self):
        result, _ = self.race(self.season(), 4, 1, 0)
        by_place = sorted(result.runs, key=lambda run: run.position)
        self.assertEqual(by_place[0].lengths, 0)
        self.assertEqual([run.lengths for run in by_place], sorted(run.lengths for run in by_place))
        self.assertEqual([run.time for run in by_place], sorted(run.time for run in by_place))

    def test_the_next_race_gets_new_conditions(self):
        season = self.season()
        seen = set()
        for _ in range(30):
            self.race(season, 0)
            seen.add(season.conditions)
        self.assertGreater(len(seen), 5)
        self.assertTrue(all(c.distance in rules.DISTANCES and c.going in rules.GOING for c in seen))

    def test_level_on_points_the_horse_with_more_wins_leads(self):
        season = self.season()
        self.race(season, 7, 6, 0)
        self.race(season, 0, 6, 1)
        outsider, runner_up = season.record(self.horses[7]), season.record(self.horses[6])
        self.assertEqual((outsider.points, outsider.firsts), (10, 1))
        self.assertEqual((runner_up.points, runner_up.firsts, runner_up.seconds), (10, 0, 2))
        table = self.table(season)
        self.assertLess(table.index(self.horses[7].name), table.index(self.horses[6].name))

    def test_level_on_points_and_wins_the_horse_with_more_seconds_leads(self):
        season = self.season()
        self.race(season, 0, 7, 6, 1)
        self.race(season, 0, 1, 2, 6)
        self.race(season, 0, 1, 2, 6)
        once_second, often_placed = season.record(self.horses[7]), season.record(self.horses[6])
        self.assertEqual((once_second.points, once_second.seconds), (5, 1))
        self.assertEqual((often_placed.points, often_placed.seconds), (5, 0))
        self.assertLess(self.horses[6].name, self.horses[7].name)
        table = self.table(season)
        self.assertLess(table.index(self.horses[7].name), table.index(self.horses[6].name))

    def test_level_on_everything_the_table_goes_by_name(self):
        season = self.season()
        self.race(season, 0, 1, 2)
        self.race(season, 1, 0, 2)
        self.assertEqual(replace(season.record(self.horses[0]), recent=()),
                         replace(season.record(self.horses[1]), recent=()))
        self.assertEqual(self.table(season)[:2], sorted(horse.name for horse in self.horses[:2]))

    def test_the_stewards_weigh_down_a_repeat_winner_and_its_next_race_feels_it(self):
        season = self.season()
        first, _ = self.race(season, 0)
        second, _ = self.race(season, 0)
        favorite = self.horses[0]
        self.assertEqual((first.weight_changes, second.weight_changes), ([], [(favorite, 0, 6)]))
        self.assertEqual(season.record(favorite).weight, 6)
        level = Season(self.rules, 1, season.conditions)
        self.assertAlmostEqual(level.strengths()[0] - season.strengths()[0], 6 * self.rules.model.weight_cost)
        self.assertEqual(season.strengths()[1:], level.strengths()[1:])
        third, _ = self.race(season, 1)
        self.assertEqual((third.runs[0].weight, third.runs[1].weight), (6, 0))

    def test_a_season_remembers_only_a_horses_latest_form(self):
        season = self.season()
        placed = []
        for race in range(rules.FORM_LENGTH + 3):
            result, _ = self.race(season, race % 8)
            placed.append(result.runs[0].position)
        self.assertEqual(season.record(self.horses[0]).starts, rules.FORM_LENGTH + 3)
        self.assertEqual(season.record(self.horses[0]).recent, tuple(placed[-rules.FORM_LENGTH:]))

    def test_the_last_race_crowns_the_leader_and_a_new_season_follows(self):
        season = self.season(length=3)
        for _ in range(2):
            result, following = self.race(season, 4)
            self.assertIsNone(result.champion)
            self.assertIs(following, season)
        result, following = self.race(season, 4)
        self.assertEqual(result.champion, self.horses[4])
        self.assertEqual((result.season, result.number, season.race), (1, 3, 3))
        self.assertEqual(result.standings[0], (self.horses[4], season.record(self.horses[4])))
        self.assertEqual(season.record(self.horses[4]).firsts, 3)

        self.assertIsNot(following, season)
        self.assertEqual((following.number, following.race, following.champion), (2, 0, self.horses[4].name))
        self.assertTrue(all(following.record(horse) == Record() for horse in self.horses))
        self.assertIn(following.conditions.distance, rules.DISTANCES)

    def test_a_saved_season_comes_back_as_it_was(self):
        season = self.season()
        self.race(season, 0)
        self.race(season, 0, 3, 5)
        saved = json.loads(json.dumps(season.saved()))
        again = Season.restore(self.rules, saved)
        self.assertEqual((again.number, again.race, again.champion, again.conditions),
                         (season.number, season.race, season.champion, season.conditions))
        self.assertEqual(again.standings(), season.standings())
        self.assertEqual(again.strengths(), season.strengths())
        self.assertEqual(again.saved(), saved)
        self.assertEqual(again.run(random.Random(3))[0], season.run(random.Random(3))[0])

    def test_a_reigning_champion_is_saved_with_the_season(self):
        _, following = self.race(self.season(length=1), 2)
        again = Season.restore(self.rules, json.loads(json.dumps(following.saved())))
        self.assertEqual((again.number, again.champion), (2, self.horses[2].name))

    def test_nothing_saved_or_another_stable_is_no_season(self):
        self.assertIsNone(Season.restore(self.rules, None))
        saved = self.season().saved()
        newcomer = replace(self.horses[0], key="newcomer")
        self.assertIsNone(Season.restore(replace(self.rules, horses=[newcomer, *self.horses[1:]]), saved))
        self.assertIsNone(Season.restore(replace(self.rules, horses=self.horses[1:]), saved))
        self.assertIsNotNone(Season.restore(replace(self.rules, horses=self.horses[::-1]), saved))


class RacingGameTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.game = HorseRacingGame(table("09_horse_racing.json"))
        self.keys = [horse.key for horse in self.game.horses]

    def session(self, credits=10_000, name="Punter"):
        return self.make_session(credits=credits, rng=RiggedRandom(1), name=name)

    def spot(self, horse, kind):
        return f"{self.keys[horse]}:{kind}"

    def price(self, session, horse, kind):
        return self.game.odds(self.game.season(session))[horse][kind]

    def stabled(self, horses):
        """The racing game with these horses in its stable file."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "horses.json"
            path.write_text(json.dumps(horses), encoding="utf-8")
            return HorseRacingGame(table("09_horse_racing.json"), path)

    def test_race_card_lists_every_horse_with_prices(self):
        card = self.game.betting_view(self.session())
        self.assertEqual((card["season"], card["race"]), (1, 1))
        self.assertEqual(len(card["runners"]), 8)
        self.assertIn(card["conditions"]["distance"], rules.DISTANCES)
        self.assertIn(card["conditions"]["going"], rules.GOING)
        for runner in card["runners"]:
            self.assertEqual(list(runner["spots"]), ["win", "place", "show"])
            win = runner["spots"]["win"]
            self.assertEqual((win["key"], win["placed"]), (f"{runner['key']}:win", True))
            self.assertRegex(win["pays"], r"^\d+:\d+$")
            self.assertEqual(runner["weight"], 0)
        self.assertEqual(self.game.layout()["bets"], [{"key": "win", "name": "Win"}, {"key": "place", "name": "Place"},
                                                      {"key": "show", "name": "Show"}])

    def test_many_bets_on_many_horses_settle_independently(self):
        session = self.session()
        prices = {(horse, kind): self.price(session, horse, kind) for horse in range(8) for kind in rules.BET_PLACES}
        bets = {self.spot(horse, kind): 10 for (horse, kind), price in prices.items() if price is not None}
        self.assertGreaterEqual(len(bets), 20)
        session.rng.favor(8, winner=5, second=2, third=7)
        current = play(self.game, session, bets)

        self.assertEqual([r["position"] for r in current.runners if r["key"] in
                          (self.keys[5], self.keys[2], self.keys[7])], [2, 1, 3])
        expected = 10_000
        for (horse, kind), price in prices.items():
            if price is None:
                continue
            expected -= 10
            finished = {5: 1, 2: 2, 7: 3}.get(horse, 9)
            if finished <= rules.BET_PLACES[kind]:
                expected += 10 + int(10 * price)
        self.assertEqual(session.wallet.total, expected)
        self.assertEqual(len(current.settlements), len(bets))
        self.assertTrue({"Racing_Win", "Racing_Across"} <= self.unlocked(session))

    def test_place_and_show_pay_for_second_and_third(self):
        session = self.session()
        place, show = self.price(session, 3, "place"), self.price(session, 6, "show")
        session.rng.favor(8, winner=0, second=3, third=6)
        play(self.game, session, {self.spot(3, "win"): 20, self.spot(3, "place"): 20, self.spot(6, "show"): 20,
                                  self.spot(6, "place"): 20})
        self.assertEqual(session.wallet.total, 10_000 - 80 + (20 + int(20 * place)) + (20 + int(20 * show)))

    def test_longshot_win_pays_the_price_on_the_board(self):
        session = self.session()
        price = self.price(session, 7, "win")
        self.assertGreaterEqual(price, 15)
        session.rng.favor(8, winner=7)
        play(self.game, session, {self.spot(7, "win"): 100})
        self.assertEqual(session.wallet.total, 10_000 + 100 * price)
        self.assertIn("Racing_Longshot", self.unlocked(session))

    def test_a_spot_takes_the_table_maximum_and_no_more(self):
        session = self.session(credits=100_000)
        session.rng.favor(8, winner=1)
        with self.assertRaisesRegex(BetError, r"Win \(Midnight Ledger\): the maximum stake is 5,000 cr"):
            self.game.start(session, {self.spot(0, "win"): 5001})
        current = play(self.game, session, {self.spot(0, "win"): 5000})
        self.assertEqual([(s.bet.amount, s.bet.label) for s in current.settlements],
                         [(5000, f"Win ({self.game.horses[0].name})")])

    def test_bad_bets_are_refused_and_cost_nothing(self):
        session = self.session(credits=100)
        unpriced = next(((horse, kind) for horse in range(8) for kind in rules.BET_PLACES
                         if self.price(session, horse, kind) is None), None)
        bad = [{}, {"bets": [{"horse": self.keys[0], "kind": "win", "amount": 5}]}, {"pegasus:win": 5},
               {self.spot(0, "exacta"): 5}, {self.keys[0]: 5}, {self.spot(0, "win"): [5]},
               {self.spot(0, "win"): 0}, {self.spot(0, "win"): -5}, {self.spot(0, "win"): 2.5},
               {self.spot(0, "win"): 5001}, {self.spot(0, "win"): 60, self.spot(1, "win"): 60}]
        if unpriced:
            bad.append({self.spot(*unpriced): 5})
        for bets in bad:
            with self.subTest(bets=bets), self.assertRaises(BetError):
                self.game.start(session, bets)
        self.assertEqual(session.wallet.total, 100)
        self.assertEqual(self.game.season(session).race, 0)

    def test_a_bet_the_board_does_not_price_is_refused(self):
        lopsided = replace(self.game.table, settings={**self.game.table.settings,
                                                      "model": {"spread": 1.0, "aptitude": 0.0, "weight_cost": 0.5}})
        game = HorseRacingGame(lopsided)
        session = self.session()
        self.assertIsNone(game.odds(game.season(session))[0]["show"])
        show = game.betting_view(session)["runners"][0]["spots"]["show"]
        self.assertEqual((show["pays"], show["placed"]), (None, False))
        with self.assertRaisesRegex(BetError, "There is no Show price on Midnight Ledger for this race."):
            game.start(session, {self.spot(0, "show"): 5})

    def test_results_update_the_standings(self):
        session = self.session()
        session.rng.favor(8, winner=4, second=1, third=0)
        current = play(self.game, session, {self.spot(4, "win"): 5})
        standings = current.view()["standings"]
        self.assertEqual([row["key"] for row in standings[:3]], [self.keys[4], self.keys[1], self.keys[0]])
        self.assertEqual([row["points"] for row in standings[:4]], [10, 5, 3, 1])
        self.assertEqual(sum(row["starts"] for row in standings), 8)
        self.assertEqual(standings[0]["recent"], [1])
        self.assertEqual(self.game.betting_view(session)["race"], 2)

    def test_season_survives_a_new_session(self):
        session = self.session()
        session.rng.favor(8, winner=4)
        play(self.game, session, {self.spot(4, "win"): 5})
        again = type(session)(self.db, session.character, session.wallet, rng=RiggedRandom(9))
        card = HorseRacingGame(table("09_horse_racing.json")).betting_view(again)
        self.assertEqual(card["race"], 2)
        self.assertEqual(card["standings"][0]["key"], self.keys[4])

    def test_a_changed_stable_starts_a_fresh_season(self):
        session = self.session()
        session.rng.favor(8, winner=4)
        play(self.game, session, {self.spot(4, "win"): 5})
        self.assertEqual(self.game.season(session).race, 1)
        stable = json.loads(Path(HORSES_PATH).read_text(encoding="utf-8"))
        stable[0]["key"] = "newcomer"
        changed = self.stabled(stable)
        fresh = changed.season(session)
        self.assertEqual((fresh.number, fresh.race), (1, 0))
        card = changed.betting_view(session)
        self.assertEqual((card["race"], card["runners"][0]["key"]), (1, "newcomer"))

    def test_the_stable_needs_four_horses_with_unique_keys(self):
        horse = {"key": "a", "name": "A", "rating": 80, "stamina": 0, "mud": 0, "style": "front", "silks": "#000"}
        for stable in ([horse] * 3, [horse] * 4):
            with self.subTest(horses=len(stable)), self.assertRaises(ValueError):
                self.stabled(stable)

    def test_a_horse_must_run_in_a_style_the_client_can_draw(self):
        stable = [{"key": key, "name": key.upper(), "rating": 80, "stamina": 0, "mud": 0, "style": style, "silks": "#000"}
                  for key, style in (("a", "front"), ("b", "stalker"), ("c", "closer"), ("d", "sprinter"))]
        with self.assertRaisesRegex(ValueError, "unknown running style in horses.json 'sprinter'"):
            self.stabled(stable)
        stable[3]["style"] = "closer"
        self.assertEqual(len(self.stabled(stable).horses), 4)

    def test_a_horse_that_keeps_winning_is_weighted_down_and_its_odds_lengthen(self):
        session = self.session()
        favorite = 0
        for race in range(1, 7):
            session.rng.favor(8, winner=favorite)
            current = play(self.game, session, {self.spot(favorite, "win"): 1})
            weight = self.game.season(session).record(self.game.horses[favorite]).weight
            # The first win is free; every win after it adds weight.
            self.assertEqual(weight, (race - 1) * 6)
        self.assertIn("Stewards: Midnight Ledger goes from +24 lb to +30 lb.", current.notes)

        season = self.game.season(session)
        level = Season(self.game.season_rules, season.number, season.conditions)
        self.assertGreater(self.game.odds(season)[favorite]["win"], self.game.odds(level)[favorite]["win"])

    def test_forty_races_crown_a_champion_and_start_a_new_season(self):
        session = self.session()
        results = []
        for race in range(1, 41):
            card = self.game.betting_view(session)
            self.assertEqual((card["season"], card["race"]), (1, race))
            current = play(self.game, session, {self.spot(race % 8, "win"): 1})
            results.append(current)
            self.assertEqual(current.season_over is not None, race == 40)

        final = results[-1].view()
        champion = final["standings"][0]
        self.assertEqual(final["season_over"], {"season": 1, "champion": champion["name"]})
        self.assertTrue(all(row["starts"] == 40 for row in final["standings"]))
        self.assertEqual(sum(row["points"] for row in final["standings"]), 40 * (10 + 5 + 3 + 1))
        self.assertEqual(sum(row["firsts"] for row in final["standings"]), 40)
        self.assertEqual(max(row["points"] for row in final["standings"]), champion["points"])
        self.assertIn("Racing_Season", self.unlocked(session))

        card = self.game.betting_view(session)
        self.assertEqual((card["season"], card["race"], card["champion"]), (2, 1, champion["name"]))
        self.assertTrue(all(row["starts"] == 0 and row["weight"] == 0 and row["points"] == 0
                            for row in card["standings"]))
        self.assertEqual(self.db.get_stats(session.character.id)["racing"]["wins"]
                         + self.db.get_stats(session.character.id)["racing"]["losses"], 40)


class SeasonBalanceTests(unittest.TestCase):
    """Seasons simulated straight from the rules, with no database, to judge the handicapping as a whole."""

    def seasons(self, handicap, count=200):
        season_rules = replace(HorseRacingGame(table("09_horse_racing.json")).season_rules, handicap=handicap)
        rng = random.Random(11)
        wins = {horse.key: 0 for horse in season_rules.horses}
        titles = dict(wins)
        most_in_a_season = []
        season = Season.start(season_rules, rng)
        for _ in range(count):
            for _ in range(season_rules.length):
                result, season = season.run(rng)
            for horse, record in result.standings:
                wins[horse.key] += record.firsts
            titles[result.champion.key] += 1
            most_in_a_season.append(max(record.firsts for _, record in result.standings))
        return wins, titles, most_in_a_season, count

    def test_handicapping_reins_in_the_best_horse_without_making_ability_irrelevant(self):
        free_wins, free_titles, free_most, count = self.seasons(replace(HANDICAP, penalty_lb=0, relief_lb=0))
        wins, titles, most, _ = self.seasons(HANDICAP)
        best, worst = "midnight_ledger", "slow_clap"
        races = count * 40

        self.assertGreater(free_wins[best] / races, 0.30)
        self.assertLess(wins[best] / races, 0.23)
        self.assertGreater(free_titles[best] / count, 0.90)
        self.assertLess(titles[best] / count, 0.80)
        self.assertLess(sum(most) / count, sum(free_most) / count - 3)
        self.assertGreater(wins[best], wins[worst] * 2)
        self.assertGreater(wins[worst], free_wins[worst])
        self.assertGreater(sum(1 for key in titles if titles[key]), sum(1 for key in free_titles if free_titles[key]))

    def test_the_house_keeps_an_edge_on_every_kind_of_bet(self):
        game = HorseRacingGame(table("09_horse_racing.json"))
        model = game.season_rules.model
        rng = random.Random(5)
        staked = {kind: 0 for kind in rules.BET_PLACES}
        returned = dict(staked)
        for _ in range(4000):
            conditions = Conditions(rng.choice(list(rules.DISTANCES)), rng.choice(list(rules.GOING)))
            weights = [rng.choice([0, 0, 4, 8, 12]) for _ in game.horses]
            strengths = [rules.strength(horse, conditions, weight, model)
                         for horse, weight in zip(game.horses, weights)]
            chances = rules.finish_probabilities(strengths, model.spread)
            order = rules.finishing_order(rules.run_race(strengths, model.spread, rng))
            for place, runner in enumerate(order, 1):
                for kind, places in rules.BET_PLACES.items():
                    price = rules.offered_odds(chances[runner][kind], game.margin)
                    if price is None:
                        continue
                    staked[kind] += 100
                    if place <= places:
                        returned[kind] += 100 + int(100 * price)
        for kind in rules.BET_PLACES:
            with self.subTest(kind=kind):
                edge = 1 - returned[kind] / staked[kind]
                self.assertGreater(edge, 0.10)
                self.assertLess(edge, 0.35)


if __name__ == "__main__":
    unittest.main()
