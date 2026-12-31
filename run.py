"""Start the Shardbox coordinator, local dashboard and three storage processes."""
import argparse
from contextlib import contextmanager
import getpass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import multiprocessing
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import traceback
from urllib.parse import parse_qs, quote, urlsplit
import webbrowser

from cluster import Cluster, NodeError
from node import DEFAULT_BASE, MAX_FILE, NODE_IDS, ROOT
from storage import Problem, Storage

ASSETS = {
    "/regular.ttf": ("DMSans_400Regular.ttf", "font/ttf"),
    "/bold.ttf": ("DMSans_700Bold.ttf", "font/ttf"),
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
}


class Dashboard(ThreadingHTTPServer):
    daemon_threads = False  # Wait for committed operations before shutting down.
    request_queue_size = 32


class Gateway(BaseHTTPRequestHandler):
    server_version = "Shardbox/1.0"

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def reply(self, status, payload, mime="application/json; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)

    def handle_request(self):
        port = self.server.server_port
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        host = self.headers.get("Host")
        if host not in allowed_hosts:
            raise Problem("Open the local dashboard address shown in your terminal.", 403)
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{host}":
            raise Problem("Use the local dashboard.", 403)
        url = urlsplit(self.path)
        if self.command == "GET" and url.path in ASSETS:
            asset, mime = ASSETS[url.path]
            return self.reply(200, (ROOT / "web" / asset).read_bytes(), mime)
        if self.headers.get("X-Shardbox") != "dashboard":
            raise Problem("Dashboard header required.", 403)
        store = self.server.store
        download = None
        if self.command == "POST" and url.path == "/api/files":
            name = parse_qs(url.query).get("name", [""])[0].strip()
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if length < 0 or self.headers.get("Transfer-Encoding"):
                raise Problem("A known file length is required.", 411)
            if length > MAX_FILE:
                raise Problem("Maximum file size is 64 MiB.", 413)
            data = self.rfile.read(length)
            if len(data) != length:
                raise Problem("The upload was interrupted.")
            with store.lock:
                result = store.upload(name, data)
            return self.reply(201, json.dumps(result).encode())
        file = re.fullmatch(r"/api/files/([0-9a-f]{32})", url.path)
        control = re.fullmatch(r"/api/nodes/([123])/(start|stop)", url.path)
        with store.lock:
            if self.command == "GET" and url.path == "/api/status":
                result = store.status()
            elif self.command == "GET" and file:
                download = store.download(file[1])
            elif self.command == "DELETE" and file:
                result = store.delete(file[1])
            elif self.command == "POST" and control:
                result = store.control(int(control[1]), control[2])
            elif self.command == "POST" and url.path == "/api/repair":
                result = store.repair()
            else:
                raise Problem("Unknown request.", 404)
        if download:
            name, data, digest, nodes, skipped = download
            return self.reply(200, data, "application/octet-stream", {
                "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe=""),
                "X-File-SHA256": digest, "X-Read-Nodes": nodes, "X-Skipped-Copies": str(skipped)})
        self.reply(200, json.dumps(result).encode())

    def dispatch(self):
        try:
            self.handle_request()
        except Problem as exc:
            self.reply(exc.code, json.dumps({"error": str(exc)}).encode())
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception:
            traceback.print_exc()
            self.reply(500, b'{"error":"Operation failed. Check the coordinator terminal and disk space."}')

    do_GET = do_POST = do_DELETE = dispatch


@contextmanager
def exclusive(root):
    """Only one coordinator can manage a data directory at a time."""
    with (root / "coordinator.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                if handle.tell() == 0:
                    handle.write(b"1")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another coordinator may be using this data directory.") from exc
        yield


def main():
    cli = argparse.ArgumentParser(description="Start Shardbox distributed file storage.")
    cli.add_argument("--port", type=int, default=8000, help="dashboard port")
    cli.add_argument("--base-port", type=int, default=DEFAULT_BASE, help="first of three node ports")
    cli.add_argument("--data-dir", type=Path, default=ROOT / "data")
    cli.add_argument("--no-browser", action="store_true")
    cli.add_argument("--external", action="store_true", help="connect to independently run nodes")
    args = cli.parse_args()
    if not (1024 <= args.port <= 65535 and 1024 <= args.base_port <= 65533):
        cli.error("Choose a dashboard port from 1024 to 65535 and a base port from 1024 to 65533.")
    if args.base_port <= args.port <= args.base_port + 2:
        cli.error("The dashboard and the storage nodes must use different ports.")
    key = secrets.token_hex(32)
    if args.external:
        key = getpass.getpass("Lab key (same on all nodes and coordinator): ")
        if len(key) < 16 or not key.isascii() or not key.isalnum():
            cli.error("Use at least 16 ASCII letters or digits for the lab key.")
    root = args.data_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:{args.port}"
    with exclusive(root), Dashboard(("127.0.0.1", args.port), Gateway) as server:
        cluster = Cluster(root, args.base_port, key, args.external)
        store = Storage(root, cluster)
        server.store = store
        try:
            if not args.external:
                for n in NODE_IDS:
                    cluster.start(n)
            snapshot = store.status()
            count = sum(n["online"] for n in snapshot["nodes"])
            print(f"\n  Shardbox | Distributed file storage\n  Dashboard: {url}\n"
                  f"  Nodes online: {count}/3\n  Data: {root}\n"
                  "  Keep this window open. Press Ctrl+C to stop.\n", flush=True)
            if not args.no_browser:
                try:
                    webbrowser.open(url)
                except webbrowser.Error:
                    pass
            server.serve_forever(poll_interval=0.25)
        except KeyboardInterrupt:
            print("\nStopping Shardbox...")
        finally:
            server.server_close()
            cluster.close()
            store.db.close()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        main()
    except (OSError, NodeError, sqlite3.Error, RuntimeError) as exc:
        sys.exit(f"Could not start Shardbox: {exc}\n"
                 "Check the data directory and ports. Try: python run.py --port 8088 --base-port 9201")
