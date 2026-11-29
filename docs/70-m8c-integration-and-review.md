# 70. M8C integration, review and fixes

## 1. Workers (provider and model verified before each launch)

| Role | Provider / model | Branch / result |
|---|---|---|
| Backend assistant, read-only queries, context, aliases, endpointer, capture lifecycle | `claudeAgent` / `claude-opus-5-5` (effort high) | `m8c/backend` at `a829b93` (docs/68) |
| Ask Till interface | `opencode` / `openrouter/z-ai/glm-5.3` (variant high). The user approved this after Argon hit its Antigravity quota. | `m8c/frontend-glm` at `d1d95ad` (docs/69) |
| Independent exact-commit review | `antigravity` / `gemini-4-argon` | Review of `d2ae585`: **APPROVED WITH FINDINGS** |
| Manager | `claudeAgent` / `claude-opus-5-5` | Integration, contract amendments, fixes |

**Not integrated:** the original Argon frontend task resumed automatically after its quota reset and produced a separate branch, `m8c/frontend` at `b730c02`. It was **not integrated**, because the approved GLM-5.3 frontend was already integrated and tested. A duplicate Argon review retry was cancelled once the original review completed.

## 2. Integration (`m8c/integration`)

| Commit | Content |
|---|---|
| `75bdb74` | Plan and contract (docs/67), shared constants |
| `a829b93` (fast-forward) | Backend and capture worker |
| `309084c` | Merge of the GLM-5.3 frontend. One conflict: both workers added a capture-stats field to `TillFlowState`; both kept (`clientCaptureStats`, `lastCaptureStats`). |
| `d2ae585` | Contract amendments and cross-worker fixes (§3) |
| this commit | Review fixes (§4) and this record |

## 3. Contract amendments (both workers asked for them)

1. `assistant_clarify` carries `amount_nano` (`"<digits>"` or null): the exact amount stated with the clarification. A candidate pick keeps it, and the old customer is still never kept. The frontend parses it strictly and treats it as optional for older servers.
2. `capture_stats` gains `late_frames` (audio that arrived after the run ended).
3. The listening hint now states the backend endpoint for every backend ("Stops after 0.7s quiet"), because the client silence detector was removed.

**Tests updated to the agreed behaviour:**
- the mic opens at Start (docs/68 C-1);
- Ask Till is the only voice entry;
- the real-backend integration test now asks "How much did I make today?" (`12 GRAM` from the ledger), "Has Alex paid?" (`Latest: 12 GRAM PAID`) and "charge Carol two grams" (UNKNOWN_CUSTOMER clarification with `2000000000`, no proposal), and checks that `capture_stats` arrives and that no prepare, confirm or cancel is sent.

## 4. Argon review of `d2ae585`: APPROVED WITH FINDINGS

**Argon's runs:** backend 1680 passed; frontend 25 files and 389 passed; offline bench identical to the manager's. Its adversarial snippets are recorded in its report.

**Findings** (each was checked against the code before acting):

| Finding | Severity | Verified | Fix |
|---|---|---|---|
| F-1: if the model leaves `spoken_customer` and `customer_username` null for a name it does not know ("charge carol five grams"), the result was an amount-only proposal. The client merged it onto the shown @alex, or the backend proposed the pending @alex. | medium (repeats the M8B risk; payment safety held because Prepare → Discard-first → Send is still required) | yes, reproduced | A **model-independent guard**, `unrecognized_name_slot`. A word in a customer slot ("charge X", "bill X", "invoice X", "for X", "to X", "from X") that is not a roster name or alias, a number, a unit, a navigation or action word, or a filler gives `UNKNOWN_CUSTOMER` with that name and the closest roster names offered as picks. It can only turn a result into a clarification; it never picks a customer. |
| F-2: a bare reply to "Who should pay 3 GRAM?" lost the amount when ambiguous ("Maria"), and an unknown bare name ("Johann") became UNCLEAR instead of UNKNOWN_CUSTOMER. | low | yes | The pending amount is kept on every unresolved name. A bare unknown name now gives `UNKNOWN_CUSTOMER` with close picks and the amount. Noise ("um") stays UNCLEAR. |
| F-3: unreachable `voice` row branches and a dead hub guard remained in `merchant-nav.ts`, contradicting docs/69 U-4. | low | yes | Removed. Only the Home `voice` (Ask Till) row remains. |

**New tests:** `backend/tests/test_m8c_review_fixes.py` adds 11 tests:
- Argon's cases 1 and 2, with the client context and with a pending customer;
- a close unknown name offering picks only;
- amount-only corrections ("Actually, make that five", "change it to five grams", "make it one gram") still merging;
- known names unaffected;
- both F-2 cases;
- noise staying unclear.

**Reliability:** this review's identifiers and quotes matched the code where the manager checked them (`_name_customer`, `_decide_charge`, the `decide` except block, the merchant-nav line ranges). Its adversarial outputs reproduced exactly.

## 5. Regressions (integrated tree with the review fixes)

| Check | Result |
|---|---|
| Backend | **1691 passed**, 87 subtests (M8B: 1552) |
| Frontend, both localhost integrations | 25 files, **389 passed**; typecheck clean; build OK |
| Offline bench, eval set v4 (183 cases, 39 Ask Till, 60 must-refuse) | A/B/C 100%; D 92.3%. Query 14/14, clarify 10/10, **old-customer leaks 0**, **0.0% false proposals and false navigations**, 0 violations. Mocked transports, so latency and cost are not evidence. |

## 6. Not yet verified (needs the Mac and the user's key, within the US$5 cap)

- whether E-1..E-7 explain the real Mac microphone failures (`--capture-debug`: levels, `legacy_peak_speech_frames`, `late_frames`, stop reason);
- endpointer parameters on real speech and noise; the real SDK frame cadence; whether the 250 ms tail and 1.5 s pre-ACK buffer are sufficient;
- real-model accuracy, latency and cost of the v3 assistant prompts on the preferred stack (Parakeet + Gemini 3.6 Flash);
- the physical G2 microphone (off) and long press (designed, disabled).

## 7. Argon focused re-check of `2434c20`: APPROVED

**Argon's runs:** backend 1691 passed, frontend 389 passed, and an offline bench identical to the manager's. Its original adversarial cases 1, 2, 3a, 3b and 3c are now all clarifications that keep the stated or pending amount and never bring back @alex. It made 47 further probes of `unrecognized_name_slot`. There are no blocker, medium or low findings.

**Two informational residuals, accepted:**
- **I-1, possible false negatives:** "Carol, five grams", "five grams Carol", "charge um carol five grams", "charge customer carol five grams", and "charge bill five grams" (Bill is also an action word). Each can still give an amount-only proposal, but only if the model *also* ignores its prompt and leaves `spoken_customer` null, *and* a customer is already shown on Ask Till.
  - Without a shown customer, the result is a MISSING_CUSTOMER clarification.
  - Every proposal is still only a form pre-fill: it is visible on the Use screen and on the Discard-first confirm card before Send.
  - The real-microphone checklist (M-7) watches for it.
- **I-2, false positives:** "charge five grams for coffee" and "charge up to five grams" become an UNKNOWN_CUSTOMER clarification when the model leaves the name null. This is safe: a clarification, the amount kept, and no payment.

The reviewed and approved application commit is `2434c20`. The kit is built from the commit that adds this section (documentation only).
