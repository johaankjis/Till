# 74. M9 multi-merchant frontend notes

**Status:** implemented offline only, on branch `m9/frontend` (from `a013d4e`, the M9 contract commit on `m9/integration`).
**Scope:** `g2-app/**` except the manager-owned `src/merchant-contract.ts` / `src/assistant-contract.ts`, plus this document. No backend, kit, index, or deployment changes.
**Contract:** [`docs/72-m9-multi-merchant-plan-and-contract.md`](72-m9-multi-merchant-plan-and-contract.md) §2 (identity model), §4 (wallet/key-material rules), §5 (HTTP API), §8 (glasses/safety/switching), §10 (frontend scope), §11 (acceptance). Built against the contract with mocked `fetch`/WebSocket; the M9 backend is built in parallel and wired by the manager at integration.
**Extends:** M8C ([`docs/69`](69-m8c-ask-till-interface.md)); the Ask Till behaviour is byte-identical to M8C — only identity display and session reset are added.

**New files:** `src/merchant-api.ts` (HTTP client, key-material pre-checks, error-code mapping, strict parsers), `src/merchant-console.ts` (companion console state, in-memory key holder), `tests/m9-helpers.ts`, `tests/m9-merchant-console.test.ts`, `tests/m9-merchant-session.test.ts`.

---

## 1. Companion "Merchant" section (`index.html` + `main.ts`)

A new card (`#merchant-panel`) between the pairing card and the state card:

- **Register form** — display name (1–64), wallet address, timezone defaulting to `Intl.DateTimeFormat().resolvedOptions().timeZone` (typed if unavailable). The `KEY_MATERIAL_MESSAGE` warning (`#merchant-warning`, set from the manager-owned constant) is **permanently visible** above the form. On submit, name and wallet inputs are cleared **immediately** (a refused seed phrase never lingers in the DOM); `validateRegisterRequest` refuses **before any network call**:
  - ≥ `SEED_PHRASE_MIN_WORDS` (12) whitespace-separated words → `seed_phrase_refused`;
  - bare 64/128 hex (with or without `0x`) → `private_key_refused`;
  - both return `KEY_MATERIAL_MESSAGE` verbatim and the value is never echoed in the error.
- **One-time key** — on 201, `registerMerchant` strict-parses `MerchantProfile` + `merchant_key` (shape: `till_mk_` + 43 urlsafe chars, `MERCHANT_KEY_LENGTH`). The key is rendered once in `#merchant-key-box` with **Copy** and **"I have saved it"**; dismissal removes it from the DOM, and the `MerchantConsole` never retained a copy (§3). A lost key needs the operator CLI rotation (docs/72 §2).
- **Use merchant key** — masked input, cleared on submit exactly like the pairing code. A plausible-shaped key is held **in memory only** and unlocks `GET /merchant/me` (profile), `POST /merchant/profile` (optional display name / timezone edit), `POST /merchant/pairing-code`. "Forget Key" (`clearKey()`) drops it; a 401 drops it automatically. The key is used only for `/merchant/*` — never for the glasses session socket.
- **Profile box** — name, `wallet_short` (and full canonical wallet), timezone, status, `onboarding_payload`, and `onboarding_link` rendered as a link, or `no bot username configured (payload only)` when it is `null` (docs/72 §6).
- **Pairing code box** — "Issue Glasses Pairing Code" shows the 6-digit code + expiry for another device; **"Pair THIS Companion Now"** reuses the exact existing `/pair` path (`pairWithCode`, below).
- **Switch merchant** — `#btn-switch-merchant`: `POST /session/logout` with the session bearer (a network failure is tolerated — the reset continues, fail-safe), then `wsClient.disconnect()`, `clearSession` (token deleted), `activeSession = null`, `merchantConsole.clearKey()`, and `app.resetSessionToUnpaired(...)` (§4). "Unpair" uses the same full reset for the same reason.

Backend error codes are mapped through `merchantErrorCopy` for **every** `MERCHANT_ERROR_CODES` entry; server-provided detail strings are shown only when clean, ≤ 200 chars, and never when they contain the bearer key or the submitted wallet.

## 2. Pairing and identity plumbing

- `pairWithBackend` (`src/api.ts`) now returns `PairedSession`: the optional `merchant` `MerchantSummary` in the `/pair` response is parsed strictly (`parseMerchantSummary`); **older servers omit it and a malformed one is dropped**, leaving `{token, expires_at}`. `saveSession` continues to persist only `token` + `expires_at` (proven by test).
- On every successful pair, `pairWithCode` runs the **full session reset first** (a pair is a brand-new session; nothing from a previous merchant may survive), then records the pair-response merchant as the defensive baseline (`flow.notePairedMerchant`), then connects. The pair feedback shows **"Paired to \<name\> · \<wallet_short\> · \<timezone\>"** when the summary is present.
- `parseServerMessage` (`src/ws-client.ts`) parses `snapshot.merchant` strictly the same way `voice.endpoint` is handled (docs/69 U-8): a malformed object is dropped as a **field**; the snapshot itself stays authoritative. The `"merchants"` capability is surfaced by `backendCapabilities` (`.merchants`) and listed in the companion capability line; snapshots without `merchant` (pre-M9 servers) render byte-identically to M8C.
- The companion state summary gains `Paired to <name> · <wallet_short> · <timezone>` (or an honest "none reported by this backend").

## 3. Merchant key handling (docs/72 §2, §10)

- The merchant key lives in one place: a private field of `MerchantConsole`. It is never written to `localStorage`/`sessionStorage` (the module never touches storage — proven by poisoned-storage tests), never in a URL, never logged, never echoed in an error message (the API layer redacts the bearer from any server-provided text), and never part of `getState()`.
- The **registration** key is returned **once** by `register()`; the console keeps no copy, and "I have saved it" removes it from the DOM. After dismissal it exists nowhere client-side.
- Inputs are cleared on submit (`#merchant-key-input`, register name/wallet), matching the pairing-code pattern.

## 4. State-reset inventory (docs/72 §8)

The **full reset** is `MerchantApp.resetSessionToUnpaired()` → `TillFlowStore.resetAllSessionState()` (both new). Unlike `setUnpaired` (transient voice/draft state only; kept unchanged for the M7B/M4 tests that pin it), it clears **everything the client built on the paired merchant**:

| State | Where cleared |
|---|---|
| Connection (`connection`, `connectionMessage`, reconnect counters/delay) | `resetAllSessionState` → `unpaired` |
| `snapshot` (kept by `setUnpaired`!) | `resetAllSessionState` → `null` |
| Merchant baseline `sessionMerchantId` | `resetAllSessionState` → `null` |
| `openOrders`, `recentTerminalOrders`, `displayRefs` | `resetAllSessionState` |
| `selectedOrderCode` | `resetAllSessionState` → `null` |
| Unconfirmed draft (`draft`, `prepareInFlight`, `confirmInFlight`, `confirmTimedOut`, `confirmAttempts`, `knownOrderCodesAtDraft`) | `discardLocalDraftOnly()` within the reset |
| Voice session (`voice`), pre-ACK buffer, native mic (`stopNativeCaptureIfActive`), voice timers | `abortVoiceSession('unpaired')` + `clearTimers()` |
| `voiceError` | `resetAllSessionState` |
| Ask Till results: `lastAcceptedVoiceId`, `lastVoiceMetrics`, `lastCaptureStats`, `lastVoiceResultId/ReceivedAtMs/ClientDeltaMs` | `resetAllSessionState` |
| Client capture counters `clientCaptureStats` | `emptyClientCaptureStats()` |
| `paidView`, `celebratedPaidCodes`, `previousOpenOrderCodes`, `previousTerminalPaidCodes`, `previousUnderpaidReceivedByCode` | `resetAllSessionState` |
| `dismissedProblemKeys`, `selectedProblemKey`, `transientError` | `resetAllSessionState` |
| `serverClockOffsetMs` | → 0 |
| All pending timers (celebration, paid accent, confirm retry, voice max/tail, motion) | `clearTimers()` / `cancelMotionSequence()` |
| Navigator: route/focus, hub `selection` + stepper, `historyFilter`, `history` paging (`EMPTY_HISTORY_PAGING`), `detail`, `queueCode`, `cancel`, `celebration`, `confirm`, `block`, `settingsPage`, `awaitingPrepare`, `notice` | `nav = initialNavState()` in `resetSessionToUnpaired` |
| Ask Till on-screen state: `voice` (proposal/answer/clarify → `IDLE_VOICE_CHARGE`), `voiceFilled`, `voiceEndpoint` | `initialNavState()` |
| Navigator caches: `hydrated`, `resyncAfterReconnect`, `lastSeenCelebrationCode`, `lastVoiceSubstate`, `lastTimedText`, `formatCheck`, history display-ref cache | `resetSessionToUnpaired` |
| Companion: stored session token (`clearSession`), `activeSession`, WS socket (`disconnect`), merchant key/profile/issued code (`merchantConsole.clearKey()`) | `main.ts` switch-merchant / unpair / pair handlers |

Intentionally **kept** (not merchant-derived): charge input mode, simulation text, animations preference, reduced-motion, native voice gate flags. The reset returns the client to **GUARD_UNPAIRED**; the post-reset lens is asserted to contain no merchant name, no draft, no order data (test: "clears EVERYTHING").

`assistant_reset` (docs/67 §3.3, the M8C rule) is sent by the reset **only** when it leaves a `VOICE_CHARGE` route while the snapshot advertises `assistant` — exactly when `go()` would send it. The switch-merchant socket is closing anyway (the server clears context on disconnect), so a refused delivery is ignored, and nothing is sent otherwise (tested).

## 5. Defensive merchant-id rule (docs/72 §8)

- `TillFlowStore` tracks `sessionMerchantId` — set by the first snapshot carrying `merchant`, or by the `/pair` response via `notePairedMerchant` (so a mismatching **first** snapshot after re-pairing is also caught).
- `MerchantApp.applySnapshot` compares `snapshot.merchant.id` with the baseline **before applying anything**: when both are known and differ, it runs the full reset first, then applies the new snapshot. The test drives a rich session (draft card, loaded history, Ask Till answer) into a merchant-2 snapshot and asserts the reset, the new identity, and no stale render.
- A **first** merchant (baseline `null`, e.g. a server upgraded mid-connection) is adopted additively — no reset (deviation U-5). Same-merchant snapshots never reset (the confirm card survives, tested).

## 6. Lens identity display (docs/72 §8)

- **Home header**: every plain `[TILL] …` status candidate gains merchant variants `[TILL] <NAME> | <rest>` with the name truncated to exactly what fits (`merchantNameTag`: printable ASCII via `toAsciiSafe`, single-spaced, upper-cased, word-boundary-snapped cut). Variants are ordered by name length, then base order, and precede the plain candidates — identity leads; pre-M9 snapshots render byte-identically. Alert/watcher states keep their texts with the truncated name (e.g. `[TILL] MERCHANT | !1 ALERT`).
- **System Status (P1)**: `primary[0]` is the merchant name (truncated to 28); `PAIRED | WATCHER: <status>` moves to `primary[1]` (25 chars, within budget). Without a merchant the screen is byte-identical to M8C.
- **Ask Till is untouched** (M8C rows, states, safety, budgets); only identity display was added.

### Renderer dump (`TILL_DUMP_VOICE=1 npx vitest run tests/m9-merchant-session.test.ts -t "identity lines"`)

```text
=== M9 HOME_DASHBOARD (merchant header) [HOME_DASHBOARD / focus=new]
+------------------------------------+
| [TILL] MERCHANT ONE | READY        | (27)
+------------------------------------+
| WAITING ...2M6R8X 580s             | (22)
| 0.5 GRAM                           | (8)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (1)]           | (24)
+------------------------------------+
violations: none

=== M9 SETTINGS_STATUS P1 (identity line) [SETTINGS_STATUS / focus=page]
+------------------------------------+
| SYSTEM STATUS | P1/2               | (20)
+------------------------------------+
| MERCHANT ONE (SIMULATION)          | (25)
| PAIRED | WATCHER: HEALTHY          | (25)
+------------------------------------+
| 1/3 > [Page 2: Gates]              | (21)
| Down: [Request Snapshot]           | (24)
+------------------------------------+
violations: none

=== M9 HOME_DASHBOARD (long name, truncated safely) [HOME_DASHBOARD / focus=new]
+------------------------------------+
| [TILL] NOOR BAKERY | READY         | (26)
+------------------------------------+
| WAITING ...2M6R8X 580s             | (22)
| 0.5 GRAM                           | (8)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (1)]           | (24)
+------------------------------------+
violations: none

=== M9 HOME_DASHBOARD (alerts + merchant) [HOME_DASHBOARD / focus=queue]
+------------------------------------+
| [TILL] MERCHANT | !1 ALERT         | (26)
+------------------------------------+
| ! UNMATCHED PAYMENT                | (19)
| 0.000000001 GRAM                   | (16)
+------------------------------------+
| 3/6 > [Active Queue (1)]           | (24)
| Down: [History]                    | (15)
+------------------------------------+
violations: none
```

## 7. Safety unchanged

- Voice never sends/confirms/cancels/pays; the only order path remains hub → Prepare → confirm card (**Discard focused**) → Down → Send.
- The full reset itself is proven to send **no** `prepare_charge` / `confirm` / `cancel` / `discard_draft` (test).
- Double tap stays native exit; the Ask Till long press stays inert (`ASSISTANT_LONG_PRESS_ENABLED=false`); no physical-G2 features were enabled.
- The merchant key and the session token are never interchangeable: the key is only sent to `/merchant/*`; the session token only to `/ws`, `/demo/*`, `/session/logout`.

## 8. Deviations and decisions (U-1..)

| ID | Decision / deviation | Reason |
|---|---|---|
| U-1 | The merchant name is the first M7B lens line deliberately pre-truncated by the caller (`merchantNameTag`), softening the docs/48 "nothing is ever truncated" rule for identity display only. The formatter itself still never truncates: candidates are explicit, every line fits, `violations` stay empty, and the plain (pre-M9) candidates remain as fallbacks. | docs/72 §8 explicitly requires the name "truncated to the existing title budget"; truncating at the candidate level keeps the zero-violation invariant and byte-identical pre-M9 rendering. |
| U-2 | Name truncation maximizes name characters over an ellipsis and snaps to a word boundary when one fits; a single long word is hard-cut. | `NOOR BAK...` wastes 3 of ~7 budget chars on dots; the word-snap keeps names legible while always within budget. |
| U-3 | Home merchant variants are ordered by name length first (then base-candidate order), and precede all plain candidates; alert/watcher candidates keep their exact texts with the truncated name. | Identity is the point of the header (docs/72 §8); safety texts (`!1 ALERT`, watcher errors) stay recognizable, and a pre-M9 snapshot still falls through to the exact M8C lines. |
| U-4 | System Status P1 re-arranges `primary` (name on line 1, `PAIRED \| WATCHER: …` on line 2) instead of appending. | Both lines fit 28 chars; without a merchant the screen is byte-identical to M8C, and no information is lost. |
| U-5 | The full reset is a **new** method pair (`resetSessionToUnpaired` / `resetAllSessionState`) instead of changing `setUnpaired`, which keeps the snapshot and is pinned by M7B/M4 tests. `setUnpaired` is untouched; "Unpair" and every successful pair now call the full reset. | docs/72 §8 requires ALL session state cleared on switch; `setUnpaired` semantics (kept snapshot) are existing tested behaviour. Resetting on **every** pair closes the "paired to merchant B while merchant A's nav state lingers" gap the snapshot baseline alone cannot catch. |
| U-6 | The defensive reset fires only when the incoming `merchant.id` and the baseline are **both known and differ**. A first merchant (baseline `null`, e.g. a mid-connection server upgrade) is adopted additively; a merchant-less snapshot never clears a baseline. | Resetting on a first-ever merchant would destroy live state (e.g. a draft card) for a purely additive display change; the contract's rule is about a merchant *change*. |
| U-7 | The `/pair` merchant summary is not persisted: `saveSession` keeps storing only `{token, expires_at}`. | The snapshot is the authoritative identity source after connect; storing a summary would duplicate it in storage for no value. |
| U-8 | The reset sends `assistant_reset` only when leaving `VOICE_CHARGE` with the `assistant` capability — even for switch merchant, where the socket is closing. | Same M8C rule as `go()` (docs/67 §3.3); a refused delivery is harmless because the server clears context on disconnect. Tested both ways. |
| U-9 | Client-side wallet validation is intentionally minimal: non-empty + the two key-material refusals. Full wallet-form validation stays server-side (`invalid_wallet`). | The contract (§4) defines the server as the wallet authority; duplicating CRC/friendly-address logic client-side risks divergence. |
| U-10 | Switch merchant proceeds with the full reset even when `POST /session/logout` fails (e.g. unreachable backend). | Fail-safe: a network error must not leave a stale merchant session usable client-side; the server token stays revoked-by-expiry otherwise. |
| U-11 | The one-time registration key is returned by `register()` and **not retained** by the console; "Use merchant key" expects the seller to paste the saved key. | Minimal in-memory footprint: between registration and use there is a moment where the key exists nowhere but the seller's storage — exactly the docs/72 §2 recovery story. |

**Contract change requests:** none. One clarification for the manager: docs/72 §5 says 401/429 "keep their existing plain detail" for `/pair`; the client accepts **both** body shapes (`{detail: {code, message}}` and `{detail: "<string>"}`) on every merchant route, so no change is needed either way.

## 9. Verification (this branch, offline only)

- `npx vitest run`: **429 passed, 3 skipped (432)**. Baseline at `a013d4e` was 386 passed, 3 skipped (389). The **43 new tests**:
  - `tests/m9-merchant-console.test.ts` — **25 tests**: key-material pre-checks (seed-phrase/hex refusal before fetch, no echo, real wallet forms accepted), display-name/timezone validation, one-time key (201 + malformed-201 refusal), error-code mapping for every `MERCHANT_ERROR_CODES` entry, bearer-header-only key transport, 401 key drop, `/merchant/profile` + `/merchant/pairing-code` + `/session/logout` strictness and redaction, `/pair` merchant summary (with / without / malformed) and storage-clean persistence, in-memory-only key (poisoned `localStorage`/`sessionStorage` spies stay empty; state and errors never contain the key), issue-code + pair-this-companion flows.
  - `tests/m9-merchant-session.test.ts` — **18 tests**: snapshot `merchant` parsing (kept / dropped-as-field / absent) + `merchants` capability, derived `flow.merchant` + baseline tracking, Home header identity (exact line, byte-identical pre-M9, long-name/alert truncation, `merchantNameTag` unit cases), System Status identity (exact, legacy, long-name), switch-merchant full reset (the whole §4 inventory, assistant_reset placement, no financial commands), defensive merchant-id reset (mismatch, same-merchant keep, additive first merchant, `/pair`-baseline mismatch).
  - `tests/m9-helpers.ts` — fixtures, not a test file.
- **All 386 baseline tests still pass**, including every M8C Ask Till suite (`m8c-ask-till`, `m8c-ask-till-dump`, `m8-voice-charge`, `m8-voice-safety.property`, …). The 3 skipped tests are the localhost-backend integration suites gated by env vars — they are unchanged and were not run (no backend in this checkout; the manager wires the real M9 backend at integration).
- `npx tsc --noEmit`: clean. `npx vite build`: clean.
- No network or paid calls, no backend changes, no push/merge/deploy, no Fable.

**Not verified here (needs the integration pass):** the real M9 backend's `/merchant/*` routes and `snapshot.merchant` against this client, the register/pairing flows end-to-end with `app.demo_fixtures --two-merchants`, and the real-backend integration suites with the M9 backend.
