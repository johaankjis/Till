# Even Hub store listing draft — Till (M13)

Store-facing copy for the Even Hub listing. Lengths respect the published CLI/portal limits
(name ≤ 20 chars, tagline ≤ 50, description ≤ 2000; the short description here is kept ≤ 80
characters per the M13 brief). Every claim is honest per docs/82 §3: **no physical-G2,
microphone/voice, mainnet or real-money claims anywhere**; the demo backend is **TON testnet
only**.

## App name

Till

(Manifest `name`: "Till" — 4 chars, contains no "Even", passes the store review rule.)

## Short description (≤ 80 characters)

> Charge on the lens, confirm, and get paid over Telegram on TON testnet.

(71 characters, verified.)

## Long description (store "description" field, ≤ 2000 characters)

Till is a payment terminal for merchants that lives on Even G2 glasses. Keep the phone in
your pocket and run the sale from the lens: pick or enter a charge for an onboarded
customer, review the amount card with Discard as the default focus, and send the request.
The customer gets a Telegram payment message from the merchant's demo bot and pays from
their own wallet; a read-only watcher records the testnet transfer and updates the glasses
and the companion automatically.

Till is non-custodial: it never holds wallet keys and never asks for a seed phrase. The
merchant enters only the public receiving address where payments arrive. Partial payments and
top-ups are tracked against each order, and transfers that first show up after an order
expired are flagged for the merchant's attention instead of being silently accepted.

The phone-side companion handles onboarding, pairing the glasses, the customer list,
Telegram invites, settings and full transaction history. Several merchants can share one
Till deployment with strictly separated wallets, customers, orders and sessions.

Every send is explicit. Nothing is charged by voice, by proximity, or in the background:
the confirmation card opens with Discard focused, and Send is the only action that creates
a payment request.

The demo backend behind this build is a TON **testnet** demonstration service operated by
the developer. It is not a production payment provider; no mainnet transfers or real funds
are involved anywhere in this app.

## Category

Payments — Crypto & DeFi.

(The public Even Hub docs do not publish a fixed store category list; the operator maps this
onto the category field the portal presents at listing time. Hackathon entry track: 02
Crypto & DeFi, subject to organizer confirmation — docs/12.)

## Keywords

payments, point of sale, merchant terminal, TON, Telegram, testnet, glasses

(Honest, none stuffed into the name or description.)

## Support contact

`<OPERATOR>` — replace with the operator's support email or contact form before submission.
The privacy policy contact (see `privacy.md`) must resolve to the same operator.

## What works (validated without physical glasses)

- Pairing the glasses with a 6-digit pairing code (issued to the merchant alongside the
  merchant console key), session sign-out, and re-pairing with a
  fresh code (verified against the real backend service code over HTTP; see the M13 report).
- The full lens charge flow by touchpad: Prepare → confirmation card with **Discard
  focused** → Down → Tap Send. A double-tap anywhere exits through the system dialog and
  never cancels or sends anything by itself.
- Telegram payment requests through the operator's demo bot, and a read-only testnet
  watcher that records matching transfers, partial payments and top-ups, then updates the
  glasses lens and the companion.
- The companion: merchant onboarding (operator-provisioned), key sign-in, pairing, customer
  list and Telegram invite links, settings, activity and transaction history with per-order
  payment detail.
- Multi-merchant isolation: separate wallets, customers, orders, sessions and limits per
  merchant.
- One earlier end-to-end TON testnet acceptance (order `TILL-RYZRUX6JTWUW`, automatic
  payment confirmation) is recorded in the project documentation; the packaged app itself
  was exercised in the official simulator and offline tests, not on hardware.

## What is not validated / not available in this release

- **Physical Even G2 glasses are not validated.** All lens evidence comes from the official
  Even Hub simulator and the automated test suite. On-device permission prompts, BLE
  behaviour, locked-phone/background lifecycle and rendering fidelity are unverified.
- **No microphone on the glasses.** Voice charge capture and spoken questions are disabled
  in this release (the app requests no microphone permission and the code keeps the voice
  gate closed in a normal build). Charges are entered with the touchpad.
- **Testnet only.** The demo backend runs on TON testnet. No mainnet transfers, no real
  money, no custody.
- Live testnet latency with several merchants at once is not measured; it is checked during
  the controlled live acceptance, not before.
- Merchant registration is operator-provisioned in this demo; there is no self-service
  sign-up.
- Lens animations are OFF by default and stay OFF unless the merchant turns them on.
