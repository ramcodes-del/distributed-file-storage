"""Lifecycle and HTTP client for three independent storage servers."""
import http.client
import json
import multiprocessing as mp
from concurrent.futures import ThreadPoolExecutor

from node import NODE_IDS, serve, sha


class NodeError(Exception):
    pass


class Cluster:
    def __init__(self, root, base_port, secret, external=False):
        self.root, self.secret = root, secret
        self.ports = {n: base_port + n - 1 for n in NODE_IDS}
        self.external = external
        self.workers = {}
        self.pool = ThreadPoolExecutor(max_workers=len(NODE_IDS))

    def start(self, number):
        if self.external:
            raise NodeError("Use the separate node terminal to start this server.")
        if number in self.workers:
            if self.workers[number][0].is_alive():
                return
            self.stop(number)
        ctx = mp.get_context("spawn")
        stop = ctx.Event()
        receiver, sender = ctx.Pipe(duplex=False)
        worker = ctx.Process(target=serve, daemon=True,
                             args=(number, self.ports[number], self.root, self.secret,
                                   stop, sender), name=f"node-{number}")
        worker.start()
        self.workers[number] = (worker, stop)
        sender.close()
        try:
            error = receiver.recv() if receiver.poll(10) else "Startup timed out"
        except EOFError:
            error = "Process exited during startup"
        finally:
            receiver.close()
        if error:
            self.stop(number)
            raise NodeError(f"Node {number} on port {self.ports[number]}: {error}")

    def stop(self, number):
        if self.external:
            raise NodeError("Use the separate node terminal to stop this server.")
        pair = self.workers.pop(number, None)
        if pair:
            worker, stop = pair
            stop.set()
            worker.join(2)
            if worker.is_alive():
                worker.terminate()
                worker.join()
            worker.close()

    def close(self):
        self.pool.shutdown(wait=True)
        for number in list(self.workers):
            self.stop(number)

    def request(self, number, method, path, data=None):
        headers = {"X-Node-Key": self.secret}
        if data is not None:
            headers["X-Chunk-SHA256"] = sha(data)
        conn = http.client.HTTPConnection("127.0.0.1", self.ports[number], timeout=4)
        try:
            conn.request(method, path, data, headers)
            response = conn.getresponse()
            if not 200 <= response.status < 300:
                raise NodeError(f"Node {number} returned {response.status}")
            return response.read()
        except (OSError, http.client.HTTPException) as exc:
            raise NodeError(f"Node {number} is unreachable") from exc
        finally:
            conn.close()

    def inventory(self):
        def ask(number):
            try:
                record = json.loads(self.request(number, "GET", "/inventory"))
                if record["id"] == number and isinstance(record["chunks"], dict):
                    return record["chunks"]
            except (NodeError, KeyError, TypeError, ValueError):
                pass
            return None   # An empty online node is {}, an offline node is None.
        return dict(zip(NODE_IDS, self.pool.map(ask, NODE_IDS)))

    def put(self, number, key, data):
        self.request(number, "PUT", "/chunks/" + key, data)

    def get(self, number, key):
        return self.request(number, "GET", "/chunks/" + key)

    def delete(self, number, key):
        self.request(number, "DELETE", "/chunks/" + key)
