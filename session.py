"""
session.py - Sections 7.5 to 7.12 and 11: everything after the lobby closes.

    DISCOVERING  HELLO / HELLO_ACK with every peer (7.5)
    SEEDING      SEED_COMMIT -> SEED_REVEAL -> seed (7.6)
    CONFIRMING   ring / boards / guilds derived, RING_CONFIRM cross-check (7.6)
    PLAYING      3 Ages x 6 Draft Turns (7.7-7.9), AGE_END after each Age (7.10)
    SCORING      SCORE_REPORT cross-check, GAME_END exactly once (7.11)
    DONE / ABORTED

Design: on_message() only STORES what arrived (keyed by phase, age and turn);
tick() checks the barriers and moves the state machine forward. Messages that
arrive early (a fast peer is already one step ahead) simply wait in storage.

One Draft Turn, as seen by this peer (sub-steps of PLAYING):
    CHOOSE -> COMMIT -> REVEAL -> TRADE -> ANNOUNCE -> PASS -> next turn
"""

import hashlib
import secrets
import time

import vlog
import engine
from engine import rules, trade, tableau, cards as ecards
from constants import *

# ---- phases
DISCOVERING, SEEDING, REVEALING, CONFIRMING = "DISCOVERING", "SEEDING", "REVEALING", "CONFIRMING"
PLAYING, AGE_ENDING, SCORING, DONE, ABORTED = "PLAYING", "AGE_END", "SCORING", "DONE", "ABORTED"
PHASE_ORDER = [DISCOVERING, SEEDING, REVEALING, CONFIRMING, PLAYING, AGE_ENDING, SCORING, DONE]

# ---- sub-steps of one Draft Turn
CHOOSE, COMMIT, REVEAL, TRADE, ANNOUNCE, PASS = "CHOOSE", "COMMIT", "REVEAL", "TRADE", "ANNOUNCE", "PASS"

AGE_NAMES = {1: "I", 2: "II", 3: "III"}
MISSES_TO_DISCONNECT = 2          # 11.3: two consecutive missed Draft Turn barriers


def sha256(data):
    """Raw 32-byte SHA-256."""
    return hashlib.sha256(data).digest()


def card_commitment(card_id, action, nonce):
    """Decision #4: SHA256(card_id utf-8 + action utf-8 + raw 32-byte nonce), hex."""
    return hashlib.sha256(card_id.encode("utf-8") + action.encode("utf-8") + nonce).hexdigest()


def is_hex(value, length):
    """True if value is a lowercase hex string of exactly `length` characters."""
    if not isinstance(value, str) or len(value) != length:
        return False
    try:
        bytes.fromhex(value)
    except ValueError:
        return False
    return value == value.lower()


def is_int(value):
    """True for a real int (bool is excluded, since True == 1 in Python)."""
    return isinstance(value, int) and not isinstance(value, bool)


def auto_player(state, seat, hand, options):
    """Simple bot used by --auto and the tests: build if possible, else a stage, else discard."""
    for wanted in (ACTION_BUILD, ACTION_WONDER_STAGE, ACTION_DISCARD):
        for card_id, action in options:
            if action == wanted:
                return card_id, action
    return options[0]


class Session:
    """One 7WD game, from the first HELLO to GAME_END."""

    def __init__(self, transport, manifest, my_peer_id, player=None,
                 turn_timeout=T_TURN_TIMEOUT, quiet=False):
        """manifest = lobby.manifest; player = None for a human, or a function like auto_player."""
        self.t = transport
        self.me = my_peer_id
        self.player = player
        self.turn_timeout = turn_timeout
        self.quiet = quiet                      # tests: don't print the game UI
        self.names = {p["peer_id"]: p["display_name"] for p in manifest}
        self.live = {p["peer_id"] for p in manifest}

        # ---- state machine
        self.phase = DISCOVERING
        self.step = None
        self.phase_started = time.monotonic()
        self.barrier_started = time.monotonic()
        self.misses = {pid: 0 for pid in self.live}

        # ---- 7.5 discovery
        self.hello_acked = set()

        # ---- 7.6 randomness ceremony
        self.my_seed_nonce = secrets.token_bytes(32)
        self.seed_commits = {}                  # pid -> commitment hex
        self.seed_reveals = {}                  # pid -> nonce hex
        self.seed = None
        self.state = None                       # the shared engine state, once the ring exists
        self.my_seat = None
        self.ring_confirms = {}                 # pid -> payload

        # ---- 7.7-7.9 draft
        self.age = 1
        self.turn = 1
        self.hand = []
        self.options = []                       # legal (card_id, action) for the local player
        self.choice = None                      # (card_id, action, nonce)
        self.turn_deadline = None
        self.card_commits = {}                  # (age, turn) -> {pid: commitment}
        self.card_reveals = {}                  # (age, turn) -> {pid: payload}
        self.announces = {}                     # (age, turn) -> {pid: payload}
        self.hand_passes = {}                   # (age, turn) -> {pid: [cards]}
        self.purchases = {}                     # (side, resource) -> purchase record (TRADE step)
        self.my_announce = None
        self.plan = None                        # cheapest payment plan for our action

        # ---- 7.10 / 7.11
        self.military = None                    # result of resolve_military for the current Age
        self.age_ends = {}                      # age -> {pid: shields}
        self.score_reports = {}                 # pid -> payload
        self.scores = None
        self.game_end_sent = False
        self.final = None

        # ---- 7.9 / 11.3 disconnect consensus
        self.incidents = {}                     # incident_id -> {"offender", "reports": set()}
        self.ping_tests = {}                    # incident_id -> {"offender", "sent", "retries"}

        # ---- open a channel to every other peer and say HELLO (7.5)
        self.t.set_peer_id(self.me)
        for p in manifest:
            if p["peer_id"] != self.me:
                self.t.add_peer(p["peer_id"], (p["host"], p["port"]))
                self.t.send(p["peer_id"], HELLO, {})
        self._ui(f"Game starting with {len(self.live)} players. Connecting to everyone...")

    # ================================================================ helpers

    def _ui(self, text):
        """Print a line for the human player (not protocol logging)."""
        if not self.quiet:
            print(text)

    def name(self, pid):
        """Display name for a peer_id."""
        return self.names.get(pid, f"peer {pid}")

    def others(self):
        """Live peer_ids other than us."""
        return self.live - {self.me}

    def seat_of(self, pid):
        """Seat of a peer_id, or None before the ring exists."""
        return self.state["seat_of"].get(pid) if self.state else None

    def pid_at(self, seat):
        """peer_id sitting at a seat."""
        return self.state["peer_at"][seat]

    @property
    def finished(self):
        """True once the game is over (DONE or ABORTED)."""
        return self.phase in (DONE, ABORTED)

    def _enter(self, phase, step=None):
        """Move to a new phase (and Draft Turn step) and restart the barrier clock."""
        self.phase = phase
        self.step = step
        self.phase_started = self.barrier_started = time.monotonic()

    def _error(self, code, offender_pid, detail, incident_id=None):
        """Section 11.2: broadcast ERROR and log it locally."""
        seat = self.seat_of(offender_pid)
        payload = {"code": code,
                   # offending_peer is a seat (8.3); before seats exist we send the peer_id
                   "offending_peer": seat if seat is not None else offender_pid,
                   "detail": detail}
        if incident_id is not None:
            payload["incident_id"] = incident_id
        vlog.log_error(f"{code} by {self.name(offender_pid)}: {detail}")
        self.t.broadcast(ERROR, payload)

    def _barrier(self, have, timeout, strikes=1):
        """Generic barrier: True once every live peer is in `have`.

        On timeout, every missing peer gets a strike; at `strikes` strikes it is
        marked DISCONNECTED (11.3). Otherwise the window restarts once more.
        """
        missing = self.others() - set(have)
        if not missing:
            for pid in have:
                self.misses[pid] = 0
            return True
        if time.monotonic() - self.barrier_started < timeout:
            return False
        for pid in sorted(missing):
            self.misses[pid] = self.misses.get(pid, 0) + 1
            if self.misses[pid] >= strikes:
                self._disconnect(pid, DC_TIMEOUT, "missed a barrier")
            else:
                vlog.log_error(f"{self.name(pid)} missed a barrier "
                               f"({self.misses[pid]}/{strikes}); waiting once more")
        self.barrier_started = time.monotonic()
        return not (self.others() - set(have)) and self.phase != ABORTED

    def _disconnect(self, pid, reason, why, announce=False):
        """Mark a peer DISCONNECTED (11.3): skip its seat from now on; abort below quorum."""
        if pid not in self.live or pid == self.me:
            return
        self.live.discard(pid)
        self.t.remove_peer(pid)
        if self.state is not None and pid in self.state["seat_of"]:
            self.state["live"][self.state["seat_of"][pid]] = False
        vlog.log_error(f"{self.name(pid)} is DISCONNECTED ({reason}: {why})")
        self._ui(f"*** {self.name(pid)} has been disconnected ({why}). ***")
        if announce:
            # Best-effort DISCONNECT after mesh consensus. "offending_peer" is our
            # extension field so receivers know who it is about (see README).
            for _ in range(3):
                self.t.broadcast(DISCONNECT, {"reason": reason,
                                              "offending_peer": pid if self.seat_of(pid) is None
                                              else self.seat_of(pid)})
        if len(self.live) < MIN_PLAYERS and self.phase not in (DONE, ABORTED):
            self.abort(DC_QUORUM_LOST)

    def abort(self, reason):
        """11.1 / 11.3: below quorum (or quitting) -> broadcast DISCONNECT and stop."""
        for _ in range(3):
            self.t.broadcast(DISCONNECT, {"reason": reason})
        self._enter(ABORTED)
        vlog.log_error(f"Session aborted: {reason}")
        self._ui(f"*** Game aborted ({reason}). ***")

    def quit(self):
        """The local user quits: tell everyone (DISCONNECT USER_QUIT)."""
        if not self.finished:
            self.abort(DC_USER_QUIT)

    # ================================================================ receiving

    def on_message(self, sender, msg_type, payload, addr):
        """Transport handler: validate, then store / react. Never crashes on bad input."""
        if sender == LOBBY_SENTINEL or sender not in self.live or self.finished:
            return
        try:
            self._dispatch(sender, msg_type, payload)
        except (KeyError, TypeError, ValueError) as exc:
            self._error(ERR_MALFORMED_MESSAGE, sender, f"{MSG_NAMES.get(msg_type)}: {exc}")

    def _dispatch(self, sender, mt, p):
        """Route one message by type."""
        if mt == HELLO:
            self.t.send(sender, HELLO_ACK, {})
        elif mt == HELLO_ACK:
            self.hello_acked.add(sender)

        elif mt in (SEED_COMMIT, SEED_REVEAL, RING_CONFIRM):
            self._on_ceremony(sender, mt, p)

        elif mt in (CARD_COMMIT, CARD_REVEAL, ACTION_ANNOUNCE, HAND_PASS):
            self._on_turn_message(sender, mt, p)

        elif mt == RESOURCE_QUERY:
            self._on_resource_query(sender, p)
        elif mt == RESOURCE_OFFER:
            self._on_resource_offer(sender, p)
        elif mt == RESOURCE_BUY:
            self._on_resource_buy(sender, p)

        elif mt == AGE_END:
            if not is_int(p["age"]) or not is_int(p["shields"]) or p["age"] not in AGES:
                raise ValueError("age/shields must be integers")
            if self.state is None or p["age"] != self.age:
                self._error(ERR_OUT_OF_PHASE, sender, f"AGE_END for age {p['age']}")
                return
            self.age_ends.setdefault(p["age"], {})[sender] = p["shields"]
        elif mt == SCORE_REPORT:
            fields = ("military", "treasury", "wonder", "civilian",
                      "scientific", "commercial", "guilds", "total")
            if any(not is_int(p[f]) for f in fields):
                raise ValueError("score fields must be integers")
            self.score_reports[sender] = p
        elif mt == GAME_END:
            vlog.log_info(f"GAME_END from {self.name(sender)}: winner seat {p.get('winner_seat')}")

        elif mt == ERROR:
            self._on_error(sender, p)
        elif mt == DISCONNECT:
            if "offending_peer" in p:
                vlog.log_info(f"{self.name(sender)} reports a disconnect: {p}")
            else:
                self._disconnect(sender, p.get("reason", DC_USER_QUIT), "they left the game")
        elif mt == PONG:
            for test in self.ping_tests.values():
                if test["offender"] == sender:
                    test["answered"] = True
        elif mt == PING:
            pass                                    # transport already answered it

        elif mt == DIRECT_MESSAGE:
            self._ui(f"[DM from {self.name(sender)}] {self._chat_text(p)}")
        elif mt == GROUP_MESSAGE:
            self._ui(f"[{self.name(sender)} to all] {self._chat_text(p)}")

    def _chat_text(self, p):
        """7.12: chat never touches game state; just validate and return the text."""
        text = p["text"]
        if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_CHAT_BYTES:
            raise ValueError("chat text missing or too long")
        return text

    # ---------------------------------------------------------------- ceremony (7.6)

    def _on_ceremony(self, sender, mt, p):
        """Store SEED_COMMIT / SEED_REVEAL / RING_CONFIRM."""
        done_with_seed = PHASE_ORDER.index(self.phase) > PHASE_ORDER.index(REVEALING)
        if mt == SEED_COMMIT:
            if not is_hex(p["commitment"], 64):
                raise ValueError("commitment must be 64 lowercase hex chars")
            if done_with_seed or PHASE_ORDER.index(self.phase) > PHASE_ORDER.index(SEEDING) \
                    and sender in self.seed_commits:
                self._error(ERR_OUT_OF_PHASE, sender, "SEED_COMMIT after the commit barrier")
                return
            self.seed_commits[sender] = p["commitment"]
        elif mt == SEED_REVEAL:
            if not is_hex(p["nonce"], 64):
                raise ValueError("nonce must be 64 lowercase hex chars")
            if done_with_seed:
                self._error(ERR_OUT_OF_PHASE, sender, "SEED_REVEAL after the seed was computed")
                return
            self.seed_reveals[sender] = p["nonce"]
        elif mt == RING_CONFIRM:
            if not is_int(p["seat"]) or not isinstance(p["wonder_board"], str):
                raise ValueError("bad RING_CONFIRM fields")
            self.ring_confirms[sender] = p

    # ---------------------------------------------------------------- draft turns (7.8)

    def _on_turn_message(self, sender, mt, p):
        """Store CARD_COMMIT / CARD_REVEAL / ACTION_ANNOUNCE / HAND_PASS by (age, turn)."""
        age, turn = p["age"], p["turn"]
        if not (is_int(age) and is_int(turn) and age in AGES and 1 <= turn <= TURNS_PER_AGE):
            raise ValueError("bad age/turn")
        key = (age, turn)
        if self.state is not None and key < (self.age, self.turn) and self.phase == PLAYING:
            self._error(ERR_OUT_OF_PHASE, sender, f"{MSG_NAMES[mt]} for past turn {key}")
            return
        if mt == CARD_COMMIT:
            if not is_hex(p["commitment"], 64):
                raise ValueError("bad commitment")
            self.card_commits.setdefault(key, {})[sender] = p["commitment"]
        elif mt == CARD_REVEAL:
            if p["action"] not in ACTIONS or not is_hex(p["nonce"], 64):
                raise ValueError("bad action/nonce")
            if p["action"] == ACTION_BUILD and not isinstance(p["card_id"], str):
                raise ValueError("BUILD reveal needs card_id")
            self.card_reveals.setdefault(key, {})[sender] = p
        elif mt == ACTION_ANNOUNCE:
            if p["action"] not in ACTIONS:
                raise ValueError("bad action")
            self.announces.setdefault(key, {})[sender] = p
        elif mt == HAND_PASS:
            if not isinstance(p["cards"], list) or not all(isinstance(c, str) for c in p["cards"]):
                raise ValueError("cards must be a list of card names")
            self.hand_passes.setdefault(key, {})[sender] = p["cards"]

    # ================================================================ the state machine

    def tick(self):
        """Advance whatever barrier we are waiting on. Called every main-loop iteration."""
        if self.finished:
            return
        self._tick_ping_tests()
        if self.phase == DISCOVERING:
            self._tick_discovering()
        elif self.phase == SEEDING:
            self._tick_seeding()
        elif self.phase == REVEALING:
            self._tick_revealing()
        elif self.phase == CONFIRMING:
            self._tick_confirming()
        elif self.phase == PLAYING:
            self._tick_turn()
        elif self.phase == AGE_ENDING:
            self._tick_age_end()
        elif self.phase == SCORING:
            self._tick_scoring()

    # ---------------------------------------------------------------- 7.5

    def _tick_discovering(self):
        """Wait for HELLO_ACK from everyone, or drop the silent ones after T_JOIN_TIMEOUT."""
        if self.others() <= self.hello_acked:
            return self._start_seeding()
        if time.monotonic() - self.phase_started >= T_JOIN_TIMEOUT:
            for pid in sorted(self.others() - self.hello_acked):
                self._disconnect(pid, DC_TIMEOUT, "never answered HELLO")
            if not self.finished:
                self._start_seeding()

    # ---------------------------------------------------------------- 7.6

    def _start_seeding(self):
        """Step 1: commit to our random nonce."""
        self._enter(SEEDING)
        commitment = hashlib.sha256(self.my_seed_nonce).hexdigest()     # Decision #2
        self.seed_commits[self.me] = commitment
        self.t.broadcast(SEED_COMMIT, {"commitment": commitment})
        self._ui("Generating the shared random seed...")

    def _tick_seeding(self):
        """Step 2: once every commitment is in, reveal ours."""
        if self._barrier(self.seed_commits, T_SEED_TIMEOUT, strikes=1):
            self._enter(REVEALING)
            nonce_hex = self.my_seed_nonce.hex()
            self.seed_reveals[self.me] = nonce_hex
            self.t.broadcast(SEED_REVEAL, {"nonce": nonce_hex})

    def _tick_revealing(self):
        """Step 3: verify every reveal, compute the seed, derive ring/boards, RING_CONFIRM."""
        if not self._barrier(self.seed_reveals, T_SEED_TIMEOUT, strikes=1):
            return
        for pid in sorted(self.others()):
            nonce = bytes.fromhex(self.seed_reveals[pid])
            if hashlib.sha256(nonce).hexdigest() != self.seed_commits[pid]:
                self._error(ERR_COMMITMENT_MISMATCH, pid, "SEED_REVEAL does not match SEED_COMMIT")
                self._disconnect(pid, DC_PROTOCOL_VIOLATION, "bad seed reveal")
        if self.finished:
            return
        # seed = SHA256(n_1 || n_2 || ... ) in ascending peer_id, live peers only
        self.seed = sha256(b"".join(bytes.fromhex(self.seed_reveals[pid])
                                    for pid in sorted(self.live)))
        ring = engine.ring_order(self.seed, sorted(self.live))          # index = seat
        boards = engine.assign_boards(self.seed, len(ring))
        self.state = engine.new_state([{"peer_id": pid, "board": b, "side": s}
                                       for pid, (b, s) in zip(ring, boards)])
        self.my_seat = self.state["seat_of"][self.me]
        mine = self.state["seats"][self.my_seat]
        self._enter(CONFIRMING)
        self.t.broadcast(RING_CONFIRM, {"seat": self.my_seat, "wonder_board": mine["board"],
                                        "wonder_side": mine["side"]})
        self._print_table()

    def _tick_confirming(self):
        """Cross-check every peer's RING_CONFIRM against our own derivation."""
        if not self._barrier(self.ring_confirms, T_SEED_TIMEOUT, strikes=1):
            return
        for pid in sorted(self.others()):
            seat = self.state["seat_of"][pid]
            info = self.state["seats"][seat]
            got = self.ring_confirms[pid]
            if (got["seat"], got["wonder_board"], got.get("wonder_side", "A")) != \
                    (seat, info["board"], info["side"]):
                self._error(ERR_RING_MISMATCH, pid,
                            f"says seat {got['seat']} {got['wonder_board']}, "
                            f"we computed seat {seat} {info['board']}")
        self._start_age(1)

    # ---------------------------------------------------------------- 7.7 / 7.8

    def _start_age(self, age):
        """Deal the Age locally (never sent on the wire) and start turn 1."""
        self.age = age
        rules.start_age(self.state, age)
        hands = engine.deal(self.seed, age, self.state["k"])
        self.hand = list(hands[self.my_seat])
        self._start_turn(1)

    def _start_turn(self, turn):
        """Begin a Draft Turn: show the hand and wait for the local choice."""
        self.turn = turn
        self.choice = None
        self.my_announce = None
        self.purchases = {}
        self._enter(PLAYING, CHOOSE)
        self.turn_deadline = time.monotonic() + self.turn_timeout
        self.options = rules.legal_actions(self.state, self.my_seat, self.hand, allow_trade=True)
        if self.player is not None:
            card_id, action = self.player(self.state, self.my_seat, self.hand, self.options)
            self.choose(card_id, action)
        else:
            self._print_choices()

    def choose(self, card_id, action):
        """The local player's pick (from the CLI or the bot). Commits it (7.8 step 1)."""
        if self.phase != PLAYING or self.step != CHOOSE:
            return False
        if (card_id, action) not in self.options:
            self._ui("That move is not allowed right now.")
            return False
        nonce = secrets.token_bytes(32)
        self.choice = (card_id, action, nonce)
        commitment = card_commitment(card_id, action, nonce)
        self.card_commits.setdefault((self.age, self.turn), {})[self.me] = commitment
        self.t.broadcast(CARD_COMMIT, {"age": self.age, "turn": self.turn,
                                       "commitment": commitment})
        self.step = COMMIT
        self.barrier_started = time.monotonic()
        self._ui(f"You chose: {action} {card_id}. Waiting for the other players...")
        return True

    def choose_index(self, number):
        """CLI helper: pick option number `number` (1-based) from the printed list."""
        if 1 <= number <= len(self.options):
            return self.choose(*self.options[number - 1])
        self._ui("No such option.")
        return False

    def _tick_turn(self):
        """Run whichever Draft Turn step we are in."""
        key = (self.age, self.turn)
        if self.step == CHOOSE:
            # A human who hasn't picked shortly before the timeout gets an automatic
            # pick, so we never miss our own barrier (and get disconnected).
            if time.monotonic() > self.turn_deadline - 1.0:
                self._ui("Time is almost up, picking automatically.")
                self.choose(*auto_player(self.state, self.my_seat, self.hand, self.options))

        elif self.step == COMMIT:
            if self._barrier(self.card_commits.get(key, {}), self.turn_timeout,
                             strikes=MISSES_TO_DISCONNECT):
                self._send_reveal()

        elif self.step == REVEAL:
            if self._barrier(self.card_reveals.get(key, {}), self.turn_timeout,
                             strikes=MISSES_TO_DISCONNECT):
                self._verify_reveals(key)
                if not self.finished:
                    self._start_trade()

        elif self.step == TRADE:
            self._tick_trade()

        elif self.step == ANNOUNCE:
            if self._barrier(self.announces.get(key, {}), self.turn_timeout,
                             strikes=MISSES_TO_DISCONNECT):
                self._apply_announces(key)
                self._send_hand_pass()

        elif self.step == PASS:
            source = self._pass_source()
            got = self.hand_passes.get(key, {})
            if source is None or source in got:
                self._finish_turn(got.get(source, []))
            elif time.monotonic() - self.barrier_started > self.turn_timeout:
                self.misses[source] = self.misses.get(source, 0) + 1
                self.barrier_started = time.monotonic()
                if self.misses[source] >= MISSES_TO_DISCONNECT:
                    self._disconnect(source, DC_TIMEOUT, "never passed its hand")

    def _send_reveal(self):
        """7.8 step 3: reveal action + nonce (+ card_id only for BUILD)."""
        card_id, action, nonce = self.choice
        payload = {"age": self.age, "turn": self.turn, "action": action, "nonce": nonce.hex()}
        if action == ACTION_BUILD:
            payload["card_id"] = card_id
        self.card_reveals.setdefault((self.age, self.turn), {})[self.me] = payload
        self.t.broadcast(CARD_REVEAL, payload)
        self.step = REVEAL
        self.barrier_started = time.monotonic()

    def _verify_reveals(self, key):
        """Check every BUILD reveal against its commitment (others hide the card, 7.8 step 3)."""
        for pid in sorted(self.others()):
            rev = self.card_reveals[key][pid]
            if rev["action"] != ACTION_BUILD:
                continue                    # card_id withheld on purpose: nothing to verify
            expected = self.card_commits[key][pid]
            if card_commitment(rev["card_id"], rev["action"], bytes.fromhex(rev["nonce"])) != expected:
                self._error(ERR_COMMITMENT_MISMATCH, pid,
                            f"CARD_REVEAL {rev['card_id']} does not match its commitment")

    # ---------------------------------------------------------------- 7.9 resource trading

    def _start_trade(self):
        """7.8 step 4: work out what we must buy; query the neighbors (or announce now)."""
        card_id, action, _ = self.choice
        self.step = TRADE
        self.barrier_started = time.monotonic()
        if action == ACTION_DISCARD or (action == ACTION_BUILD
                                        and rules.is_chain_free(self.state, self.my_seat, card_id)):
            self.plan = {"bank": 0, "left": 0, "right": 0, "buy_left": {}, "buy_right": {}}
            return self._announce()
        cost = rules._action_cost(self.state, self.my_seat, card_id, action)
        self.plan = trade.plan_payment(self.state, self.my_seat, cost, allow_trade=True)
        if self.plan is None:                   # should not happen: we checked before committing
            return self._fallback_discard("can no longer afford it")
        left, right = tableau.neighbors(self.state, self.my_seat)
        for side, seat, buys in ((ecards.LEFT, left, self.plan["buy_left"]),
                                 (ecards.RIGHT, right, self.plan["buy_right"])):
            for resource, qty in buys.items():
                pid = self.pid_at(seat)
                self.purchases[(side, resource)] = {
                    "seat": seat, "pid": pid, "qty": qty, "sent": time.monotonic(),
                    "retries": 0, "done": False}
                self.t.send(pid, RESOURCE_QUERY, {"resource": resource, "qty": qty})
        if not self.purchases:
            self._announce()

    def _tick_trade(self):
        """Wait for RESOURCE_OFFERs; re-query once, then fall back to DISCARD (7.9)."""
        if all(p["done"] for p in self.purchases.values()):
            return self._announce()
        now = time.monotonic()
        for (side, resource), p in self.purchases.items():
            if p["done"] or now - p["sent"] < T_RESOURCE_TIMEOUT:
                continue
            if p["retries"] == 0:
                p["retries"] = 1
                p["sent"] = now
                self.t.send(p["pid"], RESOURCE_QUERY, {"resource": resource, "qty": p["qty"]})
            else:
                incident_id = secrets.token_hex(8)
                self.incidents[incident_id] = {"offender": p["pid"], "reports": {self.me}}
                self._error(ERR_TIMEOUT, p["pid"], f"no RESOURCE_OFFER for {resource}",
                            incident_id=incident_id)
                return self._fallback_discard(f"{self.name(p['pid'])} did not answer in time")

    def _on_resource_query(self, sender, p):
        """Seller side: answer with what we can sell and the BUYER's price (7.9)."""
        resource = p["resource"]
        if resource not in RESOURCES or not is_int(p["qty"]) or self.state is None:
            raise ValueError("bad RESOURCE_QUERY")
        buyer = self.seat_of(sender)
        left, right = tableau.neighbors(self.state, buyer)
        side = ecards.LEFT if self.my_seat == left else ecards.RIGHT
        price = trade.trade_prices(self.state, buyer)[side][resource]
        available = sum(max(option.get(resource, 0) for option in producer)
                        for producer in tableau.producers(self.state, self.my_seat, True))
        self.t.send(sender, RESOURCE_OFFER, {"resource": resource, "qty_available": available,
                                             "price_per_unit": price})

    def _on_resource_offer(self, sender, p):
        """Buyer side: accept an offer that covers what we need -> RESOURCE_BUY."""
        if self.step != TRADE:
            return
        for (side, resource), purchase in self.purchases.items():
            if purchase["pid"] != sender or resource != p["resource"] or purchase["done"]:
                continue
            if not is_int(p["qty_available"]) or not is_int(p["price_per_unit"]):
                raise ValueError("bad RESOURCE_OFFER")
            if p["qty_available"] < purchase["qty"]:
                return self._fallback_discard(f"{self.name(sender)} cannot supply {resource}")
            coins = purchase["qty"] * p["price_per_unit"]
            self.t.send(sender, RESOURCE_BUY, {"resource": resource, "qty": purchase["qty"],
                                               "coins": coins})
            purchase["done"] = True

    def _on_resource_buy(self, sender, p):
        """Seller side: a purchase was finalized. The coins move via the public ANNOUNCE."""
        if not is_int(p["qty"]) or not is_int(p["coins"]):
            raise ValueError("bad RESOURCE_BUY")
        vlog.log_info(f"{self.name(sender)} bought {p['qty']} {p['resource']} for {p['coins']} coins")

    def _fallback_discard(self, why):
        """7.9: a committed BUILD that cannot be completed becomes a DISCARD (+3 coins)."""
        card_id, action, nonce = self.choice
        self._ui(f"Could not complete {action} {card_id} ({why}); discarding it instead.")
        self.choice = (card_id, ACTION_DISCARD, nonce)
        self.plan = {"bank": 0, "left": 0, "right": 0, "buy_left": {}, "buy_right": {}}
        self.purchases = {}
        self._announce()

    def _announce(self):
        """7.8 step 5: broadcast ACTION_ANNOUNCE in the RFC's wire format."""
        card_id, action, _ = self.choice
        payload = {"action": action, "age": self.age, "turn": self.turn}
        if action == ACTION_BUILD:
            left, right = tableau.neighbors(self.state, self.my_seat)
            bought = [{"from_seat": left, "resource": r, "qty": n}
                      for r, n in sorted(self.plan["buy_left"].items())]
            bought += [{"from_seat": right, "resource": r, "qty": n}
                       for r, n in sorted(self.plan["buy_right"].items())]
            payload["card_id"] = card_id
            payload["cost_paid"] = {"coins": self.plan["bank"], "resources_bought": bought}
        elif action == ACTION_WONDER_STAGE:
            payload["stage_index"] = self.state["seats"][self.my_seat]["stages_built"]
        self.announces.setdefault((self.age, self.turn), {})[self.me] = payload
        self.t.broadcast(ACTION_ANNOUNCE, payload)
        self.step = ANNOUNCE
        self.barrier_started = time.monotonic()

    # ---------------------------------------------------------------- applying the turn

    def _to_engine(self, seat, wire):
        """Translate an RFC ACTION_ANNOUNCE into the engine's {bank, left, right} format."""
        action = wire["action"]
        if action == ACTION_DISCARD:
            return {"action": action}
        if action == ACTION_WONDER_STAGE:
            if wire.get("stage_index") != self.state["seats"][seat]["stages_built"]:
                raise rules.IllegalAction("wrong stage_index")
            return {"action": action}            # engine charges the cheapest payment itself
        cost = wire.get("cost_paid") or {"coins": 0, "resources_bought": []}
        left, right = tableau.neighbors(self.state, seat)
        prices = trade.trade_prices(self.state, seat)
        paid = {"bank": cost.get("coins", 0), "left": 0, "right": 0}
        for item in cost.get("resources_bought", []):
            side = "left" if item["from_seat"] == left else "right" if item["from_seat"] == right else None
            if side is None:
                raise rules.IllegalAction("bought from a seat that is not a neighbor")
            price_side = ecards.LEFT if side == "left" else ecards.RIGHT
            paid[side] += prices[price_side][item["resource"]] * item["qty"]
        return {"action": action, "card_id": wire.get("card_id"), "cost_paid": paid}

    def _apply_announces(self, key):
        """Apply every live seat's ANNOUNCE (same order on every peer), then end the turn."""
        for seat in range(self.state["k"]):
            pid = self.pid_at(seat)
            if not self.state["live"][seat]:
                continue
            wire = self.announces[key][pid]
            reveal = self.card_reveals[key].get(pid, {})
            try:
                # The announced action must match the reveal (DISCARD is the 7.9 fallback).
                if wire["action"] != reveal.get("action") and wire["action"] != ACTION_DISCARD:
                    raise rules.IllegalAction("ANNOUNCE does not match CARD_REVEAL")
                if wire["action"] == ACTION_BUILD and wire.get("card_id") != reveal.get("card_id"):
                    raise rules.IllegalAction("announced card differs from the revealed card")
                rules.apply(self.state, seat, self._to_engine(seat, wire))
            except (rules.IllegalAction, KeyError, TypeError) as exc:
                # Every honest peer detects the same violation, so every peer applies
                # the same replacement (a DISCARD) and the game stays in sync.
                if pid != self.me:
                    self._error(ERR_MALFORMED_MESSAGE, pid, f"illegal ACTION_ANNOUNCE: {exc}")
                self.state["seats"][seat]["pending"] = []
                rules.apply(self.state, seat, {"action": ACTION_DISCARD})
        rules.end_turn(self.state)

    def _send_hand_pass(self):
        """7.8 step 6: pass what is left to the Age's neighbor (empty on turn 6)."""
        card_id = self.choice[0]
        self.hand.remove(card_id)
        if self.turn == TURNS_PER_AGE:
            for seat in range(self.state["k"]):
                if self.state["live"][seat]:
                    rules.discard_last_card(self.state, seat)     # the unplayed 7th card
            self.hand = []
        target = rules.pass_target(self.state, self.my_seat, self.age)
        if target is not None:
            self.t.send(self.pid_at(target), HAND_PASS,
                        {"age": self.age, "turn": self.turn, "cards": list(self.hand)})
        self.step = PASS
        self.barrier_started = time.monotonic()

    def _pass_source(self):
        """peer_id whose HAND_PASS we receive this Age (the live seat passing to us)."""
        for seat in range(self.state["k"]):
            if seat != self.my_seat and self.state["live"][seat] and \
                    rules.pass_target(self.state, seat, self.age) == self.my_seat:
                return self.pid_at(seat)
        return None

    def _finish_turn(self, incoming):
        """Both HAND_PASSes done: next turn, or the end of the Age."""
        self.hand = list(incoming)
        if self.turn < TURNS_PER_AGE:
            self._start_turn(self.turn + 1)
        else:
            self._start_age_end()

    # ---------------------------------------------------------------- 7.10

    def _start_age_end(self):
        """Resolve military locally, then broadcast our shield count as a checkpoint."""
        self.military = rules.resolve_military(self.state, self.age)
        mine = self.military["shields"][self.my_seat]
        self.age_ends.setdefault(self.age, {})[self.me] = mine
        self._enter(AGE_ENDING)
        self.t.broadcast(AGE_END, {"age": self.age, "shields": mine})
        tokens = self.military["tokens"][self.my_seat]
        self._ui(f"--- End of Age {AGE_NAMES[self.age]}: you have {mine} shields, "
                 f"military tokens this Age: {tokens or 'none'} ---")

    def _tick_age_end(self):
        """Cross-check every AGE_END against our own computation, then continue."""
        got = self.age_ends.get(self.age, {})
        if not self._barrier(got, T_SCORE_TIMEOUT, strikes=MISSES_TO_DISCONNECT):
            return
        for pid in sorted(self.others()):
            expected = self.military["shields"][self.state["seat_of"][pid]]
            if got[pid] != expected:
                self._error(ERR_AGE_MISMATCH, pid, f"reported {got[pid]} shields, we computed {expected}")
        if self.age < 3:
            self._start_age(self.age + 1)
        else:
            self._start_scoring()

    # ---------------------------------------------------------------- 7.11

    def _start_scoring(self):
        """Compute every seat's score; broadcast our own SCORE_REPORT."""
        self.scores = engine.score_all(self.state)
        mine = self.scores[self.my_seat]
        self.score_reports[self.me] = mine
        self._enter(SCORING)
        self.t.broadcast(SCORE_REPORT, dict(mine))

    def _tick_scoring(self):
        """Cross-check reports; GAME_END exactly once when they agree."""
        if not self._barrier(self.score_reports, T_SCORE_TIMEOUT, strikes=1):
            return
        fields = ("military", "treasury", "wonder", "civilian", "scientific", "commercial", "guilds")
        for pid in sorted(self.others()):
            report = self.score_reports[pid]
            expected = self.scores[self.state["seat_of"][pid]]
            if report["total"] != sum(report[f] for f in fields) or \
                    any(report[f] != expected[f] for f in fields + ("total",)):
                self._error(ERR_SCORE_MISMATCH, pid,
                            f"reported total {report['total']}, we computed {expected['total']}")
        if self.game_end_sent:
            return
        live_seats = [s for s in range(self.state["k"]) if self.state["live"][s]]
        ranked = sorted(live_seats, key=lambda s: (-self.scores[s]["total"],
                                                   -self.state["seats"][s]["coins"], s))
        self.final = {"winner_seat": ranked[0],
                      "final_scores": [{"seat": s, "total": self.scores[s]["total"],
                                        "coins": self.state["seats"][s]["coins"]}
                                       for s in live_seats]}
        self.t.broadcast(GAME_END, self.final)
        self.game_end_sent = True
        self._enter(DONE)
        self._print_results(ranked)

    # ================================================================ 7.9 / 11.3 consensus

    def _on_error(self, sender, p):
        """Log every ERROR; TIMEOUT reports with an incident_id start the consensus check."""
        code = p.get("code")
        vlog.log_error(f"ERROR from {self.name(sender)}: {code} about seat/peer "
                       f"{p.get('offending_peer')}: {p.get('detail')}")
        incident_id = p.get("incident_id")
        if code != ERR_TIMEOUT or not is_hex(incident_id, 16) or self.state is None:
            return
        offender_seat = p.get("offending_peer")
        if not is_int(offender_seat) or not 0 <= offender_seat < self.state["k"]:
            return
        offender = self.pid_at(offender_seat)
        if offender == self.me or offender not in self.live:
            return
        incident = self.incidents.setdefault(incident_id, {"offender": offender, "reports": set()})
        incident["reports"].add(sender)
        if incident_id not in self.ping_tests and self.me not in incident["reports"]:
            # Test our OWN channel to the accused peer before agreeing (7.9).
            self.ping_tests[incident_id] = {"offender": offender, "sent": time.monotonic(),
                                            "retries": 0, "answered": False}
            self.t.ping(offender)
        self._check_incident(incident_id)

    def _tick_ping_tests(self):
        """PING the accused peer; no PONG twice in a row -> corroborate the report."""
        now = time.monotonic()
        for incident_id, test in list(self.ping_tests.items()):
            if test["answered"]:
                vlog.log_info(f"{self.name(test['offender'])} answered our PING: not corroborating")
                del self.ping_tests[incident_id]
            elif now - test["sent"] >= T_RESOURCE_TIMEOUT:
                if test["retries"] == 0:
                    test["retries"], test["sent"] = 1, now
                    self.t.ping(test["offender"])
                else:
                    del self.ping_tests[incident_id]
                    self.incidents[incident_id]["reports"].add(self.me)
                    self._error(ERR_TIMEOUT, test["offender"], "no PONG either (corroborating)",
                                incident_id=incident_id)
                    self._check_incident(incident_id)

    def _check_incident(self, incident_id):
        """Disconnect only once EVERY other live peer reported the same incident."""
        incident = self.incidents[incident_id]
        needed = self.live - {incident["offender"]}
        if incident["offender"] in self.live and needed <= incident["reports"]:
            self._disconnect(incident["offender"], DC_TIMEOUT,
                             "every peer confirmed it is unresponsive", announce=True)

    # ================================================================ chat (7.12)

    def chat_all(self, text):
        """GROUP_MESSAGE to everyone (never part of the game state)."""
        self.t.broadcast(GROUP_MESSAGE, {"text": text[:MAX_CHAT_BYTES]})

    def chat_dm(self, target, text):
        """DIRECT_MESSAGE to one player, by display name or seat number."""
        for pid in self.others():
            if self.name(pid).lower() == target.lower() or \
                    (target.isdigit() and self.seat_of(pid) == int(target)):
                self.t.send(pid, DIRECT_MESSAGE, {"text": text[:MAX_CHAT_BYTES]})
                return True
        self._ui(f"No player called {target}.")
        return False

    # ================================================================ display

    def _print_table(self):
        """Show who sits where, and which Wonder each player got."""
        self._ui("\n=== The table (from the shared seed) ===")
        for seat in range(self.state["k"]):
            pid = self.pid_at(seat)
            you = "  <- you" if pid == self.me else ""
            self._ui(f"  seat {seat}: {self.name(pid):<12} {self.state['seats'][seat]['board']}{you}")

    def _print_choices(self):
        """Show the hand and the numbered legal moves."""
        info = self.state["seats"][self.my_seat]
        self._ui(f"\n=== Age {AGE_NAMES[self.age]}, turn {self.turn}  |  coins {info['coins']}"
                 f"  |  wonder stages {info['stages_built']}  |  built: "
                 f"{', '.join(info['built']) or 'nothing yet'} ===")
        self._ui("Your hand: " + ", ".join(self.hand))
        for i, (card_id, action) in enumerate(self.options, start=1):
            self._ui(f"  {i:>2}. {action:<13} {card_id}")
        self._ui(f"Type a number to play (you have {self.turn_timeout:.0f} s).")

    def status(self):
        """/status: everyone's public board."""
        if self.state is None:
            return self._ui(f"Phase: {self.phase}")
        self._ui(f"Phase: {self.phase} {self.step or ''}  Age {AGE_NAMES[self.age]} turn {self.turn}")
        for seat in range(self.state["k"]):
            info = self.state["seats"][seat]
            alive = "" if self.state["live"][seat] else "  (disconnected)"
            self._ui(f"  seat {seat} {self.name(self.pid_at(seat)):<12} {info['board']:<14} "
                     f"coins {info['coins']:>2}  stages {info['stages_built']}  "
                     f"shields {rules.shields(self.state, seat)}  built: "
                     f"{', '.join(info['built']) or '-'}{alive}")

    def _print_results(self, ranked):
        """Final scoreboard."""
        self._ui("\n=========== FINAL SCORES ===========")
        cols = ("military", "treasury", "wonder", "civilian", "scientific", "commercial", "guilds")
        self._ui(f"{'player':<12} " + " ".join(f"{c[:5]:>5}" for c in cols) + "  TOTAL")
        for seat in ranked:
            s = self.scores[seat]
            self._ui(f"{self.name(self.pid_at(seat)):<12} " +
                     " ".join(f"{s[c]:>5}" for c in cols) + f"  {s['total']:>5}")
        self._ui(f"Winner: {self.name(self.pid_at(ranked[0]))}!")
