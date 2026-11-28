# 77. M10: Till product experience and demo readiness (design spec and contract)

**Owner:** manager. Workers change this file only through the manager.

**Baseline:**
- `m9/integration` at `4617496` (reviewed application `26ff4a8`; docs/75, docs/76).
- M10 branches start from the commit that adds this document.

**Purpose:** M10 is a presentation and usability milestone. It turns the companion page and the lens into a cohesive merchant product for the hackathon demo. **It changes no backend code and no payment semantics.**

## 0. Scope adjustment (user, 2026-11-28; supersedes the priorities below where they conflict)

**Till is glasses-first.** The companion supports onboarding and configuration; it does not replace the glasses.

**Priorities:**
1. **Glasses UI (highest).**
   - Polish every payment and Ask Till screen: readability, navigation, visual hierarchy.
   - Improve the payment confirmation and settlement feedback, including finite motion within verified SDK capabilities (§5.9).
   - Every day-to-day merchant operation stays available on the glasses alone: charge, confirm, queue, cancel, history, today's sales, customers, system status, Ask Till.
2. **Companion (minimal, supporting):**
   - registration and authentication;
   - receiving wallet;
   - Telegram customer onboarding;
   - glasses pairing;
   - settings.

   The already-built dashboard stays, but only as an **optional secondary view**. After pairing, the companion lands on **Glasses**, not on Overview. Glasses, Customers and Settings come first in the navigation; Overview and Transactions follow as secondary items. **No further dashboard features.**
3. **Developer mode:** `?preview=1` is preserved unchanged.
4. **Demo:** glasses-first. It shows:
   - voice-driven charges;
   - explicit confirmation;
   - the Telegram payment request (mock Telegram log);
   - settlement;
   - Ask Till.

All safety, testing, review, spending and deployment restrictions in §2 and §9 are unchanged. Completed work is preserved:
- companion `378e794`;
- lens text `4e3991e`;
- integration fixes up to `f7c2421`.

## 1. What exists today (inspected before design)

**Companion page (`g2-app/index.html` + `src/main.ts`).** One long diagnostic page with these sections:
- runtime provenance badges;
- the simulated lens and its tap/scroll inputs (`?preview=1` only);
- the simulated voice panel (`?preview=1` only);
- pairing;
- the M9 merchant console;
- the authoritative snapshot dump with the companion lens mirror;
- the mock demo panel (`?preview=1` and mock backend only).

The CSS is inline in `index.html`.

**Default mode versus `?preview=1`.**
- Without `?preview=1` the page waits for the real Even Hub bridge. This is the mode the Even Hub simulator and the phone use.
- `?preview=1` installs the labelled mock native transport.

**Data the authenticated backend already provides.** Nothing below needs a new API:

| Need | Source (existing) |
|---|---|
| Merchant identity | `snapshot.merchant` `{id, display_name, wallet_short, timezone}`; `/pair` response `merchant`; `GET /merchant/me` (merchant key) adds `wallet_address`, `status`, `onboarding_payload`, `onboarding_link`, `created_at` |
| Today's revenue | `snapshot.today.total_nano` for paid orders, with `paid_at` inside the merchant's business day; `snapshot.business_date`, `snapshot.timezone` |
| Paid order count | `snapshot.today.count` (same definition) |
| Pending payments | `snapshot.open_orders`: status, `amount_nano`, `received_nano`, `remaining_nano`, `expires_at` |
| Recent transactions | `snapshot.open_orders` + `snapshot.recent_terminal_orders` (today's paid, cancelled and expired) |
| Older history | WS `list_orders {before, limit}` → `orders_page` (capability `list_orders`) |
| Transaction detail | the order fields; WS `get_order {code}` → `order_detail` with `reconciliation` (capability `get_order`) |
| Problems | `snapshot.problems` (kind, code, amounts, message, observed_at) |
| Connection health | WS connection state (flow state); `snapshot.watcher {status, last_checked_at}`; `snapshot.mode`, `simulation`, `network` |
| Customers | `snapshot.customers` (merchant-scoped roster) |
| Voice readiness | `snapshot.voice`, `snapshot.capabilities`, `voiceGate()` in `merchant-model.ts` |
| Profile edits | `POST /merchant/profile` (name and timezone; the wallet is immutable) with the merchant key |

**Decision A-1: no API additions in M10.** Every dashboard figure maps to a row above. If a worker finds a real gap, it stops and reports it. It does not edit the backend.

## 2. Invariants (must hold at the end of M10)

1. **Backend untouched.** No file under `backend/` changes. The schema stays v6, migrations unchanged, the ledger digest unchanged.
2. **Payment flow unchanged on the glasses:** Prepare Draft → confirm card with **Discard focused** → Down → `[Send Request]`. The companion page gets **no** button that sends `prepare_charge`, `confirm` or `cancel`. Charges are created on the glasses only.
3. **Voice never sends, confirms, cancels or pays.** The microphone opens only on explicit activation. No always-on microphone.
4. **Gates unchanged:**
   - long press and the native menu stay disabled;
   - double-tap stays the native exit;
   - the physical G2 microphone stays gated;
   - `?voice=sim` stays the only native simulated-voice path.
5. **Lens behaviour unchanged.** These stay byte-for-byte equivalent in behaviour; only visible text may change:
   - row IDs, row order, default focus;
   - gesture handling;
   - which command each row sends;
   - SDK container layout and transport.
   Every lens region stays within its existing budgets, with zero budget violations.
6. **Session isolation unchanged.** Switching merchant, logout, auth rejection or a merchant-id change still runs the full reset. Any new companion cache (dashboard, transactions, customers, details) **must be cleared by the same reset** and must never show a previous merchant's data.
7. **Credentials:**
   - The merchant key stays in memory only. It never goes to `localStorage`, `sessionStorage`, the URL, `history.state`, logs, `console.*`, or any persistent UI state.
   - Key and code inputs stay `type="password"`, `autocomplete="off"` or one-time-code, and are cleared on submit.
   - The one-time key reveal stays dismiss-to-destroy.
8. **Simulation gates:**
   - Mock transfers and mock Telegram messages are reachable **only** with `?preview=1` **and** a backend snapshot with `simulation === true` and `mode === 'mock'`.
   - Developer mode adds no authentication bypass.
   - Without `?preview=1`, no mock control is rendered or bound.
9. **Honesty:** every figure comes from the authenticated backend. No fabricated, placeholder or "sample" metrics, charts or customers. When data is missing, show an empty or unknown state.
10. **No new dependencies** (`package.json` and `package-lock.json` frozen). No web fonts or remote assets: the page must work offline.

## 3. Visual design system (companion)

**Direction:** a premium payment product. Calm, precise and typographic. Inspired by the restraint of modern payment dashboards and wallet apps, but with **no borrowed branding**: no other company's colours, logos, wordmarks, card art or copy.

### 3.1 Tokens

All tokens are CSS custom properties on `:root`. Dark values apply under `@media (prefers-color-scheme: dark)`, which is the WebView default for most phones.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--c-bg` | `#F5F6F8` | `#0B0D10` | Page |
| `--c-surface` | `#FFFFFF` | `#14171C` | Cards |
| `--c-surface-2` | `#EEF0F3` | `#1C2027` | Insets, segmented controls, hover |
| `--c-border` | `#E2E5EA` | `#272C34` | Hairlines |
| `--c-text` | `#0E1420` | `#F2F4F7` | Primary text |
| `--c-text-2` | `#4A5466` | `#B3BCC9` | Secondary text |
| `--c-text-3` | `#687385` | `#8B95A5` | Tertiary text, captions (≥4.5:1 on surface) |
| `--c-accent` | `#2F4FD8` | `#8EA6FF` | One accent: primary buttons, focus, links, active nav |
| `--c-accent-ink` | `#FFFFFF` | `#0B0D10` | Text on accent |
| `--c-success` | `#11734F` | `#45CF94` | Paid, healthy |
| `--c-warning` | `#9A5A00` | `#F2B75A` | Partial, attention, simulation |
| `--c-danger` | `#B42318` | `#FF7A70` | Problems, destructive actions |
| `--c-neutral` | `#687385` | `#8B95A5` | Expired, cancelled |

Each status colour also gets a soft tint (`--c-*-soft`, about 10–14% alpha) for pill backgrounds. Text in pills uses the solid colour and must reach ≥4.5:1 against its tint.

**Type:** system fonts only.
- Sans: `-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif`.
- Mono: `ui-monospace, "SF Mono", Menlo, Consolas, monospace`. Mono is used for order codes and wallet addresses only.
- Scale: 12 / 13 / 15 (body) / 17 / 20 / 28 / 40 (hero amount).
- Weights: 400, 500, 600.
- Amounts use `font-variant-numeric: tabular-nums`.

**Spacing:** 4-px base. Steps 4, 8, 12, 16, 20, 24, 32, 48.

**Radius:** 8 for controls and pills, 14 for cards, 20 for the hero card.

**Elevation:**
- Light: cards get `0 1px 2px rgb(16 24 40 / 6%), 0 1px 3px rgb(16 24 40 / 8%)`.
- Dark: cards use a border and no shadow.

**Motion:**
- 120–200 ms `cubic-bezier(.2,.8,.2,1)` for hover, tab change and sheet open.
- Nothing loops except an honest "connecting" indicator.
- `prefers-reduced-motion: reduce` disables every transition and animation.

**Icons:**
- One inline-SVG set authored in `src/ui/icons.ts`: 20 px, 24-unit viewBox, 1.75 stroke, round caps, `currentColor`.
- No icon fonts and no external sprites.
- Minimum set: overview, transactions, customers, glasses, settings, developer, wallet, clock, link, check, alert, mic, signal, copy, chevron, logout.

### 3.2 Components

- **App bar:** merchant name, environment pill, connection dot, and a developer pill when in developer mode.
- **Navigation:**
  - ≥1024 px: a left sidebar of 232 px with content up to 1120 px wide;
  - 640–1023 px: top tabs;
  - <640 px: a bottom tab bar with 5 items, 44-px targets and the safe-area inset.
- **Card:** title row (title, optional action), then body.
- **Stat:** label, value and an optional caption that says the source window ("Paid today · Asia/Dubai").
- **List row:** leading icon or avatar initial, primary and secondary text, then a trailing amount and status pill.
- **Status pill:**

  | Status | Pill |
  |---|---|
  | `paid` | Paid · success |
  | `pending` | Awaiting payment · accent |
  | `underpaid` | Partial · warning (shows the remaining amount) |
  | `expired` | Expired · neutral |
  | `cancelled` | Cancelled · neutral |
  | problem | Needs attention · danger |

  Map from the backend `status` value (`pending | underpaid | paid | expired | cancelled`). Unknown values show the raw value as neutral.
- **Buttons:**
  - primary: accent fill;
  - secondary: surface with a border;
  - quiet: text only;
  - destructive: danger text, filled only inside a confirm step.
- **Inputs:** a label above every field (never placeholder-only), helper text below, and error text with `aria-describedby`.
- **Sheet / detail panel:**
  - a right-side panel ≥1024 px;
  - a full-screen sheet below that;
  - `Esc` closes it and focus returns to the trigger.
- **Empty state:** an icon, one sentence and one action, all factual.
- **Notice:** info, warning or danger, for honest environment messages.

**Accessibility:**
- WCAG 2.2 AA contrast.
- A visible `:focus-visible` ring (2 px accent, 2 px offset).
- The tab list uses `role="tablist"` with arrow-key navigation.
- Every action is reachable by keyboard.
- Live status uses `aria-live="polite"`.
- Pages have landmarks: `header`, `nav`, `main`.

**Money:** always `formatGram` from `money.ts`. No floating-point arithmetic on nano values (use `BigInt` for sums).

**Time:**
- Show times in the merchant's business time zone (`snapshot.timezone`) and say so.
- Relative times ("2 min ago") are allowed only next to an absolute time.

### 3.3 Environment honesty (always visible)

The app bar shows exactly one environment pill, derived from the snapshot:

| Pill | Condition |
|---|---|
| `Simulation · mock payments` (warning tint) | `simulation === true` and `mode === 'mock'` |
| `Testnet demo` (accent tint) | `mode === 'testnet-demo'` |
| `Offline` (neutral) | Not connected |

The developer pill reads `Developer mode · simulated glasses` with `?preview=1`. Nowhere may the UI imply real money, mainnet or physical-glasses verification.

## 4. Information architecture

### 4.1 Entry: decide what to show

| State | View |
|---|---|
| No stored session and no merchant key in memory | **Welcome / onboarding** (§4.2) |
| Paired session (stored or new) | **Dashboard** (§4.3), Overview tab |
| Session rejected, logged out or switched | Back to Welcome, with a calm notice ("Signed out" / "Session ended, pair again") |

### 4.2 Guided onboarding

**Welcome to Till.** One sentence: "Take payments from your glasses. Customers pay from their own wallet; Till never holds funds."

Actions:
- **Create a merchant account** (primary). Labelled `Simulation only` when the backend is in mock mode.
- **I have a merchant key** (secondary).
- **I have a pairing code** (quiet).

**Create flow,** with a step indicator (Business → Wallet & time zone → Customers → Glasses → Done):

1. **Business.** Display name (1–64).
2. **Receiving wallet & time zone.**
   - The wallet field has a non-custodial explainer card: "Till only needs the address where you receive payments. Never enter a seed phrase or private key." Use `KEY_MATERIAL_MESSAGE` verbatim for refusals.
   - The time zone is an IANA name. Offer a `<select>` or `<datalist>` from `Intl.supportedValuesOf('timeZone')` where available, defaulting to the browser's zone.
   - Submitting this step calls the existing register API.
   - Then the **one-time merchant key** reveal:
     - Copy is allowed. A checkbox "I stored this key somewhere safe" enables Continue.
     - Continue destroys the key from the DOM.
     - The console keeps the key **in memory** for the rest of onboarding, so steps 3–4 work.
3. **Connect Telegram customers.**
   - Show the onboarding link (`onboarding_link`) with Copy. If it is `null` (no bot configured, as in the kit), show the `m_…` payload with "A Telegram bot is not configured in this environment; this is the start payload customers would open."
   - Explain that customers appear in **Customers** once they join.
   - Skippable.
4. **Pair glasses.**
   - Issue a pairing code.
   - Primary action: **Pair this device** (this companion page drives the glasses).
   - Secondary: show the 6-digit code to enter on another device.
5. **Done** → Dashboard.

**Returning merchant (key):**
- Masked key field, then the profile is loaded.
- Show the merchant identity and an option to **Pair this device**.
- Then the Dashboard.

**Pairing code only:** masked 6-digit field, then pair, then the Dashboard.

### 4.3 Dashboard tabs

**Overview**
- Identity strip: merchant name, short wallet, time zone, business date.
- Hero: **Today's revenue** (`today.total_nano`) and a caption.
- Stats:
  - **Paid today** (`today.count`);
  - **Awaiting payment** (`open_orders.length` and the sum of `remaining_nano`);
  - **Needs attention** (`problems.length`, shown only when > 0).
- **Recent activity:** up to 6 orders from open and today's terminal orders, newest first. Each opens its detail.
- **Health:** connection (connected / reconnecting / offline), payment watcher status and last check time, glasses (§4.3 Glasses summary), and voice readiness.
- Empty states: "No sales yet today." and "No payments awaiting."

**Transactions**
- Segmented filter: All, Awaiting (pending and underpaid), Paid, Expired, Cancelled, Needs attention.
- The list is built from open orders, today's terminal orders and problems.
- **Load earlier** sends `list_orders` and appends `orders_page` results. Capability-gated, deduped by code, newest first.
- **Detail panel:**
  - order code (mono), customer, amount, received, remaining, status;
  - created / expires / paid / cancelled times;
  - reconciliation from `get_order` when available, labelled "From the payment watcher".
- Problems show their kind and message as given by the backend.
- **Developer mode only:** a "Simulate customer payment (mock chain)" action on awaiting orders. It calls the existing `POST /demo/transactions` with the remaining amount, under the same gates as §2.8, and is labelled clearly as a simulation.

**Customers**
- Roster from `snapshot.customers`, searchable by name.
- An optional per-customer "today" figure only if computed from snapshot orders already on the page. Otherwise show none.
- Invite card: onboarding link or payload (§4.2 step 3). With no merchant key in memory, show "Unlock with your merchant key to show your invite link".
- Empty state: "No customers yet. Share your invite link; customers appear here after they open it in Telegram."

**Glasses**
- Pairing status (paired / not paired) and the merchant shown on the glasses.
- **Display connection,** in plain language:
  - `native_connected`: "Connected through Even Hub";
  - `preview_sim`: "Simulated in this browser (developer mode)";
  - `native_unavailable`: "Open Till from the Even Hub app to use your glasses. This browser can still manage your account."
- **Voice readiness,** from `voiceGate` and `snapshot.voice`: ready / simulated / unavailable, with the reason.
- **Capability explanations** (static, factual):
  - "Charges are confirmed on the glasses: Prepare, review, then Send."
  - "Voice never sends or confirms a payment."
  - "Double-tap exits Till."
  - "Long press is not used."
  - "The physical glasses microphone is not enabled in this build."

**Settings**
- Display name and time zone: editable with the merchant key in memory. Otherwise an **Unlock with merchant key** form.
- Receiving wallet: full address, read-only, with "Wallet changes are not supported; register a new merchant to use a different wallet."
- **Switch merchant**: the existing logout-and-reset logic, behind a confirm step.
- **Forget merchant key**.
- Version line: app build and the backend mode.

### 4.4 Developer mode (`?preview=1`)

- Adds a **Developer** nav item and the developer pill. Nothing else in the merchant UI changes, apart from the gated "Simulate customer payment" action in §4.3.
- **The Developer view contains every existing diagnostic section unchanged in behaviour,** with every existing element `id` preserved:
  - provenance;
  - pairing;
  - the merchant console;
  - snapshot and mirror;
  - simulated voice;
  - the mock demo panel;
  - banners.
  Styling may be updated to the new tokens.
- **Simulated glasses dock.**
  - `#preview-lens-card` (simulated lens and tap/scroll/double-tap inputs) renders as a collapsible dock beside the dashboard at ≥1280 px, so the demo can show the dashboard and the lens together, and inside the Developer view on narrower screens.
  - The dock's simulated voice presets sit with it. The demo needs to trigger simulated Ask Till next to the lens.
- **Without `?preview=1`:**
  - the Developer view and dock are not shown (`hidden` + `inert` + `aria-hidden`);
  - none of their preview-only listeners are bound, as today;
  - no mock control appears anywhere.

The legacy sections may stay in the DOM because `main.ts` binds them by `id`.

## 5. Glasses UI polish (lens)

The renderer stays: three text containers and the existing byte and character budgets. **Text only** (§2.5). Required outcomes:

1. **Home:**
   - the status line shows the merchant identity and today's figure within budget, plus the environment (`SIM` / `TESTNET`);
   - the primary region gives a readable summary: today's total and the pending count;
   - row labels are consistent.
2. **Ask Till states** share one header grammar:
   - `ASK TILL · READY`;
   - `ASK TILL · LISTENING` (with the live marker);
   - `ASK TILL · THINKING`;
   - an answer header;
   - `ASK TILL · CHECK` for clarification.
   The screens must still show that the microphone is closed after listening.
3. **Read-only answer pagination:**
   - Remove the duplicated `Answer (read only)` / `Payments (read only)` footer labels.
   - The footer shows the position (`Page 1/3`) and the next action (`Down: more` / `Down: Speak Again`).
   - Pages stay non-actionable; Click does nothing, as now.
4. **Customer list:** consistent handle formatting, an overflow count ("+N more on phone") using the existing roster overflow helper, and an empty state.
5. **Confirm card:**
   - clear hierarchy: amount first, then customer, then the asset/network line;
   - `[Discard]` focused by default (unchanged);
   - `Send Request` reads as the deliberate action.
6. **Waiting and paid states:** amount, customer, remaining and countdown readable at a glance. The paid state is unambiguous (`PAID` with the amount), and partial payments show the remaining amount.
7. **Navigation labels:** one vocabulary everywhere (`[< Home]`, `[Speak Again]`, `[Prepare Draft ->]`, `[Send Request]`, `[Discard]`). Remove near-duplicates.
8. **System Status screen:**
   - connection;
   - payment watcher;
   - environment (mock/testnet);
   - merchant name;
   - voice readiness;
   - problems count.

**Deliverable:** an updated lens dump of every screen in `docs/79-m10-glasses-ui.md`, generated by the tests, with zero budget violations.

### 5.9 Glasses phase 2 (scope adjustment §0)

Phase 2 builds on the merged lens text polish (`4e3991e`).

1. **Payment and Ask Till screens: a second polish pass.**
   - Glanceable hierarchy: the amount and state first.
   - One consistent footer grammar.
   - The waiting, paid, underpaid, expired and cancelled states.
   - The queue and history detail.
   - Ask Till answer and clarify pages.
2. **Telegram request status on the lens.**
   - Show honestly whether the payment request reached Telegram, using the existing order fields `telegram_message_id`, `telegram_sync_pending` and `telegram_error`.
   - Examples: `SENT TO @alex ON TELEGRAM`, `TELEGRAM PENDING`, `TELEGRAM FAILED`.
   - Never claim delivery without `telegram_message_id`.
3. **Confirmation and settlement motion.** These are the only verified capabilities:
   - text container content updates (`textContainerUpgrade`, as used by the countdown);
   - the existing border/brightness properties;
   - finite timers.

   Rules carried over from M5C (docs/29):
   - each sequence is finite, at most 2 extra decorative updates within 300 ms nominal;
   - complete financial data appears in the first frame;
   - no amount interpolation and no settlement delay;
   - cancelled on navigation, replacement, reconnect, exit or dispose;
   - OFF when the existing Animations preference is off or the OS reduced-motion preference is on.

   Pass these preferences through the existing flow state (`animationsEnabled`, reduced motion); do **not** edit `flow-state.ts`.

   Decoration must never change which proposal a Tap on `[Send Request]` confirms (delivery identity), and must never move focus or delay input.
4. **Glasses-only operations audit.** List every merchant operation and the screen that does it. Fix any operation that today needs the companion, within the lens, using existing commands only.

**Ownership for phase 2:** the glasses worker may now change **behaviour** in `merchant-nav.ts` and `merchant-model.ts`, but only for decorative motion state and display. These stay unchanged:
- row IDs, row order, default focus;
- which command each row sends;
- gates and gestures.

The frozen file list in §7 is otherwise unchanged. `sdk-bridge.ts` stays frozen. If motion needs a bridge change, stop and report it.

## 6. Demo (manager)

- **Script:** a 90-second script with eight beats, A–H (docs/81).
- **Deterministic fixture.** The kit runs the demo in a **separate state directory** (`TILL_SIM_HOME=~/till-m10-demo`) through `s demo-reset` and `s demo`. The user's existing `~/till-m7b-sim` history is never touched.
- **Labels.** Each beat is labelled as one of:
  - simulated transaction (mock chain);
  - browser mock transport;
  - native simulator;
  - testnet evidence (only existing, already recorded M6C/M7D evidence; no new transfers).

## 7. Work split and file ownership

Both workers start from the contract commit in **separate worktrees** and commit on their own branch.

| Path | Companion UI worker (OpenCode, `openrouter/z-ai/glm-5.3`) | Glasses UI worker (Claude Code, `claude-opus-5-5`) |
|---|---|---|
| `g2-app/index.html` | **owns** | read only |
| `g2-app/src/main.ts` | **owns** | read only |
| `g2-app/src/merchant-console.ts` | **owns** (keep the key invariants in §2.7) | read only |
| `g2-app/src/ui/**` (new: `dashboard-model.ts`, `onboarding.ts`, `icons.ts`, `styles.css`, views) | **owns** | read only |
| `g2-app/tests/m10-companion-*.test.ts`, `tests/m10-dashboard-*.test.ts` (new) | **owns** | n/a |
| `docs/78-m10-companion-ui-notes.md` | **owns** | n/a |
| `g2-app/src/merchant-lens.ts`, `lens-view-model.ts`, `companion-mirror.ts` | read only | **owns** |
| `g2-app/src/merchant-model.ts`, `merchant-nav.ts` | read only | **owns**, text and labels only (§2.5) |
| Existing lens/nav/voice tests and helpers (`m7b-*`, `m7c-*`, `m7d-*`, `m8*`, `m9-*`, `lens-design-and-renderer`, `ws-and-flow`, `voice-*`, `sdk-integration*`) | must not edit | **may update expected text only**; never weaken an assertion |
| `g2-app/tests/m10-lens-*.test.ts`, `docs/79-m10-glasses-ui.md` | n/a | **owns** |

**Frozen for both** (manager only):
- `backend/**`;
- `src/flow-state.ts`, `ws-client.ts`, `sdk-bridge.ts`, `mock-transport.ts`, `api.ts`, `merchant-api.ts`, `storage.ts`, `config.ts`, `types.ts`, `money.ts`, `codes.ts`, `voice-audio.ts`, `probe.ts`;
- `*-contract.ts`;
- `package.json`, `package-lock.json`, `vite.config.ts`, `app.json`;
- the property-based safety tests `m7b-safety.property.test.ts` and `m8-voice-safety.property.test.ts`;
- the index.html assertions in `m4-readiness.test.ts` and `lens-design-and-renderer.test.ts`. The companion worker must keep them passing **without editing them**: the masked pairing input, voice preset `data-text` attributes, the animations control and the absence of long-press bindings.

**Shared interface (sequencing):**
- The glasses worker keeps these signatures unchanged, so the companion worker can build against the contract commit in parallel:
  - the public `MerchantApp` API;
  - `renderCompanionMirror`;
  - every `merchant-model.ts` export that `main.ts` imports.
- Neither worker needs the other's output.

**Tests:**
- No DOM test environment is installed (and no new dependencies are allowed). The companion worker therefore puts logic in **pure modules** (`src/ui/dashboard-model.ts`, onboarding step state, status mapping, filters, history merge, gate predicates) and unit-tests them.
- The manager verifies the DOM in a real headless Chromium with screenshots.

## 8. Acceptance (manager-run)

1. The default page (no `?preview=1`) shows onboarding or the dashboard, with no diagnostic, mock or simulated-input controls visible or bound.
2. Create-merchant onboarding (simulation) works end to end against a real mock backend. Returning-merchant (key) and pairing-code flows work.
3. `?preview=1` keeps the full diagnostic interface, which still works: pair, simulated lens inputs, simulated voice, mock transfer, mock Telegram.
4. Two merchants in two origins keep independent data and sessions. Switch merchant clears all dashboard caches.
5. Payment safeguards and Ask Till unchanged (all existing suites pass unedited where frozen; lens text-only updates).
6. M9 migration and ledger tests unchanged and passing (backend suite).
7. Full backend and frontend suites, typecheck and production build pass.
8. Screenshots at 390×844, 768×1024, 1280×800 and 1440×900, light and dark, plus lens dumps.
9. Argon exact-commit review approved, with a re-review after material fixes.

## 9. Restrictions

- Simulation only.
- No paid AI calls without approval; the US$5 cap is preserved.
- No real transfers.
- No deployment or production migration.
- No push and no merge into `main`.
- The M7D live deployment stays unchanged.
- No Fable model.
