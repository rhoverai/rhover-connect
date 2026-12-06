---
name: rhover-get-started
description: Use when a person has just added Rhover or asks how to start with it, for example what Rhover covers, how connecting their Rhover account works, what Allow on Rhover's page means, or which emails Rhover sends. Do not use for a request to find or contact a lawyer, for a question about a request already made, or for legal questions.
license: Apache-2.0
---

# Get started with Rhover

Explain how Rhover works, briefly and plainly, then let the person decide what to do. Do not sell Rhover, and do not suggest hiring a lawyer unless the person asks for one.

## What to explain

1. **What Rhover is.** Call `introduction.guide` once; it needs no sign-in and returns Rhover's live instructions. Rhover introduces people in the United States to licensed lawyers who take requests through Rhover. It is not a law firm, gives no legal advice and does not rank or recommend lawyers.
2. **What it covers.** Today, U.S. trademark matters: registering a trademark and trademark disputes. If the person is already signed in, read `specialty.list` and `jurisdiction.list` (with `profession` set to `lawyer`) and name what they return instead. Other practice areas, matters outside the U.S. and emergencies are not covered.
3. **Connect.** The person signs in to Rhover through this app's Connect option, only if they choose to. Passwords and codes go only on Rhover's sign-in page, never in chat. Do not call tools that need sign-in before they have signed in.
4. **Allow.** After sign-in, Rhover shows its own page listing what this assistant may do for them and for how long. Nothing is authorized until they choose Allow there, and they can withdraw it at any time.
5. **Approval.** Nothing is sent to a lawyer, stopped or changed until they have seen the complete preview and said yes. Some steps also ask them to approve on Rhover's page.
6. **Emails.** Lawyers reply to the email the person signed in with. Rhover always sends the emails a request needs; only progress emails can be turned off. If they are signed in, `client.notifications.get` shows the current choice; change it with `client.notifications.update` only when they ask.

## Then

- Ask what they would like to do, with two or three examples: finding a trademark lawyer in their state, contacting a lawyer they name, or checking a request they already made.
- If they want a lawyer now, follow the find-a-lawyer workflow. If they ask about an existing request, follow the request-status workflow.
- If they ask about something Rhover does not cover, help with it directly and leave Rhover out of it.

## Rules

- Use only what the tools return. Never invent lawyers, prices, availability or outcomes.
- Never sign in, choose Allow, approve or enter codes for the person.
