"""
lobby.py - Section 7.1 to 7.4: discover players and agree on a game roster.

This module does not create sockets. It uses the Transport object supplied
by peer.py to broadcast lobby messages.
"""

import hashlib
import time
import secrets

import packet
import vlog
from constants import (
    LOBBY_PRESENCE, LOBBY_LEAVE, LOBBY_START_VOTE, LOBBY_START_ACK,
    LOBBY_SENTINEL, T_LOBBY_ANNOUNCE_INTERVAL, T_LOBBY_STALE,
    T_LOBBY_QUIET, T_LOBBY_TIMEOUT, MIN_PLAYERS, MAX_PLAYERS,
)


class Lobby:
    """Manage player discovery, the start vote, and the final manifest."""

    def __init__(self, transport, room_code, display_name, my_ip):
        """Create the local lobby state and register this peer in its roster."""
        self.transport = transport
        self.room_code = room_code
        self.display_name = display_name.strip()
        self.my_ip = my_ip
        self.my_lobby_peer_id = secrets.token_hex(16)
        self.started_at = time.monotonic()
        self.last_presence = 0.0
        self.last_roster_change = self.started_at
        self.last_vote = 0.0
        self.last_ack = 0.0
        self._done = False
        self._manifest = []
        self._voted_participants = None
        self._acknowledged = set()
        self._last_seen = {}

        self.roster = {
            self.my_lobby_peer_id: {
                "lobby_peer_id": self.my_lobby_peer_id,
                "display_name": self.display_name,
                "host": self.my_ip,
                "port": self.transport.game_port,
            }
        }
        self._last_seen[self.my_lobby_peer_id] = self.started_at

    @property
    def done(self):
        """Return True after a complete start vote has been agreed."""
        return self._done

    @property
    def manifest(self):
        """Return the agreed manifest, or an empty list before the vote completes."""
        return [dict(player) for player in self._manifest]

    def _participants(self):
        """Return lobby peer IDs in a consistent order."""
        return sorted(self.roster.keys())

    def _participants_hash(self, participants):
        """Hash the sorted lobby IDs using the team's documented convention."""
        joined_ids = ",".join(sorted(participants))
        return hashlib.sha256(joined_ids.encode("utf-8")).hexdigest()

    def _send_presence(self):
        """Broadcast this peer's current name and game-socket address."""
        payload = {
            "lobby_peer_id": self.my_lobby_peer_id,
            "display_name": self.display_name,
            "host": self.my_ip,
            "port": self.transport.game_port,
        }
        self.transport.lobby_broadcast(LOBBY_PRESENCE, payload)
        self.last_presence = time.monotonic()

    def _send_vote(self, participants):
        """Broadcast a start vote for the current, stable roster."""
        payload = {
            "participants": participants,
            "participants_hash": self._participants_hash(participants),
            "coordinator": self.my_lobby_peer_id,
        }
        self.transport.lobby_broadcast(LOBBY_START_VOTE, payload)
        self._voted_participants = list(participants)
        self._acknowledged = {self.my_lobby_peer_id}
        self.last_vote = time.monotonic()
        vlog.log_info("Sent start vote to the lobby.")

    def _send_start_ack(self, participants):
        """Acknowledge a start vote only when its roster matches our roster."""
        payload = {
            "lobby_peer_id": self.my_lobby_peer_id,
            "participants": list(participants),
            "participants_hash": self._participants_hash(participants),
        }
        self.transport.lobby_broadcast(LOBBY_START_ACK, payload)
        self.last_ack = time.monotonic()

    def _make_manifest(self, participants):
        """Assign peer IDs by sorted lobby_peer_id and build the manifest."""
        result = []
        for peer_id, lobby_id in enumerate(participants, start=1):
            player = self.roster[lobby_id]
            result.append({
                "peer_id": peer_id,
                "lobby_peer_id": lobby_id,
                "display_name": player["display_name"],
                "host": player["host"],
                "port": player["port"],
            })
        return result

    def _reset_vote(self):
        """Clear vote state whenever the roster changes."""
        self._voted_participants = None
        self._acknowledged = set()
        self.last_vote = 0.0
        self.last_ack = 0.0

    def _add_or_update_player(self, payload, now):
        """Validate a presence payload and update that player's roster entry."""
        lobby_id = payload.get("lobby_peer_id")
        name = payload.get("display_name")
        host = payload.get("host")
        port = payload.get("port")

        if not isinstance(lobby_id, str) or len(lobby_id) != 32:
            return
        if lobby_id == self.my_lobby_peer_id:
            return
        if not isinstance(name, str) or not name.strip():
            return
        if not isinstance(host, str) or not host:
            return
        if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
            return

        player = {
            "lobby_peer_id": lobby_id,
            "display_name": name.strip(),
            "host": host,
            "port": port,
        }
        was_new = lobby_id not in self.roster
        changed = was_new or self.roster[lobby_id] != player
        self.roster[lobby_id] = player
        self._last_seen[lobby_id] = now

        if changed:
            self.last_roster_change = now
            self._reset_vote()
            vlog.log_info(f"{player['display_name']} joined the lobby.")

    def _remove_player(self, lobby_id):
        """Remove a player and reset the vote because the roster has changed."""
        player = self.roster.pop(lobby_id, None)
        self._last_seen.pop(lobby_id, None)
        if player is not None:
            self.last_roster_change = time.monotonic()
            self._reset_vote()
            vlog.log_info(f"{player['display_name']} left the lobby.")

    def on_message(self, msg_type, payload, addr):
        """Handle one decoded lobby message delivered by Transport."""
        if self._done or not isinstance(payload, dict):
            return

        now = time.monotonic()

        if msg_type == LOBBY_PRESENCE:
            self._add_or_update_player(payload, now)

        elif msg_type == LOBBY_LEAVE:
            lobby_id = payload.get("lobby_peer_id")
            if isinstance(lobby_id, str):
                self._remove_player(lobby_id)

        elif msg_type == LOBBY_START_VOTE:
            participants = payload.get("participants")
            expected_hash = payload.get("participants_hash")
            if not isinstance(participants, list):
                return
            if any(not isinstance(item, str) for item in participants):
                return
            if participants != sorted(set(participants)):
                return
            if expected_hash != self._participants_hash(participants):
                return
            if participants != self._participants():
                return
            if not (MIN_PLAYERS <= len(participants) <= MAX_PLAYERS):
                return

            # Only the peer with the smallest lobby ID coordinates the vote.
            if payload.get("coordinator") != participants[0]:
                return
            self._voted_participants = list(participants)
            self._send_start_ack(participants)

        elif msg_type == LOBBY_START_ACK:
            lobby_id = payload.get("lobby_peer_id")
            participants = payload.get("participants")
            expected_hash = payload.get("participants_hash")
            if self._voted_participants is None:
                return
            if participants != self._voted_participants:
                return
            if expected_hash != self._participants_hash(self._voted_participants):
                return
            if lobby_id not in self._voted_participants:
                return
            self._acknowledged.add(lobby_id)

    def tick(self):
        """Send beacons, prune stale players, coordinate the vote, and enforce timeout."""
        if self._done:
            return

        now = time.monotonic()

        if now - self.started_at >= T_LOBBY_TIMEOUT:
            vlog.log_error("Lobby timed out before a game could start.")
            return

        if now - self.last_presence >= T_LOBBY_ANNOUNCE_INTERVAL:
            self._send_presence()

        stale_ids = []
        for lobby_id, last_seen in list(self._last_seen.items()):
            if lobby_id != self.my_lobby_peer_id and now - last_seen > T_LOBBY_STALE:
                stale_ids.append(lobby_id)
        for lobby_id in stale_ids:
            self._remove_player(lobby_id)

        participants = self._participants()
        player_count = len(participants)
        if not (MIN_PLAYERS <= player_count <= MAX_PLAYERS):
            self._reset_vote()
            return

        if now - self.last_roster_change < T_LOBBY_QUIET:
            return

        # Every peer can finish once it has received every player's ACK.
        if self._voted_participants == participants and len(self._acknowledged) == len(participants):
            self._manifest = self._make_manifest(participants)
            self._done = True
            vlog.log_info("All players acknowledged. Lobby is ready.")
            return

        # The lowest lobby ID is the coordinator, preventing competing votes.
        if participants[0] == self.my_lobby_peer_id:
            if self._voted_participants != participants:
                self._send_vote(participants)
            elif now - self.last_vote >= T_LOBBY_QUIET:
                # Repeat the vote until every peer's ACK has been observed.
                self._send_vote(participants)

        elif self._voted_participants == participants:
            # Repeat our ACK in case another peer missed the first one.
            if now - self.last_ack >= T_LOBBY_QUIET:
                self._send_start_ack(participants)

    def leave(self):
        """Broadcast a best-effort leave notice when this player quits."""
        if not self._done:
            self.transport.lobby_broadcast(
                LOBBY_LEAVE,
                {"lobby_peer_id": self.my_lobby_peer_id},
            )


if __name__ == "__main__":
    # A small local test that does not open network sockets.
    class FakeTransport:
        """Stand-in transport used only by this test."""

        game_port = 50000

        def __init__(self):
            self.sent = []

        def lobby_broadcast(self, msg_type, payload):
            self.sent.append((msg_type, payload))

    fake = FakeTransport()
    lobby = Lobby(fake, "test-room", "Test Player", "127.0.0.1")
    lobby._add_or_update_player({
        "lobby_peer_id": "1" * 32,
        "display_name": "Player 2",
        "host": "127.0.0.2",
        "port": 50001,
    }, time.monotonic())

    assert len(lobby.roster) == 2
    assert lobby.manifest == []
    lobby._remove_player("1" * 32)
    assert len(lobby.roster) == 1
    lobby._send_presence()
    assert fake.sent[-1][0] == LOBBY_PRESENCE
    print("lobby.py basic tests passed")
