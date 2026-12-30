"""EZ Baccarat: commission-free Punto Banco with Dragon 7 and Panda 8 bonus bets."""
from __future__ import annotations

from typing import Any, Mapping

from casino.engine.bets import BetError, Outcome, Settlement, Spot, by_key, settle
from casino.engine.cards import cards_view
from casino.engine.game import Game, Round, TableConfig, pay_rows, pay_section
from casino.engine.session import Session
from casino.rules import baccarat as rules

BET_TYPES = (("player", "Player"), ("banker", "Banker"), ("tie", "Tie"),
             ("dragon7", "Dragon 7 bonus"), ("panda8", "Panda 8 bonus"))
MAIN_BETS = ("player", "banker", "tie")
WIN_ACHIEVEMENTS = {"player": "Baccarat_Win", "banker": "Baccarat_Win", "tie": "Baccarat_Tie",
                    "dragon7": "Baccarat_Dragon7", "panda8": "Baccarat_Panda8"}
WINNER_NOTES = {"player": "Player wins!", "banker": "Banker wins!", "tie": "It's a tie!"}


class BaccaratRound(Round):
    def __init__(self, game: "BaccaratGame", session: Session, stakes: dict[str, int]):
        super().__init__(game, session, sum(stakes.values()))
        self.stakes = stakes
        shoe = session.new_shoe(game.decks)
        self.coup = rules.play_coup(shoe.draw)
        settlements = [self._settle(spot) for spot in game.spots.values() if spot.key in stakes]
        self.finish(settlements, [*self.coup.log, WINNER_NOTES[self.coup.winner]])

    def _settle(self, spot: Spot) -> Settlement:
        outcome = rules.bet_outcome(spot.key, self.coup)
        if outcome is Outcome.WIN:
            self.session.unlock(WIN_ACHIEVEMENTS[spot.key])
        return settle(self.session.wallet, spot.bet(self.stakes[spot.key]), outcome, spot.pays)

    def table_view(self) -> dict[str, Any]:
        coup = self.coup
        return {"player": {"cards": cards_view(coup.player), "total": coup.player_total},
                "banker": {"cards": cards_view(coup.banker), "total": coup.banker_total},
                "winner": coup.winner, "stakes": self.stakes}


class BaccaratGame(Game):
    game_key = "baccarat"
    display_name = "Baccarat"
    setting_names = ("decks",)
    payout_names = tuple(key for key, _ in BET_TYPES)

    def __init__(self, table: TableConfig):
        super().__init__(table)
        self.decks = int(table.settings["decks"])
        self.spots = by_key(Spot(key, label, table.paytable[key], table.min_bet if key in MAIN_BETS else 1)
                            for key, label in BET_TYPES)

    def rules_pages(self) -> list[list[str]]:
        return [
            ["Baccarat is James Bond's favorite game, and one of the easiest to play.",
             "Two hands are dealt, Player and Banker. You bet on which hand will be closer to 9, or on a tie.",
             "Aces count 1, cards 2-9 count their number, and 10s and face cards count 0.",
             "Only the last digit of a total counts: 7 + 6 = 13, which is worth 3.",
             f"The shoe holds {self.decks} decks and is reshuffled every round."],
            ["You don't make any decisions after betting. The dealer follows fixed drawing rules:",
             "A two-card 8 or 9 is a natural. If either hand has one, nobody draws.",
             "Player draws a third card on 0-5 and stands on 6-7.",
             "Banker draws based on its total and the Player's third card (standard tableau).",
             "Player and Banker bets push on a tie."],
            ["Bonus bets need a Player or Banker bet on the same coup.",
             "Dragon 7: the Banker wins with a three-card 7.",
             "Panda 8: the Player wins with a three-card 8.",
             "EZ rule: when the Banker wins with a three-card 7, Banker bets push instead of paying."],
        ]

    def paytable(self) -> list[dict[str, Any]]:
        pay = self.table.paytable
        return [pay_section(None, pay_rows((label, pay[key]) for key, label in BET_TYPES))]

    def start(self, session: Session, data: Mapping[str, Any]) -> BaccaratRound:
        stakes = self.read_stakes(data)
        if stakes.keys() & {"dragon7", "panda8"} and not stakes.keys() & {"player", "banker"}:
            raise BetError("Bonus bets need a Player or Banker bet too.")
        return BaccaratRound(self, session, stakes)
