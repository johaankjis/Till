# Till docs

Till is a hands free payment terminal for people who sell on the move. The seller says what to charge, the customer pays in Gram from Telegram, and the seller sees "paid" on their Even G2 glasses without touching a phone.

Built for the Even Realities × TVM Ventures × Daos Hub **Heads Up** hackathon (Nov 23 to 29, 2026), track **02 · Crypto & DeFi** (Gram Wallet).

> Working name. Rename freely.

## Read in this order

| # | Doc | What it covers |
|---|-----|----------------|
| 1 | [Overview](01-overview.md) | Problem, user, solution, why glasses, prior art |
| 2 | [Architecture](02-architecture.md) | Components, data flow, data model |
| 3 | [Tech stack](03-tech-stack.md) | Every tool and why it was picked |
| 4 | [Setup](04-setup.md) | Accounts, wallets, keys, local dev |
| 5 | [Payment flow](05-payment-flow.md) | Payment links, order codes, matching, edge cases |
| 6 | [Voice pipeline](06-voice-pipeline.md) | Mic audio to a structured charge |
| 7 | [Glasses UI](07-glasses-ui.md) | Screens, states, input mapping for 576 × 288 |
| 8 | [API reference](08-api-reference.md) | Backend endpoints, WebSocket messages, bot commands |
| 9 | [Build plan](09-build-plan.md) | Day by day plan for the build week |
| 10 | [Demo script](10-demo-script.md) | The 3 minute video and the live Demo Day version |
| 11 | [Judging strategy](11-judging-strategy.md) | How each judging criterion is earned |
| 12 | [Submission checklist](12-submission-checklist.md) | Everything DoraHacks needs |
| 13 | [Risks and open questions](13-risks-and-open-questions.md) | What could break and what to verify first |

## References

* [references/links.md](references/links.md): every doc, SDK and tool link in one place
* [references/hackathon-summary.md](references/hackathon-summary.md): the rules, dates and judging weights that matter
* [references/feature-requests.md](references/feature-requests.md): running list for the required "missing API features" field
* [references/env.example](references/env.example): environment variables the backend expects
* [references/glossary.md](references/glossary.md): crypto and TON terms in plain English

## One line pitch

**Your glasses are the card terminal.** Say the price, the customer pays in Telegram, you see it land without breaking eye contact.
