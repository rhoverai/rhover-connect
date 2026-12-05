"""Receive Rhover webhooks: verify each delivery before trusting it, and handle each id once.

The signing scheme is provisional until Rhover approves design note D-285.
"""

import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from rhover import webhooks

SECRET = os.environ["RHOVER_WEBHOOK_SECRET"]  # the endpoint's whsec_... signing secret
handled: set[str] = set()  # use your database in production


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/webhooks/rhover":
            self.send_response(404)
            self.end_headers()
            return
        # The raw body, exactly as received: parsing and re-serializing would break the signature.
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            delivery = webhooks.verify(body, dict(self.headers.items()), SECRET)
        except webhooks.WebhookVerificationError:
            self.send_response(400)  # not from Rhover, altered, or too old: ignore it
            self.end_headers()
            return
        if delivery.id not in handled:
            handled.add(delivery.id)
            print("event", delivery.id, delivery.payload, flush=True)  # ids and coarse states only
        self.send_response(204)
        self.end_headers()


HTTPServer(("127.0.0.1", int(os.environ.get("PORT", "3000"))), Receiver).serve_forever()
