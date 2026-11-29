# 87. M11 Mac acceptance (simulation and offline synthetic testnet)

**Status:** M11 accepted by Johaan for simulation and offline synthetic testnet evidence (2026-11-28).

| Item | Value |
|---|---|
| Reviewed application | `7726711` (Argon APPROVED; docs/85) |
| Kit | `9c263bf33d2321206986605ff1e1d745d33bc354` |
| Live deployment | M7D `9ba6bda`, unchanged |

## 1. Results reported by the operator

| Check | Result |
|---|---|
| U-1, U-2 (setup, merchants unchanged) | PASS |
| T-1 `s m11-check` | 83 backend and 57 frontend M11 tests passed |
| S-1..S-10 | Completed successfully, with the observations in §2 |
| Exact settlement | 2 GRAM to Bob |
| Excess settlement | 4 GRAM due, 5 GRAM received, 1 GRAM extra |
| Late payment | The expired order **remained expired** |
| Ask Till | Correctly reported 2 paid orders and 6 GRAM |
| Settled order selection | Cleared automatically |
| Normal merchant interface | Mock controls hidden |
| Animations | Manually returned to OFF |

## 2. Observations (inputs to M12, docs/88)

1. **No expiry notice.** When an order expired, the glasses went back to an empty active queue without an explicit notice.
2. **Missing late-payment explanation.** The expired order stayed correctly classified, but its normal transaction detail showed "Standard settlement" and did not explain the late-payment alerts attached to it.
3. **Three late-payment records for one expired order.** The number of operator clicks is unconfirmed. **This is not assumed to be a backend duplication defect**; M12 investigates it with distinct synthetic event identities.
4. **Ask Till pages.** The answer on page one was correct. Whether the later pages are useful and not blank must be checked.
5. **Animations** flickered slightly in M10 testing. They stay OFF by default.

## 3. Limitations of this acceptance

- Simulation (mock chain) and **offline synthetic** testnet tests only.
- Not verified:
  - live Toncenter, Telegram or a testnet transfer;
  - the production database migration (M7D runs schema v5);
  - physical G2;
  - real-microphone accuracy.
- The M10 extended checklist and the 90-second demo timing remain unverified.
- Deployment still needs Johaan's explicit approval (docs/86).
