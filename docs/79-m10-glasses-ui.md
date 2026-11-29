# 79. M10 glasses UI (lens text polish)

**Status:** implemented offline on branch `m10/glasses` (from `0a152f2`, the M10 contract commit). Not pushed or merged.
**Phase 2** (docs/77 §5.9, glasses-first): branch `m10/glasses2` from `f110bc2`. See [§8 Phase 2](#8-phase-2-glasses-first-docs77-59). Sections 1-7 describe phase 1; where phase 2 changed a phase-1 frame, §8.2 shows it.
**Contract:** [`docs/77-m10-design-and-contract.md`](77-m10-design-and-contract.md) §5 (glasses UI polish), §2 (invariants), §7 (file ownership).
**Scope:** visible lens text only. Changed `g2-app/src/merchant-lens.ts` (formatter) and `g2-app/src/merchant-model.ts` (row **labels** only). Updated expected text in existing lens/voice tests. Added `g2-app/tests/m10-lens-screens.test.ts`.
**Unchanged:** `lens-view-model.ts`, `companion-mirror.ts`, `merchant-nav.ts`, every frozen file, the backend, `index.html`, `main.ts`. See G-11 and G-12.

---

## 1. What did not change (behaviour freeze, docs/77 §2.5)

- **Rows, focus and commands.** The new test records, for 83 frames, the row IDs in order, the focused row and every command sent so far (type list plus an FNV-1a digest of the JSON). It compares them with the values recorded at `0a152f2` **before** any text change (`PRE_M10_PARITY` in `tests/m10-lens-screens.test.ts`). All 83 match.
- **Confirm card.** It still opens with **`[Discard]` focused**. Focus clamps, and only Down reaches `[Send Request]`. The same assertions as before pass in `m7b-merchant-navigation` and in the frozen `m7b-safety.property` and `m8-voice-safety.property` suites.
- **Layout and transport.** The SDK container layout (three text containers, coordinates, `isEventCapture`), the confirm-card border style, transport, timers, gesture handling and gates are untouched. No file outside the two formatter/model files changed in `src/`.
- **Public API.** The public `MerchantApp` API, `renderCompanionMirror` and every `merchant-model.ts` export imported by `main.ts` are unchanged. That includes `silenceLine` and `voiceGate`, whose text is also unchanged. `merchant-lens.ts` gains two exports, `envTag` and `countdownLabel`.
- **Safety copy.** The `CONFIRM_BLOCKED` card text and the guard screens are unchanged. Their text is asserted by the frozen `m7b-safety.property` test. Only their row labels moved to the shared vocabulary.

## 2. Budgets (unchanged)

| Region | Lines | Chars per line | Bytes |
|---|---|---|---|
| status (container 1) | 1 | 28 | 120 |
| primary (container 2) | 2 | 28; 34 for a handle-only line (`> @handle`) | 220 |
| footer (container 3) | 2 | 28 | 220 |

- **Characters:** printable ASCII only. Nothing is truncated: a line is picked from explicit candidates, longest first, and a miss is recorded as a violation.
- **Results:** zero violations across:
  - all 83 tour frames;
  - a stress sweep of 336 Home and System Status renders (8 names from 1 to 64 characters, including non-ASCII; 7 totals up to `999999999.999999999 GRAM`; SIM and TESTNET; 0, 1 and 12 problems);
  - every existing sweep (the M8C random answer/clarify sweep, the M7B/M8 property tests).

## 3. Label changes

### 3.1 Navigation vocabulary (row labels, `merchant-model.ts`)

| Before | After | Where |
|---|---|---|
| `< Back Home` | `< Home` | every screen |
| `Go to + New Charge` | `+ New Charge` (same as Home and Queue) | Ask Till |
| `Discard Draft (Safe)` | `Discard` | confirm card |
| `Keep Order (Safe)` | `Keep Order` | cancel card |
| `Done -> Home` | `< Home` | paid (empty queue) |
| `Retry Handshake` | `Retry Connection` (same as the other guards) | boot |
| `< Back to Presets` / `< Back to List` / `< Back to Queue` | `< Back` | custom amount / order detail |
| `Cancel` | `Cancel Voice` (same as Listening) | Ask Till starting / thinking |
| `Answer (read only)` / `Payments (read only)` | `Page n/N` (the page footer replaces it, §3.3) | Ask Till answer |
| `+N more: companion` / `More: see companion` | `+N more on phone` / `More on phone` | customer list |

Kept as is: `[Ask Till]`, `[+ New Charge]`, `[Prepare Draft ->]`, `[Send Request]` (`[Sending...]` / `[Retry Send]` while in flight), `[Speak Again]`, `[Start Listening]`, `[Stop Listening]`, `[Use in New Charge ->]`, `[Use Customer ->]`, `[Select Customer]`, `[< Back]`.

### 3.2 Screen text (`merchant-lens.ts`)

- **Environment tag:** `MOCK` → `SIM` (mock payments), `TESTNET`, and `ENV?` when unknown (was `MODE?`).
- **Home status:** `[TILL] <NAME> | READY` → `<NAME> | <ENV> | <today total>`.
  - The name is word-snapped and kept only with at least 8 characters, or the whole name.
  - Fallbacks, in order: the compact total (`4.5G`); then `<NAME> | <ENV>`; then the name-less form `[TILL] <ENV> | TODAY <total>`.
  - An alert or a paused watcher takes the total's place: `<NAME> | SIM | !1 ALERT` or `[TILL] SIM | ! WATCHER ERROR`.
- **Home primary (normal state):**
  - Line 1: `TODAY <total> | <n> PAID`, or `NO SALES YET TODAY`.
  - Line 2 (pending): `1 PENDING | <amount> <m:ss>`, `<n> PENDING | SEE ACTIVE QUEUE`, or `0 PENDING | READY TO CHARGE`.
  - Underpaid: `REMAINING <x> GRAM` (was the `0.5 / 1.5 GRAM` ratio).
  - Alert and watcher variants are unchanged.
- **Ask Till status (one grammar):**

  | State | Before | After |
  |---|---|---|
  | Ready | `ASK TILL \| READY` (or `VOICE CHARGE \| READY` on a pre-assistant backend) | `ASK TILL \| READY` |
  | Voice off | `VOICE CHARGE \| MIC: GATED` | `ASK TILL \| VOICE OFF` |
  | Starting | `LISTENING \| STARTING...` | `ASK TILL \| STARTING` |
  | Listening | `* LISTENING \| 30s MAX` / `\| LIVE` | `* ASK TILL \| LISTENING` |
  | Thinking | `PROCESSING \| RESOLVING` | `ASK TILL \| THINKING` |
  | Answer | `TODAY` (title alone) | `ASK TILL \| TODAY` |
  | Clarify | `ASK TILL \| CLARIFY`, `PICK CUSTOMER (1/4) \| 2G` | `ASK TILL \| CHECK`, `ASK TILL \| CHECK (1/4) 2G` |
  | Proposal | `VOICE \| SET BOTH`, `VOICE UPDATED \| AMOUNT`, `VOICE PARTIAL \| NO CUSTOMER` | `ASK TILL \| SET BOTH`, `ASK TILL \| NEW AMOUNT`, `ASK TILL \| NO CUSTOMER` |
  | Refused | `VOICE REFUSED \| CURRENCY` | `ASK TILL \| REFUSED CURRENCY` |
  | Error | `! VOICE UNAVAILABLE` | `! ASK TILL \| UNAVAILABLE` |

  - A simulated run puts `SIM` inside the state, for example `* ASK TILL | SIM LISTENING`.
  - The answer item page keeps `ASK TILL | LIST n/N`.
- **Thinking primary:** `Heard: ...<tail>` / `Mic closed | thinking...`. With no transcript it is `Mic closed` / `Thinking...`. The footer no longer says `Resolving voice proposal...`.
- **Answer page footer:** `Page n/N | read only`, then `Down: more`, or the next row (`Down: [Speak Again]`, or `Down: [+ New Charge]` for a simulated run). An answer item with a 32-character handle renders as a handle-only line.
- **Customer list:** the empty state is `NO CUSTOMERS YET` / `Share invite link on phone`. The overflow line is `+N more on phone`, with N from `rosterOverflow()`.
- **Confirm card:**
  - Status: `CONFIRM CHARGE | DFT:xxxx` → `CONFIRM | GRAM ON SIM` (or `ON TESTNET`).
  - With `[Send Request]` focused, the footer says `Tap: send | Up: [Discard]`.
- **Waiting (queue):**
  - The countdown is `m:ss` (`9:40`), not `580s`.
  - Primary line 1: `DUE 0.5 GRAM` while pending, `DUE 10 OF 19.999999999 GRAM` when underpaid. It was the `0 / 0.5 GRAM` ratio.
- **Paid:** status `[OK] PAID | <ref> | <ENV>`; primary line 1 `PAID <amount>`.
- **System Status page 1:**
  - Status: `SYSTEM STATUS | <ENV> | P1/2`, with a `!` prefix when the watcher is unhealthy.
  - Primary: the merchant name, then `CONNECTED | WATCHER: <state>` (was `PAIRED | ...`).
  - Footer line 2: `VOICE: READY|GATED|OFF | <n> PROBLEMS`.
- **`merchantNameTag`:** a cut that ends exactly on a word boundary keeps the last word. `NOOR BAKERY` at 11 characters was returned as `NOOR`. See G-6.

## 4. Deviations

- **G-1 Separator glyph.** The header grammar uses ASCII `|`, not `·`. The lens accepts printable ASCII only (`auditLensRegion` rejects anything else), and `ASK TILL | READY` already existed.
- **G-2 Asset/network line on the status row.** The bordered confirm card has exactly two primary lines (amount, then the handle-only customer line). The footer holds `[Discard]` / `Down: [Send Request]`. So the asset/network line is the dim status row, `CONFIRM | GRAM ON SIM`. Brightness gives the amount → customer → asset/network hierarchy. The 4-character `DFT:` draft tag is dropped from the charge card only. The blocked card keeps it, because its text is frozen.
- **G-3 Pagination wording.** The last-page hint reads `Down: [Speak Again]`, with brackets, like every other `Down:` hint. The page footer keeps one `read only` (`Page 1/3 | read only`) so a seller knows a Click does nothing. The duplicated pair of labels is gone.
- **G-4 Alerts outrank the summary.** On Home, an underpaid order, a payment problem or a paused watcher replaces today's figure on the status line and the summary in primary, as before M10. The summary returns when the alert clears. Today's total stays on Today Summary.
- **G-5 Name versus figure.** The header prefers a readable `GRAM` figure over the full name (`MERCHANT ONE (SIMULATION)` → `MERCHANT | SIM | 4.5 GRAM`). It uses the compact `4.5G` only when the full figure leaves fewer than 8 name characters (TESTNET), and a name-only header when no figure fits. The figure is always in primary.
- **G-6 `merchantNameTag` boundary fix.** This changes visible text only: a name can be one word longer when the cut lands on a space. The existing M9 unit cases are unchanged and pass.
- **G-7 System Status line on footer line 2.** Voice readiness and the problem count replace the `Down: [...]` hint on page 1. The footer's first line still shows the row and its position, and a notice (for example `VOICE -> STATUS`) still wins. Page 2 is unchanged.
- **G-8 Thinking and listening detail.**
  - Thinking shows a one-line `Heard:` tail instead of the two-line transcript, so `Mic closed` is always visible. Before, it was hidden when the transcript filled both lines.
  - The Listening status drops the `30s MAX` / `LIVE` / `NO MIC` qualifiers in favour of the shared grammar. The transcript area and the silence line are unchanged.
- **G-9 Grammar everywhere on Ask Till.**
  - The grammar applies to every Ask Till sub-state, including pre-assistant backends, proposals, refusals and errors.
  - Voice error tags are shortened (`! MIC FORMAT`, `! MIC FAILED`, `! UNAVAILABLE`) so that `! ASK TILL | <tag>` fits.
  - A refusal tag that does not fit (`OVER LIMIT`, `NOTHING HEARD`) falls back to `ASK TILL | REFUSED`. The seller-safe reason stays on the primary line.
- **G-10 "phone" wording.** The customer overflow and empty state say "on phone" (docs/77 §5.4). Existing data placeholders (`Amount: see companion`, `(see companion)`) are unchanged.
- **G-11 `lens-view-model.ts` and `companion-mirror.ts` unchanged.**
  - The native lens and the companion mirror both render the `merchant-lens.ts` view model, so mirror parity holds by construction. It is asserted for every frame.
  - The legacy builders in `lens-view-model.ts` feed only `flow-state.ts`'s legacy combined text, which is frozen. They do not feed the merchant lens.
- **G-12 `merchant-nav.ts` unchanged.** Its notices (`Order no longer open`, `VOICE -> HOME`, …) already fit the vocabulary.
- **G-13 Test text updates.**
  - Expected strings in 7 existing test files were updated to the new text. Test titles that quoted old labels were renamed, for example `defaults to [Discard]` and `renders the name-less [TILL] header without a merchant`.
  - No assertion was removed or weakened.
  - One assertion pair changed meaning slightly. The Listening status used to change from `30s MAX` to `LIVE` when text arrived. Both assertions now expect `* ASK TILL | LISTENING`, and the transcript lines are still asserted.

## 5. Verification (from `g2-app/`)

- `npm run typecheck`: passes.
- `npm test`: 26 files passed, 3 skipped (backend integration, by design); **441 passed, 4 skipped**. At `0a152f2` it was 429 passed, 4 skipped; the 12 new tests are in `m10-lens-screens.test.ts`.
- `npm run build`: passes.
- Reproduce the dump:

  ```sh
  cd g2-app && TILL_DUMP_LENS=1 npx vitest run tests/m10-lens-screens.test.ts -t "docs/79 dump"
  ```

  `TILL_DUMP_PARITY=1` prints the row/focus/command parity table.

## 6. Before and after, per screen

Generated from the real `MerchantApp` by `tests/m10-lens-screens.test.ts`: "before" at `0a152f2`, "after" on this branch. `*` marks a changed line. Row IDs and focus are identical in every pair (§1). Frames with no text change are listed as `(unchanged)`. Of 83 frames, 62 changed.

### Guards

```text
# GUARD boot connecting  [BOOT_CONNECTING focus=retry]
          BEFORE (0a152f2)                AFTER (M10)
status    [TILL] CONNECTING...            [TILL] CONNECTING...
primary   CONNECTING TO TILL BACKEND      CONNECTING TO TILL BACKEND
          Opening connection...           Opening connection...
footer  * > [Retry Handshake]             > [Retry Connection]
          2xTap Temple: Exit to OS        2xTap Temple: Exit to OS
# GUARD unpaired  [GUARD_UNPAIRED focus=retry]  (unchanged)
# GUARD auth expired  [GUARD_UNPAIRED focus=retry]  (unchanged)
# GUARD origin blocked  [GUARD_ORIGIN focus=retry]  (unchanged)
# GUARD offline (stale snapshot)  [GUARD_OFFLINE focus=retry]  (unchanged)
```

### Home

```text
# HOME pre-M9 (no merchant) 1 pending  [HOME_DASHBOARD focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MOCK | TODAY: 1 OK       [TILL] SIM | TODAY 0.5 GRAM
primary * WAITING ...2M6R8X 580s          TODAY 0.5 GRAM | 1 PAID
        * 0.5 GRAM                        1 PENDING | 0.5 GRAM 9:40
footer    2/6 > [+ New Charge]            2/6 > [+ New Charge]
          Down: [Active Queue (1)]        Down: [Active Queue (1)]
# HOME merchant, 1 pending, 3 paid  [HOME_DASHBOARD focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MERCHANT ONE | READY     MERCHANT | SIM | 4.5 GRAM
primary * WAITING ...2M6R8X 580s          TODAY 4.5 GRAM | 3 PAID
        * 0.5 GRAM                        1 PENDING | 0.5 GRAM 9:40
footer    2/6 > [+ New Charge]            2/6 > [+ New Charge]
          Down: [Active Queue (1)]        Down: [Active Queue (1)]
# HOME merchant (focus Ask Till)  [HOME_DASHBOARD focus=voice]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MERCHANT ONE | READY     MERCHANT | SIM | 4.5 GRAM
primary * WAITING ...2M6R8X 580s          TODAY 4.5 GRAM | 3 PAID
        * 0.5 GRAM                        1 PENDING | 0.5 GRAM 9:40
footer    1/6 > [Ask Till]                1/6 > [Ask Till]
          Down: [+ New Charge]            Down: [+ New Charge]
# HOME merchant, no sales yet  [HOME_DASHBOARD focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MERCHANT ONE | READY     MERCHANT ONE | SIM | 0 GRAM
primary * READY                           NO SALES YET TODAY
        * No sales yet today              0 PENDING | READY TO CHARGE
footer    2/6 > [+ New Charge]            2/6 > [+ New Charge]
          Down: [Active Queue (0)]        Down: [Active Queue (0)]
# HOME merchant, 0 pending, last sale paid  [HOME_DASHBOARD focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MERCHANT ONE | READY     MERCHANT | SIM | 0.5 GRAM
primary * READY | LAST ...EF4V8M PAID     TODAY 0.5 GRAM | 1 PAID
        * 0.5 GRAM                        0 PENDING | READY TO CHARGE
footer    2/6 > [+ New Charge]            2/6 > [+ New Charge]
          Down: [Active Queue (0)]        Down: [Active Queue (0)]
# HOME merchant, 3 pending  [HOME_DASHBOARD focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MERCHANT ONE | READY     MERCHANT | SIM | 4.5 GRAM
primary * WAITING ...AAAAA1 580s          TODAY 4.5 GRAM | 3 PAID
        * 0.5 GRAM                        3 PENDING | SEE ACTIVE QUEUE
footer    2/6 > [+ New Charge]            2/6 > [+ New Charge]
          Down: [Active Queue (3)]        Down: [Active Queue (3)]
# HOME long merchant name  [HOME_DASHBOARD focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] NOOR BAKERY | READY      NOOR BAKERY | SIM | 4.5 GRAM
primary * WAITING ...2M6R8X 580s          TODAY 4.5 GRAM | 3 PAID
        * 0.5 GRAM                        1 PENDING | 0.5 GRAM 9:40
footer    2/6 > [+ New Charge]            2/6 > [+ New Charge]
          Down: [Active Queue (1)]        Down: [Active Queue (1)]
# HOME long name + large total  [HOME_DASHBOARD focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] NOOR BAKERY | READY      NOOR BAKERY | SIM
primary * WAITING ...2M6R8X 580s          TODAY 123456.789012345 GRAM
        * 0.5 GRAM                        1 PENDING | 0.5 GRAM 9:40
footer    2/6 > [+ New Charge]            2/6 > [+ New Charge]
          Down: [Active Queue (1)]        Down: [Active Queue (1)]
# HOME testnet  [HOME_DASHBOARD focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MERCHANT ONE | READY     MERCHANT | TESTNET | 4.5G
primary * WAITING ...2M6R8X 580s          TODAY 4.5 GRAM | 3 PAID
        * 0.5 GRAM                        1 PENDING | 0.5 GRAM 9:40
footer    2/6 > [+ New Charge]            2/6 > [+ New Charge]
          Down: [Active Queue (1)]        Down: [Active Queue (1)]
# HOME underpaid order  [HOME_DASHBOARD focus=queue]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MERCHANT | !1 ALERT      MERCHANT | SIM | !1 ALERT
primary   ! ...2M6R8X UNDERPAID           ! ...2M6R8X UNDERPAID
        * 0.5 / 1.5 GRAM                  REMAINING 1 GRAM
footer    3/6 > [Active Queue (1)]        3/6 > [Active Queue (1)]
          Down: [History]                 Down: [History]
# HOME payment alert  [HOME_DASHBOARD focus=queue]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MERCHANT | !1 ALERT      MERCHANT | SIM | !1 ALERT
primary   ! UNMATCHED PAYMENT             ! UNMATCHED PAYMENT
          1 GRAM                          1 GRAM
footer    3/6 > [Active Queue (1)]        3/6 > [Active Queue (1)]
          Down: [History]                 Down: [History]
# HOME watcher catching up  [HOME_DASHBOARD focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MERCH | ! CATCHING UP    [TILL] SIM | ! CATCHING UP
primary   CHARGES PAUSED                  CHARGES PAUSED
          Watcher catching up             Watcher catching up
footer    2/6 > [+ New Charge]            2/6 > [+ New Charge]
          Down: [Active Queue (1)]        Down: [Active Queue (1)]
# HOME watcher error  [HOME_DASHBOARD focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * [TILL] MER | ! WATCHER ERROR    [TILL] SIM | ! WATCHER ERROR
primary   CHARGES PAUSED                  CHARGES PAUSED
          Watcher error                   Watcher error
footer    2/6 > [+ New Charge]            2/6 > [+ New Charge]
          Down: [Active Queue (1)]        Down: [Active Queue (1)]
```

### New charge hub

```text
# HUB new charge (pick customer)  [NEW_CHARGE_HUB focus=customer]  (unchanged)
# HUB focus Home  [NEW_CHARGE_HUB focus=home]
          BEFORE (0a152f2)                AFTER (M10)
status    NEW CHARGE | STEP 1 OF 2        NEW CHARGE | STEP 1 OF 2
primary   Customer: server default        Customer: server default
          0.5 GRAM                        0.5 GRAM
footer  * 4/4 > [< Back Home]             4/4 > [< Home]
          Down: [Prepare Draft ->]        Down: [Prepare Draft ->]
# HUB after Use (voice filled)  [NEW_CHARGE_HUB focus=prepare]  (unchanged)
```

### Customer list

```text
# CUSTOMERS roster of 6 (first)  [CUSTOMER_SELECT focus=customer:1001]  (unchanged)
# CUSTOMERS 32-char handle focused  [CUSTOMER_SELECT focus=customer:1007]  (unchanged)
# CUSTOMERS focus Back  [CUSTOMER_SELECT focus=back]  (unchanged)
# CUSTOMERS 25 (20 shown, overflow next)  [CUSTOMER_SELECT focus=customer:2020]
          BEFORE (0a152f2)                AFTER (M10)
status    SELECT CUSTOMER (20/22)         SELECT CUSTOMER (20/22)
primary   > @guest_20                     > @guest_20
        *   +5 more: see companion          +5 more on phone
footer    20/22 > [Select Customer]       20/22 > [Select Customer]
        * Down: [+5 more: companion]      Down: [+5 more on phone]
# CUSTOMERS overflow row focused  [CUSTOMER_SELECT focus=more]
          BEFORE (0a152f2)                AFTER (M10)
status    SELECT CUSTOMER (21/22)         SELECT CUSTOMER (21/22)
primary * > +5 more: see companion        > +5 more on phone
            [< Back]                        [< Back]
footer  * 21/22 > [+5 more: companion]    21/22 > [+5 more on phone]
          Down: [< Back]                  Down: [< Back]
# CUSTOMERS roster of 1  [CUSTOMER_SELECT focus=customer:1001]  (unchanged)
# CUSTOMERS empty roster  [CUSTOMER_SELECT focus=refresh]
          BEFORE (0a152f2)                AFTER (M10)
status    SELECT CUSTOMER | 0 FOUND       SELECT CUSTOMER | 0 FOUND
primary * NO CUSTOMERS JOINED YET         NO CUSTOMERS YET
        * Join via Till Telegram bot      Share invite link on phone
footer    1/2 > [Refresh Snapshot]        1/2 > [Refresh Snapshot]
          Down: [< Back]                  Down: [< Back]
# CUSTOMERS no roster (single customer server)  [CUSTOMER_SELECT focus=server]  (unchanged)
```

### Amount

```text
# AMOUNT presets  [AMOUNT_PRESET focus=preset:500000000]  (unchanged)
# AMOUNT custom editing  [AMOUNT_CUSTOM focus=adjust]  (unchanged)
# AMOUNT custom locked  [AMOUNT_CUSTOM focus=use]  (unchanged)
```

### Confirm card

```text
# CONFIRM 0.5 GRAM @alex (Discard focused)  [CONFIRM_CHARGE focus=discard]
          BEFORE (0a152f2)                AFTER (M10)
status  * CONFIRM CHARGE | DFT:draf       CONFIRM | GRAM ON SIM
primary   0.5 GRAM                        0.5 GRAM
          @alex                           @alex
footer  * 1/2 > [Discard Draft (Safe)]    1/2 > [Discard]
          Down: [Send Request]            Down: [Send Request]
# CONFIRM focus Send Request  [CONFIRM_CHARGE focus=send]
          BEFORE (0a152f2)                AFTER (M10)
status  * CONFIRM CHARGE | DFT:draf       CONFIRM | GRAM ON SIM
primary   0.5 GRAM                        0.5 GRAM
          @alex                           @alex
footer    2/2 > [Send Request]            2/2 > [Send Request]
        * Up: [Discard Draft (Safe)]      Tap: send | Up: [Discard]
# CONFIRM sending  [CONFIRM_CHARGE focus=send]
          BEFORE (0a152f2)                AFTER (M10)
status  * CONFIRM CHARGE | DFT:draf       CONFIRM | GRAM ON SIM
primary   0.5 GRAM                        0.5 GRAM
          @alex                           @alex
footer    2/2 > [Sending...]              2/2 > [Sending...]
          Waiting for server...           Waiting for server...
# CONFIRM no reply (retry)  [CONFIRM_CHARGE focus=send]
          BEFORE (0a152f2)                AFTER (M10)
status  * CONFIRM CHARGE | DFT:draf       CONFIRM | GRAM ON SIM
primary   0.5 GRAM                        0.5 GRAM
          @alex                           @alex
footer    2/2 > [Retry Send]              2/2 > [Retry Send]
          No reply: retry same draft      No reply: retry same draft
# CONFIRM 10 GRAM + 32-char handle  [CONFIRM_CHARGE focus=discard]
          BEFORE (0a152f2)                AFTER (M10)
status  * CONFIRM CHARGE | DFT:draf       CONFIRM | GRAM ON SIM
primary   10 GRAM                         10 GRAM
          @merchant_vip_customer_dubai_2026  @merchant_vip_customer_dubai_2026
footer  * 1/2 > [Discard Draft (Safe)]    1/2 > [Discard]
          Down: [Send Request]            Down: [Send Request]
# CONFIRM 10 GRAM + 32-char handle (Send)  [CONFIRM_CHARGE focus=send]
          BEFORE (0a152f2)                AFTER (M10)
status  * CONFIRM CHARGE | DFT:draf       CONFIRM | GRAM ON SIM
primary   10 GRAM                         10 GRAM
          @merchant_vip_customer_dubai_2026  @merchant_vip_customer_dubai_2026
footer    2/2 > [Send Request]            2/2 > [Send Request]
        * Up: [Discard Draft (Safe)]      Tap: send | Up: [Discard]
# CONFIRM testnet  [CONFIRM_CHARGE focus=discard]
          BEFORE (0a152f2)                AFTER (M10)
status  * CONFIRM CHARGE | DFT:draf       CONFIRM | GRAM ON TESTNET
primary   0.5 GRAM                        0.5 GRAM
          @alex                           @alex
footer  * 1/2 > [Discard Draft (Safe)]    1/2 > [Discard]
          Down: [Send Request]            Down: [Send Request]
# CONFIRM BLOCKED terms differ  [CONFIRM_BLOCKED focus=reprepare]  (unchanged)
```

### Waiting / cancel

```text
# QUEUE waiting 1/1  [ACTIVE_ORDER_QUEUE focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * WAITING 1/1 | ...2M6R8X 580s    WAITING 1/1 | ...2M6R8X 9:40
primary * 0 / 0.5 GRAM                    DUE 0.5 GRAM
          @alex                           @alex
footer    1/4 > [+ New Charge]            1/4 > [+ New Charge]
          Down: [Cancel ...2M6R8X]        Down: [Cancel ...2M6R8X]
# CANCEL card (Keep focused)  [CANCEL_CONFIRM focus=keep]
          BEFORE (0a152f2)                AFTER (M10)
status    CANCEL ...2M6R8X?               CANCEL ...2M6R8X?
primary   0.5 GRAM                        0.5 GRAM
          @alex                           @alex
footer  * 1/2 > [Keep Order (Safe)]       1/2 > [Keep Order]
          Down: [Cancel ...2M6R8X]        Down: [Cancel ...2M6R8X]
# QUEUE underpaid 19.999999999 + 32-char handle  [ACTIVE_ORDER_QUEUE focus=inspect]
          BEFORE (0a152f2)                AFTER (M10)
status    ! UNDERPAID 1/2 | ...2M6R8X     ! UNDERPAID 1/2 | ...2M6R8X
primary * Due 10 GRAM                     DUE 10 OF 19.999999999 GRAM
          @merchant_vip_customer_dubai_2026  @merchant_vip_customer_dubai_2026
footer    1/5 > [Inspect ...2M6R8X]       1/5 > [Inspect ...2M6R8X]
          Down: [Cancel ...2M6R8X]        Down: [Cancel ...2M6R8X]
# QUEUE next order 2/2  [ACTIVE_ORDER_QUEUE focus=next]
          BEFORE (0a152f2)                AFTER (M10)
status  * WAITING 2/2 | ...BBBBB2 580s    WAITING 2/2 | ...BBBBB2 9:40
primary * 0 / 0.5 GRAM                    DUE 0.5 GRAM
          @alex                           @alex
footer    4/5 > [Next (1/2)]              4/5 > [Next (1/2)]
        * Down: [< Back Home]             Down: [< Home]
# QUEUE empty  [ACTIVE_ORDER_QUEUE focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status    ACTIVE QUEUE | 0 OPEN           ACTIVE QUEUE | 0 OPEN
primary   NO OPEN ORDERS                  NO OPEN ORDERS
          All clear                       All clear
footer    1/2 > [+ New Charge]            1/2 > [+ New Charge]
        * Down: [< Back Home]             Down: [< Home]
```

### Paid

```text
# PAID 0.5 GRAM @alex  [PAID_CELEBRATION focus=done]
          BEFORE (0a152f2)                AFTER (M10)
status  * [OK] PAID | ...2M6R8X           [OK] PAID | ...2M6R8X | SIM
primary * 0.5 GRAM                        PAID 0.5 GRAM
          @alex                           @alex
footer  * 1/2 > [Done -> Home]            1/2 > [< Home]
          Down: [+ New Charge]            Down: [+ New Charge]
# PAID 19.999999999 + 32-char handle (more open)  [PAID_CELEBRATION focus=done]
          BEFORE (0a152f2)                AFTER (M10)
status  * [OK] PAID | ...2M6R8X           [OK] PAID | ...2M6R8X | SIM
primary * 19.999999999 GRAM               PAID 19.999999999 GRAM
          @merchant_vip_customer_dubai_2026  @merchant_vip_customer_dubai_2026
footer    1/2 > [Next Open Order]         1/2 > [Next Open Order]
          Down: [+ New Charge]            Down: [+ New Charge]
```

### History

```text
# HISTORY list  [HISTORY_LIST focus=order:TILL-7F3K9Q2M6R8X]  (unchanged)
# HISTORY detail P1  [HISTORY_DETAIL focus=page]  (unchanged)
# HISTORY detail P2  [HISTORY_DETAIL focus=page]  (unchanged)
```

### Today summary

```text
# TODAY summary  [DAILY_SUMMARY focus=orders]  (unchanged)
```

### System Status

```text
# STATUS P1 healthy  [SETTINGS_STATUS focus=page]
          BEFORE (0a152f2)                AFTER (M10)
status  * SYSTEM STATUS | P1/2            SYSTEM STATUS | SIM | P1/2
primary   MERCHANT ONE (SIMULATION)       MERCHANT ONE (SIMULATION)
        * PAIRED | WATCHER: HEALTHY       CONNECTED | WATCHER: HEALTHY
footer    1/3 > [Page 2: Gates]           1/3 > [Page 2: Gates]
        * Down: [Request Snapshot]        VOICE: READY | 0 PROBLEMS
# STATUS P2 gates  [SETTINGS_STATUS focus=page]  (unchanged)
# STATUS P1 watcher error + 1 problem  [SETTINGS_STATUS focus=sync]
          BEFORE (0a152f2)                AFTER (M10)
status  * ! WATCHER ERROR | P1/2          ! SYSTEM STATUS | SIM | P1/2
primary   MERCHANT ONE (SIMULATION)       MERCHANT ONE (SIMULATION)
        * PAIRED | WATCHER: ERROR         CONNECTED | WATCHER: ERROR
footer    2/3 > [Request Snapshot]        2/3 > [Request Snapshot]
        * Down: [< Back Home]             VOICE: READY | 1 PROBLEM
# STATUS P1 testnet + long name  [SETTINGS_STATUS focus=page]
          BEFORE (0a152f2)                AFTER (M10)
status  * SYSTEM STATUS | P1/2            STATUS | TESTNET | P1/2
primary   NOOR BAKERY (SIMULATION)        NOOR BAKERY (SIMULATION)
        * PAIRED | WATCHER: HEALTHY       CONNECTED | WATCHER: HEALTHY
footer    1/3 > [Page 2: Gates]           1/3 > [Page 2: Gates]
        * Down: [Request Snapshot]        VOICE: READY | 0 PROBLEMS
# STATUS P1 pre-M9 (no merchant, voice off)  [SETTINGS_STATUS focus=page]
          BEFORE (0a152f2)                AFTER (M10)
status  * SYSTEM STATUS | P1/2            SYSTEM STATUS | SIM | P1/2
primary * PAIRED | WATCHER: HEALTHY       CONNECTED | WATCHER: HEALTHY
          Session active                  Session active
footer    1/3 > [Page 2: Gates]           1/3 > [Page 2: Gates]
        * Down: [Request Snapshot]        VOICE: OFF | 0 PROBLEMS
```

### Ask Till

```text
# ASK TILL ready  [VOICE_CHARGE focus=listen]  (unchanged)
# ASK TILL starting  [VOICE_CHARGE focus=cancel]
          BEFORE (0a152f2)                AFTER (M10)
status  * LISTENING | STARTING...         ASK TILL | STARTING
primary   Opening microphone...           Opening microphone...
          Wait for LISTENING prompt       Wait for LISTENING prompt
footer  * 1/2 > [Cancel]                  1/2 > [Cancel Voice]
        * Down: [< Back Home]             Down: [< Home]
# ASK TILL listening (no text yet)  [VOICE_CHARGE focus=stop]
          BEFORE (0a152f2)                AFTER (M10)
status  * * LISTENING | 30s MAX           * ASK TILL | LISTENING
primary   Speak customer and amount       Speak customer and amount
          Example: Johaan 0.3 grams       Example: Johaan 0.3 grams
footer    1/2 > [Stop Listening]          1/2 > [Stop Listening]
          Stops after 0.7s quiet          Stops after 0.7s quiet
# ASK TILL listening (live text)  [VOICE_CHARGE focus=stop]
          BEFORE (0a152f2)                AFTER (M10)
status  * * LISTENING | LIVE              * ASK TILL | LISTENING
primary   how much did I make today       how much did I make today
          Listening... tap to stop        Listening... tap to stop
footer    1/2 > [Stop Listening]          1/2 > [Stop Listening]
          Stops after 0.7s quiet          Stops after 0.7s quiet
# ASK TILL thinking (short transcript)  [VOICE_CHARGE focus=cancel]
          BEFORE (0a152f2)                AFTER (M10)
status  * PROCESSING | RESOLVING          ASK TILL | THINKING
primary * how much did I make today       Heard: ...did I make today
        * Mic closed                      Mic closed | thinking...
footer  * 1/2 > [Cancel]                  1/2 > [Cancel Voice]
        * Resolving voice proposal...     Down: [< Home]
# ASK TILL answer page 1/4  [VOICE_CHARGE focus=page:0]
          BEFORE (0a152f2)                AFTER (M10)
status  * TODAY                           ASK TILL | TODAY
primary   3 sales                         3 sales
          4.5 GRAM                        4.5 GRAM
footer  * 1/7 > [Answer (read only)]      Page 1/4 | read only
        * Down: [Answer (read only)]      Down: more
# ASK TILL answer page 2/4  [VOICE_CHARGE focus=page:1]
          BEFORE (0a152f2)                AFTER (M10)
status  * TODAY                           ASK TILL | TODAY
primary   Best: 2 GRAM                    Best: 2 GRAM
          Newest 12:00                    Newest 12:00
footer  * 2/7 > [Answer (read only)]      Page 2/4 | read only
        * Down: [Payments (read only)]    Down: more
# ASK TILL answer page 3/4 (payments)  [VOICE_CHARGE focus=page:2]
          BEFORE (0a152f2)                AFTER (M10)
status    ASK TILL | LIST 1/2             ASK TILL | LIST 1/2
primary   @alex 1.5 PAID                  @alex 1.5 PAID
          @bob 2 PENDING                  @bob 2 PENDING
footer  * 3/7 > [Payments (read only)]    Page 3/4 | read only
        * Down: [Payments (read only)]    Down: more
# ASK TILL answer page 4/4 (payments, last)  [VOICE_CHARGE focus=page:3]
          BEFORE (0a152f2)                AFTER (M10)
status    ASK TILL | LIST 2/2             ASK TILL | LIST 2/2
primary * Item: see companion             @merchant_vip_customer_dubai_2026
                                        
footer  * 4/7 > [Payments (read only)]    Page 4/4 | read only
          Down: [Speak Again]             Down: [Speak Again]
# ASK TILL answer focus Speak Again  [VOICE_CHARGE focus=again]
          BEFORE (0a152f2)                AFTER (M10)
status  * TODAY                           ASK TILL | TODAY
primary   3 sales                         3 sales
          4.5 GRAM                        4.5 GRAM
footer    5/7 > [Speak Again]             5/7 > [Speak Again]
          Heard: ...did I make today      Heard: ...did I make today
# ASK TILL thinking (long transcript)  [VOICE_CHARGE focus=cancel]
          BEFORE (0a152f2)                AFTER (M10)
status  * PROCESSING | RESOLVING          ASK TILL | THINKING
primary * ...seven tenths of a gram       Heard: ...please thanks
        * for johaan please thanks        Mic closed | thinking...
footer  * 1/2 > [Cancel]                  1/2 > [Cancel Voice]
        * Resolving voice proposal...     Down: [< Home]
# ASK TILL charge proposal  [VOICE_CHARGE focus=use]
          BEFORE (0a152f2)                AFTER (M10)
status  * VOICE | SET BOTH                ASK TILL | SET BOTH
primary   @johaan_jis                     @johaan_jis
          0.7 GRAM                        0.7 GRAM
footer    1/3 > [Use in New Charge ->]    1/3 > [Use in New Charge ->]
          Heard: ...tenths of a gram      Heard: ...tenths of a gram
# ASK TILL partial proposal (no customer)  [VOICE_CHARGE focus=use]
          BEFORE (0a152f2)                AFTER (M10)
status  * VOICE PARTIAL | NO CUSTOMER     ASK TILL | NO CUSTOMER
primary   Customer: not heard             Customer: not heard
          3 GRAM                          3 GRAM
footer    1/3 > [Use in New Charge ->]    1/3 > [Use in New Charge ->]
          Heard: charge three grams       Heard: charge three grams
# ASK TILL ambiguity pick  [VOICE_CHARGE focus=candidate:1003]
          BEFORE (0a152f2)                AFTER (M10)
status  * PICK CUSTOMER (1/5) | 1.5G      ASK TILL | CHECK (1/5) 1.5G
primary   > @maria_coffee_roasters        > @maria_coffee_roasters
            @maria_santos                   @maria_santos
footer    1/5 > [Use Customer ->]         1/5 > [Use Customer ->]
          Amount: 1.5 GRAM                Amount: 1.5 GRAM
# ASK TILL ambiguity focus Home  [VOICE_CHARGE focus=home]
          BEFORE (0a152f2)                AFTER (M10)
status  * PICK CUSTOMER (5/5) | 1.5G      ASK TILL | CHECK (5/5) 1.5G
primary * > [< Back Home]                 > [< Home]
            @maria_coffee_roasters          @maria_coffee_roasters
footer  * 5/5 > [< Back Home]             5/5 > [< Home]
          Down: [Use Customer ->]         Down: [Use Customer ->]
# ASK TILL check (pick list)  [VOICE_CHARGE focus=candidate:1002]
          BEFORE (0a152f2)                AFTER (M10)
status  * PICK CUSTOMER (1/4) | 2G        ASK TILL | CHECK (1/4) 2G
primary   > @bob                          > @bob
            @johaan_jis                     @johaan_jis
footer    1/4 > [Use Customer ->]         1/4 > [Use Customer ->]
          Amount: 2 GRAM                  Amount: 2 GRAM
# ASK TILL check focus Speak Again  [VOICE_CHARGE focus=again]
          BEFORE (0a152f2)                AFTER (M10)
status  * PICK CUSTOMER (3/4) | 2G        ASK TILL | CHECK (3/4) 2G
primary   > [Speak Again]                 > [Speak Again]
        *   [< Back Home]                   [< Home]
footer    3/4 > [Speak Again]             3/4 > [Speak Again]
          Heard: charge sam two grams     Heard: charge sam two grams
# ASK TILL check (question)  [VOICE_CHARGE focus=again]
          BEFORE (0a152f2)                AFTER (M10)
status  * ASK TILL | CLARIFY              ASK TILL | CHECK
primary   Do you want a charge or         Do you want a charge or
          today info?                     today info?
footer    1/2 > [Speak Again]             1/2 > [Speak Again]
          Heard: ...someone something     Heard: ...someone something
# ASK TILL refused (currency)  [VOICE_CHARGE focus=again]
          BEFORE (0a152f2)                AFTER (M10)
status  * VOICE REFUSED | CURRENCY        ASK TILL | REFUSED CURRENCY
primary   Only GRAM charges supported     Only GRAM charges supported
          Heard: ...alex five dollars     Heard: ...alex five dollars
footer    1/3 > [Speak Again]             1/3 > [Speak Again]
          Hub unchanged                   Hub unchanged
# ASK TILL error (service)  [VOICE_CHARGE focus=again]
          BEFORE (0a152f2)                AFTER (M10)
status  * ! VOICE UNAVAILABLE             ! ASK TILL | UNAVAILABLE
primary   Speech service unavailable      Speech service unavailable
          Speak again or use the hub      Speak again or use the hub
footer    1/3 > [Speak Again]             1/3 > [Speak Again]
          Hub unchanged                   Hub unchanged
# ASK TILL SIM starting  [VOICE_CHARGE focus=cancel]
          BEFORE (0a152f2)                AFTER (M10)
status  * SIM VOICE | STARTING...         ASK TILL | SIM STARTING
primary   Simulated run (no mic)          Simulated run (no mic)
          Wait for LISTENING prompt       Wait for LISTENING prompt
footer  * 1/2 > [Cancel]                  1/2 > [Cancel Voice]
        * Down: [< Back Home]             Down: [< Home]
# ASK TILL SIM listening  [VOICE_CHARGE focus=stop]
          BEFORE (0a152f2)                AFTER (M10)
status  * * SIM LISTENING | NO MIC        * ASK TILL | SIM LISTENING
primary   How much did I make today?      How much did I make today?
          Listening... tap to stop        Listening... tap to stop
footer    1/2 > [Stop Listening]          1/2 > [Stop Listening]
          Stops after 0.7s quiet          Stops after 0.7s quiet
# ASK TILL SIM thinking  [VOICE_CHARGE focus=cancel]
          BEFORE (0a152f2)                AFTER (M10)
status  * PROCESSING | SIMULATED          ASK TILL | SIM THINKING
primary * How much did I make today?      Heard: ...did I make today?
        * Mic closed                      Mic closed | thinking...
footer  * 1/2 > [Cancel]                  1/2 > [Cancel Voice]
        * Resolving voice proposal...     Down: [< Home]
# ASK TILL SIM answer (single page)  [VOICE_CHARGE focus=page:0]
          BEFORE (0a152f2)                AFTER (M10)
status  * TODAY                           ASK TILL | TODAY
primary   3 sales                         3 sales
          4.5 GRAM                        4.5 GRAM
footer  * 1/3 > [Answer (read only)]      Page 1/1 | read only
        * Down: [Go to + New Charge]      Down: [+ New Charge]
# ASK TILL ready (pre-assistant backend)  [VOICE_CHARGE focus=listen]
          BEFORE (0a152f2)                AFTER (M10)
status  * VOICE CHARGE | READY            ASK TILL | READY
primary   Tap to speak a charge           Tap to speak a charge
          Say customer and GRAM amt       Say customer and GRAM amt
footer    1/3 > [Start Listening]         1/3 > [Start Listening]
        * Down: [Go to + New Charge]      Down: [+ New Charge]
# ASK TILL not configured (pre-M8 backend)  [VOICE_CHARGE focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * VOICE CHARGE | MIC: GATED       ASK TILL | VOICE OFF
primary   Voice not configured            Voice not configured
          Backend has no voice form       Backend has no voice form
footer  * 1/2 > [Go to + New Charge]      1/2 > [+ New Charge]
        * Down: [< Back Home]             Down: [< Home]
# ASK TILL not configured (no kit flag)  [VOICE_CHARGE focus=new]
          BEFORE (0a152f2)                AFTER (M10)
status  * VOICE CHARGE | MIC: GATED       ASK TILL | VOICE OFF
primary   Voice not configured            Voice not configured
          Needs ?voice=sim kit flag       Needs ?voice=sim kit flag
footer  * 1/2 > [Go to + New Charge]      1/2 > [+ New Charge]
        * Down: [< Back Home]             Down: [< Home]
```

## 7. Full after dump (all 83 frames, zero violations)

```text
=== GUARD boot connecting [BOOT_CONNECTING / focus=retry / rows=retry]
+------------------------------------+
| [TILL] CONNECTING...               | (20)
+------------------------------------+
| CONNECTING TO TILL BACKEND         | (26)
| Opening connection...              | (21)
+------------------------------------+
| > [Retry Connection]               | (20)
| 2xTap Temple: Exit to OS           | (24)
+------------------------------------+
violations: none

=== GUARD unpaired [GUARD_UNPAIRED / focus=retry / rows=retry]
+------------------------------------+
| ! UNPAIRED                         | (10)
+------------------------------------+
| NOT PAIRED                         | (10)
| Pair in companion app              | (21)
+------------------------------------+
| > [Retry Connection]               | (20)
| 2xTap Temple: Exit to OS           | (24)
+------------------------------------+
violations: none

=== GUARD auth expired [GUARD_UNPAIRED / focus=retry / rows=retry]
+------------------------------------+
| ! UNPAIRED | CODE 4401             | (22)
+------------------------------------+
| NOT PAIRED OR AUTH EXPIRED         | (26)
| Re-pair in companion app           | (24)
+------------------------------------+
| > [Retry Connection]               | (20)
| 2xTap Temple: Exit to OS           | (24)
+------------------------------------+
violations: none

=== GUARD origin blocked [GUARD_ORIGIN / focus=retry / rows=retry]
+------------------------------------+
| ! ORIGIN BLOCKED | CODE 4403       | (28)
+------------------------------------+
| WEBVIEW ORIGIN NOT ALLOWED         | (26)
| Check allowed origins cfg          | (25)
+------------------------------------+
| > [Retry Connection]               | (20)
| 2xTap Temple: Exit to OS           | (24)
+------------------------------------+
violations: none

=== GUARD offline (stale snapshot) [GUARD_OFFLINE / focus=retry / rows=retry]
+------------------------------------+
| ! OFFLINE | RECONNECTING           | (24)
+------------------------------------+
| CONNECTION LOST                    | (15)
| Stale: 1 open | try 1              | (21)
+------------------------------------+
| > [Retry Connection]               | (20)
| 2xTap Temple: Exit to OS           | (24)
+------------------------------------+
violations: none

=== HOME pre-M9 (no merchant) 1 pending [HOME_DASHBOARD / focus=new / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| [TILL] SIM | TODAY 0.5 GRAM        | (27)
+------------------------------------+
| TODAY 0.5 GRAM | 1 PAID            | (23)
| 1 PENDING | 0.5 GRAM 9:40          | (25)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (1)]           | (24)
+------------------------------------+
violations: none

=== HOME merchant, 1 pending, 3 paid [HOME_DASHBOARD / focus=new / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| MERCHANT | SIM | 4.5 GRAM          | (25)
+------------------------------------+
| TODAY 4.5 GRAM | 3 PAID            | (23)
| 1 PENDING | 0.5 GRAM 9:40          | (25)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (1)]           | (24)
+------------------------------------+
violations: none

=== HOME merchant (focus Ask Till) [HOME_DASHBOARD / focus=voice / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| MERCHANT | SIM | 4.5 GRAM          | (25)
+------------------------------------+
| TODAY 4.5 GRAM | 3 PAID            | (23)
| 1 PENDING | 0.5 GRAM 9:40          | (25)
+------------------------------------+
| 1/6 > [Ask Till]                   | (16)
| Down: [+ New Charge]               | (20)
+------------------------------------+
violations: none

=== HOME merchant, no sales yet [HOME_DASHBOARD / focus=new / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| MERCHANT ONE | SIM | 0 GRAM        | (27)
+------------------------------------+
| NO SALES YET TODAY                 | (18)
| 0 PENDING | READY TO CHARGE        | (27)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (0)]           | (24)
+------------------------------------+
violations: none

=== HOME merchant, 0 pending, last sale paid [HOME_DASHBOARD / focus=new / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| MERCHANT | SIM | 0.5 GRAM          | (25)
+------------------------------------+
| TODAY 0.5 GRAM | 1 PAID            | (23)
| 0 PENDING | READY TO CHARGE        | (27)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (0)]           | (24)
+------------------------------------+
violations: none

=== HOME merchant, 3 pending [HOME_DASHBOARD / focus=new / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| MERCHANT | SIM | 4.5 GRAM          | (25)
+------------------------------------+
| TODAY 4.5 GRAM | 3 PAID            | (23)
| 3 PENDING | SEE ACTIVE QUEUE       | (28)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (3)]           | (24)
+------------------------------------+
violations: none

=== HOME long merchant name [HOME_DASHBOARD / focus=new / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| NOOR BAKERY | SIM | 4.5 GRAM       | (28)
+------------------------------------+
| TODAY 4.5 GRAM | 3 PAID            | (23)
| 1 PENDING | 0.5 GRAM 9:40          | (25)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (1)]           | (24)
+------------------------------------+
violations: none

=== HOME long name + large total [HOME_DASHBOARD / focus=new / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| NOOR BAKERY | SIM                  | (17)
+------------------------------------+
| TODAY 123456.789012345 GRAM        | (27)
| 1 PENDING | 0.5 GRAM 9:40          | (25)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (1)]           | (24)
+------------------------------------+
violations: none

=== HOME testnet [HOME_DASHBOARD / focus=new / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| MERCHANT | TESTNET | 4.5G          | (25)
+------------------------------------+
| TODAY 4.5 GRAM | 3 PAID            | (23)
| 1 PENDING | 0.5 GRAM 9:40          | (25)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (1)]           | (24)
+------------------------------------+
violations: none

=== HOME underpaid order [HOME_DASHBOARD / focus=queue / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| MERCHANT | SIM | !1 ALERT          | (25)
+------------------------------------+
| ! ...2M6R8X UNDERPAID              | (21)
| REMAINING 1 GRAM                   | (16)
+------------------------------------+
| 3/6 > [Active Queue (1)]           | (24)
| Down: [History]                    | (15)
+------------------------------------+
violations: none

=== HOME payment alert [HOME_DASHBOARD / focus=queue / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| MERCHANT | SIM | !1 ALERT          | (25)
+------------------------------------+
| ! UNMATCHED PAYMENT                | (19)
| 1 GRAM                             | (6)
+------------------------------------+
| 3/6 > [Active Queue (1)]           | (24)
| Down: [History]                    | (15)
+------------------------------------+
violations: none

=== HOME watcher catching up [HOME_DASHBOARD / focus=new / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| [TILL] SIM | ! CATCHING UP         | (26)
+------------------------------------+
| CHARGES PAUSED                     | (14)
| Watcher catching up                | (19)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (1)]           | (24)
+------------------------------------+
violations: none

=== HOME watcher error [HOME_DASHBOARD / focus=new / rows=voice,new,queue,history,summary,status]
+------------------------------------+
| [TILL] SIM | ! WATCHER ERROR       | (28)
+------------------------------------+
| CHARGES PAUSED                     | (14)
| Watcher error                      | (13)
+------------------------------------+
| 2/6 > [+ New Charge]               | (20)
| Down: [Active Queue (1)]           | (24)
+------------------------------------+
violations: none

=== HUB new charge (pick customer) [NEW_CHARGE_HUB / focus=customer / rows=prepare,customer,amount,home]
+------------------------------------+
| NEW CHARGE | STEP 1 OF 2           | (24)
+------------------------------------+
| Customer: server default           | (24)
| 0.5 GRAM                           | (8)
+------------------------------------+
| 2/4 > [Customer]                   | (16)
| Down: [Amount]                     | (14)
+------------------------------------+
violations: none

=== HUB focus Home [NEW_CHARGE_HUB / focus=home / rows=prepare,customer,amount,home]
+------------------------------------+
| NEW CHARGE | STEP 1 OF 2           | (24)
+------------------------------------+
| Customer: server default           | (24)
| 0.5 GRAM                           | (8)
+------------------------------------+
| 4/4 > [< Home]                     | (14)
| Down: [Prepare Draft ->]           | (24)
+------------------------------------+
violations: none

=== CUSTOMERS roster of 6 (first) [CUSTOMER_SELECT / focus=customer:1001 / rows=customer:1001,customer:1002,customer:1003,customer:1005,customer:1006,customer:1007,back]
+------------------------------------+
| SELECT CUSTOMER (1/7)              | (21)
+------------------------------------+
| > @alex                            | (7)
|   @bob                             | (6)
+------------------------------------+
| 1/7 > [Select Customer]            | (23)
| Down: [Select Customer]            | (23)
+------------------------------------+
violations: none

=== CUSTOMERS 32-char handle focused [CUSTOMER_SELECT / focus=customer:1007 / rows=customer:1001,customer:1002,customer:1003,customer:1005,customer:1006,customer:1007,back]
+------------------------------------+
| SELECT CUSTOMER (6/7)              | (21)
+------------------------------------+
| >@merchant_vip_customer_dubai_2026 | (34)
|   [< Back]                         | (10)
+------------------------------------+
| 6/7 > [Select Customer]            | (23)
| Down: [< Back]                     | (14)
+------------------------------------+
violations: none

=== CUSTOMERS focus Back [CUSTOMER_SELECT / focus=back / rows=customer:1001,customer:1002,customer:1003,customer:1005,customer:1006,customer:1007,back]
+------------------------------------+
| SELECT CUSTOMER (7/7)              | (21)
+------------------------------------+
| > [< Back]                         | (10)
|   @alex                            | (7)
+------------------------------------+
| 7/7 > [< Back]                     | (14)
| Down: [Select Customer]            | (23)
+------------------------------------+
violations: none

=== CUSTOMERS 25 (20 shown, overflow next) [CUSTOMER_SELECT / focus=customer:2020 / rows=customer:2001,customer:2002,customer:2003,customer:2004,customer:2005,customer:2006,customer:2007,customer:2008,customer:2009,customer:2010,customer:2011,customer:2012,customer:2013,customer:2014,customer:2015,customer:2016,customer:2017,customer:2018,customer:2019,customer:2020,more,back]
+------------------------------------+
| SELECT CUSTOMER (20/22)            | (23)
+------------------------------------+
| > @guest_20                        | (11)
|   +5 more on phone                 | (18)
+------------------------------------+
| 20/22 > [Select Customer]          | (25)
| Down: [+5 more on phone]           | (24)
+------------------------------------+
violations: none

=== CUSTOMERS overflow row focused [CUSTOMER_SELECT / focus=more / rows=customer:2001,customer:2002,customer:2003,customer:2004,customer:2005,customer:2006,customer:2007,customer:2008,customer:2009,customer:2010,customer:2011,customer:2012,customer:2013,customer:2014,customer:2015,customer:2016,customer:2017,customer:2018,customer:2019,customer:2020,more,back]
+------------------------------------+
| SELECT CUSTOMER (21/22)            | (23)
+------------------------------------+
| > +5 more on phone                 | (18)
|   [< Back]                         | (10)
+------------------------------------+
| 21/22 > [+5 more on phone]         | (26)
| Down: [< Back]                     | (14)
+------------------------------------+
violations: none

=== CUSTOMERS roster of 1 [CUSTOMER_SELECT / focus=customer:1001 / rows=customer:1001,back]
+------------------------------------+
| SELECT CUSTOMER (1/2)              | (21)
+------------------------------------+
| > @alex                            | (7)
|   [< Back]                         | (10)
+------------------------------------+
| 1/2 > [Select Customer]            | (23)
| Down: [< Back]                     | (14)
+------------------------------------+
violations: none

=== CUSTOMERS empty roster [CUSTOMER_SELECT / focus=refresh / rows=refresh,back]
+------------------------------------+
| SELECT CUSTOMER | 0 FOUND          | (25)
+------------------------------------+
| NO CUSTOMERS YET                   | (16)
| Share invite link on phone         | (26)
+------------------------------------+
| 1/2 > [Refresh Snapshot]           | (24)
| Down: [< Back]                     | (14)
+------------------------------------+
violations: none

=== CUSTOMERS no roster (single customer server) [CUSTOMER_SELECT / focus=server / rows=server,back]
+------------------------------------+
| SELECT CUSTOMER | SINGLE           | (24)
+------------------------------------+
| SINGLE CUSTOMER MODE               | (20)
| Server picks the customer          | (25)
+------------------------------------+
| 1/2 > [Use Server Customer]        | (27)
| Down: [< Back]                     | (14)
+------------------------------------+
violations: none

=== AMOUNT presets [AMOUNT_PRESET / focus=preset:500000000 / rows=preset:500000000,preset:1000000000,preset:2000000000,preset:5000000000,preset:10000000000,custom,back]
+------------------------------------+
| SELECT AMOUNT (1/7)                | (19)
+------------------------------------+
| > 0.5 GRAM                         | (10)
|   1 GRAM                           | (8)
+------------------------------------+
| 1/7 > [Select 0.5 GRAM]            | (23)
| Down: [Select 1 GRAM]              | (21)
+------------------------------------+
violations: none

=== AMOUNT custom editing [AMOUNT_CUSTOM / focus=adjust / rows=adjust]
+------------------------------------+
| CUSTOM | STEP 5 GRAM               | (20)
+------------------------------------+
| 0.5 GRAM                           | (8)
| Range: 0.1 to 20 GRAM              | (21)
+------------------------------------+
| Up: 5 | Down: 0.1 GRAM             | (22)
| Click: finer (1 GRAM)              | (21)
+------------------------------------+
violations: none

=== AMOUNT custom locked [AMOUNT_CUSTOM / focus=use / rows=use,edit,back]
+------------------------------------+
| CUSTOM AMOUNT | LOCKED             | (22)
+------------------------------------+
| 0.5 GRAM                           | (8)
| Range: 0.1 to 20 GRAM              | (21)
+------------------------------------+
| 1/3 > [Use 0.5 GRAM]               | (20)
| Down: [Edit Again]                 | (18)
+------------------------------------+
violations: none

=== CONFIRM 0.5 GRAM @alex (Discard focused) [CONFIRM_CHARGE / focus=discard / rows=discard,send]
+------------------------------------+
| CONFIRM | GRAM ON SIM              | (21)
+------------------------------------+
| 0.5 GRAM                           | (8)
| @alex                              | (5)
+------------------------------------+
| 1/2 > [Discard]                    | (15)
| Down: [Send Request]               | (20)
+------------------------------------+
violations: none

=== CONFIRM focus Send Request [CONFIRM_CHARGE / focus=send / rows=discard,send]
+------------------------------------+
| CONFIRM | GRAM ON SIM              | (21)
+------------------------------------+
| 0.5 GRAM                           | (8)
| @alex                              | (5)
+------------------------------------+
| 2/2 > [Send Request]               | (20)
| Tap: send | Up: [Discard]          | (25)
+------------------------------------+
violations: none

=== CONFIRM sending [CONFIRM_CHARGE / focus=send / rows=discard,send]
+------------------------------------+
| CONFIRM | GRAM ON SIM              | (21)
+------------------------------------+
| 0.5 GRAM                           | (8)
| @alex                              | (5)
+------------------------------------+
| 2/2 > [Sending...]                 | (18)
| Waiting for server...              | (21)
+------------------------------------+
violations: none

=== CONFIRM no reply (retry) [CONFIRM_CHARGE / focus=send / rows=discard,send]
+------------------------------------+
| CONFIRM | GRAM ON SIM              | (21)
+------------------------------------+
| 0.5 GRAM                           | (8)
| @alex                              | (5)
+------------------------------------+
| 2/2 > [Retry Send]                 | (18)
| No reply: retry same draft         | (26)
+------------------------------------+
violations: none

=== CONFIRM 10 GRAM + 32-char handle [CONFIRM_CHARGE / focus=discard / rows=discard,send]
+------------------------------------+
| CONFIRM | GRAM ON SIM              | (21)
+------------------------------------+
| 10 GRAM                            | (7)
| @merchant_vip_customer_dubai_2026  | (33)
+------------------------------------+
| 1/2 > [Discard]                    | (15)
| Down: [Send Request]               | (20)
+------------------------------------+
violations: none

=== CONFIRM 10 GRAM + 32-char handle (Send) [CONFIRM_CHARGE / focus=send / rows=discard,send]
+------------------------------------+
| CONFIRM | GRAM ON SIM              | (21)
+------------------------------------+
| 10 GRAM                            | (7)
| @merchant_vip_customer_dubai_2026  | (33)
+------------------------------------+
| 2/2 > [Send Request]               | (20)
| Tap: send | Up: [Discard]          | (25)
+------------------------------------+
violations: none

=== CONFIRM testnet [CONFIRM_CHARGE / focus=discard / rows=discard,send]
+------------------------------------+
| CONFIRM | GRAM ON TESTNET          | (25)
+------------------------------------+
| 0.5 GRAM                           | (8)
| @alex                              | (5)
+------------------------------------+
| 1/2 > [Discard]                    | (15)
| Down: [Send Request]               | (20)
+------------------------------------+
violations: none

=== CONFIRM BLOCKED terms differ [CONFIRM_BLOCKED / focus=reprepare / rows=reprepare,home]
+------------------------------------+
| ! CONFIRM BLOCKED | DFT:draf       | (28)
+------------------------------------+
| SERVER TERMS DIFFER                | (19)
| @bob                               | (4)
+------------------------------------+
| 1/2 > [Re-Prepare Draft]           | (24)
| Picked other customer              | (21)
+------------------------------------+
violations: none

=== QUEUE waiting 1/1 [ACTIVE_ORDER_QUEUE / focus=new / rows=new,cancel,inspect,home]
+------------------------------------+
| WAITING 1/1 | ...2M6R8X 9:40       | (28)
+------------------------------------+
| DUE 0.5 GRAM                       | (12)
| @alex                              | (5)
+------------------------------------+
| 1/4 > [+ New Charge]               | (20)
| Down: [Cancel ...2M6R8X]           | (24)
+------------------------------------+
violations: none

=== CANCEL card (Keep focused) [CANCEL_CONFIRM / focus=keep / rows=keep,cancel]
+------------------------------------+
| CANCEL ...2M6R8X?                  | (17)
+------------------------------------+
| 0.5 GRAM                           | (8)
| @alex                              | (5)
+------------------------------------+
| 1/2 > [Keep Order]                 | (18)
| Down: [Cancel ...2M6R8X]           | (24)
+------------------------------------+
violations: none

=== QUEUE underpaid 19.999999999 + 32-char handle [ACTIVE_ORDER_QUEUE / focus=inspect / rows=inspect,cancel,next,new,home]
+------------------------------------+
| ! UNDERPAID 1/2 | ...2M6R8X        | (27)
+------------------------------------+
| DUE 10 OF 19.999999999 GRAM        | (27)
| @merchant_vip_customer_dubai_2026  | (33)
+------------------------------------+
| 1/5 > [Inspect ...2M6R8X]          | (25)
| Down: [Cancel ...2M6R8X]           | (24)
+------------------------------------+
violations: none

=== QUEUE next order 2/2 [ACTIVE_ORDER_QUEUE / focus=next / rows=new,cancel,inspect,next,home]
+------------------------------------+
| WAITING 2/2 | ...BBBBB2 9:40       | (28)
+------------------------------------+
| DUE 0.5 GRAM                       | (12)
| @alex                              | (5)
+------------------------------------+
| 4/5 > [Next (1/2)]                 | (18)
| Down: [< Home]                     | (14)
+------------------------------------+
violations: none

=== QUEUE empty [ACTIVE_ORDER_QUEUE / focus=new / rows=new,home]
+------------------------------------+
| ACTIVE QUEUE | 0 OPEN              | (21)
+------------------------------------+
| NO OPEN ORDERS                     | (14)
| All clear                          | (9)
+------------------------------------+
| 1/2 > [+ New Charge]               | (20)
| Down: [< Home]                     | (14)
+------------------------------------+
violations: none

=== PAID 0.5 GRAM @alex [PAID_CELEBRATION / focus=done / rows=done,new]
+------------------------------------+
| [OK] PAID | ...2M6R8X | SIM        | (27)
+------------------------------------+
| PAID 0.5 GRAM                      | (13)
| @alex                              | (5)
+------------------------------------+
| 1/2 > [< Home]                     | (14)
| Down: [+ New Charge]               | (20)
+------------------------------------+
violations: none

=== PAID 19.999999999 + 32-char handle (more open) [PAID_CELEBRATION / focus=done / rows=done,new]
+------------------------------------+
| [OK] PAID | ...2M6R8X | SIM        | (27)
+------------------------------------+
| PAID 19.999999999 GRAM             | (22)
| @merchant_vip_customer_dubai_2026  | (33)
+------------------------------------+
| 1/2 > [Next Open Order]            | (23)
| Down: [+ New Charge]               | (20)
+------------------------------------+
violations: none

=== HISTORY list [HISTORY_LIST / focus=order:TILL-7F3K9Q2M6R8X / rows=filter,order:TILL-7F3K9Q2M6R8X,order:TILL-AB2CD3EF4V8M,older,home]
+------------------------------------+
| HISTORY (ALL: 2) (2/5)             | (22)
+------------------------------------+
| ...2M6R8X PENDING 11:59            | (23)
| 0.5 GRAM                           | (8)
+------------------------------------+
| 2/5 > [Inspect ...2M6R8X]          | (25)
| Down: [Inspect ...EF4V8M]          | (25)
+------------------------------------+
violations: none

=== HISTORY detail P1 [HISTORY_DETAIL / focus=page / rows=page,repeat,list,home]
+------------------------------------+
| ...2M6R8X PENDING P1/2             | (22)
+------------------------------------+
| 0 / 0.5 GRAM                       | (12)
| @alex                              | (5)
+------------------------------------+
| 1/4 > [Page 2: Audit Info]         | (26)
| Down: [Repeat Charge]              | (21)
+------------------------------------+
violations: none

=== HISTORY detail P2 [HISTORY_DETAIL / focus=page / rows=page,repeat,list,home]
+------------------------------------+
| TILL-7F3K9Q2M6R8X P2/2             | (22)
+------------------------------------+
| 0.5 GRAM                           | (8)
| Audit: loading...                  | (17)
+------------------------------------+
| 1/4 > [Page 1: Summary]            | (23)
| Down: [Repeat Charge]              | (21)
+------------------------------------+
violations: none

=== TODAY summary [DAILY_SUMMARY / focus=orders / rows=orders,new,home]
+------------------------------------+
| TODAY ASIA/DUBAI 2026-11-26        | (27)
+------------------------------------+
| 4.5 GRAM                           | (8)
| 3 PAID | 0 PROBLEMS                | (19)
+------------------------------------+
| 1/3 > [View Today Orders]          | (25)
| Down: [+ New Charge]               | (20)
+------------------------------------+
violations: none

=== STATUS P1 healthy [SETTINGS_STATUS / focus=page / rows=page,sync,home]
+------------------------------------+
| SYSTEM STATUS | SIM | P1/2         | (26)
+------------------------------------+
| MERCHANT ONE (SIMULATION)          | (25)
| CONNECTED | WATCHER: HEALTHY       | (28)
+------------------------------------+
| 1/3 > [Page 2: Gates]              | (21)
| VOICE: READY | 0 PROBLEMS          | (25)
+------------------------------------+
violations: none

=== STATUS P2 gates [SETTINGS_STATUS / focus=page / rows=page,sync,home]
+------------------------------------+
| DEVICE & GATES | P2/2              | (21)
+------------------------------------+
| SDK 0.0.16 | 576x288 MONO          | (25)
| LP:OFF MENU:OFF MIC:GATED          | (25)
+------------------------------------+
| 1/3 > [Page 1: Status]             | (22)
| Down: [Request Snapshot]           | (24)
+------------------------------------+
violations: none

=== STATUS P1 watcher error + 1 problem [SETTINGS_STATUS / focus=sync / rows=page,sync,home]
+------------------------------------+
| ! SYSTEM STATUS | SIM | P1/2       | (28)
+------------------------------------+
| MERCHANT ONE (SIMULATION)          | (25)
| CONNECTED | WATCHER: ERROR         | (26)
+------------------------------------+
| 2/3 > [Request Snapshot]           | (24)
| VOICE: READY | 1 PROBLEM           | (24)
+------------------------------------+
violations: none

=== STATUS P1 testnet + long name [SETTINGS_STATUS / focus=page / rows=page,sync,home]
+------------------------------------+
| STATUS | TESTNET | P1/2            | (23)
+------------------------------------+
| NOOR BAKERY (SIMULATION)           | (24)
| CONNECTED | WATCHER: HEALTHY       | (28)
+------------------------------------+
| 1/3 > [Page 2: Gates]              | (21)
| VOICE: READY | 0 PROBLEMS          | (25)
+------------------------------------+
violations: none

=== STATUS P1 pre-M9 (no merchant, voice off) [SETTINGS_STATUS / focus=page / rows=page,sync,home]
+------------------------------------+
| SYSTEM STATUS | SIM | P1/2         | (26)
+------------------------------------+
| CONNECTED | WATCHER: HEALTHY       | (28)
| Session active                     | (14)
+------------------------------------+
| 1/3 > [Page 2: Gates]              | (21)
| VOICE: OFF | 0 PROBLEMS            | (23)
+------------------------------------+
violations: none

=== ASK TILL ready [VOICE_CHARGE / focus=listen / rows=listen,new,home]
+------------------------------------+
| ASK TILL | READY                   | (16)
+------------------------------------+
| Ask a charge or today info         | (26)
| E.g. how much did I make?          | (25)
+------------------------------------+
| 1/3 > [Start Listening]            | (23)
| Stops after 0.7s quiet             | (22)
+------------------------------------+
violations: none

=== ASK TILL starting [VOICE_CHARGE / focus=cancel / rows=cancel,home]
+------------------------------------+
| ASK TILL | STARTING                | (19)
+------------------------------------+
| Opening microphone...              | (21)
| Wait for LISTENING prompt          | (25)
+------------------------------------+
| 1/2 > [Cancel Voice]               | (20)
| Down: [< Home]                     | (14)
+------------------------------------+
violations: none

=== ASK TILL listening (no text yet) [VOICE_CHARGE / focus=stop / rows=stop,cancel]
+------------------------------------+
| * ASK TILL | LISTENING             | (22)
+------------------------------------+
| Speak customer and amount          | (25)
| Example: Johaan 0.3 grams          | (25)
+------------------------------------+
| 1/2 > [Stop Listening]             | (22)
| Stops after 0.7s quiet             | (22)
+------------------------------------+
violations: none

=== ASK TILL listening (live text) [VOICE_CHARGE / focus=stop / rows=stop,cancel]
+------------------------------------+
| * ASK TILL | LISTENING             | (22)
+------------------------------------+
| how much did I make today          | (25)
| Listening... tap to stop           | (24)
+------------------------------------+
| 1/2 > [Stop Listening]             | (22)
| Stops after 0.7s quiet             | (22)
+------------------------------------+
violations: none

=== ASK TILL thinking (short transcript) [VOICE_CHARGE / focus=cancel / rows=cancel,home]
+------------------------------------+
| ASK TILL | THINKING                | (19)
+------------------------------------+
| Heard: ...did I make today         | (26)
| Mic closed | thinking...           | (24)
+------------------------------------+
| 1/2 > [Cancel Voice]               | (20)
| Down: [< Home]                     | (14)
+------------------------------------+
violations: none

=== ASK TILL answer page 1/4 [VOICE_CHARGE / focus=page:0 / rows=page:0,page:1,page:2,page:3,again,new,home]
+------------------------------------+
| ASK TILL | TODAY                   | (16)
+------------------------------------+
| 3 sales                            | (7)
| 4.5 GRAM                           | (8)
+------------------------------------+
| Page 1/4 | read only               | (20)
| Down: more                         | (10)
+------------------------------------+
violations: none

=== ASK TILL answer page 2/4 [VOICE_CHARGE / focus=page:1 / rows=page:0,page:1,page:2,page:3,again,new,home]
+------------------------------------+
| ASK TILL | TODAY                   | (16)
+------------------------------------+
| Best: 2 GRAM                       | (12)
| Newest 12:00                       | (12)
+------------------------------------+
| Page 2/4 | read only               | (20)
| Down: more                         | (10)
+------------------------------------+
violations: none

=== ASK TILL answer page 3/4 (payments) [VOICE_CHARGE / focus=page:2 / rows=page:0,page:1,page:2,page:3,again,new,home]
+------------------------------------+
| ASK TILL | LIST 1/2                | (19)
+------------------------------------+
| @alex 1.5 PAID                     | (14)
| @bob 2 PENDING                     | (14)
+------------------------------------+
| Page 3/4 | read only               | (20)
| Down: more                         | (10)
+------------------------------------+
violations: none

=== ASK TILL answer page 4/4 (payments, last) [VOICE_CHARGE / focus=page:3 / rows=page:0,page:1,page:2,page:3,again,new,home]
+------------------------------------+
| ASK TILL | LIST 2/2                | (19)
+------------------------------------+
| @merchant_vip_customer_dubai_2026  | (33)
|                                    | (0)
+------------------------------------+
| Page 4/4 | read only               | (20)
| Down: [Speak Again]                | (19)
+------------------------------------+
violations: none

=== ASK TILL answer focus Speak Again [VOICE_CHARGE / focus=again / rows=page:0,page:1,page:2,page:3,again,new,home]
+------------------------------------+
| ASK TILL | TODAY                   | (16)
+------------------------------------+
| 3 sales                            | (7)
| 4.5 GRAM                           | (8)
+------------------------------------+
| 5/7 > [Speak Again]                | (19)
| Heard: ...did I make today         | (26)
+------------------------------------+
violations: none

=== ASK TILL thinking (long transcript) [VOICE_CHARGE / focus=cancel / rows=cancel,home]
+------------------------------------+
| ASK TILL | THINKING                | (19)
+------------------------------------+
| Heard: ...please thanks            | (23)
| Mic closed | thinking...           | (24)
+------------------------------------+
| 1/2 > [Cancel Voice]               | (20)
| Down: [< Home]                     | (14)
+------------------------------------+
violations: none

=== ASK TILL charge proposal [VOICE_CHARGE / focus=use / rows=use,again,home]
+------------------------------------+
| ASK TILL | SET BOTH                | (19)
+------------------------------------+
| @johaan_jis                        | (11)
| 0.7 GRAM                           | (8)
+------------------------------------+
| 1/3 > [Use in New Charge ->]       | (28)
| Heard: ...tenths of a gram         | (26)
+------------------------------------+
violations: none

=== HUB after Use (voice filled) [NEW_CHARGE_HUB / focus=prepare / rows=prepare,customer,amount,home]
+------------------------------------+
| NEW CHARGE | VOICE FILLED          | (25)
+------------------------------------+
| @johaan_jis                        | (11)
| 0.7 GRAM                           | (8)
+------------------------------------+
| 1/4 > [Prepare Draft ->]           | (24)
| Voice: tap Prepare to check        | (27)
+------------------------------------+
violations: none

=== ASK TILL partial proposal (no customer) [VOICE_CHARGE / focus=use / rows=use,again,home]
+------------------------------------+
| ASK TILL | NO CUSTOMER             | (22)
+------------------------------------+
| Customer: not heard                | (19)
| 3 GRAM                             | (6)
+------------------------------------+
| 1/3 > [Use in New Charge ->]       | (28)
| Heard: charge three grams          | (25)
+------------------------------------+
violations: none

=== ASK TILL ambiguity pick [VOICE_CHARGE / focus=candidate:1003 / rows=candidate:1003,candidate:1006,candidate:1007,again,home]
+------------------------------------+
| ASK TILL | CHECK (1/5) 1.5G        | (27)
+------------------------------------+
| > @maria_coffee_roasters           | (24)
|   @maria_santos                    | (15)
+------------------------------------+
| 1/5 > [Use Customer ->]            | (23)
| Amount: 1.5 GRAM                   | (16)
+------------------------------------+
violations: none

=== ASK TILL ambiguity focus Home [VOICE_CHARGE / focus=home / rows=candidate:1003,candidate:1006,candidate:1007,again,home]
+------------------------------------+
| ASK TILL | CHECK (5/5) 1.5G        | (27)
+------------------------------------+
| > [< Home]                         | (10)
|   @maria_coffee_roasters           | (24)
+------------------------------------+
| 5/5 > [< Home]                     | (14)
| Down: [Use Customer ->]            | (23)
+------------------------------------+
violations: none

=== ASK TILL check (pick list) [VOICE_CHARGE / focus=candidate:1002 / rows=candidate:1002,candidate:1005,again,home]
+------------------------------------+
| ASK TILL | CHECK (1/4) 2G          | (25)
+------------------------------------+
| > @bob                             | (6)
|   @johaan_jis                      | (13)
+------------------------------------+
| 1/4 > [Use Customer ->]            | (23)
| Amount: 2 GRAM                     | (14)
+------------------------------------+
violations: none

=== ASK TILL check focus Speak Again [VOICE_CHARGE / focus=again / rows=candidate:1002,candidate:1005,again,home]
+------------------------------------+
| ASK TILL | CHECK (3/4) 2G          | (25)
+------------------------------------+
| > [Speak Again]                    | (15)
|   [< Home]                         | (10)
+------------------------------------+
| 3/4 > [Speak Again]                | (19)
| Heard: charge sam two grams        | (27)
+------------------------------------+
violations: none

=== ASK TILL check (question) [VOICE_CHARGE / focus=again / rows=again,home]
+------------------------------------+
| ASK TILL | CHECK                   | (16)
+------------------------------------+
| Do you want a charge or            | (23)
| today info?                        | (11)
+------------------------------------+
| 1/2 > [Speak Again]                | (19)
| Heard: ...someone something        | (27)
+------------------------------------+
violations: none

=== ASK TILL refused (currency) [VOICE_CHARGE / focus=again / rows=again,new,home]
+------------------------------------+
| ASK TILL | REFUSED CURRENCY        | (27)
+------------------------------------+
| Only GRAM charges supported        | (27)
| Heard: ...alex five dollars        | (27)
+------------------------------------+
| 1/3 > [Speak Again]                | (19)
| Hub unchanged                      | (13)
+------------------------------------+
violations: none

=== ASK TILL error (service) [VOICE_CHARGE / focus=again / rows=again,new,home]
+------------------------------------+
| ! ASK TILL | UNAVAILABLE           | (24)
+------------------------------------+
| Speech service unavailable         | (26)
| Speak again or use the hub         | (26)
+------------------------------------+
| 1/3 > [Speak Again]                | (19)
| Hub unchanged                      | (13)
+------------------------------------+
violations: none

=== ASK TILL SIM starting [VOICE_CHARGE / focus=cancel / rows=cancel,home]
+------------------------------------+
| ASK TILL | SIM STARTING            | (23)
+------------------------------------+
| Simulated run (no mic)             | (22)
| Wait for LISTENING prompt          | (25)
+------------------------------------+
| 1/2 > [Cancel Voice]               | (20)
| Down: [< Home]                     | (14)
+------------------------------------+
violations: none

=== ASK TILL SIM listening [VOICE_CHARGE / focus=stop / rows=stop,cancel]
+------------------------------------+
| * ASK TILL | SIM LISTENING         | (26)
+------------------------------------+
| How much did I make today?         | (26)
| Listening... tap to stop           | (24)
+------------------------------------+
| 1/2 > [Stop Listening]             | (22)
| Stops after 0.7s quiet             | (22)
+------------------------------------+
violations: none

=== ASK TILL SIM thinking [VOICE_CHARGE / focus=cancel / rows=cancel,home]
+------------------------------------+
| ASK TILL | SIM THINKING            | (23)
+------------------------------------+
| Heard: ...did I make today?        | (27)
| Mic closed | thinking...           | (24)
+------------------------------------+
| 1/2 > [Cancel Voice]               | (20)
| Down: [< Home]                     | (14)
+------------------------------------+
violations: none

=== ASK TILL SIM answer (single page) [VOICE_CHARGE / focus=page:0 / rows=page:0,new,home]
+------------------------------------+
| ASK TILL | TODAY                   | (16)
+------------------------------------+
| 3 sales                            | (7)
| 4.5 GRAM                           | (8)
+------------------------------------+
| Page 1/1 | read only               | (20)
| Down: [+ New Charge]               | (20)
+------------------------------------+
violations: none

=== ASK TILL ready (pre-assistant backend) [VOICE_CHARGE / focus=listen / rows=listen,new,home]
+------------------------------------+
| ASK TILL | READY                   | (16)
+------------------------------------+
| Tap to speak a charge              | (21)
| Say customer and GRAM amt          | (25)
+------------------------------------+
| 1/3 > [Start Listening]            | (23)
| Down: [+ New Charge]               | (20)
+------------------------------------+
violations: none

=== ASK TILL not configured (pre-M8 backend) [VOICE_CHARGE / focus=new / rows=new,home]
+------------------------------------+
| ASK TILL | VOICE OFF               | (20)
+------------------------------------+
| Voice not configured               | (20)
| Backend has no voice form          | (25)
+------------------------------------+
| 1/2 > [+ New Charge]               | (20)
| Down: [< Home]                     | (14)
+------------------------------------+
violations: none

=== ASK TILL not configured (no kit flag) [VOICE_CHARGE / focus=new / rows=new,home]
+------------------------------------+
| ASK TILL | VOICE OFF               | (20)
+------------------------------------+
| Voice not configured               | (20)
| Needs ?voice=sim kit flag          | (25)
+------------------------------------+
| 1/2 > [+ New Charge]               | (20)
| Down: [< Home]                     | (14)
+------------------------------------+
violations: none
```

---

## 8. Phase 2: glasses-first (docs/77 §5.9)

**Branch:** `m10/glasses2` from `f110bc2`. Local commit only; not pushed or merged.

**Changed source:**
- `g2-app/src/merchant-lens.ts`: payment and Ask Till text, the Telegram state, and the motion decoration.
- `g2-app/src/merchant-nav.ts`: the motion state only (§8.4).

**Unchanged:** `lens-view-model.ts`, `companion-mirror.ts`, `merchant-model.ts` (no row, label, focus or command change was needed), every frozen file (`flow-state.ts`, `sdk-bridge.ts`, …), `backend/**`, `index.html`, `main.ts`, the package files.

**New tests:**
- `tests/m10-lens-motion.test.ts`: 20 tests.
- `tests/m10-lens-telegram.test.ts`: 14 tests.

**Updated expected text** (5 files): `m10-lens-screens`, `m7b-merchant-navigation`, `m7c-capability`, `m7c-closeout`, `m8c-ask-till`. Details in G2-9.

### 8.1 What did not change

- **The phase-1 parity table.** The 83-frame table (`PRE_M10_PARITY`: row IDs, row order, focus, and the command digest per frame) passes **unedited**. In `m10-lens-screens.test.ts` only expected text changed: 2 lines.
- **Frozen property tests.** `m7b-safety.property` and `m8-voice-safety.property` pass unedited. So do the frozen `CONFIRM_BLOCKED` text, the offline guard text, and the queue status that keeps the ref.
- **Rows, focus and commands under Telegram fields.** Telegram fields never change rows, focus or commands. `m10-lens-telegram` › "Telegram fields never change rows, focus or commands" checks this for every state. In both dumps below, every frame's `[screen / focus / rows]` is identical before and after.
- **Rows, focus and commands under motion.** Motion never changes rows, focus or commands either. `m10-lens-motion` › "behaviour parity" runs a full charge twice, with motion on and off, and gestures between frames: Prepare, the card, Up/Down, Send, created, Cancel card, Keep, paid, and the 4 s return. The screen/focus/rows sequence and every sent command are identical.
- **Public API.** The public `MerchantApp` API, `renderCompanionMirror`, and every `merchant-model.ts` export are unchanged. `merchant-lens.ts` adds these exports: `orderWord`, `telegramRequestState`, `TelegramRequestState`, `MerchantMotionKind`, `MerchantMotionFrame`, `MERCHANT_MOTION_STEPS_MS`, `MERCHANT_MOTION_SCREEN`, `accentHeroLine`. `MerchantLensInput` gains an optional `motion` field.
- **Budgets.** Budgets are unchanged: status 1×28, primary 2×28 (34 for a handle-only line), footer 2×28, printable ASCII only. There are zero violations in all 83 tour frames, the 21 phase-2 dump frames, and a 288-render Telegram sweep. The sweep covers 6 Telegram states × 3 handles × 4 amounts × 4 screens: queue, paid, waiting detail and paid detail.

### 8.2 Payment and Ask Till polish (second pass)

**One order vocabulary on the lens: `orderWord`.**

| Order state | Lens word |
|---|---|
| pending | `WAITING` |
| underpaid | `UNDERPAID` |
| paid | `PAID` |
| expired, or an open order whose expiry passed on the local clock | `EXPIRED` |
| cancelled | `CANCELLED` |

Home counts keep the noun: `1 PENDING`. Ask Till order items use the same words: `pending` reads `WAITING`.

**One hero line per order** (primary line 1): the state and the amount first.

| State | Hero line |
|---|---|
| WAITING | `DUE 0.5 GRAM` |
| UNDERPAID | `DUE 1 OF 1.5 GRAM` |
| PAID | `PAID 0.5 GRAM`; an overpayment adds the exact extra: `PAID 0.5 GRAM +0.1 EXTRA` |
| EXPIRED | `UNPAID 0.5 GRAM`, or `GOT 0.5 OF 1.5 GRAM` after a partial payment |
| CANCELLED | `CANCELLED 0.5 GRAM`, or `GOT x OF y GRAM` |

The same line serves the queue, the paid screen and order detail page 1. On a history row it is `<STATE> <amount>`. The second line carries the order's identity: the customer with the Telegram state (§8.3) on order screens, and `<ref> <time> @customer` on history rows.

**One footer grammar.**
- Line 1 is always `i/N > [Focused Row]`.
- Line 2, in priority order:
  1. a notice;
  2. an in-flight state (`Waiting for server...`);
  3. on a card's deliberate action, what the tap does: `Tap: send | Up: [Discard]` on the confirm card, and now `Tap: cancel order` on the cancel card;
  4. otherwise the next row, `Down: [..]`, or `Up: [..]` at a clamped end.
- Read-only answer pages keep `Page n/N | read only`. Ask Till item pages no longer carry a second page counter on the status row (§8.2 frames).

**Companion pointers replaced on day-to-day screens:**

| Where | Before | After |
|---|---|---|
| Empty queue with alerts | `1 alert(s): see companion` | `1 ALERT: SEE HOME` |
| Home alert fallback (an alert with no amount) | `N alert(s): see companion` | `N ALERTS OPEN` |
| Detail page 2, audit unavailable | `Audit: see companion` | `Audit: not available` |
| Cancel card that cannot render the customer | `Cancel via companion only` | `Cannot cancel: let it expire` (the companion has no cancel control, docs/77 §2.2) |

**Before / after, phase-1 tour.** Generated by `tests/m10-lens-screens.test.ts` at `f110bc2` and on this branch. 4 of 83 frames changed; the phase-1 fixtures carry no Telegram fields, so the Telegram lines appear only in the phase-2 dump below.

```text
# HISTORY list [HISTORY_LIST / focus=order:TILL-7F3K9Q2M6R8X / rows=filter,order:TILL-7F3K9Q2M6R8X,order:TILL-AB2CD3EF4V8M,older,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    HISTORY (ALL: 2) (2/5)              HISTORY (ALL: 2) (2/5)
primary * ...2M6R8X PENDING 11:59             WAITING 0.5 GRAM
        * 0.5 GRAM                            ...2M6R8X 11:59 @alex
footer    2/5 > [Inspect ...2M6R8X]           2/5 > [Inspect ...2M6R8X]
          Down: [Inspect ...EF4V8M]           Down: [Inspect ...EF4V8M]
# HISTORY detail P1 [HISTORY_DETAIL / focus=page / rows=page,repeat,list,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status  * ...2M6R8X PENDING P1/2              ...2M6R8X WAITING P1/2
primary * 0 / 0.5 GRAM                        DUE 0.5 GRAM
          @alex                               @alex
footer    1/4 > [Page 2: Audit Info]          1/4 > [Page 2: Audit Info]
          Down: [Repeat Charge]               Down: [Repeat Charge]
# ASK TILL answer page 3/4 (payments) [VOICE_CHARGE / focus=page:2 / rows=page:0,page:1,page:2,page:3,again,new,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status  * ASK TILL | LIST 1/2                 ASK TILL | TODAY | ORDERS
primary * @alex 1.5 PAID                      @alex 1.5 GRAM PAID
        * @bob 2 PENDING                      @bob 2 GRAM WAITING
footer    Page 3/4 | read only                Page 3/4 | read only
          Down: more                          Down: more
# ASK TILL answer page 4/4 (payments, last) [VOICE_CHARGE / focus=page:3 / rows=page:0,page:1,page:2,page:3,again,new,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status  * ASK TILL | LIST 2/2                 ASK TILL | TODAY | ORDERS
primary   @merchant_vip_customer_dubai_2026   @merchant_vip_customer_dubai_2026
        *                                     19.999999999 GRAM WAITING
footer    Page 4/4 | read only                Page 4/4 | read only
          Down: [Speak Again]                 Down: [Speak Again]
```

**Before / after, phase-2 dump.** Generated by `tests/m10-lens-telegram.test.ts` (`TILL_DUMP_LENS=1 npx vitest run tests/m10-lens-telegram.test.ts -t "phase-2 dump"`). The "before" column is the same script run against `f110bc2`. All 21 frames have zero violations, and rows/focus are identical in every pair.

```text
# QUEUE request queued (TELEGRAM PENDING) [ACTIVE_ORDER_QUEUE / focus=new / rows=new,cancel,inspect,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    WAITING 1/1 | ...2M6R8X 9:40        WAITING 1/1 | ...2M6R8X 9:40
primary   DUE 0.5 GRAM                        DUE 0.5 GRAM
        * @alex                               TELEGRAM PENDING | @alex
footer    1/4 > [+ New Charge]                1/4 > [+ New Charge]
          Down: [Cancel ...2M6R8X]            Down: [Cancel ...2M6R8X]
# QUEUE request on Telegram (sent) [ACTIVE_ORDER_QUEUE / focus=new / rows=new,cancel,inspect,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    WAITING 1/1 | ...2M6R8X 9:40        WAITING 1/1 | ...2M6R8X 9:40
primary   DUE 0.5 GRAM                        DUE 0.5 GRAM
        * @alex                               SENT TO @alex ON TELEGRAM
footer    1/4 > [+ New Charge]                1/4 > [+ New Charge]
          Down: [Cancel ...2M6R8X]            Down: [Cancel ...2M6R8X]
# QUEUE Telegram failed [ACTIVE_ORDER_QUEUE / focus=new / rows=new,cancel,inspect,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    WAITING 1/1 | ...2M6R8X 9:40        WAITING 1/1 | ...2M6R8X 9:40
primary   DUE 0.5 GRAM                        DUE 0.5 GRAM
        * @alex                               TELEGRAM FAILED | @alex
footer    1/4 > [+ New Charge]                1/4 > [+ New Charge]
          Down: [Cancel ...2M6R8X]            Down: [Cancel ...2M6R8X]
# QUEUE Telegram edit failed [ACTIVE_ORDER_QUEUE / focus=new / rows=new,cancel,inspect,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    WAITING 1/1 | ...2M6R8X 9:40        WAITING 1/1 | ...2M6R8X 9:40
primary   DUE 0.5 GRAM                        DUE 0.5 GRAM
        * @alex                               TG UPDATE FAILED | @alex
footer    1/4 > [+ New Charge]                1/4 > [+ New Charge]
          Down: [Cancel ...2M6R8X]            Down: [Cancel ...2M6R8X]
# QUEUE 32-char handle, sent (tag on status) [ACTIVE_ORDER_QUEUE / focus=new / rows=new,cancel,inspect,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status  * WAITING 1/1 | ...2M6R8X 9:40        WAITING 1/1 | TG SENT 9:40
primary   DUE 0.5 GRAM                        DUE 0.5 GRAM
          @merchant_vip_customer_dubai_2026   @merchant_vip_customer_dubai_2026
footer    1/4 > [+ New Charge]                1/4 > [+ New Charge]
          Down: [Cancel ...2M6R8X]            Down: [Cancel ...2M6R8X]
# QUEUE underpaid, update pending [ACTIVE_ORDER_QUEUE / focus=inspect / rows=inspect,cancel,new,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    ! UNDERPAID 1/1 | ...2M6R8X         ! UNDERPAID 1/1 | ...2M6R8X
primary   DUE 1 OF 1.5 GRAM                   DUE 1 OF 1.5 GRAM
        * @alex                               TELEGRAM UPDATING | @alex
footer    1/4 > [Inspect ...2M6R8X]           1/4 > [Inspect ...2M6R8X]
          Down: [Cancel ...2M6R8X]            Down: [Cancel ...2M6R8X]
# QUEUE expired unpaid [ACTIVE_ORDER_QUEUE / focus=new / rows=new,cancel,inspect,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    EXPIRED 1/1 | ...2M6R8X             EXPIRED 1/1 | ...2M6R8X
primary * 0 / 0.5 GRAM                        UNPAID 0.5 GRAM
        * @alex                               SENT TO @alex ON TELEGRAM
footer    1/4 > [+ New Charge]                1/4 > [+ New Charge]
          Down: [Cancel ...2M6R8X]            Down: [Cancel ...2M6R8X]
# QUEUE empty with an alert [ACTIVE_ORDER_QUEUE / focus=new / rows=new,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    ACTIVE QUEUE | 0 OPEN               ACTIVE QUEUE | 0 OPEN
primary   NO OPEN ORDERS                      NO OPEN ORDERS
        * 1 alert(s): see companion           1 ALERT: SEE HOME
footer    1/2 > [+ New Charge]                1/2 > [+ New Charge]
          Down: [< Home]                      Down: [< Home]
# CANCEL card (Cancel focused) [CANCEL_CONFIRM / focus=cancel / rows=keep,cancel]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    CANCEL ...2M6R8X?                   CANCEL ...2M6R8X?
primary   0.5 GRAM                            0.5 GRAM
          @alex                               @alex
footer    2/2 > [Cancel ...2M6R8X]            2/2 > [Cancel ...2M6R8X]
        * Up: [Keep Order]                    Tap: cancel order
# CANCEL card (customer unrenderable) [CANCEL_CONFIRM / focus=keep / rows=keep]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    CANCEL ...2M6R8X?                   CANCEL ...2M6R8X?
primary   0.5 GRAM                            0.5 GRAM
          Customer unreadable                 Customer unreadable
footer    > [Keep Order]                      > [Keep Order]
        * Cancel via companion only           Cannot cancel: let it expire
# PAID receipt pending [PAID_CELEBRATION / focus=done / rows=done,new]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    [OK] PAID | ...2M6R8X | SIM         [OK] PAID | ...2M6R8X | SIM
primary   PAID 0.5 GRAM                       PAID 0.5 GRAM
        * @alex                               RECEIPT PENDING | @alex
footer    1/2 > [< Home]                      1/2 > [< Home]
          Down: [+ New Charge]                Down: [+ New Charge]
# PAID receipt sent [PAID_CELEBRATION / focus=done / rows=done,new]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    [OK] PAID | ...2M6R8X | SIM         [OK] PAID | ...2M6R8X | SIM
primary   PAID 0.5 GRAM                       PAID 0.5 GRAM
        * @alex                               RECEIPT SENT TO @alex
footer    1/2 > [< Home]                      1/2 > [< Home]
          Down: [+ New Charge]                Down: [+ New Charge]
# PAID overpaid +0.1 [PAID_CELEBRATION / focus=done / rows=done,new]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    [OK] PAID | ...2M6R8X | SIM         [OK] PAID | ...2M6R8X | SIM
primary * PAID 0.5 GRAM                       PAID 0.5 GRAM +0.1 EXTRA
          @alex                               @alex
footer    1/2 > [< Home]                      1/2 > [< Home]
          Down: [+ New Charge]                Down: [+ New Charge]
# PAID 19.999999999 overpaid by 1 nano [PAID_CELEBRATION / focus=done / rows=done,new]
          BEFORE (f110bc2)                    AFTER (phase 2)
status  * [OK] PAID | ...2M6R8X | SIM         [OK] +0.000000001 GRAM EXTRA
primary   PAID 19.999999999 GRAM              PAID 19.999999999 GRAM
          @alex                               @alex
footer    1/2 > [< Home]                      1/2 > [< Home]
          Down: [+ New Charge]                Down: [+ New Charge]
# HISTORY row TILL-7F3K9Q2M6R8X [HISTORY_LIST / focus=order:TILL-7F3K9Q2M6R8X / rows=filter,order:TILL-7F3K9Q2M6R8X,order:TILL-CANCELLED0001,order:TILL-AB2CD3EF4V8M,older,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    HISTORY (ALL: 3) (2/6)              HISTORY (ALL: 3) (2/6)
primary * ...2M6R8X PENDING 11:59             WAITING 0.5 GRAM
        * 0.5 GRAM                            ...2M6R8X 11:59 @alex
footer    2/6 > [Inspect ...2M6R8X]           2/6 > [Inspect ...2M6R8X]
          Down: [Inspect ...ED0001]           Down: [Inspect ...ED0001]
# HISTORY row TILL-AB2CD3EF4V8M [HISTORY_LIST / focus=order:TILL-AB2CD3EF4V8M / rows=filter,order:TILL-7F3K9Q2M6R8X,order:TILL-CANCELLED0001,order:TILL-AB2CD3EF4V8M,older,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    HISTORY (ALL: 3) (4/6)              HISTORY (ALL: 3) (4/6)
primary * ...EF4V8M PAID 11:01                PAID 0.5 GRAM
        * 0.5 GRAM                            ...EF4V8M 11:01 @alex
footer    4/6 > [Inspect ...EF4V8M]           4/6 > [Inspect ...EF4V8M]
          Down: [Load Older]                  Down: [Load Older]
# HISTORY row TILL-CANCELLED0001 [HISTORY_LIST / focus=order:TILL-CANCELLED0001 / rows=filter,order:TILL-7F3K9Q2M6R8X,order:TILL-CANCELLED0001,order:TILL-AB2CD3EF4V8M,older,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    HISTORY (ALL: 3) (3/6)              HISTORY (ALL: 3) (3/6)
primary * ...ED0001 CANCELLED 11:50           CANCELLED 0.5 GRAM
        * 0.5 GRAM                            ...ED0001 11:50 @alex
footer    3/6 > [Inspect ...ED0001]           3/6 > [Inspect ...ED0001]
          Down: [Inspect ...EF4V8M]           Down: [Inspect ...EF4V8M]
# DETAIL P1 paid, receipt sent [HISTORY_DETAIL / focus=page / rows=page,repeat,list,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status    ORDER ...EF4V8M | PAID P1/2         ORDER ...EF4V8M | PAID P1/2
primary * 0.5 / 0.5 GRAM                      PAID 0.5 GRAM
        * @alex                               RECEIPT SENT TO @alex
footer    1/4 > [Page 2: Audit Info]          1/4 > [Page 2: Audit Info]
          Down: [Repeat Charge]               Down: [Repeat Charge]
# DETAIL P1 waiting, Telegram pending [HISTORY_DETAIL / focus=page / rows=page,repeat,list,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status  * ...2M6R8X PENDING P1/2              ...2M6R8X WAITING P1/2
primary * 0 / 0.5 GRAM                        DUE 0.5 GRAM
        * @alex                               TELEGRAM PENDING | @alex
footer    1/4 > [Page 2: Audit Info]          1/4 > [Page 2: Audit Info]
          Down: [Repeat Charge]               Down: [Repeat Charge]
# ASK TILL answer orders page [VOICE_CHARGE / focus=page:1 / rows=page:0,page:1,page:2,again,new,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status  * ASK TILL | LIST 1/2                 ASK TILL | TODAY | ORDERS
primary * @alex 1.5 PAID                      @alex 1.5 GRAM PAID
        * @bob 2 PENDING                      @bob 2 GRAM WAITING
footer    Page 2/3 | read only                Page 2/3 | read only
          Down: more                          Down: more
# ASK TILL answer last page (long handle) [VOICE_CHARGE / focus=page:2 / rows=page:0,page:1,page:2,again,new,home]
          BEFORE (f110bc2)                    AFTER (phase 2)
status  * ASK TILL | LIST 2/2                 ASK TILL | TODAY | ORDERS
primary   @merchant_vip_customer_dubai_2026   @merchant_vip_customer_dubai_2026
        *                                     19.999999999 GRAM WAITING
footer    Page 3/3 | read only                Page 3/3 | read only
          Down: [Speak Again]                 Down: [Speak Again]
```

### 8.3 Telegram request status

**Source of truth.** The lens reads only the order fields the backend serialises (`backend/app/orders.py` `_serialize_order`; read only):

| Backend event | Fields |
|---|---|
| Order created | `telegram_sync_pending = 1`, no message id: queued for the bot |
| `ack_notification` | Stores `telegram_message_id`. Clears the pending flag and the error only if the state it sent is still current; otherwise the order stays pending (an edit is due) |
| `fail_notification` | Stores a redacted `telegram_error` and keeps the order pending |
| Every paid / underpaid / cancelled / expired transition | Sets the pending flag again; the bot edits the **same** message, for example into the Paid receipt |
| History pages (`_history_order`) | `telegram_message_id` is **removed** |

In mock mode `PersistentMockTelegram` returns real message ids, so the demo reaches the sent state after the bot's outbox sync.

**Mapping** (`telegramRequestState`). Delivery is never claimed without a numeric `telegram_message_id > 0`.

| Fields | State | Waiting queue (line 2) | Paid screen (line 2) |
|---|---|---|---|
| no Telegram fields (older backend) | none | `@alex` | `@alex` |
| id null, pending, no error | `pending` | `TELEGRAM PENDING \| @alex` | `TELEGRAM PENDING \| @alex` |
| id, not pending, no error | `sent` | `SENT TO @alex ON TELEGRAM` | `RECEIPT SENT TO @alex` |
| id, pending, no error | `updating` | `TELEGRAM UPDATING \| @alex` | `RECEIPT PENDING \| @alex` |
| id null, error | `failed` | `TELEGRAM FAILED \| @alex` | `TELEGRAM FAILED \| @alex` |
| id, error | `update_failed` | `TG UPDATE FAILED \| @alex` | `RECEIPT FAILED \| @alex` |
| history copy (no id field) with error | `error` | `TELEGRAM ERROR \| @alex` | same |
| history copy without error, or id null and not pending | none | `@alex` | `@alex` |

**Where it shows:** the waiting/underpaid queue, the paid celebration and order detail page 1.
- **Paid celebration.** It reads the freshest snapshot copy of the same order (display only), so the receipt can change from `RECEIPT PENDING` to `RECEIPT SENT TO @alex` while the celebration is on screen. Rows are unchanged.
- **32-character handle.** The handle keeps its own line, and a short tag (`TG SENT`, `TG PENDING`, `TG FAILED`, `TG UPDATING`, `TG UPD FAILED`, `TG ERROR`) takes the ref's place on the status row: `WAITING 1/1 | TG SENT 9:40`. The ref stays on the Cancel and Inspect rows.

### 8.4 Confirmation and settlement motion

**Capabilities used.** Only `textContainerUpgrade` text updates (through the unchanged bridge) and the `MerchantApp` scheduler's finite timers. The border and brightness properties are **not** varied: on the bridge a style change means a `rebuildPageContainer`, and M5C limits rebuilds to real outline changes. Brightness travels with text upgrades, but the bridge diffs on text alone, so a brightness-only frame would never be sent. `sdk-bridge.ts` and `flow-state.ts` are unedited.

**Preferences.**
- `MerchantApp` reads `effectiveAnimationsEnabled` from the existing flow state. That is the companion Animations preference AND NOT OS reduced motion; `main.ts` already passes both.
- A sequence starts only when it is true. Flipping either preference mid-sequence ends the sequence at the next reconcile, and the static frame is emitted at once.

**Three sequences.** Each decorates only the hero line, by wrapping it.

| Sequence | Screen | Trigger | t = 0 | t = 150 ms | t = 300 ms |
|---|---|---|---|---|---|
| `confirm_card` | CONFIRM_CHARGE | a solicited draft card is shown (not blocked) | complete static card, `[Discard]` focused | `> 0.5 GRAM <` | static |
| `request_sent` | ACTIVE_ORDER_QUEUE | the order created by `[Send Request]` arrives | complete static queue frame | `> DUE 0.5 GRAM <` | static |
| `paid` | PAID_CELEBRATION | a watched order becomes paid (live transition only) | complete `[OK] PAID` frame | `* PAID 0.5 GRAM *` | static |

Frame tables (`TILL_DUMP_MOTION=1 npx vitest run tests/m10-lens-motion.test.ts -t "three finite sequences"`; times from the test's manual clock, columns `status | primary | footer`):

```text
# confirm_card (CONFIRM_CHARGE, 0.5 GRAM @alex)
t=  0ms | CONFIRM | GRAM ON SIM | 0.5 GRAM | @alex | 1/2 > [Discard] | Down: [Send Request]
t=150ms | CONFIRM | GRAM ON SIM | > 0.5 GRAM < | @alex | 1/2 > [Discard] | Down: [Send Request]
t=300ms | CONFIRM | GRAM ON SIM | 0.5 GRAM | @alex | 1/2 > [Discard] | Down: [Send Request]

# request_sent (ACTIVE_ORDER_QUEUE, new order)
t=1200ms | WAITING 1/2 | ...D00001 9:40 | DUE 0.5 GRAM | @alex | 1/5 > [+ New Charge] | Down: [Cancel ...D00001]
t=1350ms | WAITING 1/2 | ...D00001 9:40 | > DUE 0.5 GRAM < | @alex | 1/5 > [+ New Charge] | Down: [Cancel ...D00001]
t=1500ms | WAITING 1/2 | ...D00001 9:40 | DUE 0.5 GRAM | @alex | 1/5 > [+ New Charge] | Down: [Cancel ...D00001]

# paid (PAID_CELEBRATION, 0.5 GRAM @alex)
t=500ms | [OK] PAID | ...2M6R8X | SIM | PAID 0.5 GRAM | @alex | 1/2 > [< Home] | Down: [+ New Charge]
t=650ms | [OK] PAID | ...2M6R8X | SIM | * PAID 0.5 GRAM * | @alex | 1/2 > [< Home] | Down: [+ New Charge]
t=800ms | [OK] PAID | ...2M6R8X | SIM | PAID 0.5 GRAM | @alex | 1/2 > [< Home] | Down: [+ New Charge]
t=4500ms | [TILL] SIM | TODAY 1 GRAM | TODAY 1 GRAM | 2 PAID | 0 PENDING | READY TO CHARGE | 2/6 > [+ New Charge] | Down: [Active Queue (0)]
```

**M5C rules and how they are met:**
- **Finite.** Exactly 2 extra decorative updates, at 150 and 300 ms, both 1-region `textContainerUpgrade`s (primary). Fewer when the accent does not fit 28 characters: `accentHeroLine` returns `null` and the frame is skipped, as for `PAID 19.999999999 +0.5 EXTRA`. After 300 ms there are no timers left. Tests: "finite", "an accent that does not fit", and "motion off: the bridge writes exactly the static frames" (0 upgrades off, 2 on).
- **Complete financial data in the first frame.** Frame 0 is the static frame itself. With motion on it is byte-identical to the motion-off frame, including 19.999999999 GRAM, 32-character handles and overpayments (test "first frame"). The accent only wraps the line: no figure is removed, moved relative to its words, or interpolated.
- **No settlement delay.** Nothing waits on decoration: the PAID screen appears at once, and the 4 s return is unchanged.
- **Cancellation.** A sequence ends on any of these; tests cover each:
  - navigation (`go()`);
  - any gesture (Tap and Up/Down are handled exactly as with motion off, and the frame they produce is static);
  - replacement (a new draft, order or paid code starts a new generation; the old one never writes);
  - disconnect or reconnect (the card is blocked; a settled order never replays);
  - the preference off, or reduced motion on;
  - double-tap exit, system exit, `dispose()`, and the session reset (switch merchant).
- **Off (the default) and reduced motion.** No motion state, no timer, and every frame identical to static. The test compares a whole charge script under off, reduced, and on minus accent frames.

**Delivery identity.**
- `confirmDeliveryIdentity`, `sendAvailable`, `confirmationBlocked` and the budget audit are computed from the **static** frame. The accent frame therefore carries the same identity, so a delivered card stays confirmable through it. A new or undelivered proposal stays blocked by the unchanged bridge.
- Tests over the real SDK bridge (labelled mock transport):
  - the accent is written natively (`> 0.5 GRAM <`) while the committed identity equals the static identity, and a native Tap on the focused `[Discard]` only discards;
  - Down while the accent write is held in flight: focus moves to Send on a static frame, and a Tap is ignored until that frame is delivered. Then a Tap sends `confirm` for the same `draft_id`, and the cancelled 300 ms step writes nothing.

**Not verified natively.** As for M5C (docs/29), these are mock-transport and scheduler observations, not optical or BLE timing. The Mac simulator check is unchanged: Animations on, record the three sequences, interrupt each one.

### 8.5 Glasses-only operations audit

Every day-to-day merchant operation, the screen that does it, and its gesture path. Notation: `Tap` = temple click, `Down` / `Up` = scroll; rows are in brackets.

| Operation | Screen(s) | Gesture path on the glasses | Companion needed? |
|---|---|---|---|
| Charge from the list | Home → New Charge hub → Select Customer → (Select Amount / Custom) → confirm card | Home `[+ New Charge]` (default focus) Tap → hub `[Customer]` Tap → Down to the customer, Tap `[Select Customer]` → hub `[Prepare Draft ->]` (optional: Down `[Amount]` Tap → preset Tap, or `[Custom Stepper...]`) → Tap `[Prepare Draft ->]` → card opens on `[Discard]` → Down → Tap `[Send Request]` → queue on the new order | No |
| Charge by voice | Home → Ask Till → hub → confirm card | Home Up to `[Ask Till]` (row 1) Tap → Tap `[Start Listening]` → speak (stops on silence, or Tap `[Stop Listening]`) → Tap `[Use in New Charge ->]` (ambiguity/check: pick `[Use Customer ->]`) → hub `[Prepare Draft ->]` Tap → card → Down → Tap `[Send Request]`. Voice never sends, confirms, cancels or pays. | No (the physical mic stays gated; `?voice=sim` is the only native simulated path) |
| Confirm / discard | Confirm card | Discard: Tap (default focus). Confirm: Down, Tap `[Send Request]`. A double-tap also discards a draft (native exit). | No |
| Active queue | Active Queue | Home `[Active Queue (n)]` Tap. `[Next (i/n)]` cycles orders; `[Inspect ..]` opens detail. Shows `DUE`, the countdown and the Telegram state. Voice: "show pending payments". | No |
| Cancel an order | Queue → cancel card | Queue Down `[Cancel ..]` Tap → card on `[Keep Order]` → Down → Tap `[Cancel ..]` (footer `Tap: cancel order`) | No. An order whose customer cannot be rendered has no cancel row (safety rule), and it expires on its own; see G2-6. |
| History + detail | History list → detail P1/P2 | Home `[History]` Tap. `[Filter: ALL]` Tap cycles ALL / PAID / ALERTS. `[Inspect ..]` Tap → P1 (state, amount, Telegram); `[Page 2: Audit Info]` Tap → P2 (time, audit). `[Load Older]` pages other days. `[Repeat Charge]` pre-fills the hub. Voice: "show history". | No |
| Today's sales | Home header + summary; Today Summary | The Home status and primary lines show the total and paid count. `[Today Summary]` Tap; `[View Today Orders]` opens History. Ask Till: "how much did I make today". | No |
| Customers | Select Customer (hub) | Hub `[Customer]` Tap: up to 20 customers. Beyond 20: `+N more on phone`, but Ask Till charges any roster customer by voice. Voice: "show customers". | **Adding** customers (the Telegram invite) is companion onboarding by design (docs/77 §0). Picking customer 21+ needs voice. |
| System status | System Status P1/P2 | Home `[System Status]` Tap: P1 shows connection, watcher, env, merchant, voice, problem count; `[Page 2: Gates]` Tap. Voice: "show status". | No |
| Ask Till | Ask Till | Home `[Ask Till]` Tap → `[Start Listening]`; answers page with Down (read only); `[Speak Again]`. | No |
| Request a snapshot / refresh | System Status; empty customer list; guards | `[Request Snapshot]` Tap (System Status); `[Refresh Snapshot]` (no customers yet); `[Retry Connection]` on every guard screen | No |
| Telegram request status | Queue, Paid, Detail P1 | Shown on line 2 (§8.3); no gesture | No |
| Alerts | Home; History ALERTS; System Status | The Home status shows `!N ALERTS` and the top alert; History `[Filter]` → ALERTS lists order-linked alerts; System Status shows the problem count | Partly: see G2-7 |
| Exit | Any | Double-tap: native exit (`shutDownPageContainer(1)`) | No |
| Pair glasses, onboarding, wallet, settings, Animations preference, switch merchant | Companion | n/a | Yes, by design (docs/77 §0: the companion is minimal and supporting) |

**Fixed in phase 2:** three day-to-day screens pointed to the companion for something the glasses already have, or that the companion cannot do: the empty-queue alert pointer, the audit-unavailable line and the cancel card (§8.2). Each was fixed in the lens text, with existing commands only.

### 8.6 Deviations (phase 2)

- **G2-1 Motion ends static.** Each sequence is a transient accent: accent at 150 ms, static again at 300 ms. M5C's PAID reveal instead ended on a persistent `[OK]`. The settled view is therefore identical with motion on and off, and nothing decorative lingers that could be mistaken for data. Both updates still fall within the M5C budget (≤ 2 extra, ≤ 300 ms).
- **G2-2 Any gesture settles the frame.** Tap and Up/Down cancel the running sequence before they are handled. Decoration and input therefore never coexist: what a Tap confirms is the static card, whose identity the accent shares anyway. As a consequence, an accent is never on screen while `[Send Request]` is focused (cards always open on `[Discard]`).
- **G2-3 No border or brightness motion.** Border and brightness motion was not used; see §8.4. Text-only accents (`> x <`, `* x *`) are the supported fallback. The confirm card keeps its existing outline.
- **G2-4 Telegram tag on the status row for 32-character handles.** It replaces the ref, which stays on the action rows. Order detail P1 uses `<ref> <STATE> | <tag>`.
- **G2-5 Paid screen reads the fresh snapshot copy** of the celebrated order (display only, same code, still paid) for the receipt state and the exact extra. Navigation still uses the stored celebration order.
- **G2-6 Cancel without a renderable customer.** The cancel row is absent by the existing safety rule (`cancelCardRenderable`), and the companion has no cancel control (docs/77 §2.2). The old text `Cancel via companion only` was false. It now reads `Cannot cancel: let it expire`. **Unresolved by design**: no glasses or companion path cancels such an order.
- **G2-7 Alerts beyond the first.** Home shows the top alert and the count; History ALERTS lists alerts linked to an order (underpaid, a Telegram error, a problem referencing the order). An unmatched payment (`unknown_code`, `invalid_comment`, `predates_order`) after the first is only **counted** on the glasses. Listing every problem would need a new row or screen, and rows are frozen. **Unresolved**; it is a candidate for a later milestone.
- **G2-8 Cancel card footer.** With `[Cancel ..]` focused, line 2 reads `Tap: cancel order` instead of `Up: [Keep Order]`. `Tap: cancel | Up: [Keep Order]` is 30 characters, over the 28 budget. Up still reaches `[Keep Order]` (clamped focus, unchanged).
- **G2-9 Test text updates.** Expected strings changed in 5 existing files. No assertion was removed or weakened.
  - **`m7c-closeout` distinct-refs test.** It now reads the ref from history line 2, where the ref moved; the assertion is the same.
  - **`m7c-capability`.** A paged detail now asserts `PAID 1 GRAM` and then `PAID 1 GRAM +0.2 EXTRA`. That replaces `1 / 1` and `1.2 / 1 GRAM`, and the new expectation is stricter: the extra is exact and named.
  - **`m7b-merchant-navigation`.** `WAITING` / `DUE` replace `PENDING` / `0 / 0.5 GRAM`.
  - **`m8c-ask-till` and `m10-lens-screens`.** The item-page status and item lines changed, and a lone 32-character-handle item now keeps `19.999999999 GRAM WAITING` on line 2 (it was blank).
- **G2-10 `merchant-model.ts` unchanged.** No label change was needed. The Ask Till `pending` → `WAITING` mapping is done in the formatter.
- **G2-11 Companion motion diagnostics.** The companion's "Transition phase" readout (`main.ts`, read only) still reports the legacy flow-state motion, not these lens sequences. The view model's `motion` field does report them (`idle_to_confirm` / `confirm_to_waiting` / `waiting_to_paid`, frame 1 of 3). Wiring that readout to the merchant lens is a `main.ts` change for the companion owner.

### 8.7 Verification (from `g2-app/`)

- `npm run typecheck`: passes.
- `npx vitest run`: 33 files passed, 3 skipped (the backend integration suites, by design); **551 passed, 4 skipped**. At `f110bc2` the suite was 517 passed, 4 skipped. The 34 new tests are in `m10-lens-motion` (20) and `m10-lens-telegram` (14).
- `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1` on `backend.integration`, `m9.backend.integration` and `voice.backend.integration`:
  - Run against the repository's locked backend venv, linked temporarily and removed afterwards; no `backend/` file changed.
  - Result: 3 files, **4 passed**.
  - A first run reported one file failure in an `afterAll` hook (`Timed out: server shutdown`; uvicorn exited after the 5 s wait) with all 4 tests passing. The re-run was clean.
  - None of these suites asserts text that phase 2 changed: the confirm card, detail P2 line 1, and Ask Till proposal and ack lines are unchanged.
- `npm run build`: passes.
- Reproduce the dumps:

  ```sh
  cd g2-app
  TILL_DUMP_LENS=1 npx vitest run tests/m10-lens-screens.test.ts -t "docs/79 dump"
  TILL_DUMP_LENS=1 npx vitest run tests/m10-lens-telegram.test.ts -t "phase-2 dump"
  TILL_DUMP_MOTION=1 npx vitest run tests/m10-lens-motion.test.ts -t "three finite sequences"
  ```
