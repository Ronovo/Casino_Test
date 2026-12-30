"""Horse racing: bet on as many horses as you like, then watch a race in a season-long championship."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Mapping

from casino.config import HORSES_PATH
from casino.engine.bets import Bet, BetError, Outcome, Spot, format_ratio, settle
from casino.engine.game import Game, Round, TableConfig, check_keys, pay_section
from casino.engine.session import Session
from casino.rules import racing as rules
from casino.rules.racing import HandicapRules, Horse, Model, Record, Season, SeasonRules

BET_NAMES = {"win": "Win", "place": "Place", "show": "Show"}
LONGSHOT_ODDS = 15


@dataclass(frozen=True, kw_only=True)
class Price(Spot):
    """A horse's Win, Place or Show in one race. One with nothing to pay is too likely to be worth a price, and
    takes no bets."""
    horse: Horse
    kind: str


def horse_view(horse: Horse) -> dict[str, Any]:
    return {"key": horse.key, "name": horse.name, "silks": horse.silks}


def standings_view(standings: list[tuple[Horse, Record]]) -> list[dict[str, Any]]:
    return [{**horse_view(horse), **record.as_dict()} for horse, record in standings]


class RaceRound(Round):
    def __init__(self, game: "HorseRacingGame", session: Session, bets: list[tuple[Price, Bet]], season: Season):
        super().__init__(game, session, sum(bet.amount for _, bet in bets))
        result, following = season.run(session.rng)
        position = {run.horse.key: run.position for run in result.runs}

        settlements = []
        for price, bet in bets:
            won = position[price.horse.key] <= rules.BET_PLACES[price.kind]
            settlements.append(settle(session.wallet, bet, Outcome.WIN if won else Outcome.LOSE, price.pays))
            if won:
                session.unlock("Racing_Win")
                if price.kind == "win" and price.pays >= LONGSHOT_ODDS:
                    session.unlock("Racing_Longshot")
        paid = {(price.horse.key, price.kind) for (price, _), s in zip(bets, settlements) if s.outcome is Outcome.WIN}
        if any({(key, kind) for kind in BET_NAMES} <= paid for key, _ in paid):
            session.unlock("Racing_Across")

        winner, second = (next(run for run in result.runs if run.position == place) for place in (1, 2))
        notes = [f"{winner.horse.name} wins by {max(second.lengths, 0.1):.1f} lengths."]
        notes += [f"Stewards: {horse.name} goes from +{old} lb to +{new} lb."
                  for horse, old, new in result.weight_changes]
        self.race = {"season": result.season, "number": result.number, **asdict(result.conditions)}
        self.runners = [{**horse_view(run.horse), "style": run.horse.style, "weight": run.weight,
                         "position": run.position, "time": run.time, "lengths": round(run.lengths, 1)}
                        for run in result.runs]
        self.standings = standings_view(result.standings)
        self.season_over = None
        if result.champion:
            self.season_over = {"season": result.season, "champion": result.champion.name}
            notes.append(f"Season {result.season} is over. {result.champion.name} is the champion!")
            session.unlock("Racing_Season")
        game.save(session, following)
        self.finish(settlements, notes)

    def table_view(self) -> dict[str, Any]:
        return {"race": self.race, "runners": self.runners, "standings": self.standings,
                "season_over": self.season_over}


class HorseRacingGame(Game):
    game_key = "racing"
    display_name = "Horse Racing"
    setting_names = ("season_length", "margin", "points", "model", "handicap")

    def __init__(self, table: TableConfig, horses_path: str | Path = HORSES_PATH):
        super().__init__(table)
        with open(horses_path, encoding="utf-8") as f:
            self.horses = [Horse(**item) for item in json.load(f)]
        if len(self.horses) < 4 or len({horse.key for horse in self.horses}) != len(self.horses):
            raise ValueError("horses.json needs at least four horses with unique keys")
        check_keys("running style in horses.json", {horse.style for horse in self.horses}, rules.STYLES, complete=False)
        settings = table.settings
        for name, kind in (("model", Model), ("handicap", HandicapRules)):
            check_keys(f"{name} setting", settings[name], [field.name for field in fields(kind)])
        self.season_rules = SeasonRules(self.horses, int(settings["season_length"]), tuple(settings["points"]),
                                        Model(**settings["model"]), HandicapRules(**settings["handicap"]))
        self.margin = float(settings["margin"])

    # ------------------------------------------------------------------ season
    def season(self, session: Session) -> Season:
        """The character's saved season, started fresh if there is none or the stable has changed."""
        season = Season.restore(self.season_rules, session.db.load_table_state(session.character.id, self.table.key))
        if season is None:
            season = Season.start(self.season_rules, session.rng)
            self.save(session, season)
        return season

    def save(self, session: Session, season: Season) -> None:
        session.db.save_table_state(session.character.id, self.table.key, season.saved())

    def odds(self, season: Season) -> list[dict[str, float | None]]:
        """The price on offer for each horse and bet in the season's next race."""
        chances = rules.finish_probabilities(season.strengths(), self.season_rules.model.spread)
        return [{kind: rules.offered_odds(chance, self.margin) for kind, chance in runner.items()}
                for runner in chances]

    def prices(self, season: Season) -> dict[str, Price]:
        """The spots on the board for the season's next race, by key."""
        spots = {}
        for horse, offered in zip(self.horses, self.odds(season)):
            for kind, odds in offered.items():
                key = f"{horse.key}:{kind}"
                spots[key] = Price(key, f"{BET_NAMES[kind]} ({horse.name})", odds, self.table.min_bet,
                                   placed=odds is not None, horse=horse, kind=kind)
        return spots

    # ------------------------------------------------------------------ info
    def rules_pages(self) -> list[list[str]]:
        season, hc = self.season_rules, self.season_rules.handicap
        places = ("1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th")
        points = ", ".join(f"{value} for {place}" for value, place in zip(season.points, places))
        return [
            [f"{len(self.horses)} horses race a {season.length}-race season for the racing championship.",
             "Before each race, bet on as many horses as you like, in as many ways as you like:",
             "Win: your horse finishes first.",
             "Place: your horse finishes first or second.",
             "Show: your horse finishes in the first three.",
             "The odds on the board are fixed when you bet. A bet marked '-' is too likely to be worth a price."],
            ["Every horse has a base rating, a preferred trip (sprinter or stayer) and a preferred surface "
             "(firm ground or mud). Each race draws a distance and a going, so the favorite changes.",
             "On the day, each horse runs to its rating plus or minus some luck. The better horse usually wins, "
             "but not always, and the odds are worked out from exactly that mix.",
             "Running style only changes how the race unfolds: front-runners lead early, closers finish fast."],
            [f"Points: {points}.",
             f"The points leader after race {season.length} is champion, and a new season begins.",
             f"Handicapping: after every race the stewards look at each horse's last {hc.window} runs. A horse "
             f"that wins with {hc.hot_wins} or more wins in that span is winning too much and carries "
             f"{hc.penalty_lb} lb more, up to {hc.max_lb} lb. A weighted horse sheds {hc.relief_lb} lb each time "
             "it finishes outside the first three.",
             f"Every pound costs {season.model.weight_cost:g} rating points, so champions get reeled in."],
        ]

    def paytable(self) -> list[dict[str, Any]]:
        return [pay_section("Bets", [["Win", "1st"], ["Place", "1st or 2nd"], ["Show", "1st, 2nd or 3rd"]]),
                pay_section("Odds", [["Set from each horse's real chance", f"less {self.margin:.0%} for the house"],
                                     ["Longest price", format_ratio(rules.ODDS_LADDER[-1])],
                                     ["Shortest price", format_ratio(rules.ODDS_LADDER[0])]])]

    def layout(self) -> dict[str, Any]:
        return {"season_length": self.season_rules.length,
                "bets": [{"key": kind, "name": name} for kind, name in BET_NAMES.items()]}

    def betting_view(self, session: Session) -> dict[str, Any]:
        season = self.season(session)
        prices = self.prices(season).values()
        runners = []
        for horse in self.horses:
            record = season.record(horse)
            runners.append({**horse_view(horse), "style": horse.style, "weight": record.weight,
                            "recent": list(record.recent),
                            "spots": {price.kind: price.view() for price in prices if price.horse is horse}})
        return {"season": season.number, "race": season.race + 1, "champion": season.champion,
                "conditions": asdict(season.conditions), "runners": runners,
                "standings": standings_view(season.standings())}

    # ------------------------------------------------------------------ round
    def start(self, session: Session, data: Mapping[str, Any]) -> RaceRound:
        season = self.season(session)
        prices = self.prices(season)
        for key in data:
            price = prices.get(key)
            if price and not price.placed:
                raise BetError(f"There is no {BET_NAMES[price.kind]} price on {price.horse.name} for this race.")
        stakes = self.read_stakes(data, prices)
        return RaceRound(self, session, [(prices[key], prices[key].bet(amount)) for key, amount in stakes.items()],
                         season)
