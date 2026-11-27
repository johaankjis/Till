# 60. M8 integration, review and Mac kit (offline-tested; live AI not yet run)

**Status:**
- **Reviewed application commit:** `d6df273582bf8c4289885962e04be140e6dabde4`.
- **Followed by:** `77e123d`, a test-only fix for Argon's finding, then this record.
- **Testing so far:** offline only. No Deepgram or Claude call has been made and no key exists in this environment.
- **Not done:** no deployment, push, merge or payment. The physical G2 microphone is not enabled.

## 1. Commits (branch `milestone-7a/native-glasses-interaction`)

| Commit | Content | Author |
|---|---|---|
| `30f716e` | M7D closeout PASS and M8 approval (docs/56 §8) | manager |
| `f374ef1` | Backend: `voice_proposal`, voice confirm path removed, parser v2, Deepgram keyterms, `app.voice_kit`, `app.voice_bench` with the US$5 ledger (docs/57) | worker `claudeAgent` / `claude-opus-5-5`, branch `m8/voice-backend` |
| `2a2d6d6` | Voice interaction design (docs/58), cherry-picked from `1a0527f` | Argon `antigravity` / `gemini-4-argon`, branch `m8/voice-design` |
| `196de44` | Frontend VOICE_CHARGE, merge rule, mic gate, kit spend ledger (docs/59) | worker `claudeAgent` / `claude-opus-5-5`, branch `m8/voice-frontend` |
| `d6df273` | `?voice=sim` honoured only against a loopback backend, plus a regression test | manager |
| `77e123d` | Test-only: drain `voice_metrics` before the confirm assertions | manager (Argon finding 1) |

## 2. Manager review and decisions

- **Design (docs/58):**
  - Accepted, with four decisions: Home-only entry; `>@handle` for 32-character usernames; double-tap is always native exit; and a partial proposal never erases hub values. The design had blanked the unheard field.
  - Argon's summary misdescribed its own document (double-tap navigation, clipped handles, `VOICE !OVR` labels). The document itself was correct, and its citations checked out.
- **Backend:**
  - `confirm` reaches `create_order` only for the draft stored by `prepare_charge` on the same connection.
  - Key files: regular, not a symlink, owned by the user, mode 600, re-checked after opening.
  - The spend ledger reserves the worst case before each request. I asked for kit live calls to be counted too (done in `196de44`).
- **Frontend:** Prepare is reachable only from the hub row, and Send only from the card.
- **Gap found and closed (`d6df273`):** `?voice=sim` previously didn't require a loopback backend. On a deployed build, the URL flag plus a backend advertising live voice would have opened the microphone.

## 3. Argon exact-commit review of `d6df273`: APPROVED

**Findings:**
1. **Low, test-only:** a race in `test_full_voice_cycle_yields_only_a_proposal`, observed as 1 failure in Argon's run. Fixed in `77e123d`. The file passed 8 of 8 runs, and the full suite passes.
2. **Informational:** legacy M3 single-tap confirm methods remain in `TillFlowStore`. They are unreachable because `MerchantApp` sets `merchantNavigation: true`, and the backend never sends a voice `confirm`. Accepted as F-10.

**Verified by Argon and consistent with the manager's own reading:**
- no voice path reaches `create_order`, `prepare_charge` or `confirm`;
- the six-part mic gate;
- the mic closes before `shutDownPageContainer(1)`;
- Glasses source only;
- key-file and ledger protections;
- the raw renderer dump: every state `violations: none`, with companion parity. It is identical to the worker's and the manager's output.

**Reliability note:** parts of Argon's report don't match the code. It named tool fields (`status`, `amount_gram`, `reason`) and a `_CURRENCY_RE` that don't exist, and its descriptions of D-1 to D-8 aren't the worker's deviations. So its deviation verdicts are not relied on.
- The manager accepts D-1 to D-8 (docs/57 §6) and F-1 to F-10 (docs/59 §5) on their own documented reasoning.
- The actual parser v2 schema is `amount_decimal`, `customer_username`, `customer_candidates`, `asset` and `intent` (docs/57).

## 4. Regressions (manager, integrated tree)

| Check | Result |
|---|---|
| Frontend, both localhost integrations enabled (`d6df273`) | 21 files, **303 passed** |
| Typecheck / build | clean / OK |
| Backend (`77e123d`) | **1276 passed**, 87 subtests |
| `python -m app.voice_bench --offline` | 70 cases. Offline parser: 45.7% exact, **0.0% false proposals**. Mocked Claude pipeline: 100%. Nothing billed. |
| Kit rehearsal (Python and simulator stand-ins, dummy keys, throwaway HOME) | `s setup` upgrade; `s keys` (hidden prompts, files 0600, whitespace refused); `s keys-check` (refuses mode 644); `s voice` offline (capability `voice_proposal`, `live_configured: false`, a simulated utterance gave only `voice_proposal`, never `confirm`); `s bench`; `s spend` |

## 5. Not yet verified

- real Deepgram and Claude accuracy, latency and cost (needs your keys; within the US$5 cap);
- the simulator's real microphone `audioEvent` cadence and format on the Mac;
- V-0 to V-12 on the real simulator;
- the physical G2 microphone, which stays off and is out of M8.
