# 7WD Team Guide

Read this before writing code. If you want to change anything in **Interfaces** or **RFC Decisions**, tell the group first. Everything else is guidance.

**Target:** a working, explainable game that scores about 60–70 of 100 points.
**Rule #1:** every member must be able to explain every file at the demo, including code you didn't write and code AI wrote.

---

## 1. Roles

| Member | Role | Owns |
|---|---|---|
| Member 1 | Networking | `packet.py`, `transport.py`, PING/PONG, HELLO, DISCONNECT |
| Member 2 | Protocol / flow | `vlog.py`, `peer.py`, `lobby.py`, `session.py`, chat |
| Member 3 | Game engine | `engine/` (cards, rng, rules, scoring), ERROR codes, README |

"Owns" means you write it and review changes to it. Anyone can read anything.

---

## 2. Project structure

```
7WD/
├── peer.py          # entry point: args, main loop, CLI commands
├── constants.py     # ALL RFC numbers/strings. Never hardcode these elsewhere
├── packet.py        # Section 5: message <-> bytes
├── vlog.py          # verbose logging (every send/recv goes through here)
├── transport.py     # Section 6: sockets, channels, seq/ACK/retransmit
├── lobby.py         # Section 7.1–7.4: presence, roster, vote/ack, manifest
├── session.py       # Section 7.5–7.12: phase state machine, barriers
└── engine/
    ├── cards.json   # generated once from Card Database 7WD.xlsx
    ├── rng.py       # deterministic PRNG + shuffle
    ├── rules.py     # deal, affordability, apply actions, military
    └── scoring.py   # Section 7.11, 7 categories
```

### Layer rules (do not break these)

```
peer.py  →  session.py / lobby.py  →  transport.py  →  packet.py
                    ↓
                 engine/
```

- **`engine/` never imports socket, transport, session or vlog.** It contains pure functions only: same input, same output.
- **`packet.py` doesn't know about sockets.** It only converts bytes.
- **`transport.py` doesn't know game rules.** It moves messages reliably.
- **Only `session.py` / `lobby.py` decide WHEN to send WHICH message.**

---

## 3. Interfaces

### packet.py (done)
```python
@dataclass
class Packet:
    msg_type: int; flags: int; session_id: bytes
    sender_id: int; seq: int; ack: int; payload: dict

class MalformedMessage(Exception): ...

make_session_id(room_code: str) -> bytes                     # 16 raw bytes
encode(msg_type, session_id, sender_id, seq, ack, flags, payload: dict) -> bytes
decode(data: bytes) -> Packet                                # raises MalformedMessage
```

### vlog.py
```python
set_verbose(on: bool)
is_verbose() -> bool
log_send(pkt: Packet, peer_id, addr)     # addr = (ip, port)
log_recv(pkt: Packet, peer_id, addr)
log_info(msg: str)
log_error(msg: str)
```
Required output format (one line per datagram, including bare ACKs and retransmits):
```
[SEND] -> peer 2 (10.110.12.104:50123) CARD_COMMIT seq=14 ack=9 flags=A {"age":1,"turn":3,"commitment":"9f86..."}
[RECV] <- peer 3 (10.110.12.105:49811) ACK         seq=0  ack=14 flags=A {}
```
Flags: `A` = ACK, `R` = RETRANSMIT, `-` = none. For lobby messages, print `peer ?` and the source address.

### transport.py
```python
class Transport:
    def __init__(self, session_id: bytes, my_peer_id: int, bcast_addr: str): ...
    game_port -> int                        # ephemeral port, advertise in LOBBY_PRESENCE

    # lobby (unreliable, sender = 0xFFFF, to bcast_addr:7777)
    lobby_broadcast(msg_type, payload: dict)

    # after the manifest exists
    add_peer(peer_id: int, addr: tuple)     # create a Channel
    remove_peer(peer_id: int)
    send(peer_id, msg_type, payload)        # reliable unless msg_type in UNRELIABLE
    broadcast(msg_type, payload)            # one send() per live peer
    set_handler(fn)                         # fn(sender_id, msg_type, payload, addr)
    poll(timeout=0.05)                      # receive + deliver in-order + retransmit + bare ACKs
    channel_failed(peer_id) -> bool         # RETRY_MAX exceeded
    rtt(peer_id) -> float | None
```
Channel state per peer: `next_seq`, `unacked {seq: (bytes, sent_at, retries)}`, `rto`, `expected_seq`, `reorder_buffer {seq: Packet}`, `last_ack_sent`, `failed`.

### lobby.py
```python
class Lobby:
    def __init__(self, transport, room_code, display_name, my_ip): ...
    tick()                                   # beacons, pruning, vote/ack, timeouts
    on_message(msg_type, payload, addr)
    done -> bool
    manifest -> list[dict]   # [{"peer_id":1,"lobby_peer_id":..,"display_name":..,"host":..,"port":..}, ...]
```

### session.py
```python
class Session:
    def __init__(self, transport, manifest, my_peer_id): ...
    tick()                                   # barriers + timeouts
    on_message(sender_id, msg_type, payload, addr)
    choose(card_id: str, action: str)        # called by the CLI when the player picks
    phase -> str                             # "DISCOVERING", "SEEDING", "DRAFT", "SCORING", "DONE", "ABORTED"
```

### engine/
```python
load_cards() -> dict                         # card_id -> card info
load_boards() -> dict                        # board name -> {"A": {...}, "B": {...}}

ring_order(seed: bytes, peer_ids: list[int]) -> list[int]         # index = seat
assign_boards(seed: bytes, k: int) -> list[tuple[str, str]]       # (board, side) per seat
select_guilds(seed: bytes, k: int) -> list[str]
deal(seed: bytes, age: int, k: int) -> list[list[str]]            # hands, index = seat

new_state(seats: list[dict]) -> dict
legal_actions(state, seat, hand) -> list[tuple[str, str]]         # (card_id, action)
affordable(state, seat, card_id) -> bool
can_build_stage(state, seat) -> bool
apply(state, seat, announce: dict)           # apply one ACTION_ANNOUNCE payload
shields(state, seat) -> int
resolve_military(state, age)
score(state, seat) -> dict                   # military, treasury, wonder, civilian,
                                             # scientific, commercial, guilds, total
```

### Game state shape (the same on every peer)
```python
state = {
  "k": 3,
  "seat_of": {1: 0, 2: 2, 3: 1},            # peer_id -> seat
  "peer_at": [1, 3, 2],                     # seat -> peer_id
  "live": [True, True, True],               # per seat
  "seats": [
    {"board": "Gizah", "side": "A", "coins": 3,
     "built": ["Lumber Yard"], "stages_built": 0,
     "military_tokens": []},
    ...
  ],
  "age": 1, "turn": 1,
  "discard_pile_count": 0,
}
```
Your own hand is **not** in `state`. Session keeps `my_hand` separately.

---

## 4. Conventions

- **IDs:** `peer_id` is 1..k (manifest, header). `seat` is 0..k-1 (ring position, payloads). **They are different.** Always convert through `seat_of` / `peer_at`.
- **card_id:** the exact "Card Name" string from the spreadsheet, byte for byte (`"Clay Pit"`, `"Builders Guild"`).
- **Resources:** uppercase strings from `constants.RESOURCES` (`"WOOD"`).
- **Hex on the wire:** lowercase, no `0x` (hashes = 64 characters, nonces = 64 characters, lobby_peer_id = 32 characters).
- **Time:** `time.monotonic()` for every timer. Never `time.time()`.
- **Randomness:** `secrets.token_bytes(32)` for nonces/IDs. **Never import `random`** anywhere in the project.
- **Neighbors:** left = seat − 1, right = seat + 1 (mod k), skipping dead seats.
- **Pass direction:** `constants.PASS_DIRECTION[age]` (Age I/III left, Age II right).

---

## 5. RFC Decisions (gaps the RFC doesn't settle)

These go into the README under "Interpretations / Deviations."

| # | Topic | Decision |
|---|---|---|
| 1 | Byte order | Big-endian (`!` in struct) |
| 2 | `SHA256(n_P)` (seed commit) | Hash the **raw 32 bytes** of the nonce. Send nonce/commitment as lowercase hex. |
| 3 | `seed` | `SHA256(n_1 ‖ n_2 ‖ …)`, raw nonce bytes, ascending peer_id, live peers only. Result = 32 raw bytes. |
| 4 | Card commit | `SHA256(card_id.encode("utf-8") + action.encode("utf-8") + nonce_raw_32)`. The card is included even for WONDER_STAGE/DISCARD. |
| 5 | `participants_hash` | `SHA256(",".join(sorted_lobby_peer_ids).encode())`, hex |
| 6 | Ring | Sort peer_ids by `SHA256(seed + bytes([peer_id]))` ascending → seat order |
| 7 | Boards | Sort the 7 board names by `SHA256(seed + name.encode())`; seat i gets board i |
| 8 | Board side | **Side A only** (simplifies special powers; RFC allows it, since both sides only apply "if the group has agreed") |
| 9 | Guilds | Sort the 10 guild names by `SHA256(seed + name.encode())`, take first k+2 |
| 10 | PRNG | `next_u64()`: `int.from_bytes(SHA256(stream_seed + counter.to_bytes(4,"big"))[:8], "big")`, counter starts at 0 and increments per call |
| 11 | Per-Age stream | `stream_seed = SHA256(seed + b"AGE" + bytes([age]))` |
| 12 | Deck build | Rows in spreadsheet order, each repeated `Count @kp` times consecutively. Age III: base cards, then the selected guilds in their sorted order. |
| 13 | Shuffle | Fisher-Yates: `for i in range(n-1, 0, -1): j = next_u64() % (i+1); swap(i, j)` |
| 14 | Dealing | Seat i's hand = `deck[7*i : 7*i+7]` |
| 15 | Starting coins | 3 |
| 16 | AGE_END shields | Cumulative total shields, not just this Age |
| 17 | incident_id | `secrets.token_hex(8)` |
| 18 | Skipped (document as limitations) | Special Wonder powers (Olympia A stage 2 free build, Halikarnassus discard build), Babylon B. Trading only if time allows; otherwise an unaffordable card is never offered as BUILD. |
| 19 | Bare ACK | ACK flag + `seq = 0` + empty payload; type field = the type of the message being acknowledged. Sent immediately (within T_ACK_DELAY). |
| 20 | RTO from RTT | PING every 2 s per channel; `srtt`/`rttvar` smoothed like TCP; `rto = srtt + 4*rttvar`, clamped to [100 ms, 3.2 s] (floor = 2 x T_ACK_DELAY). |
| 21 | `cost_paid` on the wire | `coins` = the card's printed coin cost (to the bank). Trade coins are not sent separately: every peer derives them from `resources_bought` x the BUYER's price (7.9). Session translates to the engine's `{bank,left,right}`. |
| 22 | Zero-cost BUILD check (7.8 step 5) | Read literally, the RFC would flag free cards (e.g. Lumber Yard) as violations. We let the engine check legality: a zero-cost BUILD is legal if it is chain-free, has no cost, or is fully covered by own production. |
| 23 | Illegal ACTION_ANNOUNCE | Broadcast ERROR `MALFORMED_MESSAGE` (no closer code exists) and every peer applies a DISCARD for that seat instead, so honest peers stay in sync. |
| 24 | ERROR `offending_peer` before seats exist | Seats only exist after the seed. Before that we send the offender's peer_id. |
| 25 | DISCONNECT about another peer | After mesh consensus we broadcast DISCONNECT with an extra `offending_peer` field. A DISCONNECT *without* it means "the sender is leaving". |
| 26 | Turn timeout | `--turn-timeout` (RFC default 8 s; use ~60 s with humans). A human who has not picked 1 s before the deadline gets an automatic pick, so they never miss their own barrier. |
| 27 | Missed Draft Turn barrier | First miss: wait one more window. Second consecutive miss: DISCONNECTED (11.3). Seed/ring/score barriers: one miss = DISCONNECTED. |
| 29 | Turn timeout default | `--turn-timeout` defaults to 60 s (RFC default 8 s is too short for humans; timers are SHOULD-configurable, Section 10). **Every peer must use the same value**, since it is how long OTHERS wait for you. |
| 28 | Who sent a START_ACK | The header says 0xFFFF, so we add our `lobby_peer_id` to the ACK (extra field). For clients that do not, we match the source address against advertised game addresses. |

**Decisions 10–14 must be identical on every peer** or the hands diverge. Write `engine/rng.py` once, test it, and don't touch it after that.

---

## 6. Coding standards

1. **No magic numbers.** Use `constants.CARD_COMMIT`, not `0x0A`. `T_TURN_TIMEOUT`, not `8`.
2. **Names:** `snake_case` for functions/variables, `PascalCase` for classes, `UPPER_CASE` for constants.
3. **Every function gets a one-line docstring** saying what it does. Reference the RFC section where relevant: `"""Section 7.6 step 3: verify reveals and compute seed."""`
4. **Small functions.** If a function is over ~40 lines, split it.
5. **Never crash on network input.** Anything from `decode()` can be garbage. Catch `MalformedMessage`, log it, send ERROR, continue.
6. **Never trust payload fields.** Use `payload.get("age")` and validate before using. A missing field is `MALFORMED_MESSAGE`.
7. **Every send/recv goes through `vlog`.** No raw `print()` for protocol traffic.
8. **Each file gets a test block** under `if __name__ == "__main__":` that runs with `python <file>.py`.
9. **No dead code / commented-out blocks** in commits.
10. **Engine functions are pure:** no globals, no I/O, no randomness except from `rng.py` with the seed.

---

## 7. Git workflow

```
git pull                       # ALWAYS before you start
# ...code...
python <your_file>.py          # make sure its tests pass
git add <files>
git commit -m "lobby: add roster pruning"     # "<area>: <what>"
git pull                       # get others' work, fix conflicts
git push
```

- Commit through **git**, not "Add files via upload" on the website. Commits are your evidence for the Work Distribution Matrix.
- Commit small and often (every working piece).
- **Don't edit a file someone else owns** without telling them. Prevents conflicts.
- Never commit broken code to main. If it doesn't run, don't push it.

---

## 8. AI usage rules

- Allowed: explaining concepts, reviewing code, debugging, boilerplate.
- **Every AI use goes into `AI_LOG.md`**: date, tool, what you asked, what you used. Takes 30 seconds each time, and the README's AI section writes itself from it.
- **Don't commit AI code you can't explain line by line.** The demo can zero you for it.

---

## 9. Checklist

### Prerequisite (no grading without this)
- [ ] `--verbose` prints every sent/received datagram with peer, address, type, seq, ack, flags, payload
- [ ] `/verbose` toggles it at runtime

### Checkpoint 1 (tonight): lobby + chat (≈27 pts)
- [ ] `transport.py`: sockets (lobby 7777 with REUSEADDR/BROADCAST + ephemeral game socket)
- [ ] `transport.py`: channels, seq/ACK, retransmit with backoff, dedupe, in-order delivery, bare ACK after 50 ms
- [ ] LOBBY_PRESENCE every 2 s, roster pruning after 6 s
- [ ] LOBBY_LEAVE on quit
- [ ] LOBBY_START_VOTE after 3 s stable with 3–7 peers; re-broadcast if no full ACK
- [ ] LOBBY_START_ACK when roster matches; T_LOBBY_TIMEOUT 120 s enforced
- [ ] Manifest: peer_id 1..k by sorted lobby_peer_id
- [ ] HELLO / HELLO_ACK to every peer, T_JOIN_TIMEOUT
- [ ] PING / PONG, RTT measured, RTO seeded from it
- [ ] DIRECT_MESSAGE (`/dm <peer> <text>`), GROUP_MESSAGE (`/all <text>`)
- [ ] **Test:** 3 terminals find each other, connect, chat

### Checkpoint 2 (day 2): full game runs (≈+45 pts)
- [ ] `cards.json` + `rng.py` (same seed gives the same deck every run)
- [ ] SEED_COMMIT → barrier → SEED_REVEAL → verify → seed
- [ ] Ring, boards, guilds derived; RING_CONFIRM sent and checked
- [ ] Deal per Age
- [ ] CARD_COMMIT → barrier (T_TURN_TIMEOUT) → CARD_REVEAL → verify
- [ ] ACTION_ANNOUNCE (BUILD/WONDER_STAGE/DISCARD), applied to every peer's state
- [ ] Chain check on zero-cost BUILD
- [ ] HAND_PASS in the correct direction; turn 6 sends empty cards
- [ ] AGE_END with shields, military resolved, cross-checked
- [ ] **Test:** a full 3-Age game completes on 3 terminals

### Checkpoint 3 (day 3 morning): scoring + errors
- [ ] All 7 scoring categories (science with wildcards maximized)
- [ ] SCORE_REPORT cross-check, GAME_END once, ties broken by coins
- [ ] ERROR with correct code: COMMITMENT_MISMATCH, RING_MISMATCH, AGE_MISMATCH, SCORE_MISMATCH, MALFORMED_MESSAGE, OUT_OF_PHASE, TIMEOUT
- [ ] DISCONNECT: single-miss for seed/score barriers, two missed turns, RETRY_MAX on all channels
- [ ] Dead seat skipped for passing and military
- [ ] (If time) Trading: QUERY/OFFER/BUY, discounts, timeout → discard, incident_id consensus
- [ ] **Test:** multi-device on the demo network (phone hotspot fallback)

### Code freeze (day 3 noon), then
- [ ] README (PDF): build/run, verbose mode, Work Distribution Matrix, AI usage, known limitations, the Section 5 decisions above
- [ ] Every member explains every file to the others out loud
- [ ] Every peer starts in verbose mode on the demo network

---

## 10. How to run

```
python peer.py --name A --room test --verbose
python peer.py --name B --room test --verbose
python peer.py --name C --room test --verbose
```
Options: `--bcast 10.110.255.255` (broadcast address override), `--ip 10.110.12.104` (address to advertise).
