# 12. Submission checklist

Working deadline: Sunday Nov 29, 2026, 23:59 Dubai = 19:59 UTC = 14:59 Atlanta. Confirm official year, deadline and all requirements before submission; current DoraHacks/Luma links are unresolved.

## Verify submission requirements

- [ ] Official event URL, track, team-size rules, permitted pre-event work and Telegram/testnet wallet eligibility confirmed
- [ ] Public repository and license requirements confirmed
- [ ] Demo length, required description fields, feature-request limit and optional `.ehpk` packaging confirmed
- [ ] Prize rules, Demo Day details and any “how did you hear” field confirmed

## Prepare the entry

- [ ] Root README with fresh-clone locked setup, architecture and measured limitations
- [ ] Original baseline disclosed: `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d`; documentation-only architecture updates disclosed separately
- [ ] Canonical example config linked from `docs/references/env.example`; no second divergent example
- [ ] Dependency locks and exact validated runtime/tool versions
- [ ] Testnet fixtures/checks for matching, partials, duplicates, expiry/cancellation, >20 transaction recovery and authentication
- [ ] Persistent database and non-reusable full codes; lens suffixes never used for matching
- [ ] No credentials, private keys, real customer messages or populated databases in Git/history/video
- [ ] Secret scan with validated tooling and human review
- [ ] Demo shows real confirmed request and testnet transfer; small amounts funded in advance
- [ ] At most five feature requests selected from actual observations, if required
- [ ] Conservative late-payment limitation and separate Telegram/testnet-wallet customer flow disclosed

## Description draft

Till is a hands-free seller terminal for Even G2. Say an amount and an onboarded customer's username, confirm on the lens, and send a Telegram payment request. A read-only testnet watcher records payments and updates the glasses. Funds go directly from customer to seller; Till holds no wallet keys. Partial payments and top-ups are tracked, while transfers first found after expiry remain flagged for attention. Planned entry: Crypto & DeFi, subject to organizer confirmation of the testnet-wallet integration.
