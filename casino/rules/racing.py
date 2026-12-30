"""Horse racing maths: how strong a horse is today, exact odds on the finishing order, steward handicapping, and
the season those add up to.

Each horse's run is its strength plus Gumbel-distributed luck. With that noise the finishing order follows the
Plackett-Luce model, so the chance of any horse finishing in the first k places has a closed form and the
odds on the board are exact rather than estimated.
"""
from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, replace
from itertools import permutations
from typing import Any, Mapping, Sequence

GOING = {"Firm": -1.0, "Good": -0.35, "Soft": 0.35, "Heavy": 1.0}
# Furlongs -> how much the trip favors stayers (+) over sprinters (-).
DISTANCES = {5: -1.0, 6: -0.6, 8: 0.0, 10: 0.5, 12: 1.0}
BET_PLACES = {"win": 1, "place": 2, "show": 3}
# How a horse runs its race. It changes nothing but the picture, and the client draws each of these.
STYLES = ("front", "stalker", "closer")
ODDS_LADDER = (0.05, 0.1, 0.2, 0.4, 0.5, 0.6, 0.8, 1, 1.2, 1.4, 1.5, 1.6, 1.8, 2, 2.5, 3, 3.5, 4, 4.5, 5, 6, 7, 8,
               9, 10, 12, 15, 20, 25, 30, 40, 50, 60, 80, 99)
SECONDS_PER_FURLONG = 12.2
SECONDS_PER_LENGTH = 0.17
LENGTHS_PER_POINT = 0.45
MAX_LENGTHS_BEHIND = 25.0
# How many of a horse's latest finishing positions a season remembers.
FORM_LENGTH = 10


@dataclass(frozen=True)
class Horse:
    key: str
    name: str
    rating: float
    # -1 pure sprinter .. +1 pure stayer
    stamina: float
    # -1 needs firm ground .. +1 loves the mud
    mud: float
    style: str
    silks: str


@dataclass(frozen=True)
class Conditions:
    distance: int
    going: str


@dataclass(frozen=True)
class Model:
    # Scale of the luck added to every run. Bigger means more upsets.
    spread: float
    # Rating points gained by a horse perfectly suited to the trip or the ground (and lost by one that isn't).
    aptitude: float
    # Rating points lost per pound of handicap weight.
    weight_cost: float


@dataclass(frozen=True)
class HandicapRules:
    # How many of a horse's latest races the stewards look at.
    window: int
    # A horse that wins with at least this many wins in the window is winning too much.
    hot_wins: int
    penalty_lb: int
    # Weight taken off each time a weighted horse finishes outside the first three.
    relief_lb: int
    max_lb: int


def strength(horse: Horse, conditions: Conditions, weight: int, model: Model) -> float:
    """Today's rating: base ability, adjusted for trip, ground and the weight the horse has to carry."""
    return (horse.rating
            + model.aptitude * horse.stamina * DISTANCES[conditions.distance]
            + model.aptitude * horse.mud * GOING[conditions.going]
            - model.weight_cost * weight)


def win_probabilities(strengths: Sequence[float], spread: float) -> list[float]:
    top = max(strengths)
    weights = [math.exp((value - top) / spread) for value in strengths]
    total = sum(weights)
    return [weight / total for weight in weights]


def finish_probabilities(strengths: Sequence[float], spread: float) -> list[dict[str, float]]:
    """For each runner, the exact chance of finishing 1st ("win"), in the first 2 ("place") and first 3 ("show")."""
    if len(strengths) < 3:
        raise ValueError("A race needs at least three runners")
    win = win_probabilities(strengths, spread)
    chances = [{"win": 0.0, "place": 0.0, "show": 0.0} for _ in strengths]
    for first, second, third in permutations(range(len(strengths)), 3):
        # Each place is won by a runner in proportion to its share of the runners still behind the leaders.
        chance = (win[first] * win[second] / (1 - win[first])
                  * win[third] / (1 - win[first] - win[second]))
        chances[first]["win"] += chance
        for runner in (first, second):
            chances[runner]["place"] += chance
        for runner in (first, second, third):
            chances[runner]["show"] += chance
    return chances


def offered_odds(probability: float, margin: float) -> float | None:
    """The best ladder price that still leaves the house its margin, or None if no price is short enough."""
    fair = (1 - margin) / probability - 1
    prices = [price for price in ODDS_LADDER if price <= fair]
    return prices[-1] if prices else None


def run_race(strengths: Sequence[float], spread: float, rng: random.Random) -> list[float]:
    """One run per horse: strength plus Gumbel luck. The highest score wins."""
    scores = []
    for value in strengths:
        chance = min(max(rng.random(), 1e-12), 1 - 1e-12)
        scores.append(value - spread * math.log(-math.log(chance)))
    return scores


def finishing_order(scores: Sequence[float]) -> list[int]:
    """Runner indexes from first to last."""
    return sorted(range(len(scores)), key=lambda index: -scores[index])


def lengths_behind(scores: Sequence[float]) -> list[float]:
    best = max(scores)
    return [min((best - score) * LENGTHS_PER_POINT, MAX_LENGTHS_BEHIND) for score in scores]


def race_times(scores: Sequence[float], conditions: Conditions) -> list[float]:
    """Finishing time in seconds for each runner. Softer ground runs slower."""
    winner = conditions.distance * SECONDS_PER_FURLONG * (1 + 0.03 * (GOING[conditions.going] + 1))
    return [round(winner + lengths * SECONDS_PER_LENGTH, 2) for lengths in lengths_behind(scores)]


def review_weight(weight: int, recent: Sequence[int], rules: HandicapRules) -> int:
    """A horse's handicap weight after the stewards review its latest finishing positions (newest last)."""
    window = list(recent)[-rules.window:]
    if not window:
        return weight
    if window[-1] == 1 and window.count(1) >= rules.hot_wins:
        return min(rules.max_lb, weight + rules.penalty_lb)
    if window[-1] > 3:
        return max(0, weight - rules.relief_lb)
    return weight


def draw_conditions(rng: random.Random) -> Conditions:
    return Conditions(rng.choice(list(DISTANCES)), rng.choice(list(GOING)))


@dataclass(frozen=True)
class SeasonRules:
    """What a season is run under: the stable, how many races it lasts, the championship points for first place,
    second place and so on, and how runs are modelled and handicapped."""
    horses: Sequence[Horse]
    length: int
    points: Sequence[int]
    model: Model
    handicap: HandicapRules


@dataclass(frozen=True)
class Record:
    """A horse's season so far. `recent` holds its latest finishing positions, newest last."""
    starts: int = 0
    firsts: int = 0
    seconds: int = 0
    thirds: int = 0
    points: int = 0
    weight: int = 0
    recent: tuple[int, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "recent": list(self.recent)}


@dataclass(frozen=True)
class Run:
    """One horse's part in a race. `weight` is what it carried, before the stewards met."""
    horse: Horse
    weight: int
    position: int
    time: float
    lengths: float


@dataclass(frozen=True)
class RaceResult:
    season: int
    number: int
    conditions: Conditions
    # In stable order.
    runs: list[Run]
    # (horse, old weight, new weight) for each horse the stewards re-handicapped.
    weight_changes: list[tuple[Horse, int, int]]
    # The season's table after this race, leader first.
    standings: list[tuple[Horse, Record]]
    # The season's champion, if this race was its last.
    champion: Horse | None


class Season:
    """One racing championship, from its first race to its champion: every horse's record, the weight the stewards
    have put on it, and the conditions of the next race. A season holds no chips and reads no database."""

    def __init__(self, rules: SeasonRules, number: int, conditions: Conditions, champion: str | None = None):
        self.rules = rules
        self.number = number
        # Races run so far.
        self.race = 0
        self.conditions = conditions
        # The name of the horse that won the season before this one.
        self.champion = champion
        self._records = {horse.key: Record() for horse in rules.horses}

    @classmethod
    def start(cls, rules: SeasonRules, rng: random.Random, number: int = 1, champion: str | None = None) -> "Season":
        return cls(rules, number, draw_conditions(rng), champion)

    @classmethod
    def restore(cls, rules: SeasonRules, saved: Mapping[str, Any] | None) -> "Season | None":
        """The season that `saved()` wrote, or None if nothing was saved or the stable has changed since."""
        if saved is None or set(saved["horses"]) != {horse.key for horse in rules.horses}:
            return None
        season = cls(rules, saved["season"], Conditions(**saved["conditions"]), saved["champion"])
        season.race = saved["race"]
        season._records = {key: Record(**{**record, "recent": tuple(record["recent"])})
                           for key, record in saved["horses"].items()}
        return season

    def saved(self) -> dict[str, Any]:
        return {"season": self.number, "race": self.race, "champion": self.champion,
                "conditions": asdict(self.conditions),
                "horses": {key: record.as_dict() for key, record in self._records.items()}}

    def record(self, horse: Horse) -> Record:
        return self._records[horse.key]

    def strengths(self) -> list[float]:
        """How strong each horse is in the next race, in stable order."""
        return [strength(horse, self.conditions, self.record(horse).weight, self.rules.model)
                for horse in self.rules.horses]

    def standings(self) -> list[tuple[Horse, Record]]:
        rows = [(horse, self.record(horse)) for horse in self.rules.horses]
        rows.sort(key=lambda row: (-row[1].points, -row[1].firsts, -row[1].seconds, row[0].name))
        return rows

    def run(self, rng: random.Random) -> tuple[RaceResult, "Season"]:
        """Run the next race, add it to the records and let the stewards re-handicap. Returns the result and the
        season the race after it belongs to: this one, or a new season once this one has its champion."""
        rules = self.rules
        scores = run_race(self.strengths(), rules.model.spread, rng)
        times, behind = race_times(scores, self.conditions), lengths_behind(scores)
        position = {runner: place for place, runner in enumerate(finishing_order(scores), 1)}
        runs = [Run(horse, self.record(horse).weight, position[runner], times[runner], behind[runner])
                for runner, horse in enumerate(rules.horses)]

        changes = []
        for run in runs:
            before, place = self.record(run.horse), run.position
            recent = (*before.recent, place)[-FORM_LENGTH:]
            after = replace(before, starts=before.starts + 1, firsts=before.firsts + (place == 1),
                            seconds=before.seconds + (place == 2), thirds=before.thirds + (place == 3),
                            points=before.points + (rules.points[place - 1] if place <= len(rules.points) else 0),
                            weight=review_weight(before.weight, recent, rules.handicap), recent=recent)
            self._records[run.horse.key] = after
            if after.weight != before.weight:
                changes.append((run.horse, before.weight, after.weight))
        self.race += 1

        result = RaceResult(self.number, self.race, self.conditions, runs, changes, self.standings(), None)
        if self.race < rules.length:
            self.conditions = draw_conditions(rng)
            return result, self
        champion = result.standings[0][0]
        return replace(result, champion=champion), Season.start(rules, rng, self.number + 1, champion.name)
