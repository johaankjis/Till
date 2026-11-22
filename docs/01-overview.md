# 1. Overview

Till is a proposed hands-free seller terminal for the Even G2: say an amount and an onboarded customer's username, confirm the charge, deliver a Telegram request and see the testnet payment result on the lens.

## User and problem

The demo persona is a mobile coffee seller whose hands are occupied. The customer uses Telegram plus a separate testnet wallet for the planned demo. Whether Gram Wallet offers a suitable testnet flow, and whether Tonkeeper satisfies track eligibility, require verification; do not promise a Telegram-only checkout yet.

## MVP flow

1. Customer scans the seller's bot sticker and starts the bot, establishing membership.
2. Seller says “half a gram to at alex”. The backend validates an amount and known customer.
3. Lens shows `0.5 GRAM → @alex`; seller taps to confirm.
4. Bot delivers a link carrying the permanent full code, e.g. `TILL-7F3K9Q2M6R8X`.
5. Customer pays the configured testnet receiver with that code as the comment.
6. Backend verifies and records the transfer; the lens shows paid, partial payment or a problem. Lens references use a shortened suffix such as `…2M6R8X`; matching always uses full codes.
7. “Today's total” reports requested amounts of completed sales first settled that Dubai day, excluding extras and unmatched funds.

The glasses let the seller keep working without refreshing a phone. Actual background-session reliability and device input support must be measured before making work-shift claims.

## Scope

MVP: one locally provisioned demo seller; known customer usernames required; voice drafts and explicit confirmation; Telegram requests; testnet watcher with durable recovery; partial/top-up handling; expiry/cancellation; daily totals; reconnect snapshots and full-code order selection.

Stretch: amount-only open tabs and scan-to-claim assignment, menu pricing, fuzzy alternatives, TON Pay checkout, AED display, manual payment allocation. These require new contracts before implementation.

Excluded: mainnet, custody/private wallet keys, refunds, tax receipts and multi-seller administration.

**Conservative payment rule:** transfers first processed after expiry/cancellation remain unallocated problems, even if chain time was before expiry. Terminal orders never reopen. Outages can require attention outside the app; funds still go directly to the seller.

## Positioning to verify

The target is the Heads Up Crypto & DeFi track. Organizer permission for Telegram integration and Tonkeeper testnet equivalence is unresolved. Verify current wallet naming/availability, existing catalogue competitors and event/prize facts against primary sources. No claim about a billion-wallet rollout or an empty payment-app catalogue is established by this repository.
