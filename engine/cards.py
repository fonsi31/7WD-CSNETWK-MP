"""
engine/cards.py - loads up engine/cards.json (which gets generated from Card_Database_7WD.xlsx).

this is purely for data access—no sockets or randomness here. the loaded dicts are shared and cached,
so make sure callers treat them as read-only.
you can run the self-test from the project root with:  python -m engine.cards
"""

import json
import os
from functools import lru_cache

from constants import AGES, MIN_PLAYERS, MAX_PLAYERS, RESOURCES

CARDS_PATH = os.path.join(os.path.dirname(__file__), "cards.json")

# card colors, spelled the exact same way as in the spreadsheet
BROWN = "Brown"
GREY = "Grey"
BLUE = "Blue"
YELLOW = "Yellow"
GREEN = "Green"
RED = "Red"
PURPLE = "Purple"

# science symbols sent over the wire ("ANY" means player's choice / wildcard)
COMPASS = "COMPASS"
TABLET = "TABLET"
GEAR = "GEAR"
SCIENCE_ANY = "ANY"
SCIENCE_SYMBOLS = (COMPASS, TABLET, GEAR)

# scopes used for per_count effects and checking neighbors
LEFT = "LEFT"
RIGHT = "RIGHT"
SELF = "SELF"

# we only play wonder boards on side A
BOARD_SIDE = "A"


@lru_cache(maxsize=1)
def _load():
    """loads cards.json just once and caches it."""
    with open(CARDS_PATH, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_cards():
    """returns {card_id: card info}, where card_id matches the exact name in the spreadsheet."""
    return _load()["cards"]


def load_boards():
    """returns {board name: {"A": {start, stages}, "B": {...}}}."""
    return _load()["boards"]


def load_decks():
    """returns {age: [(card_id, count_for_each_k)]} keeping the spreadsheet's original order."""
    decks = _load()["decks"]
    return {int(age): [(row["card"], {int(k): n for k, n in row["counts"].items()})
                       for row in rows]
            for age, rows in decks.items()}


def guild_names():
    """returns the ten guild card_ids in the same order as the spreadsheet."""
    return list(_load()["guilds"])


def board_names():
    """returns the seven wonder board names in spreadsheet order."""
    return list(load_boards().keys())


def get_card(card_id):
    """grabs the card info for card_id, or returns None if it's not found."""
    return load_cards().get(card_id) if isinstance(card_id, str) else None


def board_side(name, side):
    """returns {start, stages} for a specific side of a given board."""
    return load_boards()[name][side]


if __name__ == "__main__":
    cards, boards = load_cards(), load_boards()
    assert len(cards) == 75 and len(boards) == 7 and len(guild_names()) == 10
    assert set(load_decks()) == set(AGES)
    for age, rows in load_decks().items():
        assert all(name in cards for name, _ in rows)
        for players in range(MIN_PLAYERS, MAX_PLAYERS + 1):
            base = sum(counts[players] for _, counts in rows)
            extra = players + 2 if age == 3 else 0
            assert base + extra == 7 * players, (age, players)
    for card in cards.values():
        assert all(n in cards for n in card["chain_from"] + card["chain_to"])
        assert all(r in RESOURCES for r in card["cost"]["resources"])
    assert cards["Glassworks"]["ages"] == [1, 2]
    assert get_card("Nope") is None and get_card(None) is None
    for board in boards.values():
        assert board[BOARD_SIDE]["start"] in RESOURCES
        assert len(board[BOARD_SIDE]["stages"]) == 3
    print("cards.py: all tests passed")