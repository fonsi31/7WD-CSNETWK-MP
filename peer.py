"""
peer.py - starting point for one 7 Wonders peer: lobby, then the game.

Run (one terminal per player):
    python peer.py --name A --room 7wd-ourgroup --verbose

Commands while running:
    <number>            play that option on your turn
    /all <text>         chat to everyone (GROUP_MESSAGE)
    /dm <name> <text>   chat to one player (DIRECT_MESSAGE)
    /status             show everyone's board
    /verbose            toggle verbose message logging on/off
    /quit               leave the game (DISCONNECT)
"""

import argparse
import queue
import socket
import sys
import threading
import time

import packet
import vlog
from constants import DEFAULT_BROADCAST_ADDR, LOBBY_SENTINEL

# RFC default T_TURN_TIMEOUT is 8 s, too short for a human choosing a card.
# Timers are SHOULD-configurable (Section 10); ALL peers must use the same value
# (TEAM_GUIDE decision #29).
DEFAULT_TURN_TIMEOUT = 60.0
from lobby import Lobby
from session import Session, auto_player
from transport import Transport


def get_arguments():
    """Read the options entered when the program is started."""
    parser = argparse.ArgumentParser(description="Start a 7 Wonders peer.")
    parser.add_argument("--name", required=True, help="The display name of this player.")
    parser.add_argument("--room", required=True, help="The room code to join.")
    parser.add_argument("--verbose", action="store_true",
                        help="Show every sent and received message.")
    parser.add_argument("--bcast", default=DEFAULT_BROADCAST_ADDR,
                        help="Broadcast address for the lobby (e.g. 192.168.1.255).")
    parser.add_argument("--ip", default=None,
                        help="IP address to advertise (default: detected LAN address).")
    parser.add_argument("--auto", action="store_true",
                        help="Let a simple bot play this peer's cards (for testing).")
    parser.add_argument("--loss", type=float, default=0.0,
                        help="Simulate packet loss, e.g. 0.2 drops 20%% of incoming packets.")
    parser.add_argument("--turn-timeout", type=float, default=DEFAULT_TURN_TIMEOUT,
                        help="Seconds per Draft Turn barrier (default 60; RFC default is 8). "
                             "Every peer must use the same value.")
    return parser.parse_args()


def detect_ip():
    """Find this machine's LAN address (no packet is actually sent)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("8.8.8.8", 80))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


def start_input_thread():
    """Read keyboard lines in the background so the network loop never blocks."""
    lines = queue.Queue()

    def reader():
        """Push each typed line into the queue."""
        for line in sys.stdin:
            lines.put(line.strip())
        lines.put("/quit")                      # stdin closed

    threading.Thread(target=reader, daemon=True).start()
    return lines


def handle_command(line, session):
    """Handle one typed line. Returns False when the user wants to quit."""
    if not line:
        return True
    if line == "/verbose":
        vlog.set_verbose(not vlog.is_verbose())
        print(f"Verbose mode {'ON' if vlog.is_verbose() else 'OFF'}")
    elif line == "/quit":
        return False
    elif session is None:
        print("Still in the lobby: only /verbose and /quit work right now.")
    elif line == "/status":
        session.status()
    elif line.startswith("/all "):
        session.chat_all(line[5:])
    elif line.startswith("/dm "):
        parts = line.split(" ", 2)
        if len(parts) == 3:
            session.chat_dm(parts[1], parts[2])
        else:
            print("Usage: /dm <name> <text>")
    elif line.isdigit():
        session.choose_index(int(line))
    else:
        print("Commands: <number>, /all, /dm, /status, /verbose, /quit")
    return True


def main():
    """Lobby, then the game; one single-threaded network loop throughout."""
    args = get_arguments()
    player_name = args.name.strip()
    room_code = args.room.strip()
    if not player_name or not room_code:
        print("[ERROR] Player name and room code cannot be empty.")
        return 1

    vlog.set_verbose(args.verbose)
    my_ip = args.ip or detect_ip()
    transport = Transport(packet.make_session_id(room_code), args.bcast)
    transport.drop_rate = args.loss
    lobby = Lobby(transport, room_code, player_name, my_ip)
    session = None

    def handler(sender, msg_type, payload, addr):
        """Lobby traffic goes to the lobby, everything else to the session."""
        if sender == LOBBY_SENTINEL:
            lobby.on_message(msg_type, payload, addr)
        elif session is not None:
            session.on_message(sender, msg_type, payload, addr)

    transport.set_handler(handler)
    lines = start_input_thread()

    print("================================")
    print("       7 WONDERS PEER")
    print("================================")
    print(f"Player name : {player_name}")
    print(f"Room code   : {room_code}")
    print(f"Address     : {my_ip}:{transport.game_port}")
    print(f"Verbose log : {'ON' if args.verbose else 'OFF'}  (toggle with /verbose)")
    print("Searching for players...")

    finished_at = None
    try:
        while True:
            transport.poll()

            if session is None:
                lobby.tick()
                if lobby.failed:
                    print("Not enough players found. Bye!")
                    return 1
                if lobby.done:
                    manifest = lobby.manifest
                    my_id = next(p["peer_id"] for p in manifest
                                 if p["lobby_peer_id"] == lobby.my_lobby_peer_id)
                    session = Session(transport, manifest, my_id,
                                      player=auto_player if args.auto else None,
                                      turn_timeout=args.turn_timeout)
            else:
                session.tick()
                if session.finished:
                    # Keep running briefly so our last messages (GAME_END) get ACKed.
                    finished_at = finished_at or time.monotonic()
                    if time.monotonic() - finished_at > 5:
                        return 0

            while not lines.empty():
                if not handle_command(lines.get(), session):
                    if session is not None:
                        session.quit()
                    else:
                        lobby.leave()
                    transport.poll()
                    return 0
    except KeyboardInterrupt:
        if session is not None:
            session.quit()
        else:
            lobby.leave()
        return 0
    finally:
        transport.close()


if __name__ == "__main__":
    raise SystemExit(main())
