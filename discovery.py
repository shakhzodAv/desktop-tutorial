"""Discovers DropSpot devices on the local network using UDP broadcast."""
import json
import socket
import threading
import time

from config import DISCOVERY_TIMEOUT, PROTOCOL_VERSION, UDP_PORT


def _encode(message):
    return json.dumps(message, ensure_ascii=False).encode("utf-8")


def _decode(data):
    """Returns a dict that matches our protocol version, or None."""
    try:
        message = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    if (not isinstance(message, dict)
            or message.get("version") != PROTOCOL_VERSION
            or not isinstance(message.get("device_id"), str)):
        return None
    return message


class Responder:
    """Background thread that replies to discovery requests from other devices."""

    def __init__(self, device_id, name, tcp_port, udp_port=UDP_PORT):
        self.device_id = device_id
        self.reply = _encode({"type": "here", "version": PROTOCOL_VERSION,
                              "device_id": device_id, "name": name[:64],
                              "tcp_port": tcp_port})
        self.udp_port = udp_port
        self._stopping = threading.Event()

    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # allows two instances to run on one computer
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        try:
            sock.bind(("", self.udp_port))
        except OSError:
            sock.close()
            raise
        sock.settimeout(0.5)
        self.udp_port = sock.getsockname()[1]
        self._sock = sock
        self._thread = threading.Thread(target=self._listen, daemon=True)
        self._thread.start()

    def _listen(self):
        while not self._stopping.is_set():
            try:
                data, address = self._sock.recvfrom(4096)
                message = _decode(data)
                if (message and message.get("type") == "discover"
                        and message["device_id"] != self.device_id):
                    self._sock.sendto(self.reply, address)
            except OSError:  # timeout or network error: keep listening
                self._stopping.wait(0.05)

    def stop(self):
        self._stopping.set()
        self._thread.join()
        self._sock.close()


def local_ip():
    """IP address of the interface used by the default route."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("10.255.255.255", 1))  # no packet is actually sent
            return sock.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def broadcast_targets():
    """General broadcast and subnet broadcast (assumes a /24 mask)."""
    targets = ["255.255.255.255"]
    ip = local_ip()
    if not ip.startswith("127."):
        targets.append(ip.rsplit(".", 1)[0] + ".255")
    return targets


def discover(device_id, udp_port=UDP_PORT, timeout=DISCOVERY_TIMEOUT,
             targets=None):
    """Returns {device_id: {"name", "ip", "tcp_port"}}."""
    request = _encode({"type": "discover", "version": PROTOCOL_VERSION,
                       "device_id": device_id})
    devices = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sent, last_error = 0, None
        for target in targets or broadcast_targets():
            try:
                sock.sendto(request, (target, udp_port))
                sent += 1
            except OSError as error:
                last_error = error
        if not sent:
            raise OSError(f"could not send broadcast: {last_error}")

        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return devices
            sock.settimeout(remaining)
            try:
                data, address = sock.recvfrom(4096)
            except socket.timeout:
                return devices
            except OSError:
                continue
            message = _decode(data)
            if not message or message.get("type") != "here":
                continue
            name, port = message.get("name"), message.get("tcp_port")
            if (message["device_id"] == device_id or not isinstance(name, str)
                    or type(port) is not int or not 0 < port < 65536):
                continue
            name = "".join(c for c in name if c.isprintable())[:64]
            devices[message["device_id"]] = {
                "name": name or "?", "ip": address[0], "tcp_port": port}
