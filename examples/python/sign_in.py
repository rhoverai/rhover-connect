"""A partner app signs a person in to Rhover (OAuth with PKCE), then acts for them.

RHOVER_CLIENT_ID is your partner app's OAuth client id; a confidential client
also passes client_secret (server-side only). Open
http://127.0.0.1:3000/connect to start.
"""

import os
import secrets
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from rhover import AuthorizationRequest, Rhover, RhoverOAuth, TokenSet

PORT = int(os.environ.get("PORT", "3000"))
REDIRECT_URI = f"http://127.0.0.1:{PORT}/callback"  # registered for your OAuth client
oauth = RhoverOAuth.discover(os.environ["RHOVER_CLIENT_ID"])

pending: dict[str, AuthorizationRequest] = {}  # by session id: use your session store
tokens: dict[str, TokenSet] = {}  # by person: use your database, encrypted


class App(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        url = urlsplit(self.path)
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get("session")
        session = cookie.value if cookie else secrets.token_urlsafe(16)
        if url.path == "/connect":
            # 1. Send the person to Rhover's sign-in, remembering the state and PKCE verifier.
            request = oauth.authorization_url(redirect_uri=REDIRECT_URI)
            pending[session] = request
            self.send_response(302)
            self.send_header("Location", request.url)
            self.send_header("Set-Cookie", f"session={session}; HttpOnly; SameSite=Lax")
            self.end_headers()
            return
        if url.path == "/callback":
            # 2. Back from Rhover: check the state, then trade the code for the person's tokens.
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            started = pending.pop(session, None)
            if started is None or query.get("state") != started.state:
                self.send_error(400, "This sign-in did not start here.")
                return
            tokens[session] = oauth.exchange_code(
                code=query.get("code", ""), code_verifier=started.code_verifier, redirect_uri=REDIRECT_URI
            )

            # 3. Act for the person. When the access token expires, refresh renews it and stores the new tokens.
            def refresh() -> str:
                renewed = oauth.refresh(tokens[session].refresh_token or "")
                tokens[session] = renewed
                return renewed.access_token

            person = Rhover.for_person(lambda: tokens[session].access_token, refresh=refresh)
            authority = person.assistant.authority.get()
            print(f"Connected: {authority['state']}", flush=True)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(f"Connected to Rhover ({authority['state']}).".encode())
            return
        self.send_error(404)


HTTPServer(("127.0.0.1", PORT), App).serve_forever()
