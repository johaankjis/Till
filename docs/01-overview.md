# 1. Overview

## The problem

People who sell on the move have no counter and no screen: street food sellers, merch sellers at events, delivery drivers, tour guides, market stall owners, barbers doing house calls. Their hands are full and their eyes are on the customer.

Telegram just put a self custodial Gram wallet into the app for its billion plus users, so in places like Dubai, Gram is becoming a real way to pay someone in person. But taking a Gram payment today means:

1. Pull out your phone and unlock it.
2. Open the wallet, find your address or a QR code, show it to the customer.
3. Wait, then refresh the wallet to check whether the money arrived and whether it was the right amount.

That's slow, awkward and easy to get wrong when there's a line.

## The user

**Primary:** a mobile seller who accepts Gram. The demo persona is a coffee cart owner at a Dubai event who serves about 60 customers in a rush hour.

**Secondary:** the customer, who should only ever need Telegram.

## The solution

Till turns the G2 into a card terminal you never have to look at.

1. **Charge by voice.** The seller says "twelve gram to at alex" or just "twelve gram".
2. **The customer gets a request in Telegram.** The Till bot sends the customer a payment button with the amount and a unique order code already filled in. One tap opens their wallet.
3. **Paid shows on the lens.** The backend watches the seller's wallet onchain, matches the payment to the order code and pushes `✓ 12 GRAM · @alex` to the glasses.
4. **Problems show up too.** Underpaid, expired or a payment with no matching order is flagged on the lens in one line.
5. **End of shift.** "Today's total" shows sales count and total Gram.

## Why the glasses are essential (not a gimmick)

| Test | Till |
|------|------|
| Glasses beat the phone | The seller has no counter or screen, and their hands and eyes are busy with the customer |
| A human has to decide | Only the seller knows what to charge. The AI just parses what they said |
| It's a session | A work shift is a natural session, so the app stays open the whole time |

## What's new versus what exists

* **The payment rails already exist.** Wallet Pay and the TON Foundation's TON Pay SDK let merchants accept Gram. Till builds on these rather than reinventing them.
* **The Even Hub catalogue has no wallet or payment app** (checked Nov 21, 2026, about 300 apps).
* **New in Till:** a screenless, hands free **seller side** for in person Gram payments, driven by voice and confirmed on a private display.

## Scope for the hackathon

**In scope (MVP)**
* Voice charge: amount plus an optional Telegram username
* Telegram bot that delivers a payment request
* Testnet payment watcher with order code matching
* Lens states: listening, waiting, paid, problem, daily total
* Ring or temple tap to confirm a charge and cancel it

**Stretch**
* Open tab mode: no username, the next customer to scan the seller's sticker gets the request
* TON Pay SDK checkout page instead of a raw payment link
* Menu aware charges ("two lattes" → price from the seller's menu)
* AED display next to the GRAM amount

**Out of scope**
* Mainnet money of any kind
* Holding, moving or converting anyone's funds (the rules forbid holding user funds)
* Refunds and tax receipts

## Track and prizes

* **Track:** 02 · Crypto & DeFi, built on Gram Wallet (TON testnet).
* **Also eligible for:** the Grand Prize, plus Best Telegram integration if the organizers confirm a Crypto track project may use the Telegram Bot API (see [open questions](13-risks-and-open-questions.md)).
