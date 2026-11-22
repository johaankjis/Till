# 9. Seven-day build plan

Working 2026 schedule, pending official event confirmation: Monday Nov 23, 12:00 Dubai / 08:00 UTC / 03:00 Atlanta through Sunday Nov 29, 23:59 Dubai / 19:59 UTC / 14:59 Atlanta. Prior Sunday–Saturday labels were inconsistent with 2026.

Original pre-hackathon baseline: `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d`. Disclose baseline and documentation-only architecture preparation. Confirm permitted pre-event work with organizers.

## Day 1 · Mon Nov 23: integration gates

- Verify event/track rules, Telegram permission and Tonkeeper testnet eligibility.
- Validate and pin runtimes, SDK/tools, one STT path and parser model; prepare reproducible locks.
- Prove simulator screen/tap reaching backend; inspect audio format and real transcription latency.
- Make a manual 0.5-GRAM testnet transfer and capture chain comment/success/pagination fixtures.
- Verify wallet handoff from Telegram on a phone, authenticated WebSocket support and host/tunnel persistence.
- Create ignore rules before handling secrets; record evidence and unresolved blockers.

Exit: three risky integrations proven (glasses, voice, chain). Full end-to-end sale is Day 2, not a Day 1 promise.

## Day 2 · Tue Nov 24: thin payment path

Initialize contracted schema; locally provision immutable receiver and initial watcher checkpoint; pair device. Onboard customer membership. Create an idempotent confirmed hardcoded charge, send bot link and detect a real payment. Record a rough video of PAID on lens. Persist and recover the same database.

## Day 3 · Wed Nov 25: voice and snapshots

Milestone 1 follow-up: root double-tap for OS exit and an explicit action menu are approved; the full QA text has now been source-verified. Complete the supported-desktop/physical-input acceptance checklist in [Glasses UI](07-glasses-ui.md) before implementing the proposed menu gestures. The old double-tap secondary-action mapping must not return.

Implement validated decimal-string parsing, required known username, transient draft confirmation and full snapshots. Map actual input events. Verify exact nano, daily Dubai totals and shortened lens references. Fuzzy alternatives are optional.

## Day 4 · Thu Nov 26: correctness and recovery

Exercise partial/top-up, fixed expiry, cancellation with partial funds, overpayment, late/unmatched transfers and duplicates. Test >20-transaction recovery, interrupted batches, restart catch-up and conservative late discovery. Verify authentication expiry/revocation, targeted cancellation and duplicate confirmation. Keep one backend process and persistent storage on any host.

## Day 5 · Fri Nov 27: UX and failure handling

Test real-size lens text and reference collisions, navigation, offline states, Telegram retry failures and fresh snapshots. Produce sticker QR. Only consider stretch after all correctness gates pass; new stretch behavior requires explicit contract review.

## Day 6 · Sat Nov 28: demonstration and submission material

Record the <=3-minute real testnet demo; label timing targets as measured results only after testing. Write judge setup, license, architecture and baseline disclosure. Pick at most five feature requests backed by actual observations.

## Day 7 · Sun Nov 29: fresh-clone validation and submission

Follow locked setup from scratch, scan for secrets, verify no wallet private keys and testnet-only configuration, then submit early. Working target is noon Atlanta, subject to official deadline confirmation.

Cut stretch first: TON Pay, menus, open tabs, fuzzy alternatives. Never cut explicit confirmation, authenticated seller scope, durable payment deduplication/recovery or honest late-payment handling.
