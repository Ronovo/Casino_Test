"""Player accounts: the shared sign-up and login code, with the characters each account owns."""
from __future__ import annotations

from ronovo_portfolio_auth import accounts
from ronovo_portfolio_auth.accounts import Account, AccountError

from casino.config import DIFFICULTIES, load_starting_chips
from casino.engine.bets import is_whole
from casino.engine.db import Character, Database, DuplicateCharacter

MAX_CHARACTER_NAME = 30
MAX_CHARACTERS = 8


class Accounts(accounts.Accounts):
    def __init__(self, db: Database):
        super().__init__(db.connect)
        self.db = db

    def create_character(self, account: Account, name: object, difficulty: object) -> Character:
        if not isinstance(name, str) or not name.strip():
            raise AccountError("Give your character a name.")
        name = " ".join(name.split())
        if len(name) > MAX_CHARACTER_NAME:
            raise AccountError(f"Please keep names to {MAX_CHARACTER_NAME} characters or fewer.")
        if difficulty not in DIFFICULTIES:
            raise AccountError("Pick a difficulty.")
        if len(self.db.list_characters(account.id)) >= MAX_CHARACTERS:
            raise AccountError(f"An account can hold {MAX_CHARACTERS} characters.")
        try:
            return self.db.create_character(name, difficulty, load_starting_chips(difficulty), account.id)
        except DuplicateCharacter:
            raise AccountError(f"'{name}' is already taken. Try another name.") from None

    def character(self, account: Account, character_id: object) -> Character | None:
        """One of the account's characters, or None when it has none with that id."""
        if not is_whole(character_id):
            return None
        return next((c for c in self.db.list_characters(account.id) if c.id == character_id), None)
