# Hackathon summary: Heads Up

Even Realities × TVM Ventures × Daos Hub. 7 day online hackathon on DoraHacks.

## Dates (Dubai time, GMT+4 → Atlanta, GMT−5)

| Event | Dubai | Atlanta |
|-------|-------|---------|
| Kickoff + Even Realities tech briefing, build starts | Nov 23, 12:00 | Nov 23, 03:00 |
| Submission deadline | Nov 29, 23:59 | Nov 29, 14:59 |
| Judging, finalists announced | Nov 30 to Dec 1 | |
| Demo Day + awards, Daos Hub Dubai (remote demos OK) | Dec 3, 14:00 to 18:00 | Dec 3, 05:00 to 09:00 |

## Track used: 02 · Crypto & DeFi
Apps: Gram Wallet, Polymarket, Hyperliquid, Trust Wallet. Example tasks: check a wallet balance, odds or a position. Place a testnet bet or order by voice and confirm with one tap.

## Prizes ($10,000 USDT + up to 10 pairs of G2)
* Grand Prize: $2,000 + 2 pairs
* 1st per track: $1,250 + 1 to 2 pairs
* 2nd per track: $375
* Best Telegram integration (any track): $1,000
* Community Partner Award: up to $500
* One cash prize per project. Paid in USDT within 7 days of Demo Day
* Finalists: fast track pitch to TVM Ventures and partner VCs, a Demo Day slot, merch

## Judging
* Usefulness on G2: 30%
* Read and write: 25%
* Technical execution: 20%
* UX for display and voice: 15%
* Business potential and safety: 10%

## Platform limits that shape Till
* One app on screen at a time. No display or alerts when the user switches away
* No access to other apps' notifications. Talk to services through their APIs
* Bring your own speech to text. The SDK gives raw mic audio
* External calls must be whitelisted in `app.json` and pass CORS. Use a backend and never ship keys in the app
* Google sign in doesn't work in the WebView. Use a separate login page or a pairing code
* Display: monochrome green, 576 × 288 per eye. No camera or speaker on the glasses

## Rules
* Teams of 1 to 4, one team per person
* Build during the hackathon. Say in the README what existed before Nov 23
* Use only the apps listed in your track
* Testnet, paper trading or read only data. Don't hold user funds. No financial advice. Never commit keys
* Respect the services' terms and the privacy of the people whose messages you show
