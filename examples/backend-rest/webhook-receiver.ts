// Receive Rhover webhooks: verify each delivery before trusting it, and skip repeats of one already handled.
// verify skips repeats within twice its tolerance (10 minutes); keep handling idempotent for later ones.
// The signing scheme is provisional until Rhover approves design note D-285.
import { createServer, type IncomingMessage } from "node:http";
import { DatabaseSync } from "node:sqlite";
import { webhooks } from "@rhover/sdk";

const secret = process.env.RHOVER_WEBHOOK_SECRET ?? ""; // the endpoint's whsec_... signing secret
// Anyone can reach this address, so nothing unsigned may cost much: a delivery holds ids and coarse states only
// and is far smaller than this, and a sender that stalls is dropped.
const MAX_BODY_BYTES = 64 * 1024;
const REQUEST_TIMEOUT_MS = 10_000;

// Accepted delivery ids, in a database every process of the receiver shares and that survives
// restarts (the SDK's default store is this process's memory only). Any SQL database works the
// same way; with Redis, claim is SET key 1 NX EX ttl and release is DEL key.
const db = new DatabaseSync(process.env.RHOVER_WEBHOOK_DB ?? "rhover-webhooks.sqlite");
db.exec("CREATE TABLE IF NOT EXISTS webhook_ids (id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)");
const replayStore: webhooks.ReplayStore = {
  claim(id, ttlSeconds) {
    const now = Math.floor(Date.now() / 1000);
    db.prepare("DELETE FROM webhook_ids WHERE expires_at <= ?").run(now);
    const added = db.prepare("INSERT OR IGNORE INTO webhook_ids (id, expires_at) VALUES (?, ?)");
    return Number(added.run(id, now + ttlSeconds).changes) === 1;
  },
  release(id) {
    db.prepare("DELETE FROM webhook_ids WHERE id = ?").run(id);
  },
};

/** The raw body, or null when it is larger than a delivery can be (declared so, or found so while reading). */
async function readBody(req: IncomingMessage): Promise<Buffer | null> {
  if (Number(req.headers["content-length"] ?? 0) > MAX_BODY_BYTES) return null;
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    size += (chunk as Buffer).length;
    if (size > MAX_BODY_BYTES) return null;
    chunks.push(chunk as Buffer);
  }
  return Buffer.concat(chunks);
}

createServer({ requestTimeout: REQUEST_TIMEOUT_MS, connectionsCheckingInterval: 1000 }, async (req, res) => {
  if (req.method !== "POST" || req.url !== "/webhooks/rhover") {
    res.writeHead(404).end();
    return;
  }
  let body: Buffer | null;
  try {
    body = await readBody(req);
  } catch {
    return; // the sender hung up before finishing: nobody is left to answer
  }
  if (body === null) {
    // Too large to be a delivery: refuse it without reading the rest or verifying anything.
    res.writeHead(413, { Connection: "close" }).end(() => req.destroy());
    return;
  }
  let delivery: webhooks.WebhookDelivery;
  try {
    // The raw body, exactly as received: parsing and re-serializing would break the signature.
    delivery = await webhooks.verify({ payload: body, headers: req.headers, secret, replayStore });
  } catch (error) {
    if (error instanceof webhooks.WebhookVerificationError && error.reason === "replayed") {
      res.writeHead(204).end(); // already accepted: acknowledge it, do nothing again
      return;
    }
    // Not from Rhover, altered, or too old: ignore it.
    res.writeHead(error instanceof webhooks.WebhookVerificationError ? 400 : 500).end();
    return;
  }
  try {
    console.log("event", delivery.id, delivery.payload); // ids and coarse states only: read details from Rhover
    res.writeHead(204).end();
  } catch {
    replayStore.release(delivery.id); // handling failed: accept Rhover's next attempt
    res.writeHead(500).end();
  }
}).listen(Number(process.env.PORT ?? 3000), "127.0.0.1");
