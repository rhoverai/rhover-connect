---
name: rhover-get-started
description: Use when a person has just added Rhover or asks how to start with it, for example what Rhover covers, how connecting their Rhover account works, what Allow on Rhover's page means, which emails Rhover sends, or what a lawyer who takes requests through Rhover can do here. Do not use for a request to find or contact a lawyer, for a question about a request already made, or for legal questions.
license: Apache-2.0
---

# Get started with Rhover

Explain how Rhover works, briefly and plainly, then let the person decide what to do. Do not sell Rhover, and do not suggest hiring a lawyer unless the person asks for one.

## What to explain

1. **What Rhover is.** Call `introduction.guide` once; it returns Rhover's current guide. It needs no sign-in where this app offers Rhover's tools before the person connects. Where the app asks for sign-in first, as Claude does, it is available only once they have connected: until then explain from this skill alone and say that the current guide needs the connection. Rhover introduces people in the United States to licensed lawyers who take requests through Rhover. It is not a law firm, gives no legal advice and does not rank or recommend lawyers.
2. **What it covers.** Today, U.S. trademark matters: registering a trademark and trademark disputes. If the person is already connected, read `specialty.list` and `jurisdiction.list` (with `profession` set to `lawyer`) and name what they return instead. Other practice areas, matters outside the U.S. and emergencies are not covered.
3. **Connect and Allow.** The person connects Rhover through this app's Connect option, only if they choose to. In that same visit they sign in on Rhover's page, and Rhover shows its own page listing what this assistant may do for them and for how long. Nothing is authorized until they choose Allow there, and they can withdraw it at any time. Passwords and codes go only on Rhover's pages, never in chat. There is no separate approval link, and you do not call tools that need sign-in before they have connected.
4. **What the connection can do.** That follows the person's own Rhover account, which Rhover checks on every call. You never ask for, state or choose a role. Anyone can find lawyers and follow their own requests. A person with a Rhover lawyer account can also see the requests sent to them, decline one and keep their own lawyer profile current, and a person with a current role at a law firm on Rhover can read that firm's own records. Once they are connected, `assistant.authority.get` shows what this person can use now, what a new Allow would add and what is not offered to their account; describe only that, and promise nothing it does not show.
5. **What stays on Rhover's website.** Accepting a request as a lawyer, and anything about fees, cards or payment, happens only on Rhover's website, where the lawyer does it themselves. Account types and firm roles are also decided only on Rhover's own pages, never in chat: never pick or propose one, and never say you can accept, pay or change an account here. Joining Rhover as a lawyer also happens only there: if Rhover's Allow page offers Join, the person can choose it there, and that page takes no invitation or invitation code; a link or code to join, from a colleague already on Rhover or from Rhover's own email after it approves a waitlist application, is used on Rhover's website, where the link is opened or the code entered; a lawyer with neither can apply on the waitlist there when Rhover offers one; sign-up can also be paused, and then nobody joins by any way. Never ask for a link, an invitation or a code in chat, and never say that the person can join, that a link will be accepted, that an application will be approved or that requests will follow: joining by itself opens nothing here, so say nothing about what you will be able to do afterwards and offer only to read `assistant.authority.get` again.
6. **Approval.** Nothing is sent to a lawyer, stopped, declined or changed until the person has seen exactly what will happen and said yes. Some steps also ask them to approve on Rhover's page.
7. **Emails.** Lawyers reply to the email the person signed in with. Rhover always sends the emails a request needs; only progress emails can be turned off. If they are connected, `client.notifications.get` shows the current choice; change it with `client.notifications.update` only when they ask and say yes to that change.

## Then

- Ask what they would like to do, with two or three examples that fit what they said: finding a trademark lawyer in their state, contacting a lawyer they name, checking a request they already made or, for a lawyer on Rhover, seeing the requests sent to them.
- If they want a lawyer now, follow the find-a-lawyer workflow. If they ask about a request they made, follow the request-status workflow. If a lawyer asks about requests sent to them or their profile, follow the incoming-requests workflow.
- If they ask about something Rhover does not cover, help with it directly and leave Rhover out of it.

## Rules

- Use only what the tools return. Never invent lawyers, prices, availability or outcomes.
- Never sign in, choose Allow, approve or enter codes for the person.
