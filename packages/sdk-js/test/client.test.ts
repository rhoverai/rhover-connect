import { beforeEach, describe, expect, it } from "vitest";
import {
  APIError,
  APP_OPERATIONS,
  AuthenticationRequiredError,
  CONTRACT_VERSION,
  ConfigurationError,
  DeniedError,
  HumanActionRequiredError,
  InvalidInputError,
  newOperationId,
  OperationConflictError,
  RateLimitedError,
  Rhover,
  RhoverConnectionError,
  RhoverForPerson,
  RhoverTimeoutError,
  UnavailableError,
  UnexpectedResponseError,
  VERSION,
} from "../src/index.js";
import { failure, fault, key, mockUrl, requests, reset } from "./helpers.js";

beforeEach(reset);

const app = (options: { maxRetries?: number } = {}) =>
  new Rhover({ secretKey: key("test"), baseUrl: mockUrl(), ...options });
const person = (options: { maxRetries?: number } = {}) =>
  new RhoverForPerson({ accessToken: "person-token", baseUrl: mockUrl(), ...options });

describe("app routes", () => {
  it("reads the app and the catalog", async () => {
    const rhover = app();
    const me = await rhover.app.get();
    expect(me).toMatchObject({ status: "active", mode: "test", professions: ["lawyer"] });
    expect((await rhover.profession.list()).items.map((p) => p.id)).toEqual(["lawyer"]);
    expect((await rhover.specialty.list()).items.length).toBeGreaterThan(0);
    const jurisdictions = await rhover.jurisdiction.list({ profession: "lawyer" });
    expect(jurisdictions.profession).toBe("lawyer");
    const fees = await rhover.introduction.fee.list();
    expect(fees.items[0]).toMatchObject({ state: "charged", currency: "USD" });
    expect(await rhover.call("app.get", {})).toEqual(me);
  });

  it("creates a handoff for the person to open", async () => {
    const rhover = app();
    const handoff = await rhover.handoff.create({ practiceArea: "trademark_registration", jurisdiction: "US-CA" });
    expect(handoff.handoffId).toMatch(/^hof_[0-9A-Za-z]{43}$/);
    expect(handoff.url).toBe(`${mockUrl()}/start/${handoff.handoffId}`);
    expect((await rhover.handoff.create()).handoffId).not.toBe(handoff.handoffId);
    expect(APP_OPERATIONS["handoff.create"]).toMatchObject({ provisional: true, mutation: true, idempotent: false });
    const error = await rhover.handoff.create({ practiceArea: "astrology" }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(InvalidInputError);
    expect((error as InvalidInputError).reason).toBe("practice_area_unavailable");
    const sent = (await requests()).filter((r) => r.path === "/v1/app/operations/handoff.create");
    expect(JSON.parse(sent[0]?.body ?? "")).toEqual({ practiceArea: "trademark_registration", jurisdiction: "US-CA" });
    expect(sent[0]?.headers.origin).toBeUndefined();
  });

  it("sends the key, the contract version and no Origin", async () => {
    const secretKey = key("test");
    await new Rhover({ secretKey, baseUrl: mockUrl() }).app.get();
    const [sent] = await requests();
    expect(sent?.path).toBe("/v1/app/operations/app.get");
    expect(sent?.headers.authorization).toBe(`Bearer ${secretKey}`);
    expect(sent?.headers["rhover-contract-version"]).toBe(CONTRACT_VERSION);
    expect(sent?.headers["content-type"]).toBe("application/json");
    expect(sent?.headers["user-agent"]).toBe(`rhover-sdk-js/${VERSION}`);
    expect(sent?.headers.origin).toBeUndefined();
    expect(JSON.parse(sent?.body ?? "")).toEqual({});
  });

  it("maps Rhover's failures to typed errors", async () => {
    const rhover = app();
    const error = await rhover.specialty.list({ profession: "doctor" }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(InvalidInputError);
    expect(error).toBeInstanceOf(APIError);
    expect(error).toMatchObject({
      status: 400,
      code: "invalid_input",
      reason: "profession_unavailable",
      field: "profession",
    });
    expect((error as APIError).operation).toBe("specialty.list");
    const other = await rhover.app.get({ appId: "00000000-0000-4000-8000-000000000000" }).catch((e: unknown) => e);
    expect(other).toMatchObject({ code: "invalid_input", reason: "app_not_found" });
  });

  it("is refused with a key of the other environment", async () => {
    const live = new Rhover({ secretKey: key("live"), baseUrl: mockUrl() });
    const error = await live.app.get().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(DeniedError);
    expect(error).toMatchObject({ status: 403, reason: "key_environment_mismatch" });
  });

  it("refuses an unknown operation and a too large body before sending", async () => {
    const rhover = app();
    // @ts-expect-error: not an app operation
    await expect(rhover.call("request.own.list", {})).rejects.toThrow(ConfigurationError);
    const big = await rhover.call("specialty.list", { profession: "x".repeat(40_000) }).catch((e: unknown) => e);
    expect(big).toBeInstanceOf(InvalidInputError);
    expect(big).toMatchObject({ status: null, reason: "request_too_large" });
    expect(await requests()).toHaveLength(0);
  });
});

describe("retries", () => {
  it("waits out rate_limited and repeats the identical request", async () => {
    await fault("app", "app.get", {
      status: 429,
      body: failure("rate_limited", { reason: "app_rate_limited" }),
      headers: { "Retry-After": "0" },
    });
    expect((await app().app.get()).status).toBe("active");
    const sent = await requests();
    expect(sent).toHaveLength(2);
    expect(sent[0]?.body).toBe(sent[1]?.body);
  });

  it("honors retryAfterSeconds from the body", async () => {
    await fault("app", "profession.list", {
      status: 429,
      body: failure("rate_limited", { retryAfterSeconds: 1 }),
      headers: { "Retry-After": "1" },
    });
    const started = Date.now();
    await app().profession.list();
    expect(Date.now() - started).toBeGreaterThanOrEqual(950);
  });

  it("gives a long wait back to the caller", async () => {
    await fault("app", "app.get", { status: 429, body: failure("rate_limited", { retryAfterSeconds: 600 }) });
    const error = await app()
      .app.get()
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(RateLimitedError);
    expect((error as RateLimitedError).retryAfterSeconds).toBe(600);
    expect(await requests()).toHaveLength(1);
  });

  it("retries a lost answer of a read", async () => {
    await fault("app", "app.get", { drop: true });
    expect((await app().app.get()).status).toBe("active");
    expect(await requests()).toHaveLength(2);
  });

  it("never repeats a mutation without an operationId after a lost answer", async () => {
    await fault("person", "assistant.connection.prepare", { drop: true });
    const error = await person()
      .assistant.connection.prepare({ actingAs: "client" })
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(RhoverConnectionError);
    expect(await requests()).toHaveLength(1);
  });

  it("repeats an uncertain confirm with the identical body", async () => {
    const operationId = newOperationId();
    const input = { operationId, preparation: "prep", digest: "a".repeat(64), confirmed: true as const };
    await fault("person", "request.own.confirm", { status: 500, body: failure("uncertain") });
    const out = await person().request.own.confirm(input);
    expect(out.outcome).toBe("stopped");
    const sent = await requests();
    expect(sent).toHaveLength(2);
    expect(sent[0]?.body).toBe(sent[1]?.body);
    expect(JSON.parse(sent[1]?.body ?? "")).toEqual(input);
  });

  it("does not retry unavailable without Retry-After, and stops at maxRetries", async () => {
    await fault("app", "introduction.fee.list", { status: 503, body: failure("unavailable") });
    await expect(app().introduction.fee.list()).rejects.toBeInstanceOf(UnavailableError);
    expect(await requests()).toHaveLength(1);
    await reset();
    const busy = { status: 503, body: failure("unavailable"), headers: { "Retry-After": "0" } };
    await fault("app", "app.get", busy, busy, busy);
    await expect(app({ maxRetries: 1 }).app.get()).rejects.toBeInstanceOf(UnavailableError);
    expect(await requests()).toHaveLength(2);
  });

  it("treats a gateway's HTML page as an unexpected response", async () => {
    const page = { status: 502, body: "<html>Bad gateway</html>" };
    await fault("app", "app.get", page, page, page);
    const error = await app()
      .app.get()
      .catch((e: unknown) => e);
    expect(error).toBeInstanceOf(UnexpectedResponseError);
    expect(error).toMatchObject({ status: 502, code: null });
    expect(await requests()).toHaveLength(3);
  });

  it("times out and can be aborted", async () => {
    // Like fetch: never answers, rejects with the signal's reason once aborted (at once if it already is).
    const hang: typeof fetch = (_input, init) =>
      new Promise((_resolve, reject) => {
        if (init?.signal?.aborted) reject(init.signal.reason);
        init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
      });
    const slow = new Rhover({ secretKey: key("test"), baseUrl: mockUrl(), fetch: hang, timeoutMs: 50, maxRetries: 0 });
    await expect(slow.app.get()).rejects.toBeInstanceOf(RhoverTimeoutError);
    const controller = new AbortController();
    const pending = new Rhover({ secretKey: key("test"), baseUrl: mockUrl(), fetch: hang }).app.get(undefined, {
      signal: controller.signal,
    });
    controller.abort(new Error("stop"));
    await expect(pending).rejects.toThrow("stop");
  });
});

describe("a partner app acting for a person", () => {
  it("pages through requests", async () => {
    const client = person();
    const items = [];
    for await (const item of client.paginate("request.own.list", { limit: 5 })) items.push(item);
    expect(items).toHaveLength(12);
    expect(new Set(items.map((i) => i.requestId)).size).toBe(12);
    const sent = await requests();
    expect(sent.map((r) => JSON.parse(r.body))).toEqual([
      { limit: 5 },
      { limit: 5, cursor: "c5" },
      { limit: 5, cursor: "c10" },
    ]);
  });

  it("gets a token from a function for every request", async () => {
    let calls = 0;
    const client = new RhoverForPerson({ accessToken: async () => `token-${++calls}`, baseUrl: mockUrl() });
    await client.profession.list({});
    await client.profession.list({});
    expect((await requests()).map((r) => r.headers.authorization)).toEqual(["Bearer token-1", "Bearer token-2"]);
  });

  it("is refused without a valid token", async () => {
    const client = new RhoverForPerson({ accessToken: () => key("test"), baseUrl: mockUrl() });
    await expect(client.profession.list({})).rejects.toThrow(/app key/);
    await fault("person", "profession.list", { status: 401, body: failure("authentication_required") });
    await expect(person().profession.list({})).rejects.toBeInstanceOf(AuthenticationRequiredError);
  });

  it("prepares, holds for the person's approval and sends once", async () => {
    const client = person();
    const match = await client.request.own.match({
      operationId: newOperationId(),
      matter: { practiceArea: "trademark_registration", jurisdiction: "US-CA" },
      matching: { kind: "rotation" },
    });
    expect(match.outcome).toBe("matched");
    const preview = await client.request.own.preview({
      operationId: newOperationId(),
      action: "create",
      selectionToken: match.selectionToken ?? "",
      recipientProfileIds: match.candidates.map((c) => c.profileId),
      request: {
        client: { kind: "requester" },
        otherParties: { state: "none" },
        story: "I need to register a trademark.",
      },
    });
    const confirmation = preview.confirmation.input;
    const held = await client.request.own.confirm(confirmation).catch((e: unknown) => e);
    expect(held).toBeInstanceOf(HumanActionRequiredError);
    const next = (held as HumanActionRequiredError).next;
    expect(next && "url" in next ? next.url : "").toMatch(/^https:\/\/rhover\.test\/approve\//);
    expect(held).toMatchObject({ reason: "human_confirmation_required" });
    const approval = (await client.follow(next as NonNullable<typeof next>)) as { state: string };
    expect(approval.state).toBe("approved");
    const sent = await client.request.own.confirm(confirmation);
    expect(sent).toMatchObject({ outcome: "created", repeated: false });
    expect(await client.request.own.confirm(confirmation)).toMatchObject({ requestId: sent.requestId, repeated: true });
    const conflict = await client.request.own
      .confirm({ ...confirmation, digest: "b".repeat(64) })
      .catch((e: unknown) => e);
    expect(conflict).toBeInstanceOf(OperationConflictError);
  });

  it("refuses to follow a link meant for the person", async () => {
    expect(() => person().follow({ url: "https://rhover.test/approve/x" })).toThrow(/person to open/);
  });
});
