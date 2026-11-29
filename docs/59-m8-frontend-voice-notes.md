# 59. M8 frontend voice notes (VOICE_CHARGE implementation)

**Status:** implemented and tested **offline only**, on branch `m8/voice-frontend` (from `2a2d6d6`, which holds the M8 backend `f374ef1` and the design in [docs58](58-m8-voice-interaction-design.md)). No provider request, no credentials, no deployment, push, merge or payment.

**Spec:** [docs58](58-m8-voice-interaction-design.md) as approved, with the manager decisions below overriding it; protocol from [docs57](57-m8-backend-voice-notes.md); [docs56](56-m7d-closeout-and-m8-plan.md) §3.2 and §6; [docs48](48-m7a-native-merchant-design.md); [docs54](54-m7d-progressive-amount-editor.md).

**Core rule (unchanged):** voice only fills the New Charge form. No voice path sends `prepare_charge` or `confirm`. The only order path is:

1. explicit `[Prepare Draft ->]` on the hub;
2. the confirm card, with `[Discard Draft (Safe)]` focused;
3. Down;
4. `[Send Request]`.

## 1. Manager decisions as implemented

| # | Decision | Implementation |
|---|---|---|
| 1 | Entry is from Home only | Home row 6 is now `[Voice Charge]`, route `VOICE_CHARGE` (it was `VOICE_SHORTCUT`). The New Charge hub keeps its 4 rows. |
| 2 | 32-character usernames | Every handle line goes through `LineBuilder.handle`, which falls back to a one-character focus marker (`>@<32 chars>`, 34 characters). Usernames are never clipped. |
| 3 | Double-tap is native exit from every state | The SDK bridge is unchanged: it calls `handleDoubleTapExit`, then `audioControl(false)`, then `shutDownPageContainer(1)`. `MerchantApp.handleDoubleTapExit` first closes the store mic (sending `discard_draft` if a session exists), then resets the voice state to idle. It never navigates. |
| 4 | Merge rule | A field the result states overwrites. An unstated field keeps the current value, which is the hub selection or, on Speak Again, the prior proposal. `Customer: not heard` / `Amount: not heard` appear only when no current value exists. The status line names what this utterance set (`VOICE \| SET CUSTOMER`, `VOICE UPDATED \| AMOUNT`). A kept amount reads `0.5 GRAM (kept)`. After Speak Again, footer line 2 shows the change (`Changed: 0.3 -> 1 GRAM`, `Changed from @johaan_jis`). The rule is applied in `mergeVoiceProposal` and `applyProposalToSelection` (`merchant-model.ts`), and holds for Use, Use with partial results, a candidate pick and Speak Again. |
| 5 | Voice never prepares or confirms | `[Use in New Charge ->]` and a candidate pick only write `nav.selection` and go to the hub. Focus lands on `prepare` when both fields are present, otherwise on `customer` (no customer and a roster of more than one) or `amount`. The hub then shows `NEW CHARGE \| VOICE FILLED` and `Voice: tap Prepare to check`. |
| 6 | Mic gate | See §2. |
| 7 | Simulation | A companion `?preview=1` panel button, `[Run Simulated Voice on Glasses]`, calls `MerchantApp.startSimulatedVoice(text)`. That sends `listen_start {simulation:true, simulation_text}` and shows the run on the glasses VOICE_CHARGE screen. Every simulated screen is labelled `SIM` (for example `SIM VOICE \| SET BOTH` and, on the hub, `NEW CHARGE \| SIM VOICE`). The glasses cannot start a simulated run: without the live gate there is no `[Start Listening]` or `[Speak Again]` row. |
| 8 | Budgets | Lens budgets are 28 characters per line, or 34 for a line holding only a handle, with regions of 1, 2 and 2 lines. The companion mirror is identical by construction (one shared view model), and parity is asserted in tests. Long press and the menu stay gated off, and VOICE_CHARGE is also on the menu-blocked list. |

## 2. Mic gate and format check

**When the mic may open.** `voiceGate()` and `TillFlowStore.canStartMerchantVoice()` both require all of the following, and `audioControl(true)` is never called otherwise:

- the backend snapshot advertises the capability `voice_proposal`;
- `snapshot.voice.live_configured === true`;
- the explicit kit flag `?voice=sim`. `config.ts` (`isVoiceSimMode`) accepts exactly one `voice=sim`, and `main.ts` uses it to set `nativeVoiceGate.verifiedFormatGate` and `liveBackendConfigured` for that session only;
- an attached native audio bridge. Preview mode never attaches one;
- a healthy, authenticated connection.

**What the screen shows otherwise.** VOICE_CHARGE reads `Voice not configured` and gives the reason on the second line:

- `Backend has no voice form`
- `Backend voice is offline`
- `Needs ?voice=sim kit flag`
- `No glasses mic bridge`

**Re-check at the ACK.** The gate is checked again in `handleVoiceListening` at the moment the mic would open. A server `listening {simulation:true}` reply to a native start is refused.

**Runtime format check.** This lives in `MerchantApp.sendVoiceAudioFrame` and applies to native frames only. Each frame must be:

- non-empty;
- an even number of bytes;
- exactly 3200 bytes (100 ms at 16 kHz mono) for each of the first 5 frames.

On a violation the app calls `store.handleNativeAudioFailure('Mic format error')`. That calls `audioControl(false)` through the hooks, sends `discard_draft`, and does not forward the frame. The screen shows `! MIC FORMAT ERROR`, with focus on `[Go to + New Charge]`.

**Physical G2 and the Phone mic.** There is no physical-G2 path and no Phone source. Phone audio events are still ignored by the bridge.

## 3. State machine

The stored phase is `nav.voice.phase`, one of `IDLE`, `ACTIVE`, `PROPOSAL`, `AMBIGUITY`, `REFUSED` or `ERROR`. The docs58 sub-states are derived from it by `voiceChargeSubstate()`:

- `IDLE` becomes `READY` or `NOT_CONFIGURED`, depending on the mic gate;
- `ACTIVE` becomes `STARTING`, `LISTENING` or `PROCESSING`, following `flow.voice.phase`;
- `PROPOSAL` becomes `PROPOSAL_COMPLETE` or `PROPOSAL_PARTIAL`;
- `AMBIGUITY`, `REFUSED` and `ERROR` map to `AMBIGUITY`, `REFUSED` and `VOICE_ERROR`.

`MerchantApp.syncVoice()` runs on every reconcile:

- **Session ended with no result.** The store has no session, yet the phase is still `ACTIVE`. This covers a server or mic error, an unhealthy watcher, and a gate refusal. The phase becomes `VOICE_ERROR`, using the seller-safe text from `classifyVoiceError` and `voiceErrorCopy`.
- **Disconnect.** The screen returns to the retained proposal, or to READY, with the notice `Disconnected: speak again`.
- **New sub-state.** It receives its default focus.

**Stale frames.** A frame is applied only when the store accepts it for the active `voice_id` (after the ACK), while the route is VOICE_CHARGE and the phase is `ACTIVE`. Everything else is ignored: frames for another `voice_id`, frames that arrive after Cancel, Back, double-tap or disconnect, and voice-scoped `confirm` drafts.

**Client re-validation.** Each `voice_proposal` is checked again against the current roster and the 20 GRAM limit. These become refusals that leave the hub unchanged:

- an unknown customer, or a username that does not match;
- an amount that is 0 or over 20 GRAM;
- more than 5 candidates;
- a customer together with candidates.

**Live transcripts.** They use `cadenceHint: 'transcript'` on the legacy `LISTENING` screen category, so the bridge's ≤ 2 Hz partial throttle applies.

## 4. Backend change (kit spend ledger)

`app.voice_bench.LedgeredChargeParser` wraps the kit's live `ClaudeChargeParser`. `app.voice_kit.build_app` always wraps it. Before each live parse it:

- computes the worst case: request bytes plus `TOOL_OVERHEAD_TOKENS` as input, and `max_tokens` as output, at that model's price;
- opens the same `SpendLedger` (`~/.till/voice-bench-ledger.json`, with the US$5.00 total cap shared with `app.voice_bench`);
- refuses with `VoiceError("Voice spend limit reached")` if the worst case exceeds the remaining cap, so nothing is sent;
- otherwise reserves the worst case, with fsync, before sending.

After the request it settles from the returned usage. If no usage came back, the request stays charged at its worst case.

| Situation | What happens |
|---|---|
| Ledger unreadable, or held by a bench run | `VoiceError("Voice spend limit unavailable")`; nothing is sent and the ledger is never reset |
| Currency refusal | Decided locally: nothing is sent and nothing is reserved |
| While the ledger is held | No await, so the ledger is opened per operation and never stays locked |

The kit startup text in `voice_kit.py` states this. Nothing else in the backend changed. Tests are in `tests/test_m8_voice_kit_ledger.py` (9 tests).

## 5. Deviations from docs58 (manager decisions win)

| ID | Deviation | Reason |
|---|---|---|
| F-1 | The design's variants that erased a field on a partial result were replaced by the merge rule. Use with a partial result keeps the hub value instead of setting `customer: null` / `amountNano: ''`. | Manager decision 4. |
| F-2 | Because the hub always holds an amount (default 0.5 GRAM), a customer-only result shows `<hub amount> (kept)`. `Amount: not heard` appears only when no valid hub amount exists. | Literal application of decision 4: "not heard" appears only when no current value exists. |
| F-3 | There is no "replaces hub selection" conflict screen (docs58 §4.6). Instead the status names the fields this utterance set, a kept amount shows `(kept)`, and after Speak Again the footer shows `Changed: …`. | Decision 4 ("show clearly which fields voice changed") covers the case without `manualSelectionTouched` tracking. |
| F-4 | The format check requires the first 5 frames to be exactly 3200 B and every frame to be even-length and non-empty. Later frames may be any even size up to 64,000 B. docs58 asked for every frame to be a multiple of 3200 B. The error text is `Mic format error`. | Manager decision 6 wording. |
| F-5 | Simulated runs start only from the companion `?preview=1` panel. On the glasses, a SIM result has no `[Speak Again]` row. The design had no simulation entry. | Decision 7: reachable in the companion only, never started from the glasses. |
| F-6 | `REFUSED` and `VOICE_ERROR` add `[Back to Proposal]` when a non-ambiguous proposal was retained. That restores it without touching the hub. | Design §4.3 Case A suggested a "Keep Previous Proposal" row. |
| F-7 | A single candidate is still shown as a pick list (AMBIGUITY with 1 row). | Explicit seller choice, with no auto-resolution. |
| F-8 | Prepare is not guarded when the customer is missing on a roster of more than one (docs58 §4.4). After Use, focus lands on `[Customer]` instead, and Prepare behaves as in M7C. | Keeps M7C hub behaviour and tests unchanged. |
| F-9 | Some lens copy differs: `* SIM LISTENING \| NO MIC`, `Speak again or use the hub`, refusal and error tags from `refusalCopy` / `voiceErrorCopy`, and the transcript tail window, which word-snaps differently (`...no wait sorry make that`). | All within 28 characters; rendered evidence is in §6. |
| F-10 | The legacy single-tap `TillFlowStore` voice confirm path is untouched. It is not reachable from `main.ts`, and the M8 backend no longer sends voice confirms. | Minimal change. |

## 6. Verification (this commit)

**g2-app**, with `TILL_RUN_INTEGRATION=1 TILL_RUN_M3_INTEGRATION=1 npm test`: 21 files, **302 passed**.

New tests:

| File | Tests | What it covers |
|---|---|---|
| `m8-voice-charge.test.ts` | 32 | States, text, merge, ambiguity, refusals, stale frames, gates, format, double-tap, disconnect, watcher, simulation, parsing |
| `m8-voice-safety.property.test.ts` | 2 | 1000 walks with the kit flag and 500 without, using adversarial voice frames |
| `m8-voice-sdk.mock-transport.test.ts` | 5 | The real SDK `audioControl` gate, the format stop, double-tap ordering |
| `m8-voice-dump.test.ts` | 2 | Every state, plus a 120-case parity and budget sweep |

The integration suites were fixed:

- `backend.integration`: the capability list now includes `voice_proposal`;
- `voice.backend.integration`: rewritten so that a proposal leads to Use, then a prefilled hub, then Prepare, the card, Send and PAID, and refusals leave the hub unchanged.

**Other checks:**

- `npm run typecheck` and `npm run build` are clean.
- Backend `pytest -q`: **1276 passed**.

The renderer dump is produced by `cd g2-app && TILL_DUMP_VOICE=1 npx vitest run tests/m8-voice-dump.test.ts -t "renders every voice state"`.

**Not verified here (needs the Mac kit):**

- the real simulator's audio cadence;
- live Deepgram or Claude;
- the manual checks V-0 to V-12 in [docs56](56-m7d-closeout-and-m8-plan.md) §6.
