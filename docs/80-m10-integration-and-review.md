# 80. M10 integration and review

**Branch:** `m10/integration` (local only; nothing pushed or merged into `main`, nothing deployed).

**Contract:** docs/77. The original commit is `0a152f2`. The scope adjustment (glasses-first, §0 and §5.9) is `f110bc2`.

## 1. Workers (provider and model verified at every launch)

| Role | Provider / model | Branch | Commit | Result |
|---|---|---|---|---|
| Companion UI | OpenCode / `openrouter/z-ai/glm-5.3` (variant high) | `m10/companion` | `378e794` | 505 tests passed; typecheck and build passed |
| Glasses UI, phase 1 (lens text) | Claude Code / `claude-opus-5-5` (effort high) | `m10/glasses` | `4e3991e` | 441 tests passed |
| Glasses UI, phase 2 (glasses-first) | Claude Code / `claude-opus-5-5` (effort high) | `m10/glasses2` | `fa2f20a` | 551 tests passed; real-backend suites passed |
| Reviewer | Antigravity / `gemini-4-argon` (thinking high) | review only | `917f6bb`, then `67c0e5a`, then `f54c734` | see §5 |

No model was substituted. Fable was not used.

## 2. Merge sequence

| Commit | What |
|---|---|
| `0a152f2` | docs/76 M9 closeout and the docs/77 contract |
| `61202a9` | Merge of the companion UI |
| `501318c` | Manager fixes after screenshots: stat contrast, card spacing, mobile app bar, developer dock reserves its column, readable pairing code and invite row, plain watcher status |
| `a0822bb` | Merge of glasses phase 1 |
| `917f6bb` | Real-backend voice test: expected lens header updated (text only). **First Argon review.** |
| `8469230` | Customer search cleared on merchant reset; tablet (640–1023 px) layout fixed |
| `67c0e5a` | Review fixes R-1..R-4, and Enter unlocks Settings. **Argon re-check APPROVED.** |
| `ed90f53` | Empty roster shows "No customers yet" |
| `f7c2421` | An open transaction detail follows the latest snapshot (paid state shown; mock action hidden) |
| `f110bc2` | docs/77 scope adjustment (glasses-first) |
| `3b8c400` | Companion lands on Glasses; nav Glasses, Customers, Settings, then Activity and Transactions; plain voice-readiness reasons |
| `bb191d0` (merge of `m10/glasses2`) | Glasses phase 2: second polish pass, Telegram status on the lens, finite confirm/sent/paid motion, glasses-only operations audit |
| `f54c734` | The developer motion readout reports the lens motion (G2-11). **Final Argon review: APPROVED.** |
| `a07453c` and later | Documentation, screenshots and kit only |

## 3. Manager findings from real-browser verification

Verified in headless Chromium 158 against a real mock backend, with scripted flows and screenshots. Three fixes:

- **Screenshots:**
  - stat values invisible because they inherited the legacy button colour;
  - cards touching;
  - 390 px horizontal overflow;
  - developer dock covering the dashboard;
  - tablet layout squeezed into a narrow column.
- **Isolation checks** (two merchants, switch merchant):
  - no merchant-1 text on any merchant-2 page;
  - the leftover customer search text was fixed;
  - **R-1 confirmed in the browser and fixed:** a key unlocked for merchant A no longer survives pairing merchant B.
- **Demo rehearsal:** the order detail panel stayed "Awaiting payment" after a mock payment, with the mock button still active. Fixed in `f7c2421`.

**Credential checks** (scripted, on every onboarding run):
- seed words never remain in the DOM or the inputs;
- the one-time key is gone from the DOM after Continue;
- no key in `localStorage`, `sessionStorage` or the URL.

## 4. Decisions

| Item | Decision |
|---|---|
| G-2 (confirm card drops the 4-character draft tag; asset/network on the status row) | **Accepted.** The tag was display-only; draft identity is still enforced by `draft_id`. |
| G-7 (System Status footer line 2 shows voice and problems) | **Accepted** |
| C-1 (`register(..., {retainKey})` opt-in) | **Accepted.** Memory only; cleared on every session exit (R-1). |
| R-4 viewport `user-scalable=no` | **Kept.** It predates M10 and targets the Even Hub WebView; Argon agreed. |
| Scope adjustment | Dashboard kept as an optional secondary view; no further dashboard features |
| G2-11 (developer motion readout in `main.ts` showed flow-state motion) | **Fixed** in `f54c734` |

## 5. Independent review (Argon)

1. **`917f6bb`: APPROVED WITH FINDINGS.**
   - R-1 (low): merchant key/profile not cleared on unpair or on pairing another merchant.
   - R-2 (low): residue in inputs and filters.
   - R-3 (low): settings form cleared before save; success styled as an error.
   - R-4 (info): accessibility.
   - The findings were valid. **Parts of that report described code that does not exist** (QR canvases, glyph frames, other colours, wrong doc names), so its deviation tables were disregarded and the re-check was asked to quote file:line for every claim.
2. **`67c0e5a` re-check: APPROVED, no findings.** Grounded, with quotes: R-1..R-4 verified, frozen files empty, and the C-1..C-8 and G-1..G-13 tables quoted from docs/78 and docs/79.
3. **`f54c734` final review: APPROVED, no findings** (see §7).

## 6. Test results at the integrated commit

| Suite | Result |
|---|---|
| Backend `pytest` | 1857 passed, 87 subtests (backend unchanged in M10) |
| Frontend `vitest`, real-backend suites enabled | 556 passed |
| Typecheck and production build | Pass |
| Frozen files (`backend/`, `flow-state.ts`, `sdk-bridge.ts`, `ws-client.ts`, `api.ts`, `merchant-api.ts`, package files, property safety tests) | No diff since `0a152f2` |

## 7. Final review

**Commit:** `f54c734`, the last application-code commit. Commits after it are documentation and kit only.
**Reviewer:** Antigravity / `gemini-4-argon`.
**Verdict: APPROVED, no findings.**

The reviewer quoted file:line for every claim and verified:
- **Motion:** decoration is computed from the static frame, so the confirm delivery identity and confirmability never depend on it.
- **Financial data:** complete in frame 0, with no interpolation.
- **Sequences:** finite (steps at 150 and 300 ms), cancelled on navigation, any gesture, replacement, disconnect, a preference change, exit, dispose or reset; OFF unless `effectiveAnimationsEnabled`.
- **Telegram honesty:** checked against `backend/app/orders.py` (`create_order`, `ack_notification`, `fail_notification`). Delivery is claimed only for a positive numeric `telegram_message_id`.
- **Freeze:** the frozen files have no diff since `0a152f2`; `merchant-model.ts` is unchanged; the 83-frame parity table is unedited (2 expected-text lines only); test edits change text only.
- **Companion:** the live detail panel cannot render another merchant's order (the cache is rebound or cleared first). The mock payment refuses a non-awaiting order.
- **Deviations:** G2-1..G2-11 all assessed as acceptable; G2-11 is resolved in `f54c734`.
- **Checks run:** `npm ci`, typecheck, `vitest` 552 passed / 4 skipped, build.

## 8. Open items

- **Native simulator and physical G2:** nothing in M10 is verified on the Mac simulator yet. Motion timing comes from mock transport and test clocks only; the M5C motion has never been native-verified either. Animations stay **OFF by default**.
- **Simulated Ask Till runs only from Home or Ask Till.** A Run while the lens shows PAID is refused, by design (pre-M10). The demo script says to return Home first.
- **G2-6:** an order whose customer cannot be shown on the lens has no cancel path; it expires.
- **G2-7:** unmatched payments after the first are only counted on the lens.
- Carried from M9: one faulted watcher blocks charges for all merchants; rate limits are held in process memory; testnet stays single-merchant.
