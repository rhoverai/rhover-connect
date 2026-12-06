// Start a person's request on Rhover from your own emails or app: your link points at this endpoint, which creates a
// handoff at the moment the person clicks and sends them on to Rhover. Never email a handoff address itself: it must be
// opened within 30 minutes and works once.
// Run from your server: RHOVER_SECRET_KEY=rho_test_sk_... RHOVER_BASE_URL=<sandbox API origin> node handoff-redirect.ts
import { createServer } from "node:http";
import { Rhover, RhoverError } from "@rhover/sdk";

const rhover = new Rhover(); // reads RHOVER_SECRET_KEY (and RHOVER_BASE_URL for the sandbox)

createServer(async (req, res) => {
  if (req.method !== "GET" || req.url !== "/start-on-rhover") {
    res.writeHead(404).end();
    return;
  }
  try {
    // Optional ids from the catalog preselect the request; the person can change them on Rhover.
    const handoff = await rhover.handoff.create({ practiceArea: "trademark_registration" });
    res.writeHead(303, { Location: handoff.url, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer" });
    res.end();
  } catch (error) {
    console.error(error instanceof RhoverError ? error.message : error);
    res.writeHead(503, { "Content-Type": "text/plain" }).end("Rhover is not available right now. Please try again.");
  }
}).listen(Number(process.env.PORT ?? 8080), () => console.log("listening"));
