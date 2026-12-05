// A partner app signs a person in to Rhover (OAuth with PKCE), then acts for them.
// RHOVER_CLIENT_ID is your partner app's OAuth client id; a confidential client also passes
// clientSecret (server-side only). Open http://127.0.0.1:3000/connect to start.
import { randomUUID } from "node:crypto";
import { createServer } from "node:http";
import { type AuthorizationRequest, Rhover, RhoverOAuth, type TokenSet } from "@rhover/sdk";

const port = Number(process.env.PORT ?? 3000);
const redirectUri = `http://127.0.0.1:${port}/callback`; // registered for your OAuth client
const oauth = await RhoverOAuth.discover({ clientId: process.env.RHOVER_CLIENT_ID ?? "" });

const pending = new Map<string, AuthorizationRequest>(); // by session id: use your session store
const tokens = new Map<string, TokenSet>(); // by person: use your database, encrypted

createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", redirectUri);
  const session = /(?:^|;\s*)session=([\w-]+)/.exec(req.headers.cookie ?? "")?.[1] ?? randomUUID();
  if (url.pathname === "/connect") {
    // 1. Send the person to Rhover's sign-in, remembering the state and PKCE verifier.
    const request = await oauth.authorizationUrl({ redirectUri });
    pending.set(session, request);
    res.writeHead(302, { Location: request.url, "Set-Cookie": `session=${session}; HttpOnly; SameSite=Lax` }).end();
    return;
  }
  if (url.pathname === "/callback") {
    // 2. Back from Rhover: check the state, then trade the code for the person's tokens.
    const request = pending.get(session);
    pending.delete(session);
    if (request === undefined || url.searchParams.get("state") !== request.state) {
      res.writeHead(400).end("This sign-in did not start here.");
      return;
    }
    const code = url.searchParams.get("code") ?? "";
    tokens.set(session, await oauth.exchangeCode({ code, codeVerifier: request.codeVerifier, redirectUri }));

    // 3. Act for the person. When the access token expires, refresh renews it and stores the new tokens.
    const person = Rhover.forPerson({
      accessToken: () => tokens.get(session)?.accessToken ?? "",
      refresh: async () => {
        const renewed = await oauth.refresh(tokens.get(session)?.refreshToken ?? "");
        tokens.set(session, renewed);
        return renewed.accessToken;
      },
    });
    const authority = await person.assistant.authority.get();
    console.log(`Connected: ${authority.state}`);
    res.writeHead(200).end(`Connected to Rhover (${authority.state}).`);
    return;
  }
  res.writeHead(404).end();
}).listen(port, "127.0.0.1");
