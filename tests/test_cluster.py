"""End-to-end tests with real HTTP services and isolated temporary storage."""
import http.client
import json
from pathlib import Path
import random
import secrets
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import quote

from cluster import Cluster, NodeError
from node import CHUNK_SIZE, sha
from run import Dashboard, Gateway
from storage import Storage


def free_range():
    for _ in range(100):
        base = random.randint(20000, 45000)
        sockets = [socket.socket() for _ in range(3)]
        try:
            for i, sock in enumerate(sockets):
                sock.bind(("127.0.0.1", base + i))
            return base
        except OSError:
            pass
        finally:
            for sock in sockets:
                sock.close()
    raise RuntimeError("Could not reserve three test ports.")


class SystemTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.cluster = Cluster(self.root, free_range(), secrets.token_hex(24))
        self.addCleanup(self.cluster.close)
        for node in (1, 2, 3):
            self.cluster.start(node)
        self.server = Dashboard(("127.0.0.1", 0), Gateway)
        self.server.store = Storage(self.root, self.cluster)
        self.addCleanup(lambda: self.server.store.db.close())
        self.addCleanup(self.server.server_close)
        runner = threading.Thread(target=self.server.serve_forever, args=(0.03,), daemon=True)
        runner.start()
        self.addCleanup(self.server.shutdown)

    def call(self, path, method="GET", data=None, expected=200):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=15)
        try:
            conn.request(method, "/api/" + path, data, {"X-Shardbox": "dashboard"})
            res = conn.getresponse()
            payload = res.read()
            self.assertEqual(res.status, expected, payload[:200])
            if res.getheader("Content-Type").startswith("application/json"):
                return json.loads(payload)
            self.assertEqual(res.getheader("X-File-SHA256"), sha(payload))
            return payload
        finally:
            conn.close()

    def upload(self, data, name="demo.bin", expected=201):
        return self.call("files?name=" + quote(name), "POST", data, expected).get("id")

    def control(self, node, action):
        self.call(f"nodes/{node}/{action}", "POST")

    def test_rotation_and_any_single_node_outage(self):
        data = b"A" * CHUNK_SIZE + b"B" * CHUNK_SIZE + b"last"
        file_id = self.upload(data)
        status = self.call("status")
        self.assertEqual([n["count"] for n in status["nodes"]], [2, 2, 2])
        copies = [[c["node"] for c in p["copies"]] for p in status["files"][0]["chunks"]]
        self.assertEqual(copies, [[1, 2], [2, 3], [1, 3]])
        for node in (1, 2, 3):
            self.control(node, "stop")
            self.assertEqual(self.call("status")["files"][0]["state"], "At risk")
            self.assertEqual(self.call("files/" + file_id), data)
            self.control(node, "start")

    def test_offline_repair_and_rebalance(self):
        data = b"x" * (CHUNK_SIZE * 2 + 34)
        f = self.upload(data)
        self.control(1, "stop")
        self.assertEqual(self.call("repair", "POST")["written"], 2)
        self.assertEqual(self.call("status")["files"][0]["state"], "Protected")
        self.control(2, "stop")
        self.assertEqual(self.call("files/" + f), data)
        self.control(1, "start")
        self.control(2, "start")
        self.assertEqual(self.call("repair", "POST")["written"], 2)
        s = self.call("status")
        self.assertEqual(s["pending"], 0)
        self.assertEqual([n["count"] for n in s["nodes"]], [2, 2, 2])

    def test_one_surviving_node_can_serve_only_complete_files(self):
        small = self.upload(b"one chunk", "small.txt")
        large = self.upload(b"x" * (2 * CHUNK_SIZE + 1), "large.bin")
        self.control(2, "stop")
        self.control(3, "stop")
        states = {f["id"]: f["state"] for f in self.call("status")["files"]}
        self.assertEqual(states, {small: "At risk", large: "Unavailable"})
        self.assertEqual(self.call("files/" + small), b"one chunk")
        self.call("files/" + large, expected=503)
        self.upload(b"needs two copies", expected=503)
        self.assertEqual(self.call("repair", "POST")["written"], 0)

    def test_chunk_boundaries_preserve_every_byte(self):
        for length in (CHUNK_SIZE - 1, CHUNK_SIZE, CHUNK_SIZE + 1, 2 * CHUNK_SIZE):
            with self.subTest(length=length):
                data = (bytes(range(256)) * (length // 256 + 1))[:length]
                file_id = self.upload(data)
                chunks = self.call("status")["files"][0]["chunks"]
                expected = [data[i:i + CHUNK_SIZE] for i in range(0, length, CHUNK_SIZE)]
                self.assertEqual([(c["size"], c["digest"]) for c in chunks],
                                 [(len(part), sha(part)) for part in expected])
                self.assertEqual(self.call("files/" + file_id), data)

    def test_repair_does_not_copy_corrupt_bytes(self):
        original = b"original"
        file_id = self.upload(original)
        paths = [self.root / f"node-{n}" / (file_id + "-0000.blk") for n in (1, 2)]
        for path in paths:
            path.write_bytes(b"damaged!")
        self.call("files/" + file_id, expected=503)
        repair = self.call("repair", "POST")
        self.assertEqual((repair["written"], repair["unavailable"]), (0, 1))
        self.call("files/" + file_id, expected=503)
        # Restore one trustworthy copy, then rebuild its peer.
        paths[0].write_bytes(original)
        self.assertEqual(self.call("repair", "POST")["written"], 1)
        self.assertEqual(paths[1].read_bytes(), original)
        self.assertEqual(self.call("files/" + file_id), original)

    def test_damaged_and_missing_copies(self):
        data = b"content" * 45000
        f = self.upload(data)
        bad = self.root / "node-1" / (f + "-0000.blk")
        missing = self.root / "node-3" / (f + "-0001.blk")
        bad.write_bytes(b"X" * CHUNK_SIZE)
        missing.unlink()
        self.assertEqual(self.call("status")["files"][0]["state"], "At risk")
        self.assertEqual(self.call("files/" + f), data)
        self.assertEqual(self.call("repair", "POST")["written"], 2)
        self.assertEqual(bad.read_bytes() + missing.read_bytes(), data)

    def test_no_readable_copy_never_returns_partial_file(self):
        f = self.upload(b"x" * (CHUNK_SIZE + 1))
        self.control(2, "stop")
        self.control(3, "stop")
        self.assertEqual(self.call("status")["files"][0]["state"], "Unavailable")
        self.assertEqual(self.call("repair", "POST")["unavailable"], 1)
        self.call("files/" + f, expected=503)
        self.upload(b"rejected", expected=503)
        self.assertEqual(len(self.call("status")["files"]), 1)

    def test_all_offline_blocks_every_download_then_recovers(self):
        data = b"abc" * CHUNK_SIZE
        regular = self.upload(data, "sample.bin")
        empty = self.upload(b"", "zero.txt")
        self.assertEqual(self.call("files/" + regular), data)
        for n in (1, 2, 3):
            self.control(n, "stop")
        status = self.call("status")
        self.assertFalse(any(n["online"] for n in status["nodes"]))
        for file_id in (regular, empty):
            error = self.call("files/" + file_id, expected=503)
            self.assertIn("offline", error["error"])
        self.assertEqual(sum(e["kind"] == "Download" for e in self.call("status")["events"]), 1)
        for n in (1, 2, 3):
            self.control(n, "start")
        self.assertEqual(self.call("files/" + regular), data)
        self.assertEqual(self.call("files/" + empty), b"")

    def test_empty_file_duplicate_names_unicode_and_restart(self):
        name = "रिपोर्ट + résumé.txt"
        f1 = self.upload(b"", name)
        f2 = self.upload(b"z" * CHUNK_SIZE, name)
        self.assertNotEqual(f1, f2)
        self.server.store.db.close()
        for n in (1, 2, 3):
            self.cluster.stop(n)
            self.cluster.start(n)
        self.server.store = Storage(self.root, self.cluster)
        self.assertEqual(self.call("files/" + f1), b"")
        self.assertEqual(self.call("files/" + f2), b"z" * CHUNK_SIZE)
        self.assertEqual(self.call("status")["files"][0]["name"], name)
        self.call("files/" + f1, "DELETE")
        self.call("files/" + f1, expected=404)
        self.assertEqual(len(self.call("status")["files"]), 1)

    def test_delete_while_offline_cleans_up_after_rejoin(self):
        f = self.upload(b"to remove")
        self.control(1, "stop")
        self.call("files/" + f, "DELETE")
        self.assertEqual(self.call("status")["pending"], 1)
        self.control(1, "start")
        s = self.call("status")
        self.assertEqual((len(s["files"]), s["pending"]), (0, 0))
        self.assertEqual(list(self.root.glob("node-*/*.blk")), [])

    def test_failed_second_write_rolls_back(self):
        original = self.cluster.put

        def fail(number, key, data):
            if number == 2:
                raise NodeError("Simulated write failure")
            original(number, key, data)

        with patch.object(self.cluster, "put", side_effect=fail):
            self.upload(b"uncommitted", expected=503)
        self.assertEqual(self.call("status")["files"], [])
        self.assertEqual(list(self.root.glob("node-*/*.blk")), [])

    def test_two_node_upload_and_invalid_names(self):
        self.control(2, "stop")
        self.upload(b"bad", "../invalid.txt", 400)
        self.upload(b"bad", "folder\\bad.txt", 400)
        f = self.upload(b"on two nodes")
        self.assertEqual(self.call("files/" + f), b"on two nodes")
        self.assertEqual([n["count"] for n in self.call("status")["nodes"]], [1, 0, 1])


if __name__ == "__main__":
    unittest.main()
