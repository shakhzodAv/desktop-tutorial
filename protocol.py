"""Message framing over TCP: [4-byte length, big-endian][UTF-8 JSON].

TCP is a byte stream with no message boundaries: data from one send() may
arrive in several parts. So we read the length first, then exactly that many bytes.
"""
import json
import struct

from config import MAX_JSON_SIZE


class ProtocolError(Exception):
    """The peer violated the protocol or closed the connection."""


def recv_exact(sock, size):
    """Reads exactly size bytes."""
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ProtocolError("connection closed too early")
        data.extend(chunk)
    return bytes(data)


def send_json(sock, message):
    body = json.dumps(message, ensure_ascii=False).encode("utf-8")
    if len(body) > MAX_JSON_SIZE:
        raise ProtocolError("message is too large")
    sock.sendall(struct.pack("!I", len(body)) + body)


def recv_json(sock):
    (length,) = struct.unpack("!I", recv_exact(sock, 4))
    if not 0 < length <= MAX_JSON_SIZE:
        raise ProtocolError(f"invalid message length: {length}")
    try:
        message = json.loads(recv_exact(sock, length).decode("utf-8"))
    except (ValueError, RecursionError) as error:
        raise ProtocolError("invalid JSON") from error
    if not isinstance(message, dict):
        raise ProtocolError("expected a JSON object")
    return message
