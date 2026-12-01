"""
engine/tableau.py - read-only helpers for checking a seat's board: neighbors, effects, and shields.

seats use ring positions 0..k-1 (NOT peer_ids). left = seat - 1, right = seat + 1
(mod k), skipping over any dead seats. nothing in here mutates the game state.
run the self-test from the project root with:  python -m engine.tableau
"""

from . import cards



def neighbors(state, seat):
    """gives back (left_seat, right_seat) while skipping dead seats, or None if nobody's there.

    if there are only two live seats left, that single opponent counts as the left neighbor and
    the right neighbor is None so nothing gets double-counted.
    """
    k = state["k"]
    found = []
    for step in (-1, 1):
        other = None
        for distance in range(1, k):
            candidate = (seat + step * distance) % k
            if state["live"][candidate]:
                other = candidate
                break
        found.append(other)
    left, right = found
    return (left, None) if left == right else (left, right)


def neighbor(state, seat, side):
    """returns whichever seat is on the given side ('LEFT' or 'RIGHT') of this seat, or None."""
    left, right = neighbors(state, seat)
    return left if side == cards.LEFT else right


def built_cards(state, seat):
    """grabs the full card info dicts for everything this seat has built so far."""
    return [cards.load_cards()[name] for name in state["seats"][seat]["built"]]


def built_stages(state, seat):
    """grabs the stage dicts (cost and effects) for all the wonder stages this seat has finished."""
    info = state["seats"][seat]
    side = cards.board_side(info["board"], info["side"])
    return side["stages"][:info["stages_built"]]


def board_start(state, seat):
    """gets the starting resource printed on this seat's wonder board."""
    info = state["seats"][seat]
    return cards.board_side(info["board"], info["side"])["start"]


def iter_effects(state, seat):
    """yields every single effect from this seat's built cards and completed wonder stages."""
    for card in built_cards(state, seat):
        yield from card["effects"]
    for stage in built_stages(state, seat):
        yield from stage["effects"]


def count_one(state, seat, effect):
    """counts whatever a per_count effect is looking for on just ONE seat's board."""
    what = effect["what"]
    if what == "STAGE":
        return state["seats"][seat]["stages_built"]
    if what == "DEFEAT":
        return sum(1 for t in state["seats"][seat]["military_tokens"] if t < 0)
    return sum(1 for c in built_cards(state, seat) if c["color"] in effect["colors"])


def count_matching(state, seat, effect):
    """counts what a per_count effect matches across every scope it targets for this seat."""
    total = 0
    for scope in effect["scope"]:
        target = seat if scope == cards.SELF else neighbor(state, seat, scope)
        if target is not None:
            total += count_one(state, target, effect)
    return total


def shields(state, seat):
    """adds up all the military shields across this seat's built cards and wonder stages."""
    return sum(e["amount"] for e in iter_effects(state, seat) if e["type"] == "shields")


def producers(state, seat, sellable_only=False):
    """returns this seat's resource production as a list of producers.

    each producer is a list of alternatives, where each alternative is {resource: amount}.
    a fixed producer just has one option, while a choice producer (like "1 of: Ore, Clay")
    has a few. setting sellable_only=True filters out Caravansery, Forum, and wonder-stage production.
    """
    result = [[{board_start(state, seat): 1}]]
    for effect in iter_effects(state, seat):
        if effect["type"] != "produce":
            continue
        if sellable_only and not effect["sellable"]:
            continue
        result.append(effect["options"])
    return result


if __name__ == "__main__":
    def make(live, k=4):
        """spins up a minimal fake game state for testing."""
        seats = [{"board": "Gizah", "side": "A", "coins": 3, "built": [],
                  "stages_built": 0, "military_tokens": []} for _ in range(k)]
        return {"k": k, "live": live, "seats": seats}

    s = make([True] * 4)
    assert neighbors(s, 0) == (3, 1) and neighbors(s, 2) == (1, 3)
    s["live"][1] = False
    assert neighbors(s, 0) == (3, 2) and neighbors(s, 2) == (0, 3)
    s["live"][2] = False
    assert neighbors(s, 0) == (3, None) and neighbors(s, 3) == (0, None)
    s["live"][3] = False
    assert neighbors(s, 0) == (None, None)

    s = make([True] * 3, 3)
    s["seats"][0]["built"] = ["Lumber Yard", "Clay Pit", "Barracks", "Stockade"]
    s["seats"][0]["stages_built"] = 1
    assert shields(s, 0) == 2 and board_start(s, 0) == "STONE"
    prods = producers(s, 0)
    assert [{"STONE": 1}] in prods and [{"ORE": 1}, {"CLAY": 1}] in prods
    s["seats"][1]["built"] = ["Caravansery", "Quarry"]
    assert len(producers(s, 1)) == 3 and len(producers(s, 1, True)) == 2
    s["seats"][2]["military_tokens"] = [1, -1, -1, 3]
    assert count_one(s, 2, {"what": "DEFEAT"}) == 2
    eff = {"what": "CARD", "colors": ["Red"], "scope": ["SELF", "RIGHT"]}
    assert count_matching(s, 0, eff) == 2
    print("tableau.py: all tests passed")