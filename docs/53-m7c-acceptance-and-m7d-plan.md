# 53. M7C acceptance record, custom-amount editor review and M7D deployment plan

**Status:** M7C accepted in the Mac simulator on `6c2d1154f02d86d0b767cbfc40bfcf9a17856761`, using mock payments and mock Telegram. The M7D deployment plan below is **prepared for approval only**. Nothing has been deployed, pushed or merged, and no live transfer has been made. The live ZimaOS deployment is still `fe29b70` on schema v5.

## 1. M7C Mac simulator acceptance (operator report, 2026-11-26)

Source: the operator's report. The manager did not inspect the screenshots or logs. Environment: the isolated kit at `6c2d115`, `TILL_MODE=mock` and a kit-only database.

| Area | Checklist | Result |
|---|---|---|
| Multiple registered customer selection | X-02 | PASS |
| Full 32-character username rendering | X-03 | PASS (simulator font) |
| Custom amount stepper | X-06, X-07 | PASS, but with the usability problem described in §2 |
| Server-validated confirmation at 1.3 and 20 GRAM | X-06, X-07 (and X-05 card content) | PASS |
| Both mock payments settled | X-06, X-07 | PASS |
| Repeat Charge keeps the customer and amount | X-08 | PASS |
| Historical order retrieval | X-09 | PASS |
| Audit detail | X-10 | PASS (`standard` provenance) |
| Asia/Dubai business-day rollover | (not a checklist row) | PASS |
| Two extra payments to a paid order classified as `after_paid` | (not a checklist row) | PASS |

Final mock accounting, as reported:
- **Nov 26:** 2 sales, 1.8 GRAM.
- **Nov 27:** 1 sale, 20 GRAM.

The two extra payments did not change either figure, which is correct: `after_paid` receipts are recorded but are not sales.

### 1.1 Not tested, or not reported

These items remain **open**. Do not count them as passed.

**M7C (§4A) rows that were not reported explicitly:**
- **X-01:** the hub's default focus and the `Customer: server default` text.
- **X-04:** selecting the 32-character customer together with a preset. The report covers the custom amounts, not the preset path to that customer.
- **X-05:** pressing **Discard** on the chosen-terms card and seeing that no order is created. The confirmations themselves were exercised.
- **X-08:** the report says Repeat Charge keeps the customer and amount. It does not say explicitly that nothing was sent before Prepare → card → Send. The unit and property tests cover this; the operator observation does not.
- **X-09:** the `[Load Older]` row disappearing when history is exhausted, and the `Loading older...` interim text. Retrieval itself passed.
- **X-03:** the unfocused, truncated `@merchant_vip_...` form on line 2.

**M7B closeout (§0A) on `6c2d115`:** none of these were reported. All remain open.
- **C-01 / C-02:** Home's boot focus with and without an alert.
- **C-03:** the locked custom-amount screen. Its M7B text, `Server: 0.5 GRAM only`, no longer applies to a capable backend.
- **C-04:** `Session active` with no "Re-pair".
- **M-09:** the partial-payment screenshot.
- **S-05, S-06, S-07:** the offline, unpaired and expiry guards.
- **P-01, P-02, P-03:** glasses/companion parity, fit, and lag/flicker on the new screens.

**Not producible in mock (unit tests only):**
- `delayed_confirmation` and `allocation_correction` audit pages. The live database has real examples; see §3.6.
- Rosters over 20 customers.
- 19.999999999 GRAM.

**Never verified anywhere yet:**
- real G2 hardware;
- glyph-width calibration of the 28/34-character budgets on device;
- long press and the native menu (both still gated off);
- the microphone (gated off);
- the companion in a separate browser against the live origin.

## 2. Custom amount editor usability review

### 2.1 What the operator hit

The editor (docs48 4B; `merchant-nav.ts` `activateStepper`) has four rows:

```
Adjust + / -
Step: 0.1G
Use X GRAM
< Back to Presets
```

Up/Down change the value only while **Adjust** is in edit mode. The step size is a separate row that cycles forward only: 0.1 → 0.5 → 1 → 5 → 0.1. A click while editing locks the value and **jumps focus to Use**, which is two rows past Step.

Changing the step size while adjusting therefore costs **4 + n gestures**, where n is 1–3 clicks:

| Gesture | Effect |
|---|---|
| click | Lock the value; focus jumps to Use |
| Up | Move to the Step row |
| click × n | Cycle to the wanted step |
| Up | Move to Adjust |
| click | Re-enter edit mode |

The step choice also persists between visits, so the next session may start on an unexpected step.

Gestures from opening the editor at 1.0 GRAM to selecting the amount:

| Target | Current design | Proposed design |
|---|---|---|
| 1.3 | 5 (step already 0.1) | 7 |
| 20 | 13 (or 190 Up gestures at 0.1) | 8 |
| 7.5 | 19 | 12 |
| 12.4 | 29 | 12 |

The current counts assume the shortest step changes from a 0.1 start.

### 2.2 Proposed design: coarse-to-fine editing, with no Step row

Up/Down still adjust the value, and double-tap stays reserved for exit. **Click moves to a finer step** instead of leaving the editor:

1. The editor opens in edit mode at the current selection, or at 1.0 GRAM. It always starts in the **coarse** stage.
2. **Coarse stage (5 GRAM).** Up/Down snap to the next or previous multiple of 5: 1 → 5 → 10 → 15 → 20. The value is clamped to 0.1–20.
3. **Click → whole stage (1 GRAM).** Up/Down move to the next or previous whole GRAM.
4. **Click → tenths stage (0.1 GRAM).** Up/Down move by ±0.1.
5. **Click → done.** The value locks and focus moves to `[Use X GRAM]`.

After locking, the rows are:

```
Use X GRAM
Edit Again
< Back to Presets
```

Edit Again restarts at the coarse stage.

- **Status line:** shows the stage, for example `CUSTOM | STEP 5 GRAM`.
- **Footer:** the next click, for example `Click: finer (1 GRAM)` or `Click: done`.
- **At a limit:** the second primary line shows `Max 20 GRAM` or `Min 0.1 GRAM` instead of silently ignoring the gesture.
- **No wraparound.** A money value never jumps from 0.1 to 20.

**Unchanged:**
- the amount precision: tenths only, 0.1–20 GRAM;
- the server's validation of every amount;
- the Discard-first confirm card;
- the presets;
- the protocol, backend and accounting.

It is a frontend-only change:
- code in `merchant-model.ts`, `merchant-nav.ts`, `merchant-lens.ts` and `companion-mirror.ts`;
- docs48 4B, plus the state diagram;
- tests.

**Tests to add:**
- the gesture counts in §2.1, written as deterministic sequences;
- snapping and clamping;
- the stepper never sending `prepare_charge` or `confirm`, added to the existing safety property tests;
- companion parity.

**Process:** a separate Opus 5.5 worker in an isolated worktree, then Argon reviews the exact commit, then a Mac re-test. The re-test covers X-06 and X-07 and new rows for the editor, plus the open §1.1 items.

## 3. M7D deployment and live acceptance plan (prepared, not executed)

### 3.1 Target and what changes

**Target.** Either `6c2d115`, or the commit that adds the §2 editor fix (decision D1). Only the following differs from the live `fe29b70`:

| Layer | Change | Consequence |
|---|---|---|
| Backend (`main.py`, `orders.py`, `provision.py`, new `demo_fixtures.py`) | Additive WebSocket commands and snapshot fields. The legacy parameterless `prepare_charge` is unchanged. | Rebuild the backend image with the same recorded Python base digest and the same hash-locked `requirements.lock`, which is unchanged. |
| `g2-app/src` | The M7B/M7C merchant client | Rebuild the web image for the **current** public origin |
| `deploy/m6c/operator-functions.sh` | Image tag only | Set it to the new backend tag in the new source export |

**Unchanged since `fe29b70`:**
- `db.py` (`SCHEMA_VERSION = 5`), `engine`, `watcher`, reconciliation, Telegram and `live`/`cli` code;
- `requirements.lock`, `package-lock.json`, `Dockerfile.backend`, `Dockerfile.web`, `nginx.conf`;
- the config template and the credential helper.

Consequences:
- **No migration** and no new public route.
- **No change** to the tunnel, config, secrets or webhook.

**Mixed-version safety** is tested in both directions:
- the new backend serves the old client unchanged;
- the new client detects missing capabilities and falls back to M7B behaviour.

The backend and the web image can therefore be swapped, and rolled back, **independently**.

`app.demo_fixtures` ships in the image. It refuses any non-mock database: 7 refusal tests pass, including against testnet and real-incident databases. **It is never run on ZimaOS.**

### 3.2 Preserved, and verified before and after

The live database `state/live-testnet.db` is never replaced, migrated, re-provisioned or reset. Specifically:
- schema v5, with integrity and quick checks;
- the audit journal and the correction and delayed-confirmation rows: counts and row digests unchanged;
- the provisioning boundary digest `6c331a8f…5930` and head LT `112006266000003`;
- the watcher checkpoint: it may only move forward, never by hand;
- orders, payments and allocations: count and sum digests unchanged by the swap itself;
- today's totals and lifetime totals;
- `config/` (public origin), `secrets/` (no contents read) and the webhook URL (`url_matches_config=true`, read-only);
- the Till cloudflared process, plus every non-Till container and cloudflared process: ID/name/state snapshots compared before and after, as in `rotate.sh`;
- the old images `till6c-backend:fe29b70`, the current web tag and the old source export: kept for rollback, never pruned.

### 3.3 Package to be built after approval

The package follows the proven `restart.sh` pattern. It is staged, root-only, stops at the first failed gate, and has a `TILL_REHEARSAL=1` mode for a local rehearsal against a reconstructed database with a Docker stand-in.

Contents:
- `m7d-<sha>-bundle.tar.gz`, with `RUNTIME_BASE_SHA`;
- the operator helper, pinned to the new tag;
- a read-only `till_m7d_check.py` baseline/compare checker;
- `deploy.sh`;
- `SHA256SUMS`.

| Stage | Action | Gate |
|---|---|---|
| 1 Preflight (live keeps serving) | Verify checksums. Record the running image IDs and the web tag. Take the non-Till snapshots. Take a read-only baseline of the ledger, journal, boundary, checkpoint and totals. Check the edge: gateway `:18680`, tunnel `:18682/ready`, public `/health`. | **No open (unpaid or underpaid) orders**, or an explicit operator acknowledgement listing them. The watcher is healthy. |
| 2 Build offline | Build `till6c-backend:<sha>` from the recorded Python digest. Build `till6c-web:<sha>` from `config/public-origin.txt` and the recorded Node and Nginx digests. Run `nginx -t` in a throwaway container. Run an offline image check: `SCHEMA_VERSION == 5`, the capabilities list, and the OCI revision label equals the SHA. | The build step is the only network access: hash-locked dependencies. |
| 3 Backend swap | Stop `till6c-backend` by exact name. Require an empty WAL/journal and no open handles. Take a whole-database backup with a verified digest and integrity check. Swap the source export, keeping the old one as `source.fe29b70`. Start the new backend with the identical `§7` flags. | Startup shows no fault, `Traceback` or `BLOCKED`. The compare checker passes. |
| 4 Verify backend | Pair through the loopback API and check readiness. Revoke the session afterwards. | `testnet-demo`, `simulation=false`, watcher `healthy`, Telegram configured, boundary intact, totals equal the baseline, webhook-info matches. |
| 5 Web swap | Stop and replace only `till6c-web` with the new tag. | Local and public `/` and `/health` respond. The served bundle contains the new build hash. |
| 6 Restart proof | Poll for 120 s. Restart the backend once and re-verify. | The ledger is identical, with no duplicate allocation. |

Downtime is the backend stop between stages 3 and 4, which takes about a minute:
- the watcher resumes from its checkpoint;
- Telegram retries webhook deliveries;
- glasses reconnect and get a fresh snapshot (M7B guarantees no stale draft survives).

**Rollback.** Either swap can be rolled back on its own:
- **Backend:** restart `till6c-backend:fe29b70` with the old source export on the **same** database. The schema is unchanged, and M7C orders are ordinary `create_order` rows. Restoring the backup is only for unexpected corruption, and is a separately approved step: it would drop anything committed after the backup.
- **Web:** restart the previous web tag.
- **Never:** re-provision, reset the checkpoint, rotate the tunnel or re-register the webhook as part of rollback.

### 3.4 Live acceptance on the Mac simulator, against the live origin, without `?preview=1`

Read-only checks first:
- [ ] **L-01** Pair with a fresh live code. Settings shows `PAIRED | WATCHER: HEALTHY` and `Session active`.
- [ ] **L-02** The snapshot advertises the capabilities. The roster lists the real registered customer(s), with no chat IDs on the companion.
- [ ] **L-03** History shows the two live sales from Nov 26 (1 GRAM), across days if applicable. `[Load Older]` works.
- [ ] **L-04** The audit page for `TILL-T6VY9DN42UHQ` shows the real correction or delayed-confirmation provenance. This closes the mock-only gap in §1.1.
- [ ] **L-05** Discard path: choose the customer and a custom amount, Prepare, see the exact terms with **Discard focused**, click Discard. No order and no Telegram message result.
- [ ] **L-06** Disconnect guard: interrupt the network while the card is shown. The card blocks (5C), and reconnecting does not revive the draft.

**One live testnet charge, separately approved (D3):**
- [ ] **L-07** Choose the registered customer and a **non-preset** custom amount, proposed as **0.3 GRAM**. Prepare, then make an explicit **Send**. Exactly one order with exactly those terms is created. The customer receives one Telegram message whose payment page shows the receiver, amount and full code.
- [ ] **L-08** The customer pays **once** from the operator's customer wallet in Tonkeeper. The order is PAID, today's totals rise by exactly 0.3 GRAM, and the Telegram receipt is edited. The audit page shows `standard`.
- [ ] **L-09** Post-check: the read-only checker shows +1 order, +1 allocation, no correction rows, and the boundary unchanged.

**Not covered by M7D unless approved separately:**
- a second real customer: needs a real Telegram user to press Start;
- real G2 hardware and glyph calibration;
- long press, the native menu and the microphone, which stay gated off.

## 4. Decisions requested

| ID | Decision | Recommendation |
|---|---|---|
| D1 | Fix the editor (§2) **before** deploying, or deploy `6c2d115` now and fix it later | **Before.** It is frontend-only and small. Then there is one live deployment, not two web swaps. |
| D2 | Approve building the M7D package (§3.3) and its local rehearsal, then execution stages 1–6 on ZimaOS | Approve preparation now. Approve execution after you have seen the package and rehearsal output. |
| D3 | One live testnet charge: customer, amount (proposed 0.3 GRAM), paid once by the operator's customer wallet | Approve separately, after stage 6 passes. |
| D4 | Close the open §1.1 items during the editor re-test on the Mac | Yes. Use the same kit, rebuilt at the new SHA. |
