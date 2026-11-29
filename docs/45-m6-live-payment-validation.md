# 45. M6 live testnet payment validation closeout

## Current validated baseline

At the start of M7A on November26,2026, the operator reports two successful live testnet sales totaling **1 GRAM**, deployed backend `fe29b70f61c47171643b37eafb54f52ee4ff283e`, schema v5, working Telegram/Tonkeeper handoff and automatic reconciliation. Treat this as operator-reported live acceptance. Runtime code is unchanged in the latest local integration `95a2aa3e212c76dc1097999da306eb9b0196a93b`, which only changes the operator helper's backend image tag.

The receiver is the supplied Till-owned active WalletV5r1 account. The integration uses native TON testnet coin; GRAM is the application's existing display label. Pre-Till funding is preserved as boundary evidence and excluded from sales. Publicly reported wallet addresses and prior raw provider captures remain in docs37/38; private credentials, customer chat identifiers and wallet keys are outside this report.

## End-to-end payment flow

The seller pairs and explicitly confirms an amount/customer draft on the glasses companion. The backend creates one durable order, and the bot sends its payment link through Telegram. The customer opens the current receiver/remainder/full-code request in Tonkeeper and signs in their own testnet wallet. The watcher verifies complete receiving-account history and immutable identity, records the payment and allocation atomically, updates order state, and queues the existing Telegram receipt edit. Glasses reconnect hydrates the authoritative state. The operator reports the final uninterrupted payment completed through this flow using automatic reconciliation, bringing the validated total to two sales/1 GRAM.

The operator identifies the final uninterrupted order as **`TILL-RYZRUX6JTWUW`** and confirms automatic payment confirmation PASS. The transaction hash and per-step logs were not supplied. The order code and reported outcomes below are the public acceptance evidence for this closeout. Physical G2 hardware and microphone acceptance remain pending.

## Audited recovery already performed

The earlier incident involved `TILL-T6VY9DN42UHQ`, amount500000000 nano. Chain time was `2026-11-25T20:04:16Z`, within its creation/expiry interval `20:03:10Z`–`20:13:10Z`. The old watcher first recorded it at `22:15:38Z` as immutable `late`, payment ID1, null allocation column and full referenced code. The checkpoint had already reached LT `112136878000001`, hash `54bf58e740a3a1aca0a464f7995fbaa4f8095884195be003dfb7a0f6172b3e7d`.

The operator later confirmed the approved correction applied successfully, with exactly one correction allocating500000000 nano and the order paid. Approval digest `886bd26f7d5441627a1ea25688cf2cb1916913c054923cdb1771923824bbb025` identifies that explicit decision. The original late receipt, evidence and checkpoint were preserved. Boundary digest `6c331a8f1965d1d0675663302ed84b49f211cbfd89f07799fea5c0cb03b85930` remains the known pre-Till disclosure. The correction records the original chain/observation times and actual review time, rather than changing history or replaying an old checkpoint.

## Restart and duplicate verification

The prepared restart package targeted `fe29b70`, used schema-v5 startup verification, checked watcher health and public order/payment pages, waited for the corrected Telegram edit, compared effective credit and today's totals, then polled for120seconds and restarted once. Its read-only checker compares ledger, correction, boundary and checkpoint invariants. Local rehearsal verified the corrected state and helper/source replacement against a reconstructed database with a Docker stand-in. Those rehearsal results are recorded separately from live acceptance.

The operator subsequently supplied the following live results on November26,2026.

| Check | Operator result |
|---|---|
| Final uninterrupted order `TILL-RYZRUX6JTWUW`, automatic payment confirmation | PASS |
| Restart verification stages1–5 | PASS |
| Duplicate allocation prevention | PASS |
| Telegram receipt | PASS |
| Glasses sales total | PASS |

These confirmations close the pending operator acceptance items. The source is the operator's live report; individual logs were not independently inspected by Codex. The earlier restart package's one-sale check describes its earlier point in time. After the final payment, the confirmed total is **two sales / 1 GRAM**. Daily totals use `paid_at` in Asia/Dubai and can roll over independently of lifetime history.

## Preserved accounting and acceptance boundary

- Incoming transaction identities are unique; corrected and ordinarily allocated receipts contribute once to effective credit.
- Schema v5 preserves payments, evidence, allocations and the initial provisioning disclosure. Corrections require explicit digest-bound approval and cannot reset the checkpoint.
- Genuine unsupported transactions, uncertain value and continuity gaps still block. No new non-credit profile was released to achieve this closeout.
- An authoritative PAID order drives the lens and Telegram outbox. Customer messaging distinguishes audited correction from automatic delayed confirmation.
- Current frontend/native display evidence includes prior operator Mac simulator success. Physical G2 gestures, optical/BLE performance, real microphone cadence and motion timing remain pending validation. Live microphone gates remain disabled.

References: [initial boundary](39-m6d-initial-provisioning-boundary-proposal.md), [R2 recovery](42-milestone-6d-r2-history-head-verification.md), [approved correction](43-late-payment-allocation-correction-proposal.md), [v5 verification procedure](44-late-allocation-offline-verification.md).
