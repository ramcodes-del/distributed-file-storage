"""Coordinator logic. SQLite contains the map and event history, never file bytes."""
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sqlite3
import threading
import uuid

from cluster import NodeError
from node import CHUNK_SIZE, MAX_FILE, NODE_IDS, sha

COPIES = 2
SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL,
    digest TEXT NOT NULL, created TEXT NOT NULL, rotation INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    key TEXT PRIMARY KEY, file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    position INTEGER NOT NULL, size INTEGER NOT NULL, digest TEXT NOT NULL,
    UNIQUE(file_id, position)
);
CREATE TABLE IF NOT EXISTS replicas (
    key TEXT NOT NULL REFERENCES chunks(key) ON DELETE CASCADE,
    node INTEGER NOT NULL, PRIMARY KEY(key, node)
);
CREATE TABLE IF NOT EXISTS cleanup (
    key TEXT NOT NULL, node INTEGER NOT NULL, PRIMARY KEY(key, node)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT, kind TEXT, detail TEXT
);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Problem(Exception):
    def __init__(self, message, code=400):
        self.code = code
        super().__init__(message)


def preference(rotation, position):
    """Rotate the first choice, including across single-chunk uploads."""
    index = (rotation + position) % len(NODE_IDS)
    return NODE_IDS[index:] + NODE_IDS[:index]


class Storage:
    def __init__(self, root, cluster):
        self.cluster = cluster
        self.lock = threading.RLock()
        self.db = sqlite3.connect(Path(root) / "catalog.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def event(self, kind, detail):
        self.db.execute("INSERT INTO events(created,kind,detail) VALUES(?,?,?)",
                        (now(), kind, detail))
        self.db.execute("DELETE FROM events WHERE id <= (SELECT max(id)-200 FROM events)")

    def file(self, file_id):
        row = self.db.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
        if row is None:
            raise Problem("File no longer exists.", 404)
        return row

    def parts(self, file_id):
        rows = self.db.execute("""
            SELECT c.*, group_concat(r.node) AS nodes FROM chunks c
            JOIN replicas r ON c.key=r.key WHERE c.file_id=?
            GROUP BY c.key ORDER BY c.position""", (file_id,))
        for row in rows:
            yield dict(row) | {"nodes": sorted(map(int, row["nodes"].split(",")))}

    def collect(self, inventory):
        """Retry deferred deletes. Never delete a currently referenced copy."""
        jobs = self.db.execute("""
            SELECT key,node FROM cleanup EXCEPT SELECT key,node FROM replicas""").fetchall()
        done = []
        for key, node in jobs:
            if inventory[node] is None:
                continue
            try:
                if key in inventory[node]:
                    self.cluster.delete(node, key)
                    del inventory[node][key]
                done.append((key, node))
            except NodeError:
                continue
        if done:
            with self.db:
                self.db.executemany("DELETE FROM cleanup WHERE key=? AND node=?", done)

    def upload(self, name, data):
        if not name or name in (".", "..") or len(name.encode()) > 255 or any(
                c in "/\\" or ord(c) < 32 or ord(c) == 127 for c in name):
            raise Problem("Choose a simple filename without folders (up to 255 UTF-8 bytes).")
        if len(data) > MAX_FILE:
            raise Problem("Maximum file size is 64 MiB.", 413)
        inv = self.cluster.inventory()
        online = {n for n in NODE_IDS if inv[n] is not None}
        if len(online) < COPIES:
            raise Problem("Start at least two nodes to store two copies of each chunk.", 503)
        rotation = self.db.execute("SELECT count(*) FROM chunks").fetchone()[0] % len(NODE_IDS)
        file_id = uuid.uuid4().hex
        manifest = []
        assignments = []
        for i, start in enumerate(range(0, len(data), CHUNK_SIZE)):
            part = data[start:start + CHUNK_SIZE]
            key = f"{file_id}-{i:04d}"
            manifest.append((key, file_id, i, len(part), sha(part)))
            targets = [n for n in preference(rotation, i) if n in online][:COPIES]
            assignments.extend((key, node) for node in targets)

        # Persist cleanup intent first. Even an interrupted upload is never listed
        # as a complete file, and uncommitted blocks can be reclaimed on restart.
        with self.db:
            self.db.executemany("INSERT INTO cleanup VALUES(?,?)", assignments)
        try:
            for i, (key, node) in enumerate(assignments):
                start = (i // COPIES) * CHUNK_SIZE
                self.cluster.put(node, key, data[start:start + CHUNK_SIZE])
            with self.db:
                self.db.execute("INSERT INTO files VALUES(?,?,?,?,?,?)",
                                (file_id, name, len(data), sha(data), now(), rotation))
                self.db.executemany("INSERT INTO chunks VALUES(?,?,?,?,?)", manifest)
                self.db.executemany("INSERT INTO replicas VALUES(?,?)", assignments)
                self.db.executemany("DELETE FROM cleanup WHERE key=? AND node=?", assignments)
                label = "chunk" if len(manifest) == 1 else "chunks"
                self.event("Upload", f"{name} · {len(manifest)} {label}, {len(assignments)} copies")
        except NodeError as exc:
            self.collect(self.cluster.inventory())
            raise Problem("Upload cancelled. A node could not store its copy. Please retry.", 503) from exc
        return {"id": file_id, "chunks": len(manifest), "size": len(data)}

    def checked_read(self, node, part):
        try:
            data = self.cluster.get(node, part["key"])
        except NodeError:
            return None
        if len(data) == part["size"] and sha(data) == part["digest"]:
            return data
        return None

    def download(self, file_id):
        file = self.file(file_id)
        # Check the servers at request time, even for zero-byte files. A browser
        # may still be showing the snapshot from before the last node stopped.
        inv = self.cluster.inventory()
        if all(inventory is None for inventory in inv.values()):
            raise Problem("All storage nodes are offline. Start the nodes before downloading.", 503)
        result = bytearray()
        used = set()
        fallbacks = 0
        for part in self.parts(file_id):
            for node in part["nodes"]:
                if inv[node] is None:
                    fallbacks += 1
                    continue
                data = self.checked_read(node, part)
                if data is not None:
                    result.extend(data)
                    used.add(node)
                    break
                fallbacks += 1
            else:
                raise Problem(f"Chunk {part['position'] + 1} has no readable copy. "
                              "Bring the missing nodes back online and retry.", 503)
        if len(result) != file["size"] or hashlib.sha256(result).hexdigest() != file["digest"]:
            raise Problem("File verification failed. No partial file was sent.", 503)
        nodes = ", ".join(str(n) for n in sorted(used))
        info = f"read from nodes {nodes}" if nodes else "empty file"
        with self.db:
            self.event("Download", f"{file['name']} · SHA-256 verified, {info}, "
                       f"skipped copies: {fallbacks}")
        return file["name"], result, file["digest"], nodes, fallbacks

    def delete(self, file_id):
        file = self.file(file_id)
        with self.db:
            self.db.execute("""INSERT OR IGNORE INTO cleanup
                SELECT r.key,r.node FROM replicas r JOIN chunks c ON r.key=c.key
                WHERE c.file_id=?""", (file_id,))
            self.db.execute("DELETE FROM files WHERE id=?", (file_id,))
            self.event("Delete", f"{file['name']} · removed from the catalog")
        self.collect(self.cluster.inventory())
        return {"deleted": file_id}

    def fix_part(self, part, rotation, live):
        """Always read actual bytes. Change placement only after two good writes/reads."""
        key = part["key"]
        previous = set(part["nodes"])
        good, source = set(), None
        for node in previous & live:
            data = self.checked_read(node, part)
            if data is not None:
                good.add(node)
                source = data
        if source is None:
            return 0, 0
        if len(live) < COPIES:
            return 0, len(good)

        # Rebuild on the available pair during outages. When all nodes are back,
        # another repair can return chunks to the original rotation.
        order = preference(rotation, part["position"])
        targets = set([n for n in order if n in live][:COPIES])
        new_keys = [(key, n) for n in targets - previous]
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO cleanup VALUES(?,?)", new_keys)
        written = 0
        for node in targets - good:
            try:
                self.cluster.put(node, key, source)
                if self.checked_read(node, part) is not None:
                    good.add(node)
                    written += 1
            except NodeError:
                continue
        if targets <= good and targets != previous:
            with self.db:
                self.db.executemany("INSERT OR IGNORE INTO cleanup VALUES(?,?)",
                                    [(key, n) for n in previous - targets])
                self.db.execute("DELETE FROM replicas WHERE key=?", (key,))
                self.db.executemany("INSERT INTO replicas VALUES(?,?)", [(key, n) for n in targets])
                self.db.executemany("DELETE FROM cleanup WHERE key=? AND node=?", new_keys)
            return written, COPIES
        return written, len(good & previous)

    def repair(self):
        inv = self.cluster.inventory()
        live = {n for n in NODE_IDS if inv[n] is not None}
        if not live:
            raise Problem("Start a storage node before checking files.", 503)
        counts = dict(checked=0, written=0, atRisk=0, unavailable=0)
        for file in self.db.execute("SELECT * FROM files").fetchall():
            for part in list(self.parts(file["id"])):
                written, valid = self.fix_part(part, file["rotation"], live)
                counts["checked"] += 1
                counts["written"] += written
                counts["atRisk"] += int(valid == 1)
                counts["unavailable"] += int(valid == 0)
        self.collect(self.cluster.inventory())
        with self.db:
            self.event("Repair", "{checked} chunks checked · {written} copies written · "
                       "{atRisk} at risk · {unavailable} unavailable".format(**counts))
        return counts

    def status(self):
        inv = self.cluster.inventory()
        self.collect(inv)
        items = []
        for row in self.db.execute("SELECT * FROM files ORDER BY rowid DESC").fetchall():
            chunks = []
            for part in self.parts(row["id"]):
                replicas = []
                for n in part["nodes"]:
                    if inv[n] is None:
                        state = "offline"
                    elif part["key"] not in inv[n]:
                        state = "missing"
                    elif inv[n][part["key"]] != [part["size"], part["digest"]]:
                        state = "damaged"
                    else:
                        state = "ok"
                    replicas.append({"node": n, "state": state})
                chunks.append({"size": part["size"], "digest": part["digest"], "copies": replicas})
            valid = min((sum(c["state"] == "ok" for c in chunk["copies"]) for chunk in chunks),
                        default=COPIES)
            state = ["Unavailable", "At risk", "Protected"][valid] if chunks else "Empty"
            items.append(dict(row) | {"chunks": chunks, "state": state})
        nodes = [{"id": n, "port": self.cluster.ports[n], "online": inv[n] is not None,
                  "count": len(inv[n] or {}), "bytes": sum(v[0] for v in (inv[n] or {}).values())}
                 for n in NODE_IDS]
        events = [dict(row) for row in self.db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 200")]
        pending = self.db.execute("SELECT count(*) FROM cleanup").fetchone()[0]
        return {"nodes": nodes, "external": self.cluster.external, "files": items,
                "events": events, "pending": pending, "chunkSize": CHUNK_SIZE,
                "limit": MAX_FILE, "copies": COPIES}

    def control(self, number, action):
        if self.cluster.external:
            raise Problem("External nodes are controlled in their own terminals.", 409)
        try:
            if action == "start":
                self.cluster.start(number)
            else:
                self.cluster.stop(number)
        except NodeError as exc:
            raise Problem(str(exc), 503) from exc
        with self.db:
            self.event("Node", f"Node 0{number} " + ("started" if action == "start" else "stopped"))
        return {"node": number, "action": action}
