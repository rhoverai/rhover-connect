// Signing a person in (discovery, PKCE, code exchange, refresh) and acting for them with renewed tokens.
// The mock plays Rhover's protected-resource metadata and an authorization server that checks
// PKCE (RFC 7636 S256) and rotates refresh tokens on its own, so these tests check the SDK
// against the protocol, not against itself.
import { createHash } from "node:crypto";
import { beforeEach, describe, expect, it } from "vitest";
import {
  AuthenticationRequiredError,
  ConfigurationError,
  InvalidInputError,
  newOperationId,
  OAuthError,
  Rhover,
  RhoverForPerson,
  RhoverOAuth,
  type TokenSet,
} from "../src/index.js";
import { expire, failure, fault, keepRefreshTokens, mockUrl, requests, reset } from "./helpers.js";

beforeEach(reset);

const REDIRECT = "https://partner.example/rhover/callback";
const MATTER = { practiceArea: "trademark_registration", jurisdiction: "US-CA" };
const MOCK_CLIENT_SECRET = "mock-client-secret";

/** The person signs in and allows the app: the authorization server redirects back with a code. */
async function approve(url: string): Promise<URLSearchParams> {
  const response = await fetch(url, { redirect: "manual" });
  expect(response.status).toBe(302);
  const location = new URL(response.headers.get("location") ?? "");
  expect(`${location.origin}${location.pathname}`).toBe(REDIRECT);
  return location.searchParams;
}

async function signIn(oauth: RhoverOAuth): Promise<TokenSet> {
  const request = await oauth.authorizationUrl({ redirectUri: REDIRECT });
  const answer = await approve(request.url);
  expect(answer.get("state")).toBe(request.state);
  return oauth.exchangeCode({
    code: answer.get("code") ?? "",
    codeVerifier: request.codeVerifier,
    redirectUri: REDIRECT,
  });
}

const discover = (options: { clientSecret?: string } = {}) =>
  RhoverOAuth.discover({ clientId: "client_example", baseUrl: mockUrl(), ...options });

describe("RhoverOAuth", () => {
  it("discovers the endpoints from Rhover", async () => {
    const oauth = await discover();
    expect(oauth.resource).toBe(`${mockUrl()}/mcp`);
    expect(oauth.issuer).toBe(`${mockUrl()}/oauth`);
    expect(oauth.authorizationEndpoint).toBe(`${mockUrl()}/oauth/authorize`);
    expect(oauth.tokenEndpoint).toBe(`${mockUrl()}/oauth/token`);
    expect(oauth.scopes).toContain("offline_access");
    expect((await requests()).map((r) => r.path)).toEqual([
      "/.well-known/oauth-protected-resource/mcp",
      "/.well-known/oauth-authorization-server/oauth",
    ]);
  });

  it("builds an authorization URL with an S256 challenge of the verifier", async () => {
    const oauth = await discover();
    const request = await oauth.authorizationUrl({ redirectUri: REDIRECT, state: "s-123" });
    // RFC 7636 4.2: BASE64URL(SHA256(ASCII(code_verifier))), no padding; verifier 43 to 128 characters.
    const expected = createHash("sha256").update(request.codeVerifier).digest("base64url");
    expect(request.codeVerifier.length).toBeGreaterThanOrEqual(43);
    expect(Object.fromEntries(new URL(request.url).searchParams)).toEqual({
      response_type: "code",
      client_id: "client_example",
      redirect_uri: REDIRECT,
      code_challenge: expected,
      code_challenge_method: "S256",
      state: "s-123",
      resource: `${mockUrl()}/mcp`,
      scope: "openid profile email offline_access",
    });
    expect((await oauth.authorizationUrl({ redirectUri: REDIRECT })).codeVerifier).not.toBe(request.codeVerifier);
  });

  it("exchanges the code and refreshes, with rotating refresh tokens", async () => {
    const oauth = await discover();
    const tokens = await signIn(oauth);
    expect(tokens).toMatchObject({ tokenType: "Bearer", expiresIn: 3600 });
    expect(tokens.refreshToken).toBeTruthy();
    const renewed = await oauth.refresh(tokens.refreshToken ?? "");
    expect(renewed.accessToken).not.toBe(tokens.accessToken);
    const reused = await oauth.refresh(tokens.refreshToken ?? "").catch((e: unknown) => e);
    expect(reused).toBeInstanceOf(OAuthError);
    expect(reused).toMatchObject({ error: "invalid_grant", status: 400 });
  });

  it("keeps the refresh token when a refresh answer carries no new one (RFC 6749 section 6)", async () => {
    await keepRefreshTokens();
    const oauth = await discover();
    const tokens = await signIn(oauth);
    expect(tokens.refreshToken).toBeTruthy();
    const renewed = await oauth.refresh(tokens.refreshToken ?? "");
    expect(renewed.refreshToken).toBe(tokens.refreshToken);
    const again = await oauth.refresh(renewed.refreshToken ?? "");
    expect([tokens.accessToken, renewed.accessToken]).not.toContain(again.accessToken);
    expect(again.refreshToken).toBe(tokens.refreshToken);
  });

  it("refuses a wrong verifier and a reused code", async () => {
    const oauth = await discover();
    const request = await oauth.authorizationUrl({ redirectUri: REDIRECT });
    const code = (await approve(request.url)).get("code") ?? "";
    const other = (await oauth.authorizationUrl({ redirectUri: REDIRECT })).codeVerifier;
    await expect(oauth.exchangeCode({ code, codeVerifier: other, redirectUri: REDIRECT })).rejects.toMatchObject({
      error: "invalid_grant",
    });
    await expect(
      oauth.exchangeCode({ code, codeVerifier: request.codeVerifier, redirectUri: REDIRECT }),
    ).rejects.toBeInstanceOf(OAuthError);
  });

  it("sends a confidential client's secret, and never shows it", async () => {
    const oauth = await discover({ clientSecret: MOCK_CLIENT_SECRET });
    expect((await signIn(oauth)).accessToken).toBeTruthy();
    const sent = (await requests()).find((r) => r.path === "/oauth/token");
    expect(new URLSearchParams(sent?.body).get("client_secret")).toBe(MOCK_CLIENT_SECRET);
    expect(JSON.stringify(oauth)).not.toContain(MOCK_CLIENT_SECRET);
    const wrong = await discover({ clientSecret: "not-the-secret" });
    await expect(signIn(wrong)).rejects.toMatchObject({ error: "invalid_client", status: 401 });
  });

  const PRM = {
    resource: "https://mcp.rhover.ai/mcp",
    authorization_servers: ["https://auth.example"],
    scopes_supported: [],
    bearer_methods_supported: ["header"],
  };
  const ASM = {
    issuer: "https://auth.example",
    authorization_endpoint: "https://auth.example/oauth2/authorize",
    token_endpoint: "https://auth.example/oauth2/token",
    code_challenge_methods_supported: ["S256"],
  };
  const metadataServer =
    (prm: unknown, asm: unknown): typeof fetch =>
    async (input) => {
      const path = new URL(String(input)).pathname;
      if (path === "/.well-known/oauth-protected-resource/mcp") return Response.json(prm);
      if (path.startsWith("/.well-known/oauth-authorization-server")) return Response.json(asm);
      return new Response(null, { status: 404 });
    };

  it.each([
    ["another resource", { ...PRM, resource: "https://evil.example/mcp" }, ASM],
    ["another issuer", PRM, { ...ASM, issuer: "https://evil.example" }],
    ["a plain http endpoint", PRM, { ...ASM, token_endpoint: "http://auth.example/token" }],
    ["no S256", PRM, { ...ASM, code_challenge_methods_supported: ["plain"] }],
    ["no authorization server", { ...PRM, authorization_servers: [] }, ASM],
  ])("refuses metadata with %s", async (_, prm, asm) => {
    const error = await RhoverOAuth.discover({
      clientId: "client_example",
      baseUrl: "https://mcp.rhover.ai",
      fetch: metadataServer(prm, asm),
    }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(OAuthError);
    expect(error).toMatchObject({ error: "invalid_metadata" });
  });

  it("asks for no scope when Rhover advertises none", async () => {
    const oauth = await RhoverOAuth.discover({
      clientId: "client_example",
      baseUrl: "https://mcp.rhover.ai",
      fetch: metadataServer(PRM, ASM),
    });
    expect(oauth.tokenEndpoint).toBe("https://auth.example/oauth2/token");
    expect(new URL((await oauth.authorizationUrl({ redirectUri: REDIRECT })).url).searchParams.has("scope")).toBe(
      false,
    );
  });

  it("refuses bad arguments before any request", async () => {
    await expect(RhoverOAuth.discover({ clientId: "", baseUrl: mockUrl() })).rejects.toBeInstanceOf(ConfigurationError);
    const oauth = await discover();
    await expect(oauth.authorizationUrl({ redirectUri: "/relative" })).rejects.toBeInstanceOf(ConfigurationError);
    await expect(oauth.refresh("")).rejects.toBeInstanceOf(ConfigurationError);
    expect(() => new RhoverForPerson({ accessToken: "t", refresh: "no" as never, baseUrl: mockUrl() })).toThrow(
      ConfigurationError,
    );
  });
});

/** Tokens of a signed-in person and the caller's refresh, which stores both new tokens. */
async function signedIn() {
  const oauth = await discover();
  const tokens = await signIn(oauth);
  const stored = { access: tokens.accessToken, refresh: tokens.refreshToken ?? "" };
  const calls: string[] = [];
  const refresh = async () => {
    calls.push(stored.access);
    const renewed = await oauth.refresh(stored.refresh);
    stored.access = renewed.accessToken;
    stored.refresh = renewed.refreshToken ?? "";
    return renewed.accessToken;
  };
  return { stored, calls, refresh };
}

describe("Rhover.forPerson", () => {
  it("refreshes an expired token once and repeats the identical call", async () => {
    const { stored, calls, refresh } = await signedIn();
    const person = Rhover.forPerson({ accessToken: stored.access, refresh, baseUrl: mockUrl() });
    expect(person).toBeInstanceOf(RhoverForPerson);
    const first = stored.access;
    await person.profession.list();
    expect(calls).toEqual([]);
    await expire(first);
    const match = await person.request.own.match({ matter: MATTER, matching: { kind: "rotation" } });
    expect(match.outcome).toBe("matched");
    expect(calls).toEqual([first]);
    const sent = (await requests()).filter((r) => r.operation === "request.own.match");
    expect(sent.map((r) => r.headers.authorization)).toEqual([`Bearer ${first}`, `Bearer ${stored.access}`]);
    expect(sent[0]?.body).toBe(sent[1]?.body);
    await person.profession.list();
    expect(calls).toEqual([first]);
    expect((await requests()).at(-1)?.headers.authorization).toBe(`Bearer ${stored.access}`);
  });

  it("throws a refused token without refresh, or after one refresh", async () => {
    await expire("old-token");
    const error = await new RhoverForPerson({ accessToken: "old-token", baseUrl: mockUrl() }).profession
      .list()
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(AuthenticationRequiredError);
    expect(error).toMatchObject({ reason: "token_expired" });
    await expire("old-token-2");
    let calls = 0;
    const person = new RhoverForPerson({
      accessToken: "old-token",
      refresh: () => {
        calls++;
        return "old-token-2";
      },
      baseUrl: mockUrl(),
    });
    await expect(person.profession.list()).rejects.toBeInstanceOf(AuthenticationRequiredError);
    expect(calls).toBe(1);
  });

  it("shares one refresh between concurrent calls", async () => {
    const { stored, calls, refresh } = await signedIn();
    const person = Rhover.forPerson({ accessToken: stored.access, refresh, baseUrl: mockUrl() });
    await expire(stored.access);
    await Promise.all(Array.from({ length: 6 }, () => person.profession.list()));
    // Refresh tokens rotate: a second refresh with the used one would have failed.
    expect(calls.length).toBe(1);
  });
});

describe("operationId", () => {
  const person = () => new RhoverForPerson({ accessToken: "person-token", baseUrl: mockUrl() });
  const UUID4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

  it("is filled in where the SDK may", async () => {
    const client = person();
    const match = await client.request.own.match({ matter: MATTER, matching: { kind: "rotation" } });
    const revoke = await client.assistant.authority.revoke();
    const sent = Object.fromEntries((await requests()).map((r) => [r.operation, JSON.parse(r.body)]));
    expect(sent["request.own.match"].operationId).toMatch(UUID4);
    expect(sent["assistant.authority.revoke"].operationId).toMatch(UUID4);
    expect(revoke.operationId).toBe(sent["assistant.authority.revoke"].operationId);
    const preview = await client.request.own.preview({
      action: "create",
      selectionToken: match.selectionToken ?? "",
      recipientProfileIds: match.candidates.map((c) => c.profileId),
      request: { client: { kind: "requester" }, otherParties: { state: "none" }, story: "A trademark." },
    });
    expect(preview.confirmation.input.operationId).toMatch(UUID4);
  });

  it("keeps a given one, and retries reuse the body", async () => {
    await fault("person", "request.own.match", { status: 503, body: failure("uncertain") });
    const client = person();
    const mine = newOperationId();
    await client.request.own.match({ operationId: mine, matter: MATTER, matching: { kind: "rotation" } });
    await client.request.own.match({ matter: MATTER, matching: { kind: "rotation" } });
    const bodies = (await requests()).map((r) => JSON.parse(r.body));
    expect(bodies.slice(0, 2).map((b) => b.operationId)).toEqual([mine, mine]);
    expect(bodies[0]).toEqual(bodies[1]);
    expect(bodies[2].operationId).toMatch(UUID4);
    expect(bodies[2].operationId).not.toBe(mine);
  });

  it("is never made up for a confirm: that one is copied from the preview", async () => {
    const error = await person()
      .call("request.own.confirm", { confirmed: true, digest: "d", preparation: "p" } as never)
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(InvalidInputError);
    expect(JSON.parse((await requests()).at(-1)?.body ?? "{}")).not.toHaveProperty("operationId");
  });
});
