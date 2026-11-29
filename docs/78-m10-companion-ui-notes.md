# 78. M10 companion UI notes

**Status:** implemented on branch `m10/companion` (from the M10 contract commit `0a152f2`).
**Worker:** companion UI (OpenCode, `openrouter/z-ai/glm-5.3`).
**Contract:** [`docs/77-m10-design-and-contract.md`](77-m10-design-and-contract.md). Everything below is scoped to the companion page; the lens (§5) belongs to the glasses worker.
**Scope of code:** `g2-app/index.html`, `g2-app/src/main.ts`, `g2-app/src/merchant-console.ts` (additive, key invariants preserved), new `g2-app/src/ui/**` modules, new `g2-app/tests/m10-*` tests, this document. No backend change, no new dependency, no web font, no remote asset.

---

## 1. What was built

The companion page is now a merchant product instead of a diagnostic dump:

- **App bar (always visible, §3.2/§3.3):** merchant name, the single environment pill (`Simulation · mock payments` / `Testnet demo` / `Offline` / `Connecting…`), the connection dot, and the `Developer mode · simulated glasses` pill (preview only).
- **Entry decision (§4.1):** no stored session → the Welcome view with its three actions (Create a merchant account — labelled *simulation only* while the backend reports mock mode; I have a merchant key; I have a pairing code). A paired session opens the Dashboard, Overview tab. Logout / auth rejection / switch merchant returns to Welcome with a calm notice.
- **Guided onboarding (§4.2):** Business → Wallet & time zone → one-time key reveal → Telegram customers (skippable) → Pair glasses → Done → Dashboard. The wallet step shows the non-custodial explainer and refuses seed-phrase/private-key input with `KEY_MATERIAL_MESSAGE` verbatim (the existing `validateRegisterRequest` guard, before any network call). The time zone field offers an `<datalist>` from `Intl.supportedValuesOf('timeZone')` (where available) defaulting to the browser's zone. The one-time key reveal is shown once; Continue is gated behind the "I stored this key somewhere safe" checkbox and destroys the key from the DOM on click. The `MerchantConsole` keeps the key **in memory only** for the remaining steps (see §5, C-1). The returning-merchant (key) and pairing-code flows are masked `type="password"` inputs cleared immediately on submit.
- **Dashboard (§4.3):** Overview (identity strip, today's revenue hero, paid/awaiting/needs-attention stats, recent activity, health), Transactions (six segmented filters, a merged newest-first list of open + terminal + loaded-page orders and problems, *Load earlier* via the existing `list_orders`, a detail panel with `get_order` reconciliation labelled "From the payment watcher"), Customers (searchable roster, honest per-customer "paid today" figure, invite card), Glasses (pairing status, plain-language display connection, voice readiness, the five static capability facts), Settings (profile edit with the key in memory or an unlock form, read-only wallet, two-step *Switch merchant*, *Forget merchant key*, version line).
- **Responsive (§3.2):** sidebar nav at ≥1024 px, top tabs at 640–1023 px, a bottom tab bar with 44-px targets and the safe-area inset below 640 px. The detail panel is a right-side sheet at ≥1024 px and a full-screen sheet below; `Esc` closes it and focus returns to the trigger.
- **Design system (§3.1):** tokens exactly as specified on `:root` with `prefers-color-scheme: dark` overrides, system fonts only, the 12/13/15/17/20/28/40 scale, 4-px spacing, radii 8/14/20, the specified card elevation (border-only in dark), 120–200 ms `cubic-bezier(.2,.8,.2,1)` motion, a global `prefers-reduced-motion` kill switch, a visible `:focus-visible` ring, `role="tablist"` with arrow-key navigation, and an authored 20-icon inline-SVG set in `src/ui/icons.ts` (24-unit viewBox, 1.75 stroke, round caps, `currentColor`; no icon font, no sprite).
- **Honesty (§2.9):** every figure comes from the snapshot / roster / profile; when data is missing the UI shows an explicit unknown or empty state and never a fabricated number, chart or customer.

## 2. Module map

| Module | Kind | Contents |
|---|---|---|
| `src/ui/dashboard-model.ts` | pure | status pill mapping (incl. `underpaid` → Partial + remaining), the single environment pill, connection health, BigInt `sumNano`, the Overview view model, order merge/dedupe + `recentActivity` (≤6, newest first), the six filters + `transactionRows` (orders or problems), customer search + `paidTodayGramByCustomer`, `formatTimeInZone`, display-connection and voice-readiness copy, `reconciliationLabel`, the mock-payment gate (`canSimulateCustomerPayment` / `mockPaymentGateReason`), the history cache (`requestDashboardHistory` / `acceptDashboardOrdersPage`, matched by the echoed `before`), the detail cache (`openDashboardDetail` / `acceptDashboardOrderDetail`, matched by open code + outstanding request), and `DashboardCache` with `rebindDashboardCache` (session isolation). |
| `src/ui/onboarding.ts` | pure | the onboarding state machine (screens, step indicator, the destroy-to-continue key reveal, returning-merchant and pairing-code flows) and the time-zone suggestion helper. |
| `src/ui/icons.ts` | pure | the inline-SVG icon set (`renderIcon`, static markup only). |
| `src/main.ts` | DOM | all companion wiring: app bar rendering, view switching, the five panel renderers, the detail panel, onboarding forms, tablist keyboard navigation, dock reparenting, and the reset hooks listed in §4. |
| `index.html` | markup | the new shell (app bar, nav, onboarding, dashboard panels, dock, detail sheet) plus **every legacy diagnostic section, unchanged, inside `#view-developer`** with every existing element id and the legacy `<style>` block byte-identical. |
| `src/merchant-console.ts` | additive | `register(req, { retainKey })` option (default unchanged: the key is returned once and never retained). |

## 3. Data-source table per widget

| Widget | Source (existing; no new API, Decision A-1) |
|---|---|
| App bar merchant name | `snapshot.merchant.display_name` / `GET /merchant/me` profile |
| Environment pill | `snapshot.simulation`, `snapshot.mode`, WS connection state |
| Connection dot / Overview "Connection" | WS `connection` state (flow state) |
| Today's revenue hero, Paid today | `snapshot.today.total_nano` / `today.count` (business day per `snapshot.business_date`, `snapshot.timezone`) |
| Awaiting payment stat | `snapshot.open_orders` length + BigInt sum of `remaining_nano` |
| Needs attention stat / filter rows | `state.activeProblems` (from `snapshot.problems` + the client-resolved underpaid/delivery/watcher problems) |
| Recent activity | `snapshot.open_orders` + `snapshot.recent_terminal_orders` (≤6, newest first) |
| Health: watcher | `snapshot.watcher.status`, `watcher.last_checked_at` (formatted in `snapshot.timezone`) |
| Health: glasses | `sdkTransportKind` (native bridge / preview simulation / unavailable) |
| Health + Glasses: voice | `voiceGate()` in `merchant-model.ts` + `snapshot.voice` |
| Transactions list | open + terminal orders + `orders_page` results (existing `list_orders`, capability-gated) |
| Load earlier | WS `list_orders {before, limit}` → `orders_page` (existing capability `list_orders`) |
| Detail panel reconciliation | WS `get_order {code}` → `order_detail.reconciliation` (existing capability `get_order`) |
| Customers roster / search | `snapshot.customers` (via the existing `fullCustomerRoster`) |
| Per-customer "paid today" | computed only from paid orders already in `snapshot.recent_terminal_orders` |
| Invite card | profile `onboarding_link` / `onboarding_payload` (`GET /merchant/me`, key in memory) |
| Settings wallet | profile `wallet_address` (key in memory) or `snapshot.merchant.wallet_short` |
| Profile edits | existing `POST /merchant/profile` |
| Pair this device / pairing code | existing `POST /merchant/pairing-code` + the existing `/pair` path |
| Switch merchant | existing logout-and-reset path (`POST /session/logout` + the full client reset) |
| Mock customer payment (dev-only) | existing `POST /demo/transactions` via `submitDemoTransaction` |

## 4. Session-reset inventory additions (docs/74 §4 extension)

The M9 full reset is unchanged. M10 adds exactly one client cache container, `DashboardCache` in `src/ui/dashboard-model.ts`, holding: loaded history pages (`orders`, `nextBefore`, `loaded`, `pending`), the open detail panel, the transactions filter and the customer search string. It is cleared by:

- **switch merchant** (`doSwitchMerchant`) and **unpair** — both call `exitToOnboarding`, which drops the cache;
- **auth rejection** — the WS `onAuthRejected` callback (and the two demo-panel 401 paths) call `exitToOnboarding`;
- **merchant-id change** — `renderCompanion` runs `rebindDashboardCache(cache, snapshot.merchant?.id)` on every state change: an id change (including the defensive reset inside `MerchantApp.applySnapshot`, where the id passes through `null`) returns a fresh empty cache;
- **every fresh pair** — `pairWithCode` runs the existing full reset and then `enterDashboard`, which starts from `emptyDashboardCache`.

Additionally, `orders_page` replies are accepted only while the dashboard's own `list_orders` request is outstanding and the reply echoes its `before` cursor, and `order_detail` only for the code the dashboard has open — so a late reply for a previous merchant's request can never render (tested in `tests/m10-dashboard-history.test.ts`, including the "page from merchant A after switching to B" case). The onboarding machine is stateless across sessions (`exitToOnboarding` re-creates it) and holds no secrets; the merchant key remains only in `MerchantConsole` memory.

## 5. How developer mode is gated

- The shipped HTML carries `#view-developer` with `class="hidden" inert aria-hidden="true"` and `#developer-dock` with `class="hidden"`. **Without `?preview=1` main.ts never touches either**: the developer view is hidden + inert + aria-hidden, the Developer nav item, the developer pill and the dock stay hidden, and no preview-only listener is bound (the existing `if (config.previewMode)` blocks, and the new dock/mock-payment bindings, all stay inside that gate). No mock control exists in the merchant views.
- With `?preview=1`: the `inert`/`aria-hidden` attributes are removed once, the Developer tab and developer pill appear, and the full diagnostic interface keeps working exactly as before — same sections, same ids, same bindings (`pair`, simulated lens inputs, simulated voice, mock transfer, mock Telegram).
- **Simulated glasses dock:** `#preview-lens-card` and `#voice-preview-panel` (the lens + its tap/scroll/double-tap inputs and the simulated voice presets) live in `#dock-slot-narrow` inside the developer view. At ≥1280 px in preview mode the *same DOM nodes* are reparented into the fixed `#developer-dock` beside the dashboard (collapsible via `#dock-toggle`, `aria-expanded` maintained); below 1280 px they return to the developer view. Reparenting moves nodes, so every existing listener keeps working; behaviour is unchanged.
- **The only developer-mode addition to merchant views:** the "Simulate customer payment (mock chain)" button in the Transactions detail panel. It is bound only inside `if (config.previewMode)` and rendered only when `canSimulateCustomerPayment({ previewMode, simulation, mode, hasSession })` passes **and** the order is awaiting; it calls the existing `submitDemoTransaction` with the order's `remaining_nano`, shows the honest `[SIMULATION]` result, and handles a 401 like the existing demo panel. Gate unit tests cover all failing combinations.

## 6. Verification (this branch, offline)

- `npm run typecheck` — clean.
- `npm test` — **505 passed, 4 skipped (509)**. The 4 skips are the localhost real-backend suites (`backend.integration`, `m9.backend.integration`, `voice.backend.integration`), skipped without env vars as before. The **76 new tests**: `m10-companion-onboarding` (18), `m10-companion-gates` (14), `m10-companion-html` (14), `m10-dashboard-model` (20), `m10-dashboard-history` (10). All pre-existing suites pass unedited, including the frozen `m4-readiness` and `lens-design-and-renderer` index.html assertions (the masked pairing input, the voice preset `data-text` attributes, the animations control, no long-press bindings).
- `npm run build` — clean.
- Dev server (`npx vite --host 127.0.0.1 --port 5199 --strictPort`) — started; `/`, `/src/main.ts` and all three new `src/ui/*` modules transform and serve (200). No desktop browser was attached to this session, so a live console-error check was not possible; the 211 `byId` references in `main.ts` were cross-checked against `index.html` programmatically (none missing) and the full module graph compiles under dev, test and build.
- A scripted end-to-end run against a real mock backend (create/pair/switch isolation) is the manager's acceptance step (docs/77 §8) — it needs a backend, which this checkout does not run.

## 7. Deviations from docs/77 (C-1…)

| ID | Deviation / decision | Reason |
|---|---|---|
| C-1 | `MerchantConsole.register()` gained an explicit `{ retainKey: true }` option (default off, M9 behaviour untouched) instead of unconditionally retaining the registration key. | docs/72 §2 and the frozen M9 test pin "register keeps no copy"; docs/77 §4.2 needs the key in memory only for the remaining onboarding steps. An opt-in keeps both contracts true simultaneously. The key still never leaves memory and the DOM reveal is still destroy-on-Continue. |
| C-2 | The environment pill shows `Connecting…` (neutral) when connected but the snapshot states no payment mode (pre-M7 backend). | §3.3's table defines the three known conditions; the fourth state must not imply a mode it cannot verify (§2.9 honesty). A stale last snapshot still names its mode while disconnected; the connection dot reports the connection separately. |
| C-3 | The *Needs attention* filter shows the problem rows (which already include every underpaid, delivery and watcher issue) rather than repeating the underpaid orders as order rows. | §4.3 builds the list "from open orders, terminal orders and problems"; the resolved problem list already covers each underpaid order with its code/amounts, so duplicating them as order rows would show every shortage twice. The *Awaiting* filter still shows the underpaid orders as order rows. |
| C-4 | Problem rows whose code does not match any known order (e.g. an unmatched payment) render as non-interactive rows; only problems that map to a known order open the detail panel. | The detail panel is order-shaped; inventing order fields for a code the backend did not provide would fabricate data (§2.9). The problem's kind, message, amount and observed time are shown in the row itself. |
| C-5 | The bottom tab bar shows 5 items normally and a 6th (Developer) in developer mode, and the dock collapses via a Hide/Show toggle rather than a persistent affordance. | §3.2 specifies "5 items" for the standard bottom bar; hiding diagnostics would make preview mode unusable on phones. The dock's collapse behaviour is not specified beyond "collapsible". |
| C-6 | The create-flow *Back* from the Wallet step goes to the Business step via a `wallet-back` event; the reducer otherwise matches §4.2 exactly. | §4.2 does not define back-navigation; without it a mistyped business name would force a restart. The full form (all three fields) is still submitted at the Wallet step, per the contract. |
| C-7 | Legacy diagnostic sections keep their original dark styling with scoped token overrides for legibility (surface/text/border colours only). | §4.4 says "Styling may be updated" — the full restyle is not required and keeping the sections byte-stable minimises risk to the frozen lens-geometry assertions. |
| C-8 | A stored session whose merchant the pre-M9 backend never reports keeps a stable `null` cache baseline (no churn), and the Settings wallet shows `wallet_short` (full address only with the key in memory). | docs/77 requires the full address in Settings; without a key there is no source for it, and fabricating or hiding it would be dishonest. The unlock form is one field away. |

## 8. Known limitations

- No DOM test environment exists (and none may be added), so the DOM wiring itself is only covered by the manager's headless-Chromium acceptance pass; all logic that can be pure lives in the tested `src/ui/*` modules.
- `Intl.supportedValuesOf('timeZone')` is unavailable on older runtimes; the field falls back to free text with the resolved zone as the only suggestion, and the server still validates the name.
- The Overview stats are clickable shortcuts into filtered Transactions (spec leaves stat actions undefined); the *Needs attention* stat is hidden when zero, per §4.3.
- The dashboard's `list_orders` requests are independent of the glasses navigator's own history paging; both match replies against their own pending cursor, so a page is applied only where it was requested.
