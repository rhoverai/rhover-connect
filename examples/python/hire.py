"""A partner app sends an introduction request for a person who signed in to Rhover through it.

The person approves the request on Rhover itself; your app can never approve
for them. RHOVER_ACCESS_TOKEN is the person's OAuth access token for your app
(see sign_in.py).
"""

import os
import time

from rhover import HumanActionRequiredError, Rhover

rhover = Rhover.for_person(os.environ["RHOVER_ACCESS_TOKEN"])

# 1. Lawyers who can take the matter, in neutral rotation (ids copied from the catalog).
#    The SDK adds a fresh operationId; pass your own to repeat this exact request later.
match = rhover.request.own.match(
    {
        "matter": {"practiceArea": "trademark_registration", "jurisdiction": "US-CA"},
        "matching": {"kind": "rotation"},
    }
)
if match["outcome"] != "matched" or match["selectionToken"] is None:
    raise SystemExit(f"No match: {match['reason']}")

# 2. Preview the request. Show the person all of it, and continue only if they agree.
preview = rhover.request.own.preview(
    {
        "action": "create",
        "selectionToken": match["selectionToken"],
        "recipientProfileIds": [lawyer["profileId"] for lawyer in match["candidates"]],
        "request": {
            "client": {"kind": "requester"},
            "otherParties": {"state": "none"},
            "story": "I run a small bakery and want to register its name as a trademark.",
        },
    }
)
print(preview["preview"]["summary"])

# 3. Confirm with the preview's confirmation, byte for byte (its operationId included).
#    A new request from a partner app is held until the person approves it on Rhover.
confirmation = preview["confirmation"]["input"]
try:
    rhover.request.own.confirm(confirmation)
except HumanActionRequiredError as held:
    assert held.next is not None
    print(f"Ask the person to approve on Rhover: {held.next['url']}")
    # 4. Read the approval until the person answers (here every few seconds).
    while (state := rhover.follow(held.next)["state"]) == "awaiting_approval":
        time.sleep(3)
    if state != "approved":
        raise SystemExit(f"Not sent: {state}") from None

# 5. Repeat the identical confirm once: now it sends. Repeating it again never sends twice.
sent = rhover.request.own.confirm(confirmation)
print(f"Request {sent['requestId']}: {sent['outcome']}")
