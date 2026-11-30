"""
constants.py - every fixed value defined by RFC 7WD-1.
Import this everywhere; never hardcode these numbers in other files.
"""

# ---------------------------------------------------------------
# Section 5 - Common Packet Format
# ---------------------------------------------------------------
VERSION = 1
HEADER_FMT = "!BBBB16sHHII"   # big-endian: Ver, Type, Flags, Reserved,
                              # SessionID(16), SenderPeerID, PayloadLen, Seq, Ack
HEADER_SIZE = 32
MAX_DATAGRAM = 1200           # bytes; split rather than rely on IP fragmentation
LOBBY_SENTINEL = 0xFFFF       # Sender Peer ID during the Lobby Phase

# Flags byte
FLAG_ACK = 0x01               # bit 0
FLAG_RETRANSMIT = 0x02        # bit 1

# ---------------------------------------------------------------
# Section 8.1 - Message types
# ---------------------------------------------------------------
LOBBY_PRESENCE   = 0x01
LOBBY_LEAVE      = 0x02
LOBBY_START_VOTE = 0x03
LOBBY_START_ACK  = 0x04
HELLO            = 0x05
HELLO_ACK        = 0x06
SEED_COMMIT      = 0x07
SEED_REVEAL      = 0x08
RING_CONFIRM     = 0x09
CARD_COMMIT      = 0x0A
CARD_REVEAL      = 0x0B
ACTION_ANNOUNCE  = 0x0C
HAND_PASS        = 0x0D
RESOURCE_QUERY   = 0x0E
RESOURCE_OFFER   = 0x0F
RESOURCE_BUY     = 0x10
AGE_END          = 0x11
SCORE_REPORT     = 0x12
GAME_END         = 0x13
ERROR            = 0x14
PING             = 0x15
PONG             = 0x16
DISCONNECT       = 0x17
DIRECT_MESSAGE   = 0x18
GROUP_MESSAGE    = 0x19

# Type code -> name, for verbose logging
MSG_NAMES = {
    LOBBY_PRESENCE: "LOBBY_PRESENCE",
    LOBBY_LEAVE: "LOBBY_LEAVE",
    LOBBY_START_VOTE: "LOBBY_START_VOTE",
    LOBBY_START_ACK: "LOBBY_START_ACK",
    HELLO: "HELLO",
    HELLO_ACK: "HELLO_ACK",
    SEED_COMMIT: "SEED_COMMIT",
    SEED_REVEAL: "SEED_REVEAL",
    RING_CONFIRM: "RING_CONFIRM",
    CARD_COMMIT: "CARD_COMMIT",
    CARD_REVEAL: "CARD_REVEAL",
    ACTION_ANNOUNCE: "ACTION_ANNOUNCE",
    HAND_PASS: "HAND_PASS",
    RESOURCE_QUERY: "RESOURCE_QUERY",
    RESOURCE_OFFER: "RESOURCE_OFFER",
    RESOURCE_BUY: "RESOURCE_BUY",
    AGE_END: "AGE_END",
    SCORE_REPORT: "SCORE_REPORT",
    GAME_END: "GAME_END",
    ERROR: "ERROR",
    PING: "PING",
    PONG: "PONG",
    DISCONNECT: "DISCONNECT",
    DIRECT_MESSAGE: "DIRECT_MESSAGE",
    GROUP_MESSAGE: "GROUP_MESSAGE",
}

# Directed messages (sent to one peer); everything else is broadcast
DIRECTED = {
    HELLO, HELLO_ACK, HAND_PASS,
    RESOURCE_QUERY, RESOURCE_OFFER, RESOURCE_BUY,
    PING, PONG, DIRECT_MESSAGE,
}

# NOT carried by the Section 6 reliability layer (no seq, no ACK, no retransmit)
#   - LOBBY_*: no manifest peer_id exists yet (Section 7.4 / 8.1)
#   - PING/PONG: measure RTT, MUST NOT be retransmitted or ACKed (Section 8.1)
#   - DISCONNECT: "best-effort" (Section 8.3) - send a few times instead
UNRELIABLE = {
    LOBBY_PRESENCE, LOBBY_LEAVE, LOBBY_START_VOTE, LOBBY_START_ACK,
    PING, PONG, DISCONNECT,
}

# ---------------------------------------------------------------
# Section 8.2 - Shared enumerations (exact strings on the wire)
# ---------------------------------------------------------------
ACTION_BUILD = "BUILD"
ACTION_WONDER_STAGE = "WONDER_STAGE"
ACTION_DISCARD = "DISCARD"
ACTIONS = (ACTION_BUILD, ACTION_WONDER_STAGE, ACTION_DISCARD)

RESOURCES = ("WOOD", "ORE", "CLAY", "STONE", "GLASS", "PAPYRUS", "TEXTILE")
RAW_MATERIALS = ("WOOD", "ORE", "CLAY", "STONE")
MANUFACTURED_GOODS = ("GLASS", "PAPYRUS", "TEXTILE")

ERR_COMMITMENT_MISMATCH = "COMMITMENT_MISMATCH"
ERR_RING_MISMATCH = "RING_MISMATCH"
ERR_AGE_MISMATCH = "AGE_MISMATCH"
ERR_SCORE_MISMATCH = "SCORE_MISMATCH"
ERR_MALFORMED_MESSAGE = "MALFORMED_MESSAGE"
ERR_OUT_OF_PHASE = "OUT_OF_PHASE"
ERR_TIMEOUT = "TIMEOUT"

DC_USER_QUIT = "USER_QUIT"
DC_QUORUM_LOST = "QUORUM_LOST"
DC_PROTOCOL_VIOLATION = "PROTOCOL_VIOLATION"
DC_TIMEOUT = "TIMEOUT"

MAX_CHAT_BYTES = 1000         # Section 8.3, DIRECT/GROUP_MESSAGE text limit

# ---------------------------------------------------------------
# Section 10 - Timing parameters (seconds)
# ---------------------------------------------------------------
T_ACK_DELAY = 0.05
RTO_INIT = 0.2
RTO_MAX = 3.2
RETRY_MAX = 6
SEND_WINDOW = 4               # max unACKed messages in flight per channel (6.1)

T_JOIN_TIMEOUT = 10
T_SEED_TIMEOUT = 10
T_TURN_TIMEOUT = 8
T_RESOURCE_TIMEOUT = 5
T_SCORE_TIMEOUT = 10

T_LOBBY_ANNOUNCE_INTERVAL = 2
T_LOBBY_STALE = 6
T_LOBBY_QUIET = 3
T_LOBBY_TIMEOUT = 120

# Stage 3: our own choices (not in the RFC) - see TEAM_GUIDE decision #20
PING_INTERVAL = 2.0               # seconds between PINGs per channel
RTO_MIN = 2 * T_ACK_DELAY         # never retransmit faster than a peer may delay its ACK

# ---------------------------------------------------------------
# Section 1.3 / 7.1 - Session limits and ports
# ---------------------------------------------------------------
LOBBY_PORT = 7777
DEFAULT_BROADCAST_ADDR = "255.255.255.255"
MIN_PLAYERS = 3
MAX_PLAYERS = 7

# ---------------------------------------------------------------
# Game rules (base game; not stated in the RFC - see README)
# ---------------------------------------------------------------
STARTING_COINS = 3
DISCARD_COINS = 3
CARDS_PER_HAND = 7
TURNS_PER_AGE = 6
AGES = (1, 2, 3)
TRADE_BASE_PRICE = 2
TRADE_DISCOUNT_PRICE = 1
MILITARY_WIN_VP = {1: 1, 2: 3, 3: 5}
MILITARY_LOSS_VP = -1

# Pass direction per Age (Section 3): Ages I and III pass left, Age II right
PASS_LEFT = "LEFT"
PASS_RIGHT = "RIGHT"
PASS_DIRECTION = {1: PASS_LEFT, 2: PASS_RIGHT, 3: PASS_LEFT}
