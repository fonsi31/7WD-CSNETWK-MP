---
title: "7WD: A Peer-to-Peer UDP Implementation of 7 Wonders"
subtitle: "CSNETWK Machine Project, RFC 7WD-1 · T1 AY 2026–2027"
---

| | |
|---|---|
| **Group members** | Alfonso Cauilan · Drake De Guzman · Zach Baun |
| **Repository** | https://github.com/fonsi31/7WD-CSNETWK-MP |
| **Language** | Python 3 (standard library only) |

# 1. Overview

This project implements **7WD v1** (RFC 7WD-1): a fully decentralized, peer-to-peer version of the card-drafting game *7 Wonders* running over UDP. There is no server, dealer or referee. Every peer:

- finds other players through **broadcast lobby gossip** (Sections 7.1–7.4),
- keeps one **reliable channel** to every other peer, built by us on top of UDP (Section 6),
- derives seating, Wonder boards, guilds and every deal from a **commit-reveal random seed** (Section 7.6),
- plays all 3 Ages with **commit-reveal card selection**, resource trading and military (Sections 7.7–7.10),
- independently computes **every player's final score** and cross-checks it with every other peer (Section 7.11),
- detects and handles **errors and disconnections by consensus** (Sections 10–11).

All 25 message types in the RFC Message Catalog (Section 8.1) are implemented, including chat.

# 2. Requirements

- **Python 3.10 or newer.** Tested on Windows 11 (Python 3.14) and Linux (Python 3.10).
- **No third-party packages** are needed to run the game.
- `openpyxl` is only needed to regenerate `engine/cards.json` from the card spreadsheet (already generated and committed).
- All peers must be on the **same LAN / Wi-Fi** (the lobby uses broadcast, RFC Section 7.1). A phone hotspot works if the school Wi-Fi blocks broadcast between devices.

# 3. Build and Run Instructions

There is nothing to compile. From the project folder:

```
python peer.py --name <your name> --room <room code> --verbose
```

Every player uses the **same room code**. The lobby forms automatically once 3–7 players are present and the roster has been stable for 3 seconds.

## 3.1 Verbose mode (required for checking)

Verbose mode prints **every datagram sent and received** by that peer, one line each, including bare ACKs, retransmissions and PING/PONG:

```
[SEND] -> peer 2 (10.110.12.104:50123) CARD_COMMIT      seq=14 ack=9 flags=A {"age":1,"turn":3,"commitment":"9f86..."}
[RECV] <- peer 3 (10.110.12.105:49811) ACK              seq=0 ack=14 flags=A {}
[SEND] -> peer ? (255.255.255.255:7777) LOBBY_PRESENCE   seq=0 ack=0 flags=- {"lobby_peer_id":"a3f9...",...}
```

Each line shows: direction, peer ID (`?` during the lobby, when the header carries the `0xFFFF` sentinel), the peer's address, message type, sequence number, ack number, flags (`A` = ACK, `R` = RETRANSMIT, `-` = none) and the JSON payload.

- **Turn on at startup:** add `--verbose`.
- **Toggle while running:** type `/verbose`.

## 3.2 Command-line options

| Option | Meaning |
|---|---|
| `--name NAME` | Display name (required) |
| `--room CODE` | Room code; `session_id = SHA256(room_code)[0:16]` (required) |
| `--verbose` | Start with verbose message logging on |
| `--ip ADDR` | Address to advertise in LOBBY_PRESENCE. Default: detected LAN address. Use `127.0.0.1` when running all peers on one machine. |
| `--bcast ADDR` | Broadcast address for the lobby (default `255.255.255.255`; e.g. `192.168.1.255` if the OS requires the subnet broadcast) |
| `--turn-timeout S` | Draft Turn barrier timeout in seconds (default 60; RFC default 8). **All peers must use the same value.** |
| `--auto` | A simple bot plays this peer's cards (for testing) |
| `--loss P` | Simulate packet loss: drop a fraction P of incoming datagrams (e.g. `0.2`) to demonstrate the reliability layer |

## 3.3 In-game commands

| Command | Effect |
|---|---|
| `<number>` | Play that option on your turn (the list shows every legal BUILD / WONDER_STAGE / DISCARD) |
| `/all <text>` | GROUP_MESSAGE to every player |
| `/dm <name> <text>` | DIRECT_MESSAGE to one player |
| `/status` | Show every player's public board (coins, stages, shields, built cards) |
| `/verbose` | Toggle verbose mode |
| `/quit` | Leave (broadcasts DISCONNECT) |

## 3.4 Example: three peers on one machine

Open three terminals in the project folder:

```
python peer.py --name A --room test --ip 127.0.0.1 --verbose
python peer.py --name B --room test --ip 127.0.0.1 --auto
python peer.py --name C --room test --ip 127.0.0.1 --auto
```

## 3.5 Example: several machines

On each laptop (same network, no `--ip`, so the LAN address is detected):

```
python peer.py --name <name> --room 7wd-<group> --verbose
```

Allow Python through the firewall on **private** networks when Windows asks. If peers never find each other, try a phone hotspot or pass `--bcast` with the subnet broadcast address.

## 3.6 Demonstration recipes

- **Reliability under loss:** start every peer with `--loss 0.2`. Verbose mode shows dropped packets, `flags=R` retransmissions with the same sequence number, out-of-order buffering, and the game still ends with identical scores.
- **Disconnection:** start 4 peers with `--turn-timeout 8`, then close one terminal mid-game. The remaining 3 miss two consecutive barriers, mark it DISCONNECTED, skip its seat and finish the game. With only 3 peers, the remaining 2 abort with DISCONNECT `QUORUM_LOST`.

## 3.7 Self-tests

```
python packet.py        # header encode/decode, malformed input rejected
python vlog.py          # verbose line format
python transport.py     # 10 reliable messages under 20% loss + RTT/RTO measurement
python lobby.py         # roster agreement, interop ACKs, lobby timeout
python -m engine.rng    # (also: engine.cards, engine.tableau, engine.trade, engine.rules, engine.scoring)
```

# 4. Architecture

```
                 peer.py         entry point, main loop, keyboard commands
                    │
        ┌───────────┴───────────┐
     lobby.py               session.py      protocol phases, barriers, cross-checks
   (7.1-7.4)              (7.5-7.12, 11)
        │                       │
        │                   engine/          game rules (pure functions)
        └───────────┬───────────┘
              transport.py                   UDP sockets + reliability layer (4, 6, 10)
                    │
               packet.py                     32-byte header + JSON (5)
        constants.py · vlog.py               RFC constants · verbose logging
```

| File | Responsibility | RFC |
|---|---|---|
| `constants.py` | Every message type, flag, timer, port and enumeration string from the RFC | 5, 8, 10 |
| `packet.py` | Encode/decode the 32-byte big-endian header + UTF-8 JSON payload; rejects malformed datagrams | 5 |
| `vlog.py` | Verbose logging of every sent/received datagram; runtime toggle | prerequisite |
| `transport.py` | Lobby socket (port 7777, broadcast) and one game socket; per-peer channels with sequence numbers, cumulative ACKs, bare ACKs, retransmission with exponential backoff, deduplication, in-order delivery, send window of 4; PING/PONG with RTT-based RTO | 4, 6, 10 |
| `lobby.py` | Presence gossip, roster pruning, START_VOTE/ACK quorum, lobby timeout, manifest derivation | 7.1–7.4 |
| `session.py` | HELLO, seed ceremony, ring confirmation, Draft Turns, trading, AGE_END, scoring consensus, GAME_END, chat, ERROR handling, disconnection consensus | 7.5–7.12, 11 |
| `engine/` | Card database, seeded PRNG and dealing, legality and payment, trading prices, military, the 7 scoring categories | 7.6–7.11, App. A |
| `peer.py` | Command-line options, the single-threaded main loop, user commands | — |

**Design notes**

- **Single-threaded event loop.** `transport.poll()` waits up to 50 ms on both sockets with `select`, handles what arrived, then services retransmission and PING timers. A background thread only reads keyboard input into a queue. There are no race conditions on protocol state.
- **Layering.** Transport never interprets game messages; it delivers them upward through a registered callback. The engine never touches the network. `peer.py` creates one `Transport` and passes it to the lobby and session (dependency injection), so no module imports a higher layer.
- **Store, then advance.** `Session.on_message()` only validates and stores what arrived (by phase, Age and turn); `Session.tick()` checks barriers and advances. Messages from a peer that is already one step ahead simply wait until they are needed.
- **Determinism.** All shared randomness comes from the seed via a documented SHA-256 counter-mode PRNG (see Section 6 below, decisions 10–14). The engine is pure, so every peer computes byte-identical game state.

# 5. Protocol Coverage

| Type | Message | Where | Notes |
|---|---|---|---|
| 0x01 | LOBBY_PRESENCE | lobby | Every 2 s, unreliable; roster entries pruned after 6 s |
| 0x02 | LOBBY_LEAVE | lobby | On quit or when giving up |
| 0x03 | LOBBY_START_VOTE | lobby | After 3 s of stable roster; re-proposed until fully ACKed; forced vote at T_LOBBY_TIMEOUT |
| 0x04 | LOBBY_START_ACK | lobby | Only when the roster matches; re-sent on every matching vote |
| 0x05/0x06 | HELLO / HELLO_ACK | session | First reliable message on each channel; T_JOIN_TIMEOUT |
| 0x07/0x08 | SEED_COMMIT / SEED_REVEAL | session | Reveal only after all commitments; mismatch → ERROR COMMITMENT_MISMATCH + disconnect |
| 0x09 | RING_CONFIRM | session | Seat + board cross-checked; mismatch → ERROR RING_MISMATCH |
| 0x0A/0x0B | CARD_COMMIT / CARD_REVEAL | session | Every turn incl. turn 6; card_id revealed only for BUILD; BUILD reveals verified |
| 0x0C | ACTION_ANNOUNCE | session | Public log; validated by the engine on every peer |
| 0x0D | HAND_PASS | session | Left in Ages I/III, right in Age II; empty on turn 6 |
| 0x0E–0x10 | RESOURCE_QUERY / OFFER / BUY | session | Seller computes the buyer's price (discounts); retry once, then DISCARD fallback |
| 0x11 | AGE_END | session | Cumulative shields cross-checked; mismatch → AGE_MISMATCH |
| 0x12 | SCORE_REPORT | session | 7 categories + total cross-checked; mismatch → SCORE_MISMATCH |
| 0x13 | GAME_END | session | Sent exactly once, after all reports agree |
| 0x14 | ERROR | session | All 7 codes; received ERRORs are logged, never crash the peer |
| 0x15/0x16 | PING / PONG | transport | Every 2 s per channel; RTT → RTO; not ACKed or retransmitted |
| 0x17 | DISCONNECT | session | Voluntary quit, quorum loss, and after mesh consensus |
| 0x18/0x19 | DIRECT / GROUP_MESSAGE | session | Only after HELLO; never satisfy a barrier; never in the public log |

**Disconnection handling (Section 11.3).** Broadcast-observable misses are decided by each peer independently: a missed seed, ring or score barrier disconnects immediately; a missed Draft Turn barrier disconnects on the second consecutive miss. A trading timeout is private to the buyer, so the buyer broadcasts `ERROR TIMEOUT` with a fresh `incident_id`. Every other peer then PINGs the accused peer itself (once, plus one retry) and only re-broadcasts the same `incident_id` if it also gets no PONG. The accused peer is marked DISCONNECTED only when **every** other live peer has corroborated that incident. A peer that ignores trade requests but still answers PINGs is therefore never disconnected (tested).

# 6. Interpretations of the RFC

The RFC leaves these points open. Every peer must agree on them, so they are documented here.

| # | Topic | Our interpretation |
|---|---|---|
| 1 | Byte order | Header fields are big-endian (network byte order) |
| 2 | Seed commitment | `SHA256(raw 32-byte nonce)`; nonce and hash sent as lowercase hex |
| 3 | Seed | `SHA256(n_1 ‖ n_2 ‖ …)` over raw nonces of live peers, ascending peer_id |
| 4 | Card commitment | `SHA256(card_id UTF-8 + action UTF-8 + raw 32-byte nonce)`; the card is included for every action |
| 5 | participants_hash | `SHA256(",".join(sorted lobby_peer_ids))`, hex |
| 6 | Ring | peer_ids sorted by `SHA256(seed + peer_id as 1 byte)` |
| 7 | Boards | board names sorted by `SHA256(seed + name)`; seat i gets the i-th |
| 8 | Board side | Side A only (the RFC uses both sides only "if the group has agreed") |
| 9 | Guilds | guild names sorted by `SHA256(seed + name)`; first k+2 |
| 10 | PRNG | `next_u64 = first 8 bytes of SHA256(stream_seed + 4-byte big-endian counter)`, counter from 0 |
| 11 | Per-Age stream | `stream_seed = SHA256(seed + b"AGE" + age as 1 byte)` |
| 12 | Deck order | Spreadsheet row order, each card repeated by its player-count column; Age III appends the selected guilds |
| 13 | Shuffle | Fisher-Yates from the end: `j = next_u64() % (i + 1)` |
| 14 | Dealing | Seat i's hand = `deck[7i : 7i + 7]` |
| 15 | Starting coins | 3 (base game; not stated in the RFC) |
| 16 | AGE_END shields | Cumulative shields so far (what military compares), not only this Age |
| 17 | incident_id | 8 random bytes, hex |
| 18 | Bare ACK | ACK flag + `seq = 0` + empty payload (seq 0 is never a real message); sent immediately on receipt, within T_ACK_DELAY |
| 19 | RTO from RTT | TCP-style `srtt`/`rttvar` smoothing from PING/PONG; `RTO = srtt + 4·rttvar`, clamped to [100 ms, 3.2 s]. The floor is 2 × T_ACK_DELAY so a peer that legally delays its ACK is not retransmitted to. |
| 20 | cost_paid | `coins` = printed coin cost paid to the bank. Trade coins are derived by every peer from `resources_bought` × the buyer's price. |
| 21 | Zero-cost BUILD check | Read literally, Section 7.8 step 5 would reject free cards such as Lumber Yard. We accept a zero-cost BUILD if it is chain-free, costs nothing, or is fully covered by the builder's own production. |
| 22 | Illegal ACTION_ANNOUNCE | ERROR `MALFORMED_MESSAGE` (no closer code exists); every peer applies a DISCARD for that seat instead, keeping honest peers in sync |
| 23 | ERROR before seats exist | `offending_peer` carries the peer_id until the ring is formed |
| 24 | DISCONNECT about another peer | After consensus we add an `offending_peer` field; a DISCONNECT without it means the sender itself is leaving |
| 25 | Turn timeout | Default 60 s instead of 8 s (timers are SHOULD-configurable, Section 10); a human who has not chosen 1 s before the deadline gets an automatic pick |
| 26 | Missed Draft Turn barrier | First miss: wait one more window; second consecutive miss: DISCONNECTED |
| 27 | START_ACK sender | The header carries 0xFFFF, so we also send our `lobby_peer_id` in the ACK; for clients that do not, the sender is matched by source address |
| 28 | Proposing a vote | We only propose when we hold the lowest lobby_peer_id (proposing is a MAY), but accept a vote from any peer |
| 29 | Lobby forced vote | After T_LOBBY_TIMEOUT, one forced vote with a 6 s window; then LOBBY_LEAVE and exit |

# 7. Known Limitations and Deviations

- **Special one-time Wonder powers are not implemented:** Olympia A stage 2 (one free build per Age) and Halikarnassus A stage 2 (build from the discard pile). Those stages can still be built; their cost is paid but the special ability does nothing. Every other stage effect (VP, coins, shields, resources) works. Side B powers do not apply (decision 8).
- **Broadcast-type messages use N−1 unicast sends.** Section 4 says an implementation SHOULD send them as one datagram to the local broadcast address when all peers share a broadcast domain; we always use unicast, which the RFC requires as the fallback anyway.
- **A peer that crashes mid-Age loses the cards in its hand;** the ring skips its seat and the game continues with the remaining hands.
- **No datagram splitting.** Every 7WD message fits in 1200 bytes (the largest, a 7-card HAND_PASS, is far below), so `packet.encode` raises an error instead of splitting.
- **Turn timeout default is 60 s,** not the RFC's 8 s (see decision 25). Peers using different values will disconnect each other.
- **Lobby discovery is LAN-only** (as specified, Section 7.1).
- **Deck secrecy is not provided:** any peer can compute every hand from the seed. This is a known, accepted limitation of the RFC itself (Section 12.1).
- **Testing:** verified on one machine with 3–7 peers, under simulated loss up to 25%, with a crashed peer, with quorum loss, and with a peer that ignores trade requests. Multi-device testing on the demo network will be done before the demo.

# 8. Third-Party Code and Data

- **Card data** (`engine/cards.json`) was generated from the course-provided *Card Database 7WD.xlsx*, which credits the open-source **joffrey-bion/seven-wonders** project (github.com/joffrey-bion/seven-wonders) and the published *7 Wonders* rules (Antoine Bauza / Repos Production).
- **openpyxl** is used only by `engine/make_cards.py` to read the spreadsheet.
- No other third-party libraries are used; everything else is the Python standard library.

# 9. Work Distribution Matrix

> **Check before submitting** that every mark matches what each person actually did (false reporting is academic misconduct).

| Task / Feature | Alfonso Cauilan | Drake De Guzman | Zach Baun |
|---|:-:|:-:|:-:|
| UDP socket handling, message framing, and per-peer channel management | ✓ | | |
| Lobby Phase: presence gossip, roster convergence, session formation | | ✓ | |
| Randomness Ceremony & Ring/Wonder/Guild derivation (commit-reveal) | ✓ | | ✓ |
| Draft Turn engine (commit-reveal, hand pass, all Ages and turns) | ✓ | | ✓ |
| Resource Trading logic | ✓ | | ✓ |
| Military Resolution & End-of-Game scoring consensus | ✓ | | ✓ |
| Peer disconnection consensus & error handling | ✓ | | |
| Message serialisation/deserialisation (all message types) | ✓ | | |
| Verbose mode (message logging, toggle on/off) | ✓ | ✓ | |
| Testing & interoperability | ✓ | ✓ | ✓ |
| README / documentation / AI disclosure | ✓ | | |

*Alfonso Cauilan: networking & protocol integration (packet, transport, session). Drake De Guzman: logging, lobby, CLI entry point (vlog, lobby, initial peer). Zach Baun: game engine (engine/).*

# 10. AI Usage

We used **Claude (Anthropic)** throughout the project, and Drake De Guzman also used **ChatGPT (OpenAI)** for the lobby. The course allows AI assistance if every use is disclosed and all AI-produced code is reviewed, tested and understood by the group. Below is exactly what it was used for.

| Part | Who wrote it | How AI was used |
|---|---|---|
| Learning the protocol | — | Explanations of the RFC, UDP sockets, sliding windows, cumulative ACKs, RTT/RTO estimation and the game rules |
| Team guide used during development (interfaces, coding conventions, RFC interpretations, checklist; its interpretations are reproduced in Section 6) | Claude, decisions agreed by the team | Drafted by Claude; the team reviewed and agreed on every interpretation |
| `constants.py` | Claude | Transcribed from RFC Sections 5, 8 and 10; reviewed by Alfonso Cauilan |
| `packet.py` | Alfonso Cauilan | Step-by-step guidance on `struct` and validation; Claude reviewed it and pointed out bugs, which Alfonso Cauilan fixed |
| `vlog.py` | Drake De Guzman (first version), Alfonso Cauilan (current format) | Claude specified the required output format and reviewed both versions |
| `transport.py`: sockets, lobby broadcast, reliable channels (seq/ACK, retransmission, window, dedup, ordering) | Alfonso Cauilan | Written from a skeleton provided by Claude; Claude reviewed each stage and pointed out bugs, which Alfonso Cauilan fixed; Claude ran the packet-loss tests |
| `transport.py`: PING/PONG and RTT-based RTO | Claude | Written by Claude; reviewed and tested by Alfonso Cauilan |
| `engine/` (cards, PRNG, rules, trading, scoring) | Claude, via Zach Baun | Generated with Claude from the team guide and the card spreadsheet; reviewed and self-tested by Zach Baun |
| `lobby.py` | Drake De Guzman, with ChatGPT | Drake used **ChatGPT** to help write the first version; Claude then reviewed it, fixed interoperability issues (vote/ACK formats), implemented the T_LOBBY_TIMEOUT forced-vote rule, and added tests |
| `session.py` | Claude | Written by Claude from the RFC and the team guide; reviewed and tested by the team on Windows (single-machine and multi-peer games) |
| `peer.py` | Drake De Guzman (argument parsing), Claude (main loop and commands) | — |
| Testing | Team + Claude | Claude wrote and ran simulated tests (3–7 players, packet loss, crashes, quorum loss, ignored trade requests); the team ran real games on Windows |
| README | Claude, completed by the team | Drafted by Claude; the team filled in names, the work matrix and test results, and checked this section for accuracy |

**Tools used:** Claude (Anthropic), by all members; ChatGPT (OpenAI), by Drake De Guzman for `lobby.py`.

**How we verified AI-generated work.** Every file has a runnable self-test, and every AI-written change was run before it was committed. We tested complete games with every peer reaching identical final scores, under simulated packet loss and with crashed peers. Before the demo, each member walks the others through the code they did not write, so that every member can explain any part of the submission.
