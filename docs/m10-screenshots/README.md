# M10 screenshots

**How these were captured:**
- Headless Chromium 158 (container), driving the real companion: `vite` dev server from `m10/integration` at `f54c734`.
- Backend: a real local mock backend with **offline simulated voice** (`app.voice_kit`), scratch database, two synthetic merchants.
- Fonts: Inter / Liberation stand in for the system fonts, so the Mac will render SF Pro instead.
- Every payment is a **simulated transaction on the mock chain**. The lens images are the **browser mock transport** (`?preview=1`), not the native Even Hub simulator and not physical G2.
- In `onboard-3-key-once.png` the one-time merchant key is masked on purpose.

## Glasses (lens), demo order

| File | State |
|---|---|
| `lens-home.png` | Home: an alert outranks the summary (an underpaid order) |
| `lens-listening.png` | Ask Till, simulated listening |
| `lens-ask-today-before.png` | Ask Till answer: today's sales (read-only pages) |
| `lens-voice-proposal.png` | Voice proposal `@alex 3 GRAM` (fills the form only) |
| `lens-hub-filled.png` | New Charge, voice-filled, `[Prepare Draft ->]` |
| `lens-confirm-discard-focused.png` | Confirm card, **Discard focused** |
| `lens-confirm-send-focused.png` | Confirm card, `[Send Request]` focused after Down |
| `lens-waiting.png`, `lens-waiting-telegram-sent.png` | Waiting, `DUE 3 GRAM`, `SENT TO @alex ON TELEGRAM` |
| `lens-paid-celebration.png` | `PAID 3 GRAM`, `RECEIPT SENT TO @alex` |
| `lens-ask-today-after.png` | Ask Till after settlement: total updated |
| `lens-s1-unknown-name.png` | "Carol, five grams" after an @alex charge: asks back (S-1), no @alex proposal |
| `lens-merchant2-home.png` | Second merchant (Noor Bakery): its own Home |

## Developer mode (`?preview=1`)

| File | Shows |
|---|---|
| `dev-glasses-home.png`, `dev-confirm-card.png` | Companion beside the simulated-glasses dock |
| `dev-mock-telegram-log.png` | The mock Telegram messages the customers received |
| `dev-detail-simulate-payment.png`, `dev-paid.png` | Order detail with "Simulate customer payment (mock chain)", then paid |
| `dev-diagnostics.png` | The full legacy diagnostic interface (Developer tab) |

## Companion (minimal, supporting)

| File | Shows |
|---|---|
| `welcome-{390,768,1280,1440}-{light,dark}.png` | Welcome |
| `onboard-1..7-*.png` | Create merchant: business, seed phrase refused, one-time key (masked), Telegram payload, pairing code, done, landing |
| `landing-glasses-*-{light,dark}.png` | After pairing the companion lands on **Glasses** |
| `activity-*-{light,dark}.png` | Optional secondary view (Activity) |
| `transactions-*.png`, `detail-*.png`, `customers-*.png`, `settings-*.png` | Secondary views at 390 px and 1280 px |
