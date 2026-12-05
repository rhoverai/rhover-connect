"""Receive Rhover webhooks with asyncio: verify each delivery, and skip repeats of one already handled.

averify skips repeats within twice its tolerance (10 minutes); keep handling idempotent for later ones.
The signing scheme is provisional until Rhover approves design note D-285.
"""

import asyncio
import os
import sqlite3
import time
from contextlib import closing
from http import HTTPStatus

from rhover import webhooks

SECRET = os.environ["RHOVER_WEBHOOK_SECRET"]  # the endpoint's whsec_... signing secret


class SqliteReplayStore:
    """Accepted delivery ids, in a database every process shares and that survives restarts.

    Each call runs in a worker thread, so the event loop never waits on the database. With an
    async client, await it directly: in redis.asyncio, claim is SET key 1 NX EX ttl and release is DEL key.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        with closing(self.connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS webhook_ids (id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)")

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, isolation_level=None)

    async def claim(self, id: str, ttl: int) -> bool:
        def insert() -> bool:
            now = int(time.time())
            with closing(self.connect()) as db:
                db.execute("DELETE FROM webhook_ids WHERE expires_at <= ?", (now,))
                added = db.execute("INSERT OR IGNORE INTO webhook_ids (id, expires_at) VALUES (?, ?)", (id, now + ttl))
                return added.rowcount == 1

        return await asyncio.to_thread(insert)

    async def release(self, id: str) -> None:
        def delete() -> None:
            with closing(self.connect()) as db:
                db.execute("DELETE FROM webhook_ids WHERE id = ?", (id,))

        await asyncio.to_thread(delete)


replay_store: webhooks.AsyncReplayStore = SqliteReplayStore(
    os.environ.get("RHOVER_WEBHOOK_DB", "rhover-webhooks.sqlite")
)


async def receive(path: str, headers: dict[str, str], body: bytes) -> int:
    """The webhook route: in an ASGI app (FastAPI, Starlette), your request handler."""
    if path != "/webhooks/rhover":
        return 404
    try:
        # The raw body, exactly as received: parsing and re-serializing would break the signature.
        delivery = await webhooks.averify(body, headers, SECRET, replay_store=replay_store)
    except webhooks.WebhookVerificationError as refused:
        # Already accepted: acknowledge it, do nothing again. Otherwise not from Rhover, altered, or too old.
        return 204 if refused.reason == "replayed" else 400
    try:
        print("event", delivery.id, delivery.payload, flush=True)  # ids and coarse states only
    except Exception:
        await replay_store.release(delivery.id)  # handling failed: accept Rhover's next attempt
        return 500
    return 204


async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """A minimal HTTP/1.1 server, one request per connection, so the example needs nothing but the SDK."""
    with closing(writer):
        request = (await reader.readline()).decode("latin-1").split()
        if not request:
            return
        headers = {}
        while (line := await reader.readline()).strip():
            name, _, value = line.decode("latin-1").partition(":")
            headers[name.strip().lower()] = value.strip()
        length = headers.get("content-length", "0")
        if len(request) != 3 or not (length.isascii() and length.isdigit()):
            status = 400
        else:
            status = await receive(request[1], headers, await reader.readexactly(int(length)))
        writer.write(f"HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\nContent-Length: 0\r\n\r\n".encode())
        await writer.drain()


async def main() -> None:
    server = await asyncio.start_server(serve, "127.0.0.1", int(os.environ.get("PORT", "3000")))
    async with server:
        await server.serve_forever()


asyncio.run(main())
