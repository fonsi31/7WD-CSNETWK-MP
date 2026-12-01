"""
engine/scoring.py - calculates end-of-game scores across the seven categories from Section 7.11.

score() gives back the exact same dict on every peer for a given state, which is what
SCORE_REPORT cross-checking depends on. pure functions only here.
run the self-test from the project root with:  python -m engine.scoring
"""

from itertools import product

from . import cards, tableau

COINS_PER_VP = 3               # treasury: 1 VP for every 3 coins, rounded down
SCIENCE_SET_BONUS = 7          # 7 bonus VP for each full Compass+Tablet+Gear set

CATEGORY_OF_COLOR = {cards.BLUE: "civilian", cards.YELLOW: "commercial",
                     cards.PURPLE: "guilds"}
CATEGORIES = ("military", "treasury", "wonder", "civilian",
              "scientific", "commercial", "guilds")


def _effect_vp(state, seat, effect):
    """returns how many victory points an effect is worth right now (0 if it doesn't give VP)."""
    if effect["type"] == "vp":
        return effect["amount"]
    if effect["type"] == "per_count" and effect["vp"]:
        return effect["vp"] * tableau.count_matching(state, seat, effect)
    return 0


def _science_points(compass, tablet, gear):
    """Section 7.11: squares each symbol count and adds the bonus for every complete set."""
    return compass ** 2 + tablet ** 2 + gear ** 2 + SCIENCE_SET_BONUS * min(compass, tablet, gear)


def scientific(state, seat):
    """calculates the science score while assigning any wildcard symbols to maximize the total."""
    counts = {symbol: 0 for symbol in cards.SCIENCE_SYMBOLS}
    wildcards = 0
    for effect in tableau.iter_effects(state, seat):
        if effect["type"] != "science":
            continue
        if effect["symbol"] == cards.SCIENCE_ANY:
            wildcards += 1
        else:
            counts[effect["symbol"]] += 1
    best = 0
    for extra in product(range(wildcards + 1), repeat=2):
        if sum(extra) > wildcards:
            continue
        spare = wildcards - sum(extra)
        points = _science_points(counts[cards.COMPASS] + extra[0],
                                 counts[cards.TABLET] + extra[1],
                                 counts[cards.GEAR] + spare)
        best = max(best, points)
    return best


def _card_vp_by_category(state, seat):
    """adds up card VPs grouped by category (civilian, commercial, and guilds) for a seat."""
    totals = {"civilian": 0, "commercial": 0, "guilds": 0}
    for card in tableau.built_cards(state, seat):
        category = CATEGORY_OF_COLOR.get(card["color"])
        if category:
            totals[category] += sum(_effect_vp(state, seat, e) for e in card["effects"])
    return totals


def score(state, seat):
    """returns a seat's score breakdown across all seven categories plus their "total"."""
    info = state["seats"][seat]
    by_card = _card_vp_by_category(state, seat)
    result = {
        "military": sum(info["military_tokens"]),
        "treasury": info["coins"] // COINS_PER_VP,
        "wonder": sum(_effect_vp(state, seat, e)
                      for stage in tableau.built_stages(state, seat)
                      for e in stage["effects"]),
        "civilian": by_card["civilian"],
        "scientific": scientific(state, seat),
        "commercial": by_card["commercial"],
        "guilds": by_card["guilds"],
    }
    result["total"] = sum(result[name] for name in CATEGORIES)
    return result


def score_all(state):
    """returns score(state, seat) for every seat in the game, indexed by seat."""
    return [score(state, seat) for seat in range(state["k"])]


def rank_seats(state, scores):
    """sorts seats from best to worst: total VP, then coins, then lowest seat index (for display only)."""
    return sorted(range(state["k"]),
                  key=lambda s: (-scores[s]["total"], -state["seats"][s]["coins"], s))


def winners(state, scores):
    """finds the seat(s) tied for first on (total VP, coins); multiple seats means a shared victory."""
    def key(seat):
        """tie-breaker key: checks total VP first, then remaining coins."""
        return (scores[seat]["total"], state["seats"][seat]["coins"])
    best = max(key(seat) for seat in range(state["k"]))
    return [seat for seat in range(state["k"]) if key(seat) == best]


if __name__ == "__main__":
    def make(built, coins=0, stages=None, tokens=None):
        """builds a barebones fake ring state using Gizah boards; built[i] holds seat i's cards."""
        stages, tokens = stages or {}, tokens or {}
        seats = [{"board": "Gizah", "side": "A", "coins": coins.get(i, 0) if isinstance(coins, dict) else coins,
                  "built": built[i], "stages_built": stages.get(i, 0),
                  "military_tokens": tokens.get(i, [])} for i in range(len(built))]
        return {"k": len(seats), "live": [True] * len(seats), "seats": seats}

    assert _science_points(2, 1, 1) == 13 and _science_points(3, 0, 0) == 9
    sci = lambda cards_built: scientific(make([cards_built, [], []]), 0)
    assert sci(["Apothecary", "Scriptorium", "Workshop"]) == 3 + 7
    assert sci(["Apothecary", "Dispensary"]) == 4
    assert sci(["Scientists Guild", "Apothecary", "Scriptorium"]) == 10  # wildcard becomes Gear: 1+1+1 + 7
    assert sci(["Scientists Guild"]) == 1
    assert sci(["Scientists Guild", "Apothecary", "Dispensary", "Observatory"]) == 13
    assert sci([]) == 0

    state = make(
        [["Altar", "Pawnshop", "Lumber Yard", "Ore Vein", "Haven"],
         ["Workers Guild", "Strategists Guild"],
         ["Stone Pit"]],
        coins={0: 7, 1: 7, 2: 1}, stages={0: 2},
        tokens={0: [1, -1, 3], 1: [-1, -1]})
    mine = score(state, 0)
    assert mine == {"military": 3, "treasury": 2, "wonder": 8, "civilian": 5,
                    "scientific": 0, "commercial": 2, "guilds": 0, "total": 20}, mine
    # seat 1's neighbors are seat 0 (left) and seat 2 (right)
    # Workers: brown cards on neighbors = 2 + 1 = 3; Strategists: defeat tokens = 1 (seat 0) + 0 (seat 2)
    other = score(state, 1)
    assert other["guilds"] == 3 + 1 and other["military"] == -2 and other["treasury"] == 2
    assert other["total"] == 4 - 2 + 2
    assert score_all(state)[0] == mine and len(score_all(state)) == 3

    scores = score_all(state)
    assert rank_seats(state, scores)[0] == 0 and winners(state, scores) == [0]
    tie = [dict(scores[0]), dict(scores[1]), dict(scores[2])]
    tie[1]["total"] = tie[0]["total"]
    assert winners(state, tie) == [0, 1]            # same total and same coins: shared win
    state["seats"][1]["coins"] = 9
    assert winners(state, tie) == [1] and rank_seats(state, tie)[0] == 1
    print("scoring.py: all tests passed")