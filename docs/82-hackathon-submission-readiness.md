# 82. Hackathon submission readiness (M10)

**Status date:** 2026-11-28.
**Working deadline:** Sun **Nov 29, 2026, 23:59 Dubai** (19:59 UTC). This is unconfirmed; see docs/12 and docs/references/hackathon-summary.md. **Confirm the official deadline today.**

Legend:
- ✅ ready in the repo or kit;
- 🟡 needs the user;
- ❌ not done / not claimable.

## 1. Rules to confirm (user, on the official event page)

| | Item |
|---|---|
| 🟡 | Official event URL, track 02 (Crypto & DeFi), team size, permitted pre-event work |
| 🟡 | Whether Telegram bot delivery plus a testnet wallet meets eligibility |
| 🟡 | Video length limit (notes say 3 minutes), required description fields, feature-request count (notes say up to 5) |
| 🟡 | Public repository and license requirements. **No LICENSE file exists in the repo yet.** |
| 🟡 | Whether the `.ehpk` package is optional or required (`cd g2-app && npm run pack`) |

## 2. Product and demo

| | Item | Where |
|---|---|---|
| ✅ | Glasses-first product: polished lens (payments, Ask Till, Telegram status, finite motion) and a minimal companion for onboarding, pairing, customers and settings (activity views optional) | docs/77, docs/79, docs/78, docs/80 |
| ✅ | Glasses lens polish within the native SDK limits | docs/79 |
| ✅ | 90-second demo script with deterministic setup (`s demo-prepare`) and evidence labels | docs/81 |
| ✅ | Screenshots of key UI states (desktop, tablet, mobile; light and dark; developer mode with the lens) | docs/m10-screenshots/ |
| 🟡 | Record the demo video (Mac, kit `s demo …`). Re-run `s demo-prepare` before each take. | docs/81 §1 |
| 🟡 | Mac manual validation of M10 (M10.md in the kit) | kit `M10.md` |
| ❌ | Physical G2 validation, physical G2 microphone, real-microphone accuracy | Not claimed (docs/71, docs/76) |
| ❌ | Live testnet multi-merchant | Testnet stays single-merchant (docs/72 §7) |

## 3. Claims you can make, and claims you must not

**Can claim:**
- Non-custodial: the customer pays from their own wallet to the merchant's receiving address. Till never asks for seed phrases or private keys.
- Explicit confirmation on the glasses: Prepare, confirm card with Discard focused, Down, then Send. Voice never sends, confirms, cancels or pays.
- Multi-merchant isolation in simulation: separate wallets, customers, orders, sessions and Ask Till context.
- An earlier testnet acceptance: order `TILL-RYZRUX6JTWUW` with automatic payment confirmation PASS (docs/45). Say plainly that the M10 demo itself is simulation.

**Must not claim:**
- mainnet, or real money;
- physical-glasses verification;
- measured real-audio accuracy or latency;
- production deployment of M8–M10;
- multi-merchant testnet.

## 4. Repository hygiene

| | Item |
|---|---|
| ✅ | No credentials, keys or populated databases are committed by M10 (no new secrets paths; merchant keys stay in kit `state*/` with mode 0600, outside the repo) |
| 🟡 | Run a secret scan over the history before making the repo public |
| 🟡 | Root README: add the M10 product screenshots and the demo instructions (docs/81) |
| 🟡 | Disclose the original baseline `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d` and the pre-event documentation, as docs/12 requires |
| 🟡 | Choose up to five feature requests from **observed** gaps (docs/references/feature-requests.md); none are verified yet |
| ✅ | The deployed M7D service is unchanged; nothing from M8–M10 is deployed |
| ❌ | Branches are local only. Nothing has been pushed or merged into `main`. The user must decide what to publish. |

## 5. Description draft (update of docs/12)

> Till turns Even G2 glasses into a hands-free payment terminal for merchants on the move. The merchant asks Till by voice ("How much did I make today?", "Charge Alex three grams"), reviews a confirmation card on the lens, and sends a payment request that the customer pays from their own TON wallet via Telegram. A read-only watcher settles payments and updates the glasses and the merchant dashboard. Till is non-custodial, supports several independent merchants, and keeps every send behind an explicit on-lens confirmation. The submitted demo runs in simulation (mock chain); an earlier milestone verified an end-to-end testnet payment.
