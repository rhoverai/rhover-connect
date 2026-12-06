"""Start a person's request on Rhover from your own emails or app.

Your link points at this endpoint, which creates a handoff at the moment the person clicks and sends them on to
Rhover. Never email a handoff address itself: it must be opened within 30 minutes and works once.

Run from your server:
RHOVER_SECRET_KEY=rho_test_sk_... RHOVER_BASE_URL=<sandbox API origin> python handoff_redirect.py
"""

import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from rhover import Rhover, RhoverError

rhover = Rhover()  # reads RHOVER_SECRET_KEY (and RHOVER_BASE_URL for the sandbox)


class StartOnRhover(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (the standard library's name)
        if self.path != "/start-on-rhover":
            self.send_response(404)
            self.end_headers()
            return
        try:
            # Optional ids from the catalog preselect the request; the person can change them on Rhover.
            handoff = rhover.handoff.create({"practiceArea": "trademark_registration"})
        except RhoverError as error:
            print(error, flush=True)
            self.send_response(503)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Rhover is not available right now. Please try again.")
            return
        self.send_response(303)
        self.send_header("Location", handoff["url"])
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()


HTTPServer(("127.0.0.1", int(os.environ.get("PORT", "8080"))), StartOnRhover).serve_forever()
