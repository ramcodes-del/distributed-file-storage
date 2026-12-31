"""An independent chunk store. Run directly for a manually managed cluster."""
import argparse
import getpass
import hashlib
import hmac
import json
import multiprocessing as mp
import os
from pathlib import Path
import re
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer

CHUNK_SIZE = 256 * 1024
MAX_FILE = 64 * 1024 * 1024
NODE_IDS = (1, 2, 3)
DEFAULT_BASE = 9101
ROOT = Path(__file__).resolve().parent
KEY = re.compile(r"[a-f0-9]{32}-[0-9]{4}")


def sha(data):
    return hashlib.sha256(data).hexdigest()


class ChunkStore:
    """Only chunk identifiers are used as filenames. A user filename never reaches disk."""

    def __init__(self, directory):
        self.root = Path(directory)
        self.root.mkdir(parents=True, exist_ok=True)
        self.cache = {}
        for item in self.root.glob(".inflight-*.tmp"):
            item.unlink(missing_ok=True)

    def path(self, key):
        if not KEY.fullmatch(key):
            raise ValueError("Invalid chunk key")
        return self.root / (key + ".blk")

    def put(self, key, data):
        dest = self.path(key)
        with tempfile.NamedTemporaryFile(dir=self.root, prefix=".inflight-",
                                         suffix=".tmp", delete=False) as tmp:
            try:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
                tmp.close()
                os.replace(tmp.name, dest)
                self.cache.pop(key, None)
            finally:
                tmp.close()
                Path(tmp.name).unlink(missing_ok=True)

    def get(self, key):
        with self.path(key).open("rb") as handle:
            return handle.read(CHUNK_SIZE + 1)

    def inventory(self):
        # Avoid hashing every file every time the overview refreshes.
        result = {}
        for path in self.root.glob("*.blk"):
            key = path.stem
            if not KEY.fullmatch(key):
                continue
            try:
                st = path.stat()
                stamp = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
                if key not in self.cache or self.cache[key][0] != stamp:
                    self.cache[key] = (stamp, sha(self.get(key)))
                result[key] = [st.st_size, self.cache[key][1]]
            except FileNotFoundError:
                continue
            except OSError:
                result[key] = [0, "unreadable"]
        self.cache = {k: v for k, v in self.cache.items() if k in result}
        return result


class NodeAPI(BaseHTTPRequestHandler):
    server_version = "ShardboxNode/1.0"

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def log_message(self, *args):
        pass

    def reply(self, code, data=b"", content_type="application/octet-stream"):
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Type", content_type)
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self):
        supplied = self.headers.get("X-Node-Key", "").encode("utf-8")
        if not hmac.compare_digest(supplied, self.server.secret.encode("utf-8")):
            return self.reply(403)
        store = self.server.store
        try:
            if self.command == "GET" and self.path == "/inventory":
                data = {"id": self.server.number, "chunks": store.inventory()}
                return self.reply(200, json.dumps(data).encode(), "application/json")
            match = re.fullmatch(r"/chunks/([a-f0-9]{32}-[0-9]{4})", self.path)
            if not match:
                return self.reply(404)
            key = match[1]
            if self.command == "GET":
                return self.reply(200, store.get(key))
            if self.command == "PUT":
                size = int(self.headers.get("Content-Length", "-1"))
                if not 0 < size <= CHUNK_SIZE:
                    return self.reply(400)
                data = self.rfile.read(size)
                if len(data) != size or sha(data) != self.headers.get("X-Chunk-SHA256"):
                    return self.reply(422)
                store.put(key, data)
                return self.reply(201)
            if self.command == "DELETE":
                store.path(key).unlink(missing_ok=True)
                store.cache.pop(key, None)
                return self.reply(204)
        except FileNotFoundError:
            return self.reply(404)
        except ValueError:
            return self.reply(400)
        except OSError:
            return self.reply(500)

    do_GET = do_DELETE = do_PUT = dispatch


def serve(number, port, root, secret, stop=None, ready=None):
    """Bind only to loopback. The optional parent controls this process in demo mode."""
    try:
        server = HTTPServer(("127.0.0.1", port), NodeAPI)
        server.store = ChunkStore(Path(root) / f"node-{number}")
    except OSError as exc:
        if ready is None:
            raise
        ready.send(str(exc))
        ready.close()
        return
    with server:
        server.number, server.secret = number, secret
        if ready is None:
            print(f"Node {number} listening on 127.0.0.1:{port}", flush=True)
            server.serve_forever()
        else:
            ready.send(None)
            ready.close()
            server.timeout = 0.2
            parent = mp.parent_process()
            try:
                while not stop.is_set() and parent.is_alive():
                    server.handle_request()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Run a single Shardbox node on loopback.")
    cli.add_argument("--id", type=int, choices=NODE_IDS, required=True)
    cli.add_argument("--port", type=int)
    cli.add_argument("--data-dir", type=Path, default=ROOT / "data")
    options = cli.parse_args()
    key = getpass.getpass("Lab key (same on all nodes and coordinator): ")
    if len(key) < 16 or not key.isascii() or not key.isalnum():
        cli.error("Use at least 16 ASCII letters or digits for the lab key.")
    try:
        serve(options.id, options.port or DEFAULT_BASE + options.id - 1, options.data_dir, key)
    except KeyboardInterrupt:
        pass
