"""File transfer over TCP.

OFFER -> ACCEPT | REJECT -> file bytes -> RESULT
"""
import hashlib
import os
import shutil
import socket
import threading
import uuid

from config import (CHUNK_SIZE, MAX_FILE_SIZE, OFFER_WAIT_TIMEOUT,
                    PROTOCOL_VERSION, SOCKET_TIMEOUT, TCP_PORT)
from protocol import ProtocolError, recv_json, send_json

# User-friendly messages for every transfer outcome
STATUS_TEXT = {
    "ok": "file transferred, SHA-256 matched",
    "declined": "the receiver declined the file or did not respond in time",
    "busy": "the receiver is busy with another transfer",
    "invalid": "the receiver rejected the request (invalid data or version)",
    "hash_mismatch": "SHA-256 mismatch, the file was not saved",
    "io_error": "the receiver could not save the file (no space or permission)",
}


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while True:
            chunk = file.read(CHUNK_SIZE)
            if not chunk:
                return digest.hexdigest()
            digest.update(chunk)


# ---------- sender ----------

def send_file(host, port, path, sender_name="DropSpot", on_progress=None):
    """Sends a file. Returns a status from STATUS_TEXT."""
    size = os.path.getsize(path)
    if size > MAX_FILE_SIZE:
        raise ValueError("the file is larger than 2 GB")
    checksum = sha256_file(path)  # before connecting: also checks that the file is readable

    with open(path, "rb") as file, \
            socket.create_connection((host, port), timeout=SOCKET_TIMEOUT) as sock:
        send_json(sock, {"type": "OFFER", "version": PROTOCOL_VERSION,
                         "sender_name": sender_name,
                         "filename": os.path.basename(path),
                         "size": size, "sha256": checksum})

        sock.settimeout(OFFER_WAIT_TIMEOUT)
        answer = recv_json(sock)
        if answer.get("type") == "REJECT":
            return _known_status(answer.get("reason"))
        if answer.get("type") != "ACCEPT":
            raise ProtocolError("unexpected reply from the receiver")
        sock.settimeout(SOCKET_TIMEOUT)

        done = 0
        while done < size:
            chunk = file.read(min(CHUNK_SIZE, size - done))
            if not chunk:
                raise OSError("the file changed while being sent")
            sock.sendall(chunk)
            done += len(chunk)
            if on_progress:
                on_progress(done, size)

        result = recv_json(sock)
        if result.get("type") != "RESULT":
            raise ProtocolError("the receiver did not send RESULT")
        return _known_status(result.get("status"))


def _known_status(status):
    if not isinstance(status, str) or status not in STATUS_TEXT:
        raise ProtocolError("unknown status from the receiver")
    return status


# ---------- saving the file ----------

WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL",
                    *(f"COM{i}" for i in range(1, 10)),
                    *(f"LPT{i}" for i in range(1, 10))}
MAX_NAME_BYTES = 200


def safe_name(filename):
    """Keeps only the file name: a path sent by the peer must not be used."""
    name = filename.replace("\\", "/").split("/")[-1]
    name = "".join(c for c in name if c.isprintable() and c not in '<>:"|?*')
    name = name.strip(" .")
    if not name:
        raise ProtocolError("invalid file name")
    if name.split(".")[0].rstrip().upper() in WINDOWS_RESERVED:
        name = "_" + name
    stem, extension = os.path.splitext(name)
    if len(extension.encode()) > 20:
        stem, extension = name, ""
    while len((stem + extension).encode()) > MAX_NAME_BYTES:
        stem = stem[:-1]
    return stem + extension


def finalize_file(part_path, directory, filename):
    """Renames the .part file. A taken name gets a suffix: photo (1).jpg."""
    stem, extension = os.path.splitext(filename)
    number = 0
    while True:
        name = f"{stem} ({number}){extension}" if number else filename
        path = os.path.join(directory, name)
        try:
            open(path, "xb").close()  # reserve the name, never overwrite an existing file
        except FileExistsError:
            number += 1
            continue
        try:
            os.replace(part_path, path)
        except OSError:
            os.remove(path)
            raise
        return path


# ---------- receiver ----------

def parse_offer(message):
    """Validates an OFFER. Network data cannot be trusted."""
    filename, size = message.get("filename"), message.get("size")
    checksum, sender = message.get("sha256"), message.get("sender_name")
    if (message.get("type") != "OFFER"
            or message.get("version") != PROTOCOL_VERSION
            or not isinstance(filename, str)
            or type(size) is not int or not 0 <= size <= MAX_FILE_SIZE
            or not isinstance(checksum, str) or len(checksum) != 64
            or not isinstance(sender, str)):
        raise ProtocolError("invalid OFFER")
    sender = "".join(c for c in sender if c.isprintable())[:64]
    return {"filename": safe_name(filename), "size": size,
            "sha256": checksum.lower(), "sender_name": sender or "?"}


def _reject(sock, reason):
    send_json(sock, {"type": "REJECT", "reason": reason})
    return reason, None


def receive_file(sock, directory, decide, busy_lock, on_progress=None):
    """Handles one incoming connection.

    decide(offer) returns True if the user agrees.
    Returns (status, path of the saved file or None).
    """
    sock.settimeout(SOCKET_TIMEOUT)
    try:
        offer = parse_offer(recv_json(sock))
    except ProtocolError:
        return _reject(sock, "invalid")

    if not busy_lock.acquire(blocking=False):
        return _reject(sock, "busy")
    try:
        if not decide(offer):
            return _reject(sock, "declined")
        return _download(sock, directory, offer, on_progress)
    finally:
        busy_lock.release()


def _download(sock, directory, offer, on_progress):
    size = offer["size"]
    part_path = os.path.join(directory, f".{uuid.uuid4().hex}.part")
    try:
        os.makedirs(directory, exist_ok=True)
        if shutil.disk_usage(directory).free < size:
            return _reject(sock, "io_error")
        part = open(part_path, "xb")
    except OSError:
        return _reject(sock, "io_error")

    try:
        digest = hashlib.sha256()
        write_failed = False
        with part:
            send_json(sock, {"type": "ACCEPT"})
            done = 0
            while done < size:
                chunk = sock.recv(min(CHUNK_SIZE, size - done))
                if not chunk:
                    raise ProtocolError("the transfer was interrupted")
                done += len(chunk)
                digest.update(chunk)
                if not write_failed:
                    try:
                        part.write(chunk)
                        part.flush()
                    except OSError:
                        # keep reading the stream so the sender gets RESULT
                        write_failed = True
                if on_progress:
                    on_progress(done, size)

        path = None
        if write_failed:
            status = "io_error"
        elif digest.hexdigest() != offer["sha256"]:
            status = "hash_mismatch"
        else:
            try:
                path = finalize_file(part_path, directory, offer["filename"])
                status = "ok"
            except OSError:
                status = "io_error"
        try:
            send_json(sock, {"type": "RESULT", "status": status})
        except OSError:
            if status != "ok":  # the verified file is already saved
                raise
        return status, path
    finally:
        if os.path.exists(part_path):  # remove the .part file if it is still there
            os.remove(part_path)


class FileServer:
    """TCP server: each connection is handled in its own thread."""

    def __init__(self, get_directory, decide, on_result, on_progress=None,
                 busy_lock=None):
        self.get_directory = get_directory
        self.decide = decide
        self.on_result = on_result      # (status, path, ip, error text)
        self.on_progress = on_progress
        self.busy_lock = busy_lock or threading.Lock()
        self.port = None
        self._stopping = threading.Event()
        self._clients = {}              # socket -> thread
        self._guard = threading.Lock()

    def start(self, port=TCP_PORT):
        try:
            self._server = socket.create_server(("0.0.0.0", port))
        except OSError:
            self._server = socket.create_server(("0.0.0.0", 0))
        self._server.settimeout(0.5)
        self.port = self._server.getsockname()[1]
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def _accept_loop(self):
        while not self._stopping.is_set():
            try:
                client, address = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            thread = threading.Thread(target=self._handle,
                                      args=(client, address[0]), daemon=True)
            with self._guard:
                self._clients[client] = thread
            thread.start()

    def _handle(self, client, ip):
        try:
            with client:
                status, path = receive_file(client, self.get_directory(),
                                            self.decide, self.busy_lock,
                                            self.on_progress)
            self.on_result(status, path, ip, None)
        except (OSError, ProtocolError) as error:
            self.on_result("error", None, ip, str(error))
        finally:
            with self._guard:
                self._clients.pop(client, None)

    def stop(self):
        """Aborts active transfers and waits for .part files to be removed."""
        self._stopping.set()
        self._thread.join()
        self._server.close()  # calling stop() again is safe
        with self._guard:
            active = list(self._clients.items())
        for client, _ in active:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        for _, thread in active:
            thread.join(timeout=3)
