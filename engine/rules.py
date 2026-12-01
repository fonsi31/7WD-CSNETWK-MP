"""
engine/rules.py - handles dealing, legal moves, applying ACTION_ANNOUNCEs, and military (Sections 7.7-7.10).

all pure functions here: same state + same input = exact same output on every peer. the only
randomness comes from rng.py via our shared seed.

here is the turn lifecycle for the session layer (call these in this exact order on every peer):
    start_age(state, age)                      # once at the start of each Age
    apply(state, seat, announce)               # once per seat, in whatever order they arrive
    end_turn(state)                            # once ALL seats' announces have been applied
    discard_last_card(state, seat)             # after turn 6, to toss the unplayed card
    resolve_military(state, age)               # at the very end of each Age

apply() checks an announce against the START-of-turn board and handles payment right away,
but the card or stage isn't actually placed—and coin gains (like Tavern, Vineyard, or trade income)—aren't
credited until end_turn(). that way every announce gets judged on the exact same board state,
so network arrival order never changes the outcome.
run the self-test from the project root with:  python -m engine.rules
"""

from constants import (
    ACTION_BUILD, ACTION_DISCARD, ACTION_WONDER_STAGE, ACTIONS, AGES, CARDS_PER_HAND,
    DISCARD_COINS, MAX_PLAYERS, MILITARY_LOSS_VP, MILITARY_WIN_VP, MIN_PLAYERS,
    PASS_DIRECTION, PASS_LEFT, STARTING_COINS,
)
from . import cards, rng, tableau, trade

PENDING_CARD = "CARD"
PENDING_STAGE = "STAGE"
PENDING_DISCARD = "DISCARD"


class IllegalAction(ValueError):
    """thrown by apply() whenever an ACTION_ANNOUNCE breaks the rules (maps to a protocol error)."""


# ---------------------------------------------------------------
# setup and dealing (Section 7.6-7.7, Decisions 12-15)
# ---------------------------------------------------------------

def build_deck(age, k, guilds=None):
    """Decision 12: puts together the ordered, unshuffled deck for one Age (tacks on guilds in Age III)."""
    deck = []
    for card_id, counts in cards.load_decks()[age]:
        deck.extend([card_id] * counts[k])
    if age == 3:
        deck.extend(guilds or [])
    return deck


def deal(seed, age, k):
    """Decisions 13-14: shuffles the Age deck and splits it into k hands (where index = seat)."""
    if age not in AGES or not MIN_PLAYERS <= k <= MAX_PLAYERS:
        raise ValueError(f"cannot deal age={age} k={k}")
    guilds = rng.select_guilds(seed, k) if age == 3 else None
    deck = build_deck(age, k, guilds)
    rng.age_stream(seed, age).shuffle(deck)
    return [deck[CARDS_PER_HAND * i:CARDS_PER_HAND * (i + 1)] for i in range(k)]


def new_state(seats):
    """sets up a fresh shared game state. expects seats[i] = {"peer_id", "board", "side"} for seat i."""
    k = len(seats)
    return {
        "k": k,
        "seat_of": {s["peer_id"]: i for i, s in enumerate(seats)},
        "peer_at": [s["peer_id"] for s in seats],
        "live": [True] * k,
        "seats": [{"board": s["board"], "side": s.get("side", cards.BOARD_SIDE),
                   "coins": STARTING_COINS, "built": [], "stages_built": 0,
                   "military_tokens": [], "pending_coins": 0, "pending": []}
                  for s in seats],
        "age": 1, "turn": 1, "discard_pile_count": 0,
    }


def start_age(state, age):
    """kicks off an Age by setting the Age number and resetting the turn counter back to 1."""
    state["age"] = age
    state["turn"] = 1


def pass_target(state, seat, age):
    """finds which seat gets this seat's hand next (the closest live neighbor in PASS_DIRECTION)."""
    side = cards.LEFT if PASS_DIRECTION[age] == PASS_LEFT else cards.RIGHT
    return tableau.neighbor(state, seat, side)


# ---------------------------------------------------------------
# affordability and legal moves (Section 7.8-7.9)
# ---------------------------------------------------------------

def is_chain_free(state, seat, card_id):
    """returns True if this seat already built a prerequisite card that chains into card_id."""
    card = cards.get_card(card_id)
    built = state["seats"][seat]["built"]
    return card is not None and any(name in built for name in card["chain_from"])


def affordable(state, seat, card_id, allow_trade=False):
    """returns True if seat can BUILD card_id (meaning it isn't built yet, and it's either chain-free or payable).

    when allow_trade=False, only the seat's own coins and production count (since the session layer
    doesn't do trading yet, it shouldn't suggest a build that requires buying from neighbors).
    """
    card = cards.get_card(card_id)
    if card is None or card_id in state["seats"][seat]["built"]:
        return False
    if is_chain_free(state, seat, card_id):
        return True
    return trade.plan_payment(state, seat, card["cost"], allow_trade) is not None


def next_stage(state, seat):
    """gets the next wonder stage this seat can build ({cost, effects}), or None if they finished them all."""
    info = state["seats"][seat]
    stages = cards.board_side(info["board"], info["side"])["stages"]
    return stages[info["stages_built"]] if info["stages_built"] < len(stages) else None


def _stage_cost(stage):
    """wraps a wonder stage's resource cost into the standard cost-dict format that trade.py expects."""
    return {"coins": 0, "resources": stage["cost"]}


def can_build_stage(state, seat, allow_trade=False):
    """returns True if this seat still has a wonder stage left and can actually afford it."""
    stage = next_stage(state, seat)
    if stage is None:
        return False
    return trade.plan_payment(state, seat, _stage_cost(stage), allow_trade) is not None


def legal_actions(state, seat, hand, allow_trade=False):
    """builds a list of (card_id, action) pairs that seat is allowed to play from `hand`, keeping hand order."""
    stage_ok = can_build_stage(state, seat, allow_trade)
    actions = []
    for card_id in dict.fromkeys(hand):
        if cards.get_card(card_id) is None:
            continue
        if affordable(state, seat, card_id, allow_trade):
            actions.append((card_id, ACTION_BUILD))
        if stage_ok:
            actions.append((card_id, ACTION_WONDER_STAGE))
        actions.append((card_id, ACTION_DISCARD))
    return actions


def make_announce(state, seat, card_id, action, allow_trade=False):
    """creates the engine fields for an ACTION_ANNOUNCE: {"action", "card_id", "cost_paid"}.

    cost_paid looks like {"bank": coins to bank, "left": coins to left neighbor,
    "right": coins to right neighbor}; everything is zero if it's a free chain build.
    """
    zero = {"bank": 0, "left": 0, "right": 0}
    announce = {"action": action, "card_id": card_id, "cost_paid": zero}
    if action == ACTION_DISCARD:
        return announce
    if action == ACTION_BUILD and is_chain_free(state, seat, card_id):
        return announce
    cost = _action_cost(state, seat, card_id, action)
    plan = trade.plan_payment(state, seat, cost, allow_trade)
    if plan is None:
        raise IllegalAction(f"seat {seat} cannot pay for {action} {card_id}")
    announce["cost_paid"] = {k: plan[k] for k in zero}
    return announce


def _action_cost(state, seat, card_id, action):
    """gets the cost dict for either a BUILD (the card's printed cost) or a WONDER_STAGE (next stage's cost)."""
    if action == ACTION_BUILD:
        return cards.load_cards()[card_id]["cost"]
    stage = next_stage(state, seat)
    if stage is None:
        raise IllegalAction("no wonder stage left to build")
    return _stage_cost(stage)


# ---------------------------------------------------------------
# applying ACTION_ANNOUNCE (Section 7.8)
# ---------------------------------------------------------------

def _parse_announce(announce):
    """checks the structure of an announce and returns (action, card_id, cost_paid or None)."""
    if not isinstance(announce, dict):
        raise IllegalAction("announce must be an object")
    action = announce.get("action")
    if action not in ACTIONS:
        raise IllegalAction(f"bad action: {action!r}")
    card_id = announce.get("card_id")
    if action == ACTION_BUILD and cards.get_card(card_id) is None:
        raise IllegalAction(f"unknown card: {card_id!r}")
    return action, card_id, _parse_cost_paid(announce.get("cost_paid"))


def _parse_cost_paid(raw):
    """extracts (bank, left, right) as non-negative ints, or returns None if cost_paid wasn't provided."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise IllegalAction("cost_paid must be an object")
    values = []
    for key in ("bank", "left", "right"):
        value = raw.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise IllegalAction(f"bad cost_paid.{key}: {value!r}")
        values.append(value)
    return tuple(values)


def _check_payment(state, seat, cost, paid):
    """makes sure the announced payment matches the cheapest valid plan and returns {bank, left, right}."""
    plan = trade.plan_payment(state, seat, cost, allow_trade=True)
    if plan is None:
        raise IllegalAction("seat cannot afford this")
    if paid is None:
        return {k: plan[k] for k in ("bank", "left", "right")}
    bank, left, right = paid
    if bank != cost["coins"]:
        raise IllegalAction("bank payment must equal the printed coin cost")
    if left + right < plan["left"] + plan["right"]:
        raise IllegalAction("trade payment is below the cheapest valid purchase")
    if bank + left + right > state["seats"][seat]["coins"]:
        raise IllegalAction("payment exceeds the seat's coins")
    return {"bank": bank, "left": left, "right": right}


def _pay(state, seat, payment):
    """takes the coins out of seat's purse right away, while queuing neighbor trade income for end_turn()."""
    left, right = tableau.neighbors(state, seat)
    targets = ((payment["left"], left), (payment["right"], right))
    if any(amount and other is None for amount, other in targets):
        raise IllegalAction("paying a neighbor that does not exist")
    for amount, other in targets:
        if amount:
            state["seats"][other]["pending_coins"] += amount
    state["seats"][seat]["coins"] -= payment["bank"] + payment["left"] + payment["right"]


def _require_idle(state, seat):
    """makes sure a seat only gets to make one move per turn."""
    if state["seats"][seat]["pending"]:
        raise IllegalAction("seat already acted this turn")


def _apply_build(state, seat, card_id, paid):
    """BUILD: free if chained, otherwise charges the printed cost; card gets placed in end_turn()."""
    info = state["seats"][seat]
    if card_id in info["built"]:
        raise IllegalAction(f"{card_id} is already built")
    if is_chain_free(state, seat, card_id):
        if paid is not None and any(paid):
            raise IllegalAction("a chain build must have an all-zero cost_paid")
    else:
        _pay(state, seat, _check_payment(state, seat, cards.load_cards()[card_id]["cost"], paid))
    info["pending"].append({"kind": PENDING_CARD, "id": card_id})


def _apply_stage(state, seat, card_id, paid):
    """WONDER_STAGE: charges the next stage's cost and queues it to be marked built in end_turn()."""
    stage = next_stage(state, seat)
    if stage is None:
        raise IllegalAction("no wonder stage left to build")
    _pay(state, seat, _check_payment(state, seat, _stage_cost(stage), paid))
    info = state["seats"][seat]
    info["pending"].append({"kind": PENDING_STAGE, "index": info["stages_built"]})


def _apply_discard(state, seat, card_id, paid):
    """DISCARD: tosses the card into the discard pile and gives the seat DISCARD_COINS."""
    if paid is not None and any(paid):
        raise IllegalAction("a discard cannot pay anything")
    state["seats"][seat]["coins"] += DISCARD_COINS
    state["discard_pile_count"] += 1
    state["seats"][seat]["pending"].append({"kind": PENDING_DISCARD})


def apply(state, seat, announce):
    """applies one ACTION_ANNOUNCE payload for `seat`. raises IllegalAction (without mutating state) if invalid."""
    action, card_id, paid = _parse_announce(announce)
    _require_idle(state, seat)
    handler = {ACTION_BUILD: _apply_build, ACTION_WONDER_STAGE: _apply_stage,
               ACTION_DISCARD: _apply_discard}[action]
    handler(state, seat, card_id, paid)


def discard_last_card(state, seat):
    """handles the turn 6 leftover: dumps the unplayed 7th card into the discard pile for zero coins."""
    state["discard_pile_count"] += 1


# ---------------------------------------------------------------
# end of turn: placing cards and crediting deferred coins
# ---------------------------------------------------------------

def _place_pending(info):
    """moves this turn's pending card or wonder stage onto the seat's actual board."""
    for entry in info["pending"]:
        if entry["kind"] == PENDING_CARD:
            info["built"].append(entry["id"])
        elif entry["kind"] == PENDING_STAGE:
            info["stages_built"] += 1


def _pending_effects(state, seat):
    """yields the effects of whatever this seat just placed, in placement order."""
    info = state["seats"][seat]
    side = cards.board_side(info["board"], info["side"])
    for entry in info["pending"]:
        if entry["kind"] == PENDING_CARD:
            yield from cards.load_cards()[entry["id"]]["effects"]
        elif entry["kind"] == PENDING_STAGE:
            yield from side["stages"][entry["index"]]["effects"]


def _coin_gain(state, seat, effect):
    """calculates how many coins an effect pays out right now (0 if it's not a coin effect)."""
    if effect["type"] == "coins":
        return effect["amount"]
    if effect["type"] == "per_count" and effect["coins"]:
        return effect["coins"] * tableau.count_matching(state, seat, effect)
    return 0


def end_turn(state):
    """drops everyone's card/stage onto the board simultaneously, pays out coin gains and trade income, and bumps the turn."""
    for info in state["seats"]:
        _place_pending(info)
    gains = [sum(_coin_gain(state, i, e) for e in _pending_effects(state, i))
             for i in range(state["k"])]
    for info, gain in zip(state["seats"], gains):
        info["coins"] += gain + info["pending_coins"]
        info["pending_coins"] = 0
        info["pending"] = []
    state["turn"] += 1


# ---------------------------------------------------------------
# military (Section 7.10, Decision 16)
# ---------------------------------------------------------------

def shields(state, seat):
    """totals up all the shields this seat has collected across the game so far (Decision 16)."""
    return tableau.shields(state, seat)


def resolve_military(state, age):
    """compares shields against both live neighbors and hands out conflict tokens.

    returns {"shields": [cumulative shields per seat], "tokens": [new tokens per seat]}.
    disconnected/dead seats sit this out and don't get any tokens.
    """
    strength = [shields(state, i) for i in range(state["k"])]
    new_tokens = [[] for _ in range(state["k"])]
    for seat in range(state["k"]):
        if not state["live"][seat]:
            continue
        for other in tableau.neighbors(state, seat):
            if other is None or strength[seat] == strength[other]:
                continue
            new_tokens[seat].append(
                MILITARY_WIN_VP[age] if strength[seat] > strength[other] else MILITARY_LOSS_VP)
    for info, tokens in zip(state["seats"], new_tokens):
        info["military_tokens"].extend(tokens)
    return {"shields": strength, "tokens": new_tokens}


if __name__ == "__main__":
    import copy

    from . import scoring

    def fresh(boards=("Gizah", "Olympia", "Rhodos"), built=None, coins=None):
        """spins up a quick test state; `built` and `coins` let us override specific seats."""
        state = new_state([{"peer_id": i + 1, "board": b, "side": "A"}
                           for i, b in enumerate(boards)])
        for seat, names in (built or {}).items():
            state["seats"][seat]["built"] = list(names)
        for seat, amount in (coins or {}).items():
            state["seats"][seat]["coins"] = amount
        return state

    def expect_illegal(state, seat, announce):
        """makes sure apply() rejects a bad announce and doesn't mutate the state at all."""
        before = copy.deepcopy(state)
        try:
            apply(state, seat, announce)
        except IllegalAction:
            assert state == before, "a rejected announce must not change the state"
            return
        raise AssertionError(f"accepted illegal announce {announce}")

    def test_dealing():
        """checks that deals are deterministic and use every single card in the deck once."""
        seed = bytes(range(32))
        for players in range(MIN_PLAYERS, MAX_PLAYERS + 1):
            for age in AGES:
                hands = deal(seed, age, players)
                assert hands == deal(seed, age, players)
                assert len(hands) == players and all(len(h) == 7 for h in hands)
                guilds = rng.select_guilds(seed, players) if age == 3 else None
                flat = [c for h in hands for c in h]
                assert sorted(flat) == sorted(build_deck(age, players, guilds))
        assert deal(seed, 1, 3) != deal(bytes(32), 1, 3)
        assert [len(h) for h in deal(seed, 3, 4)] == [7] * 4

    def test_build_rules():
        """tests free, paid, chained, duplicate, and malformed build moves."""
        s = fresh()
        apply(s, 0, {"action": "BUILD", "card_id": "Lumber Yard"})
        assert s["seats"][0]["built"] == [] and s["seats"][0]["coins"] == 3   # gets placed in end_turn
        expect_illegal(s, 0, {"action": "BUILD", "card_id": "Clay Pit", "cost_paid": {"bank": 1}})  # can't do a 2nd action
        end_turn(s)
        assert s["seats"][0]["built"] == ["Lumber Yard"] and s["turn"] == 2
        expect_illegal(s, 0, {"action": "BUILD", "card_id": "Lumber Yard"})       # already built this
        expect_illegal(s, 0, {"action": "BUILD", "card_id": "Nope"})
        expect_illegal(s, 0, {"action": "FLY", "card_id": "Lumber Yard"})
        expect_illegal(s, 0, "BUILD")
        expect_illegal(s, 0, {"action": "BUILD", "card_id": "Clay Pit", "cost_paid": {"bank": 0}})
        expect_illegal(s, 0, {"action": "BUILD", "card_id": "Clay Pit", "cost_paid": {"bank": -1}})
        expect_illegal(s, 0, {"action": "BUILD", "card_id": "Clay Pit", "cost_paid": {"bank": True}})
        apply(s, 0, {"action": "BUILD", "card_id": "Clay Pit", "cost_paid": {"bank": 1}})
        end_turn(s)
        assert s["seats"][0]["coins"] == 2

        s = fresh(built={0: ["Baths"]})
        assert affordable(s, 0, "Aqueduct") and not affordable(s, 0, "Baths")
        assert not affordable(s, 1, "Aqueduct")
        apply(s, 0, {"action": "BUILD", "card_id": "Aqueduct", "cost_paid": {}})   # free via chain
        expect_illegal(s, 1, {"action": "BUILD", "card_id": "Aqueduct"})           # has neither Baths nor stone
        expect_illegal(s, 2, {"action": "BUILD", "card_id": "Courthouse"})
        s2 = fresh(built={0: ["Baths"]})
        expect_illegal(s2, 0, {"action": "BUILD", "card_id": "Aqueduct", "cost_paid": {"bank": 1}})

    def test_discard_and_stage():
        """checks that discarding gives 3 coins and wonder stages cost resources in strict order."""
        s = fresh()
        apply(s, 1, {"action": "DISCARD", "card_id": "Tavern"})
        assert s["seats"][1]["coins"] == 6 and s["discard_pile_count"] == 1
        s = fresh()
        expect_illegal(s, 1, {"action": "DISCARD", "card_id": "Tavern", "cost_paid": {"bank": 1}})
        s = fresh()
        assert not can_build_stage(s, 0)                      # Gizah A stage 1 needs 2 stone, we only produce 1
        s["seats"][0]["built"] = ["Stone Pit"]
        assert can_build_stage(s, 0)
        apply(s, 0, {"action": "WONDER_STAGE", "card_id": "Altar"})
        end_turn(s)
        assert s["seats"][0]["stages_built"] == 1 and next_stage(s, 0)["cost"] == {"WOOD": 3}
        assert not can_build_stage(s, 0, allow_trade=True)    # neighbors only have 1 wood to sell
        expect_illegal(s, 0, {"action": "WONDER_STAGE", "card_id": "Altar"})
        s["seats"][0]["stages_built"] = 3
        assert next_stage(s, 0) is None and not can_build_stage(s, 0)

    def test_deferred_coins():
        """verifies that coin payouts depend on the end-of-turn board, not the order announces arrive."""
        base = fresh(built={0: ["Lumber Yard", "Ore Vein"], 1: ["Quarry"], 2: ["Stone Pit"]})
        moves = {0: {"action": "BUILD", "card_id": "Vineyard"},
                 1: {"action": "BUILD", "card_id": "Tavern"},
                 2: {"action": "BUILD", "card_id": "Clay Pool"}}
        outcomes = []
        for order in ((0, 1, 2), (2, 1, 0), (1, 0, 2)):
            s = copy.deepcopy(base)
            for seat in order:
                apply(s, seat, moves[seat])
            end_turn(s)
            outcomes.append(s)
        assert outcomes[0] == outcomes[1] == outcomes[2]
        # Vineyard counts: our 2 brown + left neighbor (seat 2) Stone Pit & Clay Pool + right neighbor (seat 1) Quarry = 5
        assert [x["coins"] for x in outcomes[0]["seats"]] == [3 + 5, 3 + 5, 3]
        # Ephesos A stage 2 (2 wood) pays 9 coins; we buy the 1 missing wood from Olympia on our right
        s = fresh(boards=("Ephesos", "Olympia", "Rhodos"), built={0: ["Lumber Yard"]})
        s["seats"][0]["stages_built"] = 1
        announce = make_announce(s, 0, "Altar", "WONDER_STAGE", allow_trade=True)
        assert announce["cost_paid"] == {"bank": 0, "left": 0, "right": 2}
        apply(s, 0, announce)
        end_turn(s)
        assert s["seats"][0]["stages_built"] == 2 and s["seats"][0]["coins"] == 3 - 2 + 9
        assert s["seats"][1]["coins"] == 3 + 2

    def test_trading():
        """makes sure buyers pay immediately while sellers receive their coins in end_turn()."""
        s = fresh(coins={0: 5})
        assert not affordable(s, 0, "Stockade") and affordable(s, 0, "Stockade", allow_trade=True)
        announce = make_announce(s, 0, "Stockade", "BUILD", allow_trade=True)
        pay = announce["cost_paid"]
        assert pay["bank"] == 0 and pay["left"] + pay["right"] == 2
        expect_illegal(s, 0, {"action": "BUILD", "card_id": "Stockade",
                              "cost_paid": {"bank": 0, "left": 0, "right": 1}})   # didn't pay enough
        expect_illegal(s, 0, {"action": "BUILD", "card_id": "Stockade",
                              "cost_paid": {"bank": 0, "left": 9, "right": 0}})   # more coins than they own
        apply(s, 0, announce)
        assert s["seats"][0]["coins"] == 3
        assert [x["pending_coins"] for x in s["seats"]] == [0, pay["right"], pay["left"]]
        end_turn(s)
        assert s["seats"][1]["coins"] == 3 + pay["right"] and s["seats"][2]["coins"] == 3 + pay["left"]
        try:
            make_announce(fresh(coins={0: 0}), 0, "Stockade", "BUILD", allow_trade=True)
            raise AssertionError("expected IllegalAction")
        except IllegalAction:
            pass

    def test_legal_actions():
        """checks that unplayable cards can't be built, discard is always an option, and duplicates merge."""
        s = fresh(coins={0: 0})
        acts = legal_actions(s, 0, ["Lumber Yard", "Mine", "Lumber Yard"])
        assert ("Lumber Yard", "BUILD") in acts and ("Mine", "BUILD") not in acts
        assert ("Mine", "DISCARD") in acts and acts.count(("Lumber Yard", "DISCARD")) == 1
        assert legal_actions(s, 0, ["Not A Card"]) == []

    def test_military():
        """tests shield comparisons with live neighbors, Age-based token values, and skipping dead seats."""
        s = fresh(built={0: ["Barracks", "Stockade"], 1: ["Guard Tower"], 2: []})
        result = resolve_military(s, 1)
        assert result["shields"] == [2, 1, 0] and result["tokens"] == [[1, 1], [-1, 1], [-1, -1]]
        assert [x["military_tokens"] for x in s["seats"]] == [[1, 1], [-1, 1], [-1, -1]]
        s["live"][2] = False
        resolve_military(s, 2)
        assert s["seats"][0]["military_tokens"] == [1, 1, 3]
        assert s["seats"][1]["military_tokens"] == [-1, 1, -1]
        assert s["seats"][2]["military_tokens"] == [-1, -1]
        s = fresh(built={0: ["Barracks"], 1: ["Guard Tower"], 2: []})
        resolve_military(s, 3)
        assert [x["military_tokens"] for x in s["seats"]] == [[5], [5], [-1, -1]]

    def test_passing():
        """checks that Age I/III pass left, Age II passes right, and dead seats get skipped."""
        s = fresh()
        assert pass_target(s, 0, 1) == 2 and pass_target(s, 0, 2) == 1 and pass_target(s, 0, 3) == 2
        s["live"][2] = False
        assert pass_target(s, 0, 1) == 1

    def play(players, trading):
        """simulates a full 3-Age game with seeded bots picking random legal moves; returns (state, scores)."""
        game_seed = rng.sha256(bytes([players, int(trading)]))
        ring = rng.ring_order(game_seed, list(range(1, players + 1)))
        boards = rng.assign_boards(game_seed, players)
        state = new_state([{"peer_id": p, "board": b, "side": sd}
                           for p, (b, sd) in zip(ring, boards)])
        bot = rng.Prng(rng.sha256(game_seed + b"bot"))
        for age in AGES:
            start_age(state, age)
            hands = deal(game_seed, age, players)
            for _turn in range(6):
                announces = []
                for seat in range(players):
                    options = legal_actions(state, seat, hands[seat], trading)
                    card_id, action = options[bot.next_u64() % len(options)]
                    announces.append(make_announce(state, seat, card_id, action, trading))
                    hands[seat].remove(card_id)
                for seat in reversed(range(players)):          # arrival order shouldn't affect anything
                    apply(state, seat, announces[seat])
                end_turn(state)
                passed = [None] * players
                for seat in range(players):
                    passed[pass_target(state, seat, age)] = hands[seat]
                hands = passed
                assert all(info["coins"] >= 0 for info in state["seats"])
            assert all(len(h) == 1 for h in hands)
            for seat in range(players):
                discard_last_card(state, seat)
            resolve_military(state, age)
        return state, scoring.score_all(state)

    def test_full_games():
        """makes sure full 3-Age games for 3..7 players are deterministic and score consistently."""
        for players in range(MIN_PLAYERS, MAX_PLAYERS + 1):
            for trading in (False, True):
                state_a, scores_a = play(players, trading)
                state_b, scores_b = play(players, trading)
                assert state_a == state_b and scores_a == scores_b
                for sc in scores_a:
                    assert sc["total"] == sum(sc[name] for name in scoring.CATEGORIES)
                assert state_a["turn"] == 7 and state_a["age"] == 3
                assert state_a["discard_pile_count"] >= players * len(AGES)

    for test in (test_dealing, test_build_rules, test_discard_and_stage, test_deferred_coins,
                 test_trading, test_legal_actions, test_military, test_passing, test_full_games):
        test()
    print("sample 4-player trading game totals:", [x["total"] for x in play(4, True)[1]])
    print("rules.py: all tests passed")