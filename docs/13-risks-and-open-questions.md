# 13. Risks and open questions

## Ask the organizers at kickoff

1. **Can a Crypto & DeFi project use the Telegram Bot API** to deliver payment requests, since Best Telegram integration is open to all tracks and Gram Wallet lives inside Telegram?
   *If not:* the customer flow becomes "scan the seller's sticker → `/pay` page → wallet" with no bot. The track entry still stands.
2. **Does demoing with Tonkeeper testnet count as using Gram Wallet**, if Gram Wallet itself has no testnet mode? It's the same asset on the same chain.
3. **Can the G2 app stay connected for a whole session** while the phone screen is off or the Even Realities App is in the background? This decides whether a real shift works.

## Verify yourself on day 1

| # | Question | How to check | Fallback |
|---|----------|--------------|----------|
| 1 | Does Gram Wallet support testnet? | Look in Gram Wallet settings and docs.ton.org | Use Tonkeeper testnet for the demo and explain the swap |
| 2 | Which payment link opens a wallet from Telegram's in app browser? | Try the universal link and `ton://` on a real phone | Show a QR on the `/pay` page to scan with the wallet |
| 3 | Does toncenter v3 return the decoded comment for testnet transfers? | Send one by hand and inspect the JSON | Use the v2 `getTransactions` endpoint, or decode the message body yourself |
| 4 | Mic audio format and latency from the simulator | ASR template plus timing logs | Clip based Whisper instead of streaming |
| 5 | Which input events the SDK emits for the temple touchpad and the R1 ring | Log every event in the minimal template | Map everything to tap and double tap |
| 6 | Do ✓ ⚠ ● ◷ render on the lens? | Simulator | ASCII fallbacks |

## Risks

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Username speech recognition is unreliable | High | Medium | Known customers list, fuzzy match, swipe alternatives, open tab mode |
| Testnet faucet too slow (2 GRAM per hour) | Medium | Medium | Fund both wallets days ahead, use small amounts (0.5 to 2 GRAM) in demos |
| Judges ask "why not a tablet?" | High | High | Lead with mobile sellers (no counter), not shops. Rehearse the answer |
| Judges think matching is AI magic | Medium | High | Request log panel in the video, real tx hashes linked to the testnet explorer |
| toncenter rate limits during the demo | Low | High | API key, poll only while orders are open, back off on 429 |
| Bot can't message a customer who never started it | Certain | Medium | The sticker QR does `/start s_<id>` first. That's part of the flow by design |
| WebView loses the WebSocket | Medium | Medium | Auto reconnect, resync state from `/sellers/{id}/today` and open orders |
| Scope creep into TON Pay or menus | Medium | High | Follow the cut order in the [build plan](09-build-plan.md) |
