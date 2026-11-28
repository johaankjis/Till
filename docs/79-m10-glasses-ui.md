# 79. M10 glasses UI (lens text polish)

**Status:** implemented offline on branch `m10/glasses` (from `0a152f2`, the M10 contract commit). Not pushed or merged.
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
