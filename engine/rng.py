"""
engine/rng.py - deterministic PRNG and seed-derived orderings (RFC Decisions 6-13).

Every peer must derive byte-identical results from the shared seed, so do not
change anything in this file after the group has tested it.
Never import `random` anywhere in this project.
Run the self-test from the project root:  python -m engine.rng
"""

import hashlib

from . import cards

COUNTER_BYTES = 4              # Decision 10: counter is 4 bytes, big-endian
WORD_BYTES = 8                 # Decision 10: first 8 bytes of the hash
AGE_TAG = b"AGE"               # Decision 11


def sha256(data):
    """Return the raw 32-byte SHA-256 of data."""
    return hashlib.sha256(data).digest()


class Prng:
    """Decision 10: SHA-256 counter-mode generator seeded by a stream seed."""

    def __init__(self, stream_seed):
        """Start a stream at counter 0."""
        self.stream_seed = stream_seed
        self.counter = 0

    def next_u64(self):
        """Return the next 64-bit unsigned integer and advance the counter."""
        block = sha256(self.stream_seed + self.counter.to_bytes(COUNTER_BYTES, "big"))
        self.counter += 1
        return int.from_bytes(block[:WORD_BYTES], "big")

    def shuffle(self, items):
        """Decision 13: in-place Fisher-Yates, j = next_u64() % (i + 1)."""
        for i in range(len(items) - 1, 0, -1):
            j = self.next_u64() % (i + 1)
            items[i], items[j] = items[j], items[i]


def age_stream(seed, age):
    """Decision 11: the PRNG stream for one Age, SHA256(seed + b'AGE' + age)."""
    return Prng(sha256(seed + AGE_TAG + bytes([age])))


def ring_order(seed, peer_ids):
    """Decision 6: peer_ids sorted by SHA256(seed + peer_id); index = seat."""
    return sorted(peer_ids, key=lambda peer_id: sha256(seed + bytes([peer_id])))


def _sorted_by_name_hash(seed, names):
    """Sort names by SHA256(seed + utf-8 name), ascending (Decisions 7 and 9)."""
    return sorted(names, key=lambda name: sha256(seed + name.encode("utf-8")))


def assign_boards(seed, k):
    """Decision 7/8: seat i gets the i-th hash-sorted board, side A only."""
    names = _sorted_by_name_hash(seed, cards.board_names())
    return [(names[seat], cards.BOARD_SIDE) for seat in range(k)]


def select_guilds(seed, k):
    """Decision 9: the first k + 2 guilds in hash-sorted order."""
    return _sorted_by_name_hash(seed, cards.guild_names())[:k + 2]


if __name__ == "__main__":
    zero_seed = bytes(32)
    first = Prng(zero_seed)
    values = [first.next_u64() for _ in range(3)]
    again = Prng(zero_seed)
    assert values == [again.next_u64() for _ in range(3)]
    expected = int.from_bytes(sha256(zero_seed + bytes(4))[:8], "big")
    assert values[0] == expected and first.counter == 3

    deck = list(range(20))
    age_stream(zero_seed, 1).shuffle(deck)
    assert sorted(deck) == list(range(20)) and deck != list(range(20))
    other = list(range(20))
    age_stream(zero_seed, 1).shuffle(other)
    assert deck == other
    third = list(range(20))
    age_stream(zero_seed, 2).shuffle(third)
    assert third != deck

    ring = ring_order(zero_seed, [1, 2, 3, 4])
    assert sorted(ring) == [1, 2, 3, 4] and ring == ring_order(zero_seed, [4, 3, 2, 1])
    boards = assign_boards(zero_seed, 7)
    assert len({name for name, _ in boards}) == 7
    assert all(side == "A" for _, side in boards)
    assert boards[:3] == assign_boards(zero_seed, 3)
    guilds = select_guilds(zero_seed, 5)
    assert len(guilds) == 7 and len(set(guilds)) == 7
    print("regression vector (seed=32 zero bytes):", values[0], ring, boards[0], guilds[0])
    print("rng.py: all tests passed")
