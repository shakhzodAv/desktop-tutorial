"""Tests: python -m unittest -v"""
import hashlib
import os
import queue
import socket
import tempfile
import threading
import unittest
import uuid

from discovery import Responder, discover
from protocol import ProtocolError, recv_json, send_json
from transfer import FileServer, safe_name, send_file


class TransferTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = os.path.join(temp.name, "src")
        self.target = os.path.join(temp.name, "dst")
        os.mkdir(self.source)
        os.mkdir(self.target)
        self.answer = True
        self.results = queue.Queue()
        self.server = FileServer(lambda: self.target,
                                 lambda offer: self.answer,
                                 lambda *result: self.results.put(result))
        self.server.start(0)
        self.addCleanup(self.server.stop)

    def make_file(self, name, data):
        path = os.path.join(self.source, name)
        with open(path, "wb") as file:
            file.write(data)
        return path

    def send(self, path):
        return send_file("127.0.0.1", self.server.port, path, "test")

    def result(self):
        return self.results.get(timeout=5)

    def read(self, name):
        with open(os.path.join(self.target, name), "rb") as file:
            return file.read()

    def raw_offer(self, data=b"x" * 100, **changes):
        offer = {"type": "OFFER", "version": 1, "sender_name": "raw",
                 "filename": "a.bin", "size": len(data),
                 "sha256": hashlib.sha256(data).hexdigest(), **changes}
        sock = socket.create_connection(("127.0.0.1", self.server.port), 5)
        self.addCleanup(sock.close)
        send_json(sock, offer)
        return sock

    def test_binary_file(self):
        data = os.urandom(5 * 1024 * 1024 + 7)
        self.assertEqual(self.send(self.make_file("d.bin", data)), "ok")
        self.assertEqual(self.read("d.bin"), data)

    def test_empty_file_unicode_name(self):
        name = "пустой файл 파일.txt"
        self.assertEqual(self.send(self.make_file(name, b"")), "ok")
        self.assertEqual(self.read(name), b"")

    def test_declined(self):
        self.answer = False
        self.assertEqual(self.send(self.make_file("a.txt", b"abc")), "declined")
        self.assertEqual(os.listdir(self.target), [])

    def test_same_name_gets_suffix(self):
        path = self.make_file("photo.jpg", b"new")
        with open(os.path.join(self.target, "photo.jpg"), "wb") as file:
            file.write(b"old")
        self.assertEqual(self.send(path), "ok")
        self.result()
        self.assertEqual(self.send(path), "ok")
        self.assertEqual(self.read("photo.jpg"), b"old")
        self.assertEqual(self.read("photo (1).jpg"), b"new")
        self.assertEqual(self.read("photo (2).jpg"), b"new")

    def test_hash_mismatch(self):
        sock = self.raw_offer(sha256="0" * 64)
        self.assertEqual(recv_json(sock)["type"], "ACCEPT")
        sock.sendall(b"x" * 100)
        self.assertEqual(recv_json(sock)["status"], "hash_mismatch")
        self.result()
        self.assertEqual(os.listdir(self.target), [])

    def test_broken_transfer_leaves_no_file(self):
        sock = self.raw_offer()
        recv_json(sock)
        sock.sendall(b"only part")
        sock.close()
        self.assertEqual(self.result()[0], "error")
        self.assertEqual(os.listdir(self.target), [])

    def test_stop_during_transfer_removes_part(self):
        sock = self.raw_offer()
        recv_json(sock)
        sock.sendall(b"half")
        self.server.stop()
        self.assertEqual(os.listdir(self.target), [])

    def test_invalid_offers(self):
        for changes in ({"size": -1}, {"size": "5"}, {"version": 99},
                        {"filename": ".."}, {"sha256": "short"}):
            with self.subTest(changes=changes):
                answer = recv_json(self.raw_offer(**changes))
                self.assertEqual(answer, {"type": "REJECT",
                                          "reason": "invalid"})

    def test_second_transfer_is_busy(self):
        first = self.raw_offer()
        self.assertEqual(recv_json(first)["type"], "ACCEPT")
        self.assertEqual(self.send(self.make_file("b.txt", b"b")), "busy")

    def test_unwritable_folder(self):
        self.target = self.make_file("not_a_folder", b"")
        self.assertEqual(self.send(self.make_file("c.txt", b"c")), "io_error")

    def test_safe_name(self):
        self.assertEqual(safe_name("../../etc/passwd"), "passwd")
        self.assertEqual(safe_name("C:\\Windows\\a.txt"), "a.txt")
        self.assertEqual(safe_name("NUL.txt"), "_NUL.txt")
        long_name = safe_name("파" * 300 + ".txt")
        self.assertTrue(long_name.endswith(".txt"))
        self.assertLessEqual(len(long_name.encode()), 200)
        with self.assertRaises(ProtocolError):
            safe_name("..")


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.responder = Responder("receiver-id", "Ноутбук", 50505, udp_port=0)
        self.responder.start()
        self.addCleanup(self.responder.stop)

    def search(self, device_id):
        return discover(device_id, udp_port=self.responder.udp_port,
                        timeout=0.5, targets=["127.0.0.1", "127.0.0.1"])

    def test_found_once(self):
        self.assertEqual(self.search(uuid.uuid4().hex), {"receiver-id": {
            "name": "Ноутбук", "ip": "127.0.0.1", "tcp_port": 50505}})

    def test_ignores_itself(self):
        self.assertEqual(self.search("receiver-id"), {})

    def test_survives_garbage(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for data in (b"\xff\x00", b"[1]", b"{}", b"[" * 3000):
                sock.sendto(data, ("127.0.0.1", self.responder.udp_port))
        self.assertIn("receiver-id", self.search("other"))


if __name__ == "__main__":
    unittest.main()
