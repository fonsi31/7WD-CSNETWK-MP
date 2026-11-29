import json
import struct
import hashlib
from dataclasses import dataclass
from constants import (VERSION, HEADER_FMT, HEADER_SIZE, MAX_DATAGRAM, MSG_NAMES)

def make_session_id(room_code: str) -> bytes:
    return hashlib.sha256(room_code.encode("utf-8")).digest()[:16]

#String -> bytes
def encode(msg_type, session_id, sender_id, seq, ack, flags, payload) -> bytes:

    if len(session_id) != 16:
        raise ValueError("session_id must be 16 bytes")

    body = json.dumps(payload).encode("utf-8")
    header = struct.pack(HEADER_FMT, VERSION, msg_type, flags, 0,
                        session_id, sender_id, len(body), seq,
                        ack)

    data = header + body

    if len(data) > MAX_DATAGRAM:
        raise ValueError(f"datagram too large: {len(data)} bytes")

    return data

#bytes -> string
def decode(data: bytes):
    if len(data) < HEADER_SIZE:
        raise MalformedMessage("Too short to even have a header")

    #unpack the header
    (ver, msg_type, flags, _reserved, session_id, sender_id,
    length, seq, ack) = struct.unpack(HEADER_FMT, data[:HEADER_SIZE])

    if ver != VERSION:
        raise MalformedMessage(f"bad version: {ver}")
    if msg_type not in MSG_NAMES:
        raise MalformedMessage(f"Type not supported: {msg_type}")
    if length != len(data) - HEADER_SIZE:
        raise MalformedMessage(f"header should be exactly: {HEADER_SIZE}")

    body = data[HEADER_SIZE:]
    try:
        payload = json.loads(body.decode("utf-8"))
    except(UnicodeDecodeError, json.JSONDecodeError):
        raise MalformedMessage("bad JSON")

    if not isinstance(payload, dict):
        raise MalformedMessage("payload should be of type dict")

    return Packet(msg_type, flags, session_id, sender_id, seq, ack, payload)


@dataclass
class Packet:
    msg_type: int
    flags: int
    session_id: bytes
    sender_id: int
    seq: int
    ack: int
    payload: dict

class MalformedMessage(Exception):
    pass

#test
if __name__ == "__main__":
    sid = make_session_id("test")
    d = encode(0x01, sid, 0xFFFF, 0, 0, 0, {"display_name": "A", "port": 5000})
    p = decode(d)

    assert p.msg_type == 0x01 and p.sender_id == 0xFFFF
    assert p.session_id == sid and p.payload["port"] == 5000

    assert len(encode(0x05, sid, 1, 1, 0, 0, {})) == 34

    for bad in [b"abc", b"\x02" + d[1:], d[:-1]]:
        try:
            decode(bad)
            print("FAIL: accepted", bad[:10])
        except MalformedMessage as e:
            print("ok, rejected:", e)

    print("all tests passed")