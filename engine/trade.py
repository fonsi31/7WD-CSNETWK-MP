"""
engine/trade.py - can a seat pay for something, and what is the cheapest way? (Section 7.9)

Pure functions over the game state. A "cost" is {"coins": int, "resources": {RES: n}}.
Own production is used first; any shortfall is bought from the left/right neighbor
at 2 coins/unit (1 with a trading discount). Only a neighbor's sellable production
(brown/grey cards and the board's starting resource) can be bought.
Run the self-test from the project root:  python -m engine.trade
"""

from itertools import product

from constants import RESOURCES, TRADE_BASE_PRICE, TRADE_DISCOUNT_PRICE
from . import cards, tableau


def _to_vector(need):
    """Convert {resource: n} to a tuple of counts ordered by constants.RESOURCES."""
    return tuple(need.get(resource, 0) for resource in RESOURCES)


def _from_vector(vector):
    """Convert a count tuple back to a {resource: n} dict, dropping zeros."""
    return {r: n for r, n in zip(RESOURCES, vector) if n}


def _reduce(vector, option):
    """Subtract one production alternative from a need vector (never below 0)."""
    counts = list(vector)
    for resource, amount in option.items():
        index = RESOURCES.index(resource)
        counts[index] = max(0, counts[index] - amount)
    return tuple(counts)


def remaining_needs(producer_list, need):
    """Return every need vector still unmet after assigning each producer an alternative."""
    states = {_to_vector(need)}
    for options in producer_list:
        states = {_reduce(state, option) for state in states for option in options}
    return states


def can_cover(producer_list, need):
    """True if the producers can supply `need` all at once."""
    if not need:
        return True
    return (0,) * len(RESOURCES) in remaining_needs(producer_list, need)


def trade_prices(state, seat):
    """Return {"LEFT": {res: price}, "RIGHT": {res: price}} for seat as the buyer."""
    prices = {side: {r: TRADE_BASE_PRICE for r in RESOURCES}
              for side in (cards.LEFT, cards.RIGHT)}
    for effect in tableau.iter_effects(state, seat):
        if effect["type"] != "discount":
            continue
        sides = (cards.LEFT, cards.RIGHT) if effect["direction"] == "BOTH" \
            else (effect["direction"],)
        for side in sides:
            for resource in effect["resources"]:
                prices[side][resource] = TRADE_DISCOUNT_PRICE
    return prices


def _cheapest_split(remaining, left_producers, right_producers, prices):
    """Cheapest way to buy the `remaining` vector from the two neighbors, or None.

    Returns (total_cost, left_need, right_need). Ties prefer the left neighbor.
    """
    ranges = [range(n, -1, -1) for n in remaining]
    best = None
    for from_left in product(*ranges):
        left = {r: n for r, n in zip(RESOURCES, from_left) if n}
        right = {r: need - n for r, need, n in zip(RESOURCES, remaining, from_left)
                 if need - n}
        cost = sum(prices[cards.LEFT][r] * n for r, n in left.items()) + \
            sum(prices[cards.RIGHT][r] * n for r, n in right.items())
        if best is not None and cost >= best[0]:
            continue
        if can_cover(left_producers, left) and can_cover(right_producers, right):
            best = (cost, left, right)
    return best


def _neighbor_producers(state, seat):
    """Return (left_producers, right_producers): what each neighbor can sell."""
    left, right = tableau.neighbors(state, seat)
    return ([] if left is None else tableau.producers(state, left, True),
            [] if right is None else tableau.producers(state, right, True))


def plan_payment(state, seat, cost, allow_trade=True):
    """Cheapest payment for `cost`, or None if seat cannot pay it.

    Returns {"bank": coins to the bank, "left": coins to the left neighbor,
    "right": coins to the right neighbor, "buy_left": {res: n}, "buy_right": {res: n}}.
    With allow_trade=False only own production counts.
    """
    coins = state["seats"][seat]["coins"]
    if cost["coins"] > coins:
        return None
    options = remaining_needs(tableau.producers(state, seat), cost["resources"])
    zero = (0,) * len(RESOURCES)
    if zero in options:
        return {"bank": cost["coins"], "left": 0, "right": 0, "buy_left": {}, "buy_right": {}}
    if not allow_trade:
        return None
    left_prod, right_prod = _neighbor_producers(state, seat)
    prices = trade_prices(state, seat)
    best = None
    for remaining in sorted(options):
        found = _cheapest_split(remaining, left_prod, right_prod, prices)
        if found and (best is None or found[0] < best[0]):
            best = found
    if best is None or cost["coins"] + best[0] > coins:
        return None
    return _payment_dict(cost["coins"], best[1], best[2], prices)


def _payment_dict(bank, buy_left, buy_right, prices):
    """Assemble the plan_payment result from the units bought on each side."""
    return {"bank": bank,
            "left": sum(prices[cards.LEFT][r] * n for r, n in buy_left.items()),
            "right": sum(prices[cards.RIGHT][r] * n for r, n in buy_right.items()),
            "buy_left": buy_left, "buy_right": buy_right}


if __name__ == "__main__":
    def make(boards, coins=10):
        """Build a minimal ring state; boards = [(name, built_cards)]."""
        seats = [{"board": b, "side": "A", "coins": coins, "built": list(c),
                  "stages_built": 0, "military_tokens": []} for b, c in boards]
        return {"k": len(seats), "live": [True] * len(seats), "seats": seats}

    def cost(coins=0, **res):
        """Shorthand for a cost dict."""
        return {"coins": coins, "resources": {k.upper(): v for k, v in res.items()}}

    s = make([("Gizah", []), ("Olympia", ["Clay Pit"]), ("Rhodos", ["Lumber Yard"])])
    free = plan_payment(s, 0, cost())
    assert free == {"bank": 0, "left": 0, "right": 0, "buy_left": {}, "buy_right": {}}
    assert plan_payment(s, 0, cost(stone=1), allow_trade=False)["bank"] == 0
    assert plan_payment(s, 0, cost(wood=1), allow_trade=False) is None
    # Seat 0: left = seat 2 (Rhodos, ORE + Lumber Yard), right = seat 1 (Olympia: WOOD, Clay Pit)
    plan = plan_payment(s, 0, cost(wood=2))
    assert plan["left"] + plan["right"] == 4 and plan["buy_left"] == {"WOOD": 1}
    assert plan["buy_right"] == {"WOOD": 1}
    # a discount halves one side; the cheaper side is preferred
    s["seats"][0]["built"] = ["West Trading Post"]
    plan = plan_payment(s, 0, cost(wood=1))
    assert plan["left"] == 1 and plan["right"] == 0 and plan["buy_left"] == {"WOOD": 1}
    # a choice producer sells only one of its resources
    s["seats"][1]["built"] = ["Clay Pit"]
    s["seats"][2]["built"] = []
    s["seats"][0]["built"] = []
    both = plan_payment(s, 0, cost(ore=1, clay=1))
    assert both is not None and both["left"] + both["right"] == 4
    s2 = make([("Gizah", []), ("Gizah", ["Clay Pit"]), ("Gizah", [])])
    assert plan_payment(s2, 0, cost(ore=1, clay=1)) is None
    # Caravansery and Forum production is not for sale
    s3 = make([("Gizah", []), ("Gizah", ["Caravansery"]), ("Gizah", [])])
    assert plan_payment(s3, 0, cost(wood=1)) is None
    # not enough coins
    s4 = make([("Gizah", []), ("Olympia", []), ("Olympia", [])], coins=1)
    assert plan_payment(s4, 0, cost(wood=1)) is None
    assert plan_payment(s4, 0, cost(coins=2)) is None
    # printed coin cost plus trade must fit in the purse
    s5 = make([("Gizah", []), ("Olympia", []), ("Olympia", [])], coins=2)
    assert plan_payment(s5, 0, cost(coins=1, wood=1)) is None
    assert plan_payment(s5, 0, cost(wood=1))["left"] + plan_payment(s5, 0, cost(wood=1))["right"] == 2
    print("trade.py: all tests passed")
