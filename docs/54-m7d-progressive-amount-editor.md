# 54. M7D implementation notes: progressive custom amount editor

**Status:** implemented in `g2-app/` on branch `m7d/progressive-amount-editor`. Committed locally; not pushed, merged or deployed. Frontend and docs only. There is no backend, protocol, schema, payment, authentication, reconciliation, audit or Telegram change. Nothing was run against a live server, ZimaOS, Toncenter, Telegram or the Mac simulator.

Spec: [docs53](53-m7c-acceptance-and-m7d-plan.md) §2.2 (owner-approved). Screen: [docs48](48-m7a-native-merchant-design.md) 4B and its gesture-table row. Earlier clients: [docs51](51-m7b-implementation-notes.md) (M7B) and [docs52](52-m7c-implementation-notes.md) (M7C).

## 1. What was built

| File | Change |
|---|---|
| `g2-app/src/merchant-model.ts` | `EditorStage` (`COARSE`/`WHOLE`/`TENTHS`) with steps 5 / 1 / 0.1 GRAM. New pure BigInt helpers: `stepEditorValue` (snap and clamp), `editorStartNano`, `nextEditorStage`, `clampStepperNano`, `atStepperMax`/`atStepperMin` and `stageStepLabel`. `StepperState.stepIndex` becomes `stage`. `STEPPER_STEPS_NANO` and `stepLabel` are removed. `AMOUNT_CUSTOM` rows: `adjust` while editing; `use` / `edit` / `back` once locked. |
| `g2-app/src/merchant-nav.ts` | `openStepper` always starts at COARSE. Up/Down call `stepEditorValue`. Click while editing advances the stage, then locks and focuses `use`. `[Edit Again]` restarts at COARSE. The Step row is gone. Back (long press) while editing locks the value and focuses `edit`. |
| `g2-app/src/merchant-lens.ts` | Editing: the status is `CUSTOM \| STEP <n> GRAM` and primary L2 is `Max 20 GRAM` / `Min 0.1 GRAM` at a limit. Footer L1 previews the Up/Down targets and footer L2 says what the next click does. Locked: the status is `CUSTOM AMOUNT \| LOCKED`, and the capability note shows on a pre-M7C backend. |
| `g2-app/tests/m7d-amount-editor.test.ts` (new) | 22 tests (§4). |
| `g2-app/tests/m7b-safety.property.test.ts` | Editor-biased seeded walks on both backends (§4). |
| `g2-app/tests/m7b-native-parity.mock-transport.test.ts` | Native vs. companion parity for 7 editor states × 2 backends. The budget walk covers every stage. |
| Existing tests | §5. |
| `docs/48`, `docs/design/m7a/navigation-state-machine.mmd`, `docs/design/m7a/wireframes.html` | 4B text, wireframes, gesture-table row and state diagram. |

`companion-mirror.ts` and `lens-view-model.ts` are unchanged. The companion mirror writes the same three region strings as the native containers, so parity holds by construction, and the new tests check it.

## 2. Behaviour

1. **Opening.** `[Custom Stepper...]` enters edit mode in the **COARSE** stage every time. Nothing about the step persists between visits. The start value is `selection.amountNano` floored to tenths and clamped to 0.1–20 GRAM, or 1.0 GRAM if the selection is not a valid nano string.
2. **Snapping.** For stage step `s` and value `v`, in BigInt nano:
   - Up → `floor(v/s)·s + s`, the next multiple strictly above `v`.
   - Down → the previous multiple strictly below `v`: `v − s` if `v` is a multiple of `s`, otherwise `floor(v/s)·s`.
   - The result is clamped to `[0.1, 20]` GRAM. Nothing wraps.
   - Examples: COARSE `1→5→10→15→20`, `7.3`↓`5`. WHOLE `7.3`↑`8`, `7.3`↓`7`. TENTHS `±0.1`.
3. **Min edge (chosen and documented).** Down below the first multiple clamps to the **0.1 GRAM minimum**. For example, COARSE `4`↓`0.1` and WHOLE `0.7`↓`0.1`. From 0.1, Up returns to the grid (COARSE `5`, WHOLE `1`, TENTHS `0.2`). This is the natural clamp result, and it matches the lower bound on screen.
4. **Click while editing.** COARSE → WHOLE → TENTHS → done. Done locks the value and focuses `[Use X GRAM]`.
5. **Locked rows.**
   - `[Use X GRAM]` writes exactly `stepper.valueNano` into `selection.amountNano` and returns to `NEW_CHARGE_HUB` focused on `[Prepare Draft ->]`.
   - `[Edit Again]` returns to COARSE from the current value.
   - `[< Back to Presets]` returns to presets without saving.
6. **Indication.**
   - Status line: `CUSTOM | STEP 5 GRAM`, `… 1 GRAM` or `… 0.1 GRAM`.
   - Footer L1: where Up/Down go, for example `Up: 10 | Down: 5 GRAM`. At a limit it reads `Up: max | Down: 15 GRAM` or `Up: 5 GRAM | Down: min`.
   - Footer L2: `Click: finer (1 GRAM)`, `Click: finer (0.1 GRAM)` or `Click: done`.
   - Primary L2: `Max 20 GRAM` / `Min 0.1 GRAM` at a limit, otherwise `Range: 0.1 to 20 GRAM`.
7. **Back** (the gated long-press accelerator, off by default).
   - **While editing:** leaves edit mode, keeps the value, and focuses `[Edit Again]`. The old behaviour was the same, with focus on `[Adjust]`.
   - **When locked:** returns to `AMOUNT_PRESET` without saving.
8. **Customer.** The editor never touches `selection.customer`.
9. **Arithmetic.** All amounts are nano strings with BigInt arithmetic. Floats are never used.

Gestures from 1.0 GRAM: opening is not counted; the final Click on `[Use]` is counted.

| Target | Sequence | Count |
|---|---|---|
| 1.3 | C C U U U C C | 7 |
| 20 | U U U U C C C C | 8 |
| 7.5 | U C U U C U U U U U C C | 12 |
| 12.4 | U U C U U C U U U U C C | 12 |

## 3. Deviations and choices beyond docs53 §2.2

- **Footer L1 previews the Up/Down targets.** It shows, for example, `Up: 10 | Down: 5 GRAM` rather than a step size. With snapping, "+5" would be inaccurate from a value like 7.3.
- **Locked status line** reads `CUSTOM AMOUNT | LOCKED`. docs53 specifies the status only while editing.
- **Start value is floored to tenths.** Only a repeat charge can carry a non-tenths amount (for example 19.999999999 → 19.9). Flooring never raises the amount, and the seller sees the value before using it.
- **Rows while editing.** There is one row, `adjust`. It exists for focus bookkeeping; the footer is replaced by the stage footer. Up/Down never move focus while editing.
- **The preset row keeps the label `Custom Stepper...`.** It is unchanged to keep the M7B/M7C wireframes and acceptance rows stable.
- **Back-while-editing** focuses `[Edit Again]` rather than `[Use]`, so a reflexive Click after Back re-opens editing instead of saving.

## 4. Tests added

- `m7d-amount-editor.test.ts`:
  - pure snapping, the min edge, no-wrap and start-value tests;
  - the four docs53 §2.1 targets as deterministic sequences with exact counts (7 / 8 / 12 / 12) and exact saved nano;
  - exact status, primary and footer text per stage, at max, at min and locked;
  - Step row absent; COARSE on every visit; Edit Again; Back to Presets without saving;
  - gated Back while editing and when locked; `DEFAULT_MERCHANT_GATES` unchanged; double tap sends nothing financial;
  - customer preservation through enter, edit, Back, Edit Again, Back to Presets and Use, then an exact `prepare_charge {customer_id, amount_nano}` and a Discard-first card;
  - pre-M7C: capability note, parameterless prepare and the blocked mismatch;
  - lens budgets (1/2/2 lines, ≤ 28 chars, `auditLensRegion`) for every tenth 0.1–20 in every stage, plus the locked rows, on both backends.
- `m7b-safety.property.test.ts`, new `M7D` describe:
  - 1500 editor-biased seeded walks on each backend (pre-M7C and capable). An added `to_editor` event walks into the editor with real Down/Click gestures.
  - Gestures on `AMOUNT_PRESET` / `AMOUNT_CUSTOM` never send anything. The only exception is the pre-existing double-tap exit's `discard_draft`.
  - `confirm` only by Click on a non-fresh CONFIRM_CHARGE card focused on `send`, with `sendAvailable`, from the same connection epoch.
  - Prepare only from the hub's `prepare` row: exactly the selection when capable, parameterless otherwise.
  - Every charge the fake backend created maps to one of those confirms.
  - 200 replayed in-editor walks per backend check tenths precision, the range, the customer and zero budget violations after every gesture.
- `m7b-native-parity.mock-transport.test.ts`: native containers = companion mirror = view model for coarse, whole, tenths, at max, at min, locked and Edit-Again-focused states, on pre-M7C and capable backends (14 tests).

## 5. Existing tests changed (each because the Step row or the persisted 0.5G step is gone)

- `m7b-helpers.ts`: new `lockEditor(h)`, which clicks through the remaining stages (at most 3).
- `m7b-closeout.test.ts` LOW-3: locking takes three clicks. Up from 0.5 in COARSE is 5 GRAM. The locked footer is `1/3 > [Use 5 GRAM]` / `Down: [Edit Again]`.
- `m7b-merchant-navigation.test.ts`:
  - "Click locks" → `lockEditor` (3 clicks).
  - The safe-row test locks with `lockEditor`.
  - The stepper test is rewritten for stages. The clamp loops are kept; then whole → tenths → +0.1 gives 0.2 GRAM, with the new footer text.
- `m7c-capability.test.ts`:
  - 2.5 GRAM is now reached by whole → 2, then tenths → 2.5.
  - The max test locks with `lockEditor`.
- `m7b-native-parity.mock-transport.test.ts`:
  - The budget walk sweeps all three stages.
  - The 20 GRAM card test locks with `lockEditor`.
- `backend.integration.test.ts`: 1.5 GRAM is now reached by whole → 1, then tenths ×5 → 1.5, then done and Use. The assertions are unchanged.

## 6. Safety: unchanged

- `confirm` is sent only by `sendConfirm` on CONFIRM_CHARGE with `send` focused.
- Discard is the default focus on the card.
- Double tap stays the native exit (`shutDownPageContainer(1)`).
- `DEFAULT_MERCHANT_GATES` stay `{longPress: false, menu: false}`, and the microphone gate stays unchanged.
- The pre-M7C backend still gets a parameterless `prepare_charge` and the "Server: 0.5 GRAM only" notes.
- The editor sends no command at all.
