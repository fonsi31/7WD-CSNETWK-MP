"""
vlog.py - simple logging functions for the 7 Wonders peer program.

Other files should use these functions instead of writing their own
send/receive log messages. This keeps terminal output consistent.
"""

import json
from constants import MSG_NAMES, FLAG_ACK, FLAG_RETRANSMIT, LOBBY_SENTINEL

_verbose = False

def set_verbose(enabled):
    """Turn detailed logging on or off."""
    global _verbose
    _verbose = enabled


def message_name(msg_type):
    """Return a readable message name when a message code is known."""

    if isinstance(msg_type, str):
        return msg_type

    return MSG_NAMES.get(msg_type, "UNKNOWN_MESSAGE")

def log_info(message):
    """Print a normal program information message."""
    print(f"[INFO] {message}")


def log_error(message):
    """Print an error message."""
    print(f"[ERROR] {message}")

def is_verbose():
    """Return True if verbose logging is on."""
    return _verbose

def format_flags(flags):
    """Turn the flags byte into letters: A = ACK, R = RETRANSMIT, - = none."""
    out = ""

    if flags & FLAG_ACK:
        out = out + "A"
    if flags & FLAG_RETRANSMIT:
        out = out + "R"

    return out or "-"

def format_peer(peer_id, addr):
    """'peer 2 (10.0.0.5:50123)', or 'peer ?' during the lobby."""
    who = "?" if peer_id == LOBBY_SENTINEL or peer_id is None else str(peer_id)
    return f"peer {who} ({addr[0]}:{addr[1]})"

def format_type(pkt):
    """Message name, or 'ACK' for a bare ACK (ACK flag set, empty payload)."""
    if (pkt.flags & FLAG_ACK) and pkt.seq == 0 and pkt.payload == {}:
        return "ACK"

    return message_name(pkt.msg_type)

def _log_packet(direction, arrow, pkt, peer_id, addr):
    """Print one datagram as a single readable line."""
    if not _verbose:
        return
    payload = json.dumps(pkt.payload, separators=(",", ":"))
    print(f"[{direction}] {arrow} {format_peer(peer_id, addr)} "
          f"{format_type(pkt):<16} seq={pkt.seq} ack={pkt.ack} "
          f"flags={format_flags(pkt.flags)} {payload}")

def log_send(pkt, peer_id, addr):
    """Log an outgoing datagram (call once per actual sendto)."""
    _log_packet("SEND", "->", pkt, peer_id, addr)

def log_recv(pkt, peer_id, addr):
    """Log an incoming datagram (call for every decoded packet)."""
    _log_packet("RECV", "<-", pkt, peer_id, addr)
    
if __name__ == "__main__":
    from packet import Packet, make_session_id
    sid = make_session_id("test")
    set_verbose(True)

    log_send(Packet(0x0A, 0x01, sid, 1, 14, 9, {"age": 1, "turn": 3, "commitment": "9f86ab"}),
             2, ("10.110.12.104", 50123))
    log_recv(Packet(0x0A, 0x01, sid, 3, 0, 14, {}), 3, ("10.110.12.105", 49811))   # bare ACK
    log_send(Packet(0x01, 0x00, sid, 0xFFFF, 0, 0, {"display_name": "A"}),
             0xFFFF, ("255.255.255.255", 7777))                                      # lobby
    log_send(Packet(0x0B, 0x03, sid, 1, 15, 9, {"age": 1}), 2, ("10.110.12.104", 50123))  # A+R
    log_recv(Packet(0x06, 0x01, sid, 2, 1, 1, {}), 2, ("10.110.12.104", 50123))

    set_verbose(False)
    log_send(Packet(0x05, 0, sid, 1, 1, 0, {}), 2, ("1.2.3.4", 5))   # must print nothing
    log_info("vlog test complete")