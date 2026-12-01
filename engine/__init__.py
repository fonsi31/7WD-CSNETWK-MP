"""
engine - just the pure game logic for 7WD (no sockets, logging, or I/O stuff here).

session.py only interacts with the engine through whatever is exported below. you can run the
self-tests from the project root one module at a time like this:
    python -m engine.cards   (works for: rng, tableau, trade, rules, scoring too)
if you need to regenerate cards.json from the spreadsheet, just run:
    python -m engine.make_cards Card_Database_7WD.xlsx
"""

from .cards import load_cards, load_boards, load_decks
from .rng import ring_order, assign_boards, select_guilds
from .rules import (
    IllegalAction, deal, new_state, start_age, legal_actions, affordable,
    can_build_stage, make_announce, apply, end_turn, discard_last_card,
    pass_target, shields, resolve_military,
)
from .scoring import score, score_all, rank_seats, winners
from .trade import plan_payment, trade_prices

__all__ = [
    "load_cards", "load_boards", "load_decks", "ring_order", "assign_boards",
    "select_guilds", "IllegalAction", "deal", "new_state", "start_age",
    "legal_actions", "affordable", "can_build_stage", "make_announce", "apply",
    "end_turn", "discard_last_card", "pass_target", "shields", "resolve_military",
    "score", "score_all", "rank_seats", "winners", "plan_payment", "trade_prices",
]