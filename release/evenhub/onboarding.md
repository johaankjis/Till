# Even Hub onboarding — how a merchant goes from install to first payment (M13)

Store-facing onboarding copy (adapt for the listing's onboarding/install section). It
describes the real flows in this release, step by step, without hardware claims. The demo
backend behind the app is **TON testnet only**.

## 1. Install Till on the Even app

1. On the paired phone, open the **Even Realities** app and go to Even Hub (the app's
   plugin catalogue).
2. Install **Till** (the operator's private, beta or public build, as published) and open it.
3. Till appears in the glasses menu; launching it there shows the lens ("Glasses") surface.
   The phone keeps the companion: onboarding, customers, settings, and full history.

First run without a paired session is never a blank screen: the lens shows a plain
"unpaired" guard message telling the merchant to pair on the phone, and the phone shows
the Welcome screen with the pairing entries.

## 2. The operator onboards the merchant

Till's demo backend is operator-run and has **no self-service sign-up**. The operator
provisions each merchant offline against the verified testnet database (name, time zone,
and the merchant's own public testnet receiving address — never a private key or seed
phrase), and hands the merchant:

- a **merchant key** (shown once; it unlocks the console and can issue pairing codes), and
- a **6-digit pairing code** (valid five minutes, one use, shown only to that merchant).

## 3. The merchant pairs with the pairing code

(The operator issues the 6-digit pairing code together with the merchant's console key.)

On the phone companion (or the pair form):

- **"I have a pairing code"** → enter the 6-digit code → the glasses session is created and
  saved for that backend origin; the lens comes alive with the merchant's dashboard.
- Returning merchants choose **"I have a merchant key"** instead, and pair from there.
- **Pairing another device:** a signed-in merchant can press **Show pairing code** to get a
  fresh 6-digit code for a second device.
- **Sign out and re-pair:** signing out (switch merchant / sign out in Settings) logs the
  session out on the backend, clears the stored token and all session state, and returns to
  the Welcome screen; pairing again with a fresh code starts a clean session. A used code
  never pairs twice.

## 4. Customers join via a Telegram link

1. In the companion's Customers step (or the customer list), the merchant sees the Telegram
   invite link for their shop (for example `https://t.me/<shop-bot>?start=m_<shop>`).
2. The merchant shares that link with a customer. Opening it in Telegram starts the shop
   bot with the merchant's onboarding payload, which registers the customer's Telegram
   username and chat id **with that merchant only**.
3. From then on the merchant can charge that customer by name from the lens.

## 5. The first charge: Prepare → confirm card (Discard focused) → Down → Send

On the glasses lens, with the phone anywhere in range:

1. **Prepare.** From the home screen, tap to open the charge hub. Pick the customer and the
   amount (presets or a typed amount), then **Prepare Draft**. Nothing is sent yet.
2. **Confirm card — Discard is focused.** The lens shows the exact amount, asset and
   customer on a confirmation card with **[Discard] focused by default**. A single tap
   discards; you must press **Down** to reach [Send Request].
3. **Down → Send.** Press Down to focus [Send Request], then tap. The order is created and
   the customer receives the Telegram payment request from the shop bot.
4. **Get paid.** The customer pays from their own wallet on TON testnet. The read-only
   watcher records the transfer, the lens shows the payment (partial payments and top-ups
   are tracked), and the companion's history shows the full order detail.
5. At any time, tap through the lens to today's figures, history and settings. A double-tap
   exits through the system dialog and never cancels or sends anything on its own.

No voice, camera or location is used at any point in this release; the microphone is
disabled and every payment request requires the explicit Down + Send confirmation.
