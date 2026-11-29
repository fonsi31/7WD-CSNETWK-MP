"""
vlog.py - simple logging functions for the 7 Wonders peer program.

Other files should use these functions instead of writing their own
send/receive log messages. This keeps terminal output consistent.
"""

_verbose = False


def set_verbose(enabled):
    """Turn detailed logging on or off."""
    global _verbose
    _verbose = enabled


def message_name(msg_type):
    """Return a readable message name when a message code is known."""
    from constants import MSG_NAMES

    if isinstance(msg_type, str):
        return msg_type

    return MSG_NAMES.get(msg_type, "UNKNOWN_MESSAGE")


def log_send(msg_type, destination="broadcast"):
    """Print a message when this peer sends a packet."""
    if _verbose:
        print(f"[SEND] {message_name(msg_type)} to {destination}")


def log_recv(msg_type, sender="unknown"):
    """Print a message when this peer receives a packet."""
    if _verbose:
        print(f"[RECV] {message_name(msg_type)} from {sender}")


def log_info(message):
    """Print a normal program information message."""
    print(f"[INFO] {message}")


def log_error(message):
    """Print an error message."""
    print(f"[ERROR] {message}")


if __name__ == "__main__":
    # Small manual test. Run: python vlog.py
    set_verbose(True)
    log_send("LOBBY_PRESENCE")
    log_recv("LOBBY_PRESENCE", "Peer 2")
    log_info("Logging test complete")
