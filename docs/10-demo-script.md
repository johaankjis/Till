# 10. Demo script

Use only your own test accounts and small testnet amounts. Proposed video limit and Demo Day details require organizer verification. No real credentials, pairing codes or session tokens in recordings/logs.

## Proposed three-minute video

| Time | Show and explain |
|---|---|
| 0:00–0:25 | Mobile coffee seller: hands occupied; checking a payment interrupts service |
| 0:25–0:40 | Till on simulator/device; describe the hands-free seller terminal |
| 0:40–1:40 | Say “half a gram to at alex”; confirm `0.5 GRAM`; bot request opens full-code pay page; customer signs the transfer in a verified testnet wallet; lens shows PAID and `…2M6R8X` |
| 1:40–2:10 | Separate order: send 0.3 of 0.5 GRAM, see 0.2 remaining, top up with same full code, see PAID |
| 2:10–2:35 | Architecture: raw audio → STT → validated parser draft → human confirmation; chain watcher independently verifies money; direct customer-to-seller funds |
| 2:35–3:00 | If both orders paid today, show `2 sales · 1 GRAM`; explain testnet-only, extras excluded, late discovery limitation and future open tabs |

Use a simulator lens view and customer phone recording side by side, with redacted timestamped service evidence. The full first-order code is `TILL-7F3K9Q2M6R8X`; a second order must have a different permanent code. Arrange funding before recording, including fees; current faucet limits remain a verification task.

## Honest answers

- Why glasses? The seller can keep working and glance at state without opening a phone.
- Is payment matching AI? No. Matching uses the receiving account, verified chain transaction and full invoice code; AI only proposes a charge.
- Does the customer need only Telegram? Planned demo uses Telegram plus a testnet wallet. Gram Wallet support and track acceptance require confirmation.
- Money safety? Backend holds no wallet private keys and cannot move funds. Testnet only.
- What if a payment is found after expiry? It is retained as a late problem even if its chain time preceded expiry. No automatic reopen, manual voice allocation or refund.
- What did we build before kickoff? Original baseline `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d` was documentation only; disclose subsequent architecture documentation separately.

Live demo: verify date/location/remote rules first, prepare a funded customer test wallet and a recorded backup. Do not ask a judge to use mainnet funds. Do not claim an untested Gram Wallet mainnet flow works.
