# 10. Demo script

## 10.1 Submission video (max 3:00)

Layout for the whole video: **simulator lens view on the left**, **customer's phone (screen recording) on the right**, plus a small **request log panel** along the bottom showing each real API call (toncenter, Telegram, Claude) with timestamps. The log proves the data is real, not AI theater.

| Time | Show | Say |
|------|------|-----|
| 0:00 to 0:20 | Photo or clip of a busy street coffee cart | "Telegram just gave a billion people a Gram wallet. But if you sell coffee from a cart, taking a Gram payment means stopping, unlocking your phone and refreshing a wallet while the line grows." |
| 0:20 to 0:35 | Till title card | "Till turns Even G2 into a card terminal you never look at. You say the price, the customer pays in Telegram, and it lands on your lens." |
| 0:35 to 1:45 | **Live flow:** tap → "twelve gram to at alex" → CONFIRM → tap → bot message appears on the phone → tap Pay → Tonkeeper testnet confirms → lens flips to **✓ PAID** | Narrate lightly. Let the moment of the lens flipping to PAID breathe for a second |
| 1:45 to 2:10 | Edge case: customer sends 10 instead of 12 → lens shows `⚠ Short 2 GRAM` → bot asks for the rest → paid | "It catches mistakes too, so the seller never has to check." |
| 2:10 to 2:35 | Architecture diagram | "Voice goes through Deepgram, Claude turns it into a charge, the bot sends a payment link with a unique order code, and we watch the TON chain and match by that code. We never hold funds. Everything here is testnet." |
| 2:35 to 3:00 | "Today: 14 sales · 168 GRAM" on the lens | "Next: menus, open tabs for walk up customers and Gram Wallet on mainnet. Till, the terminal for people who sell on the move." |

## 10.2 Live Demo Day (Dec 3, Daos Hub, or remote)

* Bring printed stickers with the bot QR. Hand one to a judge and charge **them** live: "two gram to you". They pay from their own phone (Tonkeeper testnet prepared beforehand, or your second phone).
* Backup: a pre recorded run of the full flow, queued and ready to play.
* Fund the testnet wallets the day before (2 GRAM per hour limit).

## 10.3 Likely judge questions

| Question | Answer |
|----------|--------|
| Why not a tablet facing the customer? | Mobile sellers have no counter and their hands are full. The glasses are the only screen that needs no hands and no space |
| Isn't this just Wallet Pay or TON Pay? | Those are the rails, and we build on them. Till is the seller's terminal for in person sales, which those don't cover |
| Is the payment check real or AI? | Real. The request log shows every toncenter call, and the AI only parses what the seller said |
| What if the customer has no Telegram? | It's a Gram product, and Gram Wallet ships inside Telegram, so that's the user base we're targeting |
| Money safety? | Testnet only, no keys on our side, funds go wallet to wallet, never through us |
| What did you build versus reuse? | See the README section "What existed before Nov 23" |
