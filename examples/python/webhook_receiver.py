"""Receive Rhover webhooks: verify each delivery before trusting it, and skip repeats of one already handled.

verify skips repeats within twice its tolerance (10 minutes); keep handling idempotent for later ones.
The signing scheme is provisional until Rhover approves design note D-285.
"""

import os
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from rhover import webhooks

SECRET = os.environ["RHOVER_WEBHOOK_SECRET"]  # the endpoint's whsec_... signing secret


class SqliteReplayStore:
    """Accepted delivery ids, in a database every process shares and that survives restarts.

    The SDK's default store is this process's memory only. Any SQL database works
    the same way; with Redis, claim is SET key 1 NX EX ttl and release is DEL key.
    """

    def __init__(self, path: str) -> None:
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("CREATE TABLE IF NOT EXISTS webhook_ids (id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)")

    def claim(self, id: str, ttl: int) -> bool:
        now = int(time.time())
        self.db.execute("DELETE FROM webhook_ids WHERE expires_at <= ?", (now,))
        added = self.db.execute("INSERT OR IGNORE INTO webhook_ids (id, expires_at) VALUES (?, ?)", (id, now + ttl))
        return added.rowcount == 1

    def release(self, id: str) -> None:
        self.db.execute("DELETE FROM webhook_ids WHERE id = ?", (id,))


replay_store = SqliteReplayStore(os.environ.get("RHOVER_WEBHOOK_DB", "rhover-webhooks.sqlite"))


class Receiver(BaseHTTPRequestHandler):
    def answer(self, status: int) -> None:
        self.send_response(status)
        self.end_headers()

    def do_POST(self) -> None:
        if self.path != "/webhooks/rhover":
            self.answer(404)
            return
        # The raw body, exactly as received: parsing and re-serializing would break the signature.
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            delivery = webhooks.verify(body, dict(self.headers.items()), SECRET, replay_store=replay_store)
        except webhooks.WebhookVerificationError as refused:
            # Already accepted: acknowledge it, do nothing again. Otherwise not from Rhover, altered, or too old.
            self.answer(204 if refused.reason == "replayed" else 400)
            return
        try:
            print("event", delivery.id, delivery.payload, flush=True)  # ids and coarse states only
        except Exception:
            replay_store.release(delivery.id)  # handling failed: accept Rhover's next attempt
            self.answer(500)
            return
        self.answer(204)


HTTPServer(("127.0.0.1", int(os.environ.get("PORT", "3000"))), Receiver).serve_forever()
