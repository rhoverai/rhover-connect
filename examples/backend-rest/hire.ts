// A partner app sends an introduction request for a person who signed in to Rhover through it.
// The person approves the request on Rhover itself; your app can never approve for them.
// RHOVER_ACCESS_TOKEN is the person's OAuth access token for your app (see sign-in.ts).
import { HumanActionRequiredError, Rhover } from "@rhover/sdk";

const rhover = Rhover.forPerson({ accessToken: process.env.RHOVER_ACCESS_TOKEN ?? "" });

// 1. Lawyers who can take the matter, in neutral rotation (ids copied from the catalog).
//    The SDK adds a fresh operationId; pass your own to repeat this exact request later.
const match = await rhover.request.own.match({
  matter: { practiceArea: "trademark_registration", jurisdiction: "US-CA" },
  matching: { kind: "rotation" },
});
if (match.outcome !== "matched" || match.selectionToken === null) throw new Error(`No match: ${match.reason}`);

// 2. Preview the request. Show the person all of it, and continue only if they agree.
const preview = await rhover.request.own.preview({
  action: "create",
  selectionToken: match.selectionToken,
  recipientProfileIds: match.candidates.map((lawyer) => lawyer.profileId),
  request: {
    client: { kind: "requester" },
    otherParties: { state: "none" },
    story: "I run a small bakery and want to register its name as a trademark.",
  },
});
console.log(preview.preview.summary);

// 3. Confirm with the preview's confirmation, byte for byte (its operationId included).
//    A new request from a partner app is held until the person approves it on Rhover.
const confirmation = preview.confirmation.input;
try {
  await rhover.request.own.confirm(confirmation);
} catch (error) {
  if (!(error instanceof HumanActionRequiredError) || error.next === null || !("operation" in error.next)) throw error;
  console.log(`Ask the person to approve on Rhover: ${error.next.url}`);
  // 4. Read the approval until the person answers (here every few seconds).
  for (;;) {
    const approval = (await rhover.follow(error.next)) as { state: string };
    if (approval.state === "approved") break;
    if (approval.state !== "awaiting_approval") throw new Error(`Not sent: ${approval.state}`);
    await new Promise((resolve) => setTimeout(resolve, 3000));
  }
}

// 5. Repeat the identical confirm once: now it sends. Repeating it again never sends twice.
const sent = await rhover.request.own.confirm(confirmation);
console.log(`Request ${sent.requestId}: ${sent.outcome}`);
