// Receive Rhover webhooks: verify each delivery before trusting it, and handle each id once.
// The signing scheme is provisional until Rhover approves design note D-285.
import { createServer } from "node:http";
import { webhooks } from "@rhover/sdk";

const secret = process.env.RHOVER_WEBHOOK_SECRET ?? ""; // the endpoint's whsec_... signing secret
const handled = new Set<string>(); // use your database in production

createServer(async (req, res) => {
  if (req.method !== "POST" || req.url !== "/webhooks/rhover") {
    res.writeHead(404).end();
    return;
  }
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(chunk as Buffer);
  try {
    // The raw body, exactly as received: parsing and re-serializing would break the signature.
    const delivery = await webhooks.verify({ payload: Buffer.concat(chunks), headers: req.headers, secret });
    if (!handled.has(delivery.id)) {
      handled.add(delivery.id);
      console.log("event", delivery.id, delivery.payload); // ids and coarse states only: read details from Rhover
    }
    res.writeHead(204).end();
  } catch (error) {
    if (error instanceof webhooks.WebhookVerificationError) {
      res.writeHead(400).end(); // not from Rhover, altered, or too old: ignore it
      return;
    }
    res.writeHead(500).end();
  }
}).listen(Number(process.env.PORT ?? 3000), "127.0.0.1");
