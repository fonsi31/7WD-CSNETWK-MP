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
        self.channels = {}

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

        self._check_retransmits()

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

        self._handle_game(pkt, addr)

    def _handle_game(self, pkt, addr):
        """Section 6: process acks, dedupe, reorder, deliver in order"""
        ch = self.channels.get(pkt.sender_id)
        if ch is None:
            return

        # 1. process the ack part (any packet can carry one) if a peer acks
        if pkt.flags & FLAG_ACK:
            is_deleted = False
            for seq in list(ch.unacked):
                if seq <= pkt.ack:
                    ch.unacked.pop(seq)
                    is_deleted = True
            if is_deleted:
                ch.rto = RTO_INIT
            while ch.queue and len(ch.unacked) < SEND_WINDOW:
                msg_type, payload = ch.queue.pop(0)
                self.send(ch.peer_id, msg_type, payload)

        # 2. bare ack? nothing more to do
        if pkt.seq == 0 and pkt.payload == {} and pkt.flags & FLAG_ACK:
            return

        # 3. Unreliable types (PING/PONG/DISCONNECT): deliver correctly no ACK
        if pkt.msg_type in UNRELIABLE:
            self._deliver(pkt, addr)
            return

        # 4. reliable
        if pkt.seq < ch.expected:
            #duplicate
            self._send_bare_ack(ch, pkt.msg_type)
        elif pkt.seq > ch.expected:
            #too early
            ch.buffer[pkt.seq] = pkt
            self._send_bare_ack(ch, pkt.msg_type)
        else:
            self._deliver(pkt, addr)
            ch.expected += 1
            while ch.expected in ch.buffer:
                self._deliver(ch.buffer.pop(ch.expected), addr)
                ch.expected += 1
            self._send_bare_ack(ch, pkt.msg_type)

    def _deliver(self, pkt, addr):
        """Hand one message to the upper layer"""
        if self.handler:
            self.handler(pkt.sender_id, pkt.msg_type, pkt.payload, addr)

    def _check_retransmits(self):
        """Section 6.3: resend anything older than rto, with backoff."""
        now = time.monotonic()
        for ch in self.channels.values(): #iterate over each channels
            if ch.failed:
                continue
            for seq, entry in list(ch.unacked.items()): #iterate over each unacked messages of a peer to one channel
                msg_type, payload, sent_at, retries = entry
                if now - sent_at < ch.rto:
                    continue
                if retries >= RETRY_MAX:
                    ch.failed = True
                    vlog.log_error(f"channel to peer {ch.peer_id} failed after {RETRY_MAX} retries")
                    ch.unacked.clear()
                    break
                self._raw_send(ch, msg_type, seq, FLAG_RETRANSMIT, payload)
                entry[2] = now
                entry[3] = retries + 1
                ch.rto = min(ch.rto * 2, RTO_MAX)

    def channel_failed(self, peer_id):
        """True if we gave up on this peer's channel (RETRY_MAX)."""
        ch = self.channels.get(peer_id)
        return ch is None or ch.failed

    def close(self):
        """Close both sockets"""
        self.lobby_sock.close()
        self.game_sock.close()

    def set_peer_id(self, peer_id):
        """Switch from 0xFFFF to our manifest peer_id once the lobby closes"""
        self.my_peer_id = peer_id

    def add_peer(self, peer_id, addr):
        """Create a channel to a peer (from the manifest)"""
        self.channels[peer_id] = Channel(peer_id, addr)

    def remove_peer(self, peer_id):
        """Forget a disconnected peer"""
        self.channels.pop(peer_id, None)

    def _raw_send(self, ch, msg_type, seq, flags, payload):
        """Encode one datagram with our current ack number and send it"""
        ack = ch.expected - 1
        if ack > 0:
            flags |= FLAG_ACK
        data = packet.encode(msg_type, self.session_id, self.my_peer_id,
                             seq, ack, flags, payload)
        self.game_sock.sendto(data, ch.addr)
        vlog.log_send(packet.decode(data), ch.peer_id, ch.addr)

    def send(self, peer_id, msg_type, payload):
        """Directed send. Reliable unless msg_type is in unreliable"""
        ch = self.channels.get(peer_id)
        if ch is None or ch.failed:
            return

        if msg_type in UNRELIABLE:
            self._raw_send(ch, msg_type, 0, 0, payload)
            return

        if len(ch.unacked) >= SEND_WINDOW:
            ch.queue.append((msg_type, payload))
            return
        
        seq = ch.next_seq
        ch.next_seq += 1
        ch.unacked[seq] = [msg_type, payload, time.monotonic(), 0]
        self._raw_send(ch, msg_type, seq, 0, payload)

    def broadcast(self, msg_type, payload):
        for peer_id in list(self.channels):
            self.send(peer_id, msg_type, payload)

    def _send_bare_ack(self, ch, msg_type):
        self._raw_send(ch, msg_type, 0, FLAG_ACK, {})
            
class Channel:
    """Section 6: per-peer reliable channel state."""
    def __init__(self, peer_id, addr):
        self.peer_id = peer_id
        self.addr = addr
        self.next_seq = 1
        self.unacked = {}
        self.rto = RTO_INIT
        self.expected = 1
        self.buffer = {}
        self.queue = []
        self.failed = False