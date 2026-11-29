"""
transport.py - Section 4 & 6: UDP sockets, per-peer channels, reliability.
"""

import select
import socket
import time

import packet
import vlog
from constants import *

class Transport:
    def __init__(self, session_id, bcast_addr=DEFAULT_BROADCAST_ADDR):
        self.session_id = session_id
        self.bcast_addr = bcast_addr
        self.my_peer_id = LOBBY_SENTINEL
        self.handler = None

        # Lobby socket: shared port 7777, receives broadcasts
        self.lobby_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.lobby_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            self.lobby_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        self.lobby_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.lobby_sock.bind(("", LOBBY_PORT))

        # Game socket: our own ephemeral port
        self.game_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.game_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.game_sock.bind(("", 0))
        self.game_port = self.game_sock.getsockname()[1]

    def set_handler(self, fn):
        """Register the function that receives every delivered message"""
        self.handler = fn

    # --------- lobby (unreliable) ------------

    def lobby_broadcast(self, msg_type, payload):
        """Send one lobby message to the broadcast address on LOBBY_PORT"""
        data = packet.encode(msg_type, self.session_id, LOBBY_SENTINEL, 0, 0, 0, payload)
        addr = (self.bcast_addr, LOBBY_PORT)
        self.game_sock.sendto(data, addr)
        vlog.log_send(packet.decode(data), LOBBY_SENTINEL, addr)

    # -------- receiving ----------
    def poll(self, timeout=0.05):
        """Wait up to `timeout` seconds for packets, handle them, then run timers."""
        readable, _, _ = select.select([self.lobby_sock, self.game_sock], [], [], timeout)
        for sock in readable:
            try:
                data, addr = sock.recvfrom(2048)
            except (ConnectionResetError, OSError):
                continue
            self._handle_datagram(data, addr)

    def _handle_datagram(self, data, addr):
        """decode one datagram and route it"""

        try:
            pkt = packet.decode(data)
        except packet.MalformedMessage as e:
            vlog.log_error(f"malformed datagram for {addr}: {e}")
            return

        if pkt.session_id != self.session_id:
            return

        vlog.log_recv(pkt, pkt.sender_id, addr)

        if pkt.sender_id == LOBBY_SENTINEL:
            # lobby traffic: no reliability, deliver straight up
            if self.handler:
                self.handler(LOBBY_SENTINEL, pkt.msg_type, pkt.payload, addr)
            return

    def close(self):
        """Close both sockets"""
        self.lobby_sock.close()
        self.game_sock.close()

if __name__ == "__main__":
    import secrets, sys
    name = sys.argv[1] if len(sys.argv) > 1 else "A"
    t = Transport(packet.make_session_id("test"))
    vlog.set_verbose(True)
    t.set_handler(lambda sid, mt, pl, addr:
                  vlog.log_info(f"handler got {vlog.message_name(mt)} from {pl.get('display_name')}"))
    my_lid = secrets.token_hex(16)
    last = 0
    while True:
        if time.monotonic() - last > T_LOBBY_ANNOUNCE_INTERVAL:
            t.lobby_broadcast(LOBBY_PRESENCE, {"lobby_peer_id": my_lid, "display_name": name,
                                               "host": "127.0.0.1", "port": t.game_port})
            last = time.monotonic()
        t.poll()