"""
lobby.py - Section 7.1 to 7.4: discover players and agree on a game roster.

This module does not create sockets. It uses the Transport object supplied
by peer.py to broadcast lobby messages.

Interop notes (see TEAM_GUIDE / README):
- Any peer's LOBBY_START_VOTE is accepted ("this is not an election", 7.4).
  We only *propose* when we hold the lowest lobby_peer_id, to keep traffic low.
- LOBBY_START_ACK only requires participants_hash (8.3). We also send our
  lobby_peer_id as an extra field; if another client omits it, the sender is
  identified by matching its source address against the roster.
"""

import hashlib
import time
import secrets

import vlog
from constants import (
    LOBBY_PRESENCE, LOBBY_LEAVE, LOBBY_START_VOTE, LOBBY_START_ACK,
    T_LOBBY_ANNOUNCE_INTERVAL, T_LOBBY_STALE,
    T_LOBBY_QUIET, T_LOBBY_TIMEOUT, MIN_PLAYERS, MAX_PLAYERS,
)

# How long the single forced final vote (7.4) may take before we give up.
FORCED_VOTE_WINDOW = 2 * T_LOBBY_QUIET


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
        self._done = False
        self._failed = False
        self._forced_at = None          # when we sent the forced final vote (7.4)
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

    # ------------------------------------------------------------ state

    @property
    def done(self):
        """Return True after a complete start vote has been agreed."""
        return self._done

    @property
    def failed(self):
        """Return True if we gave up searching (7.4 timeout); peer.py should exit."""
        return self._failed

    @property
    def manifest(self):
        """Return the agreed manifest, or an empty list before the vote completes."""
        return [dict(player) for player in self._manifest]

    def _participants(self):
        """Return lobby peer IDs in a consistent order."""
        return sorted(self.roster.keys())

    def _participants_hash(self, participants):
        """Hash the sorted lobby IDs using the team's documented convention (#5)."""
        joined_ids = ",".join(sorted(participants))
        return hashlib.sha256(joined_ids.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------ sending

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
        """Broadcast a start vote, then ACK it ourselves (we agree with our own proposal)."""
        self.transport.lobby_broadcast(LOBBY_START_VOTE, {"participants": list(participants)})
        if self._voted_participants != list(participants):
            self._voted_participants = list(participants)
            self._acknowledged = set()
        self.last_vote = time.monotonic()
        vlog.log_info("Sent start vote to the lobby.")
        self._send_start_ack(participants)

    def _send_start_ack(self, participants):
        """Acknowledge a roster that matches ours (participants_hash is the RFC field)."""
        payload = {
            "participants_hash": self._participants_hash(participants),
            "lobby_peer_id": self.my_lobby_peer_id,       # extra field, ignored by others
        }
        self.transport.lobby_broadcast(LOBBY_START_ACK, payload)
        self._acknowledged.add(self.my_lobby_peer_id)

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

    def _give_up(self, reason):
        """7.4: broadcast LOBBY_LEAVE, stop searching, and tell the user."""
        self.leave()
        self._failed = True
        vlog.log_error(f"Lobby closed without a game: {reason}")

    # ------------------------------------------------------------ roster

    def _reset_vote(self):
        """Clear vote state whenever the roster changes."""
        self._voted_participants = None
        self._acknowledged = set()
        self.last_vote = 0.0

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

    def _ack_sender(self, payload, addr):
        """Work out which roster member sent an ACK (the header only carries 0xFFFF)."""
        lobby_id = payload.get("lobby_peer_id")
        if isinstance(lobby_id, str) and lobby_id in self.roster:
            return lobby_id
        # Fallback for clients that send only participants_hash: match the source
        # address against advertised game addresses (we send lobby traffic from our
        # game socket, and most clients do too).
        exact = [lid for lid, p in self.roster.items() if (p["host"], p["port"]) == tuple(addr)]
        if len(exact) == 1:
            return exact[0]
        by_port = [lid for lid, p in self.roster.items() if p["port"] == addr[1]]
        if len(by_port) == 1:
            return by_port[0]
        return None

    # ------------------------------------------------------------ receiving

    def on_message(self, msg_type, payload, addr):
        """Handle one decoded lobby message delivered by Transport."""
        if self._failed or not isinstance(payload, dict):
            return
        if self._done:
            # A slower peer may have missed our ACK and re-proposes the same roster:
            # keep answering it, or that peer could never close its lobby.
            if msg_type == LOBBY_START_VOTE and payload.get("participants") == self._voted_participants:
                self._send_start_ack(self._voted_participants)
            return

        now = time.monotonic()

        if msg_type == LOBBY_PRESENCE:
            self._add_or_update_player(payload, now)

        elif msg_type == LOBBY_LEAVE:
            lobby_id = payload.get("lobby_peer_id")
            if isinstance(lobby_id, str) and lobby_id != self.my_lobby_peer_id:
                self._remove_player(lobby_id)

        elif msg_type == LOBBY_START_VOTE:
            # Accept a vote from ANY peer whose list equals our own roster (7.4).
            participants = payload.get("participants")
            if not isinstance(participants, list):
                return
            if any(not isinstance(item, str) for item in participants):
                return
            if participants != sorted(set(participants)):
                return
            if not (MIN_PLAYERS <= len(participants) <= MAX_PLAYERS):
                return
            if participants != self._participants():
                return              # roster disagrees: MUST NOT ack, keep gossiping
            if self._voted_participants != participants:
                self._voted_participants = list(participants)
                self._acknowledged = set()
            # Re-ACK on every matching vote, including re-proposals (7.4).
            self._send_start_ack(participants)

        elif msg_type == LOBBY_START_ACK:
            expected_hash = payload.get("participants_hash")
            current = self._voted_participants or self._participants()
            if expected_hash != self._participants_hash(current):
                return
            sender = self._ack_sender(payload, addr)
            if sender is None or sender not in current:
                return
            if self._voted_participants is None:
                self._voted_participants = list(current)    # ACK arrived before the VOTE
            self._acknowledged.add(sender)

    # ------------------------------------------------------------ timers

    def tick(self):
        """Send beacons, prune stale players, coordinate the vote, and enforce timeouts."""
        if self._done or self._failed:
            return

        now = time.monotonic()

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

        # Lobby CLOSED once every listed peer (including us) has ACKed the same roster.
        if (self._voted_participants == participants
                and MIN_PLAYERS <= player_count <= MAX_PLAYERS
                and set(participants) <= self._acknowledged):
            self._manifest = self._make_manifest(participants)
            self._done = True
            vlog.log_info("All players acknowledged. Lobby is ready.")
            return

        # T_LOBBY_TIMEOUT (MUST, 7.4): one forced final vote, then give up.
        if self._forced_at is not None:
            if now - self._forced_at >= FORCED_VOTE_WINDOW:
                self._give_up("forced final vote did not reach agreement")
            return
        if now - self.started_at >= T_LOBBY_TIMEOUT:
            if player_count >= MIN_PLAYERS:
                vlog.log_info("Lobby timeout reached: sending one forced final vote.")
                self._forced_at = now
                self._send_vote(participants[:MAX_PLAYERS])
            else:
                self._give_up(f"not enough players found ({player_count}/{MIN_PLAYERS})")
            return

        if not (MIN_PLAYERS <= player_count <= MAX_PLAYERS):
            self._reset_vote()
            return

        if now - self.last_roster_change < T_LOBBY_QUIET:
            return

        # Proposing is a MAY: we only propose when we hold the lowest lobby ID.
        if participants[0] == self.my_lobby_peer_id:
            if self._voted_participants != participants or now - self.last_vote >= T_LOBBY_QUIET:
                # First proposal, or re-proposal until every ACK is seen (7.4).
                self._send_vote(participants)

    def leave(self):
        """Broadcast a best-effort leave notice when this player quits."""
        if not self._done:
            self.transport.lobby_broadcast(
                LOBBY_LEAVE,
                {"lobby_peer_id": self.my_lobby_peer_id},
            )


if __name__ == "__main__":
    # Local tests with an in-memory "network": every broadcast reaches every lobby,
    # including the sender (like a real LAN broadcast). No sockets are opened.

    class Hub:
        """Delivers every broadcast to every registered lobby on the next step."""

        def __init__(self):
            self.lobbies = []
            self.queue = []

        def step(self):
            """Tick every lobby, then deliver everything that was broadcast."""
            for lobby in self.lobbies:
                lobby.tick()
            pending, self.queue = self.queue, []
            for lobby, msg_type, payload, addr in pending:
                lobby.on_message(msg_type, payload, addr)

    class FakeTransport:
        """Stand-in transport: lobby_broadcast goes to the Hub."""

        def __init__(self, hub, port, strip_ack_id=False):
            self.hub = hub
            self.game_port = port
            self.strip_ack_id = strip_ack_id     # behave like another group's client

        def lobby_broadcast(self, msg_type, payload):
            payload = dict(payload)
            if self.strip_ack_id and msg_type == LOBBY_START_ACK:
                payload.pop("lobby_peer_id", None)
            for lobby in self.hub.lobbies:
                self.hub.queue.append((lobby, msg_type, payload, ("127.0.0.1", self.game_port)))

    def run(hub, seconds):
        """Step the hub until every lobby is done/failed or time runs out."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            hub.step()
            if all(l.done or l.failed for l in hub.lobbies):
                return
            time.sleep(0.02)

    # Test 1: three normal peers agree on the same manifest.
    hub = Hub()
    hub.lobbies = [Lobby(FakeTransport(hub, 50000 + i), "t", n, "127.0.0.1")
                   for i, n in enumerate("ABC")]
    run(hub, 15)
    assert all(l.done for l in hub.lobbies), "test 1: lobby did not close"
    manifests = [l.manifest for l in hub.lobbies]
    assert manifests[0] == manifests[1] == manifests[2]
    assert [p["peer_id"] for p in manifests[0]] == [1, 2, 3]
    print("test 1 passed: 3 peers agreed on one manifest")

    # Test 2: one peer behaves like another group's client (ACK has only participants_hash).
    hub = Hub()
    hub.lobbies = [Lobby(FakeTransport(hub, 51000 + i, strip_ack_id=(i == 1)), "t", n, "127.0.0.1")
                   for i, n in enumerate("ABC")]
    run(hub, 15)
    assert all(l.done for l in hub.lobbies), "test 2: interop ACK not accepted"
    print("test 2 passed: hash-only ACKs accepted (sender matched by address)")

    # Test 3: T_LOBBY_TIMEOUT with too few players -> give up with LOBBY_LEAVE.
    T_LOBBY_TIMEOUT = 0.5
    hub = Hub()
    hub.lobbies = [Lobby(FakeTransport(hub, 52000 + i), "t", n, "127.0.0.1")
                   for i, n in enumerate("AB")]
    run(hub, 5)
    assert all(l.failed and not l.done for l in hub.lobbies), "test 3: did not give up"
    print("test 3 passed: timeout with 2 players -> LOBBY_LEAVE and give up")

    print("lobby.py: all tests passed")
