# 58. M8 Voice-to-Charge Glasses Interaction Design (`VOICE_CHARGE`, `576×288` Monochrome Lens)

**Status:** Interaction design artifact for Milestone 8 (`m8/voice-design`, based on `30f716eaca4aef57df661abcfb57e465feba3be1`). Design document only; zero source code, backend, database, or deployment changes are made by this document.  
**Governing authority:** [`docs/56-m7d-closeout-and-m8-plan.md`](56-m7d-closeout-and-m8-plan.md) §2–§3, §6, §8; [`docs/48-m7a-native-merchant-design.md`](48-m7a-native-merchant-design.md) §1–§5; [`docs/47-m7a-gesture-capability-matrix.md`](47-m7a-gesture-capability-matrix.md) §2–§5; [`docs/54-m7d-progressive-amount-editor.md`](54-m7d-progressive-amount-editor.md) §1–§6.

---

## 1. Current Baseline ("Today" Evidence with `file:line` Citations) & Approved M8 Rules

Every claim below about the existing repository at commit `30f716e` cites the exact file and line range. Proposed M8 protocol and UI additions are explicitly labelled **`PROPOSED (M8)`**.

### 1.1 Verified Baseline in `g2-app/` and `backend/` Today (`30f716e`)

1. **Lens Geometry & Character Budgets (`g2-app/src/lens-view-model.ts`):**
   - Logical canvas is `576×288` px (`LENS_CANVAS` at [`g2-app/src/lens-view-model.ts:42-50`](../g2-app/src/lens-view-model.ts#L42-L50)) with three non-overlapping `TextContainerProperty` regions (`LENS_REGIONS` at [`g2-app/src/lens-view-model.ts:94-137`](../g2-app/src/lens-view-model.ts#L94-L137)):
     - `status` (`containerID = 1`, `x=32, y=20, w=512, h=36`, `paddingLength=0`, `defaultTextColor=2`, `isEventCapture=0`, `maxLines=1`);
     - `primary` (`containerID = 2`, `x=24, y=68, w=528, h=88`, `paddingLength=8`, `defaultTextColor=4`, `isEventCapture=1`, `maxLines=2`);
     - `footer` (`containerID = 3`, `x=32, y=168, w=512, h=76`, `paddingLength=0`, `defaultTextColor=2`, `isEventCapture=0`, `maxLines=2`).
   - Region UTF-8 byte caps are `status: 120`, `primary: 220`, `footer: 220` (`LENS_REGION_MAX_BYTES` at [`g2-app/src/lens-view-model.ts:142-143`](../g2-app/src/lens-view-model.ts#L142-L143)), well within the 999-byte firmware cap (`LENS_TEXT_MAX_BYTES = 999` at [`g2-app/src/lens-view-model.ts:53`](../g2-app/src/lens-view-model.ts#L53)).
   - Single-line character budgets ([`g2-app/src/lens-view-model.ts:56-62, 160-162`](../g2-app/src/lens-view-model.ts#L56-L62)):
     - Normal lines (`kind: 'normal'`): `LENS_SINGLE_LINE_BUDGET = 28` printable ASCII characters (`PRINTABLE_ASCII_LINE_RE = /^[\x20-\x7e]*$/` at [`g2-app/src/lens-view-model.ts:158`](../g2-app/src/lens-view-model.ts#L158)).
     - Dedicated handle-only lines (`kind: 'handle'`, allowed in `primary` only): `LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS = 34` characters, matching `HANDLE_ONLY_LINE_RE = /^(?:> ?| {1,2})?@[\x21-\x7e]{1,32}$/` ([`g2-app/src/lens-view-model.ts:157, 208-215`](../g2-app/src/lens-view-model.ts#L157)).
   - For 32-character maximum Telegram usernames (`@` + 32 chars = 33 chars), `LineBuilder.handle` in [`g2-app/src/merchant-lens.ts:96-109`](../g2-app/src/merchant-lens.ts#L96-L109) uses a 1-character prefix (`'>'` or `' '`) so `>@<32_chars>` or ` @<32_chars>` is 34 characters (`<= 34`) and still matches `HANDLE_ONLY_LINE_RE`.
   - `fitLensLine` ([`g2-app/src/lens-view-model.ts:176-187`](../g2-app/src/lens-view-model.ts#L176-L187)) picks the first candidate `<= budget` without truncating; `auditLensRegion` ([`g2-app/src/lens-view-model.ts:194-226`](../g2-app/src/lens-view-model.ts#L194-L226)) validates line counts, character budgets, `HANDLE_ONLY_LINE_RE`, printable ASCII, and byte caps.
   - Companion mirror parity: `renderCompanionMirror` ([`g2-app/src/companion-mirror.ts:21-36`](../g2-app/src/companion-mirror.ts#L21-L36)) writes `view.regions.status`, `view.regions.primary`, and `view.regions.footer` directly from the shared `LensViewModel` ([`g2-app/src/main.ts:237-238, 542-546`](../g2-app/src/main.ts#L542-L546)).

2. **Merchant Navigation & Voice Placeholder Today (`g2-app/src/merchant-model.ts`, `merchant-lens.ts`, `merchant-nav.ts`):**
   - Route #11 is `'VOICE_SHORTCUT'` (`MerchantRoute` at [`g2-app/src/merchant-model.ts:30-46, 55-71`](../g2-app/src/merchant-model.ts#L30-L46)), entered from Home row 6 (`row('voice', 'Voice Shortcut')` at [`g2-app/src/merchant-model.ts:602`](../g2-app/src/merchant-model.ts#L602); `activate` in [`g2-app/src/merchant-nav.ts:653`](../g2-app/src/merchant-nav.ts#L653)).
   - Today `VOICE_SHORTCUT` is a static gate screen (`buildVoice` in [`g2-app/src/merchant-lens.ts:921-930`](../g2-app/src/merchant-lens.ts#L921-L930): `VOICE SHORTCUT | MIC: GATED` / `LIVE MIC GATED OFF` / `Use [+ New Charge] presets`) with two rows (`row('new', 'Go to + New Charge')` and `row('home', '< Back Home')` at [`g2-app/src/merchant-model.ts:725-726`](../g2-app/src/merchant-model.ts#L725-L726), default focus `'new'` at [`g2-app/src/merchant-model.ts:786-787`](../g2-app/src/merchant-model.ts#L786-L787)).
   - Today `MerchantApp.handleConfirmDraft` ([`g2-app/src/merchant-nav.ts:464-499`](../g2-app/src/merchant-nav.ts#L464-L499)) requires `this.nav.awaitingPrepare && this.nav.route === 'NEW_CHARGE_HUB' && flow.connection === 'authenticated' && draft.voice_id === undefined`; any draft with `voice_id !== undefined` is rejected as unsolicited via `this.store.discardUnsolicitedDraft()` ([`g2-app/src/merchant-nav.ts:471-474`](../g2-app/src/merchant-nav.ts#L471-L474), [`g2-app/src/flow-state.ts:1783-1791`](../g2-app/src/flow-state.ts#L1783-L1791)).
   - Today `MerchantApp` forwards `handleVoiceListening`, `handleVoiceTranscript`, `handleVoiceProcessing`, and `handleVoiceMetrics` to `this.store` ([`g2-app/src/merchant-nav.ts:578-592`](../g2-app/src/merchant-nav.ts#L578-L592)), but `buildMerchantLensView` does not render any active voice session on the merchant screens.

3. **Confirmation Safety Invariants Today (`g2-app/src/merchant-model.ts`, `merchant-nav.ts`, `sdk-bridge.ts`, `flow-state.ts`):**
   - `CONFIRM_CHARGE` is a bordered card screen (`CARD_SCREENS` at [`g2-app/src/merchant-model.ts:81-85`](../g2-app/src/merchant-model.ts#L81-L85)) with clamped focus (`CLAMPED_FOCUS_SCREENS` at [`g2-app/src/merchant-model.ts:88-92`](../g2-app/src/merchant-model.ts#L88-L92); `handleScroll` clamps `idx + direction` to `0..rows.length - 1` at [`g2-app/src/merchant-nav.ts:617-619`](../g2-app/src/merchant-nav.ts#L617-L619)).
   - Default focus on `CONFIRM_CHARGE` is always `'discard'` (`1/2 > [Discard Draft (Safe)]`, [`g2-app/src/merchant-model.ts:651, 764-765`](../g2-app/src/merchant-model.ts#L764-L765); [`g2-app/src/merchant-nav.ts:485`](../g2-app/src/merchant-nav.ts#L485)).
   - `MerchantApp.sendConfirm` ([`g2-app/src/merchant-nav.ts:756-766`](../g2-app/src/merchant-nav.ts#L756-L766)) is the sole caller of `this.store.confirmDraft(confirm.draftId)` ([`g2-app/src/flow-state.ts:1700-1719`](../g2-app/src/flow-state.ts#L1700-L1719)), and requires `view.merchantScreen === 'CONFIRM_CHARGE' && view.focusedRowId === 'send' && view.sendAvailable`.
   - At the SDK bridge layer, `CLICK_EVENT` on `current.screen === 'CONFIRM'` is dropped unless `committedScreen === 'CONFIRM'`, `committedConfirmDeliveryIdentity === current.lensView.confirmDeliveryIdentity`, and `styleCommittedForConfirm` is true ([`g2-app/src/sdk-bridge.ts:937-958`](../g2-app/src/sdk-bridge.ts#L937-L958)).
   - Double-tap (`OsEventTypeList.DOUBLE_CLICK_EVENT = 3`) is checked before `CLICK_EVENT` in [`g2-app/src/sdk-bridge.ts:894-905`](../g2-app/src/sdk-bridge.ts#L894-L905): it sets `renderStopped = true`, clears render timers, calls `flow.handleDoubleTapExit()` (which stops native mic capture, clears voice timers, and sends `discard_draft` if transient state existed at [`g2-app/src/flow-state.ts:1608-1622`](../g2-app/src/flow-state.ts#L1608-L1622) and [`g2-app/src/merchant-nav.ts:943-949`](../g2-app/src/merchant-nav.ts#L943-L949)), calls `stopNativeMic()` (`bridge.audioControl(false)` at [`g2-app/src/sdk-bridge.ts:454-464`](../g2-app/src/sdk-bridge.ts#L454-L464)), and invokes `bridge.shutDownPageContainer(1)`.
   - `LONG_PRESS_EVENT` (`9`) and `menuItemClickEvent` are gated off by default (`DEFAULT_MERCHANT_GATES = { longPress: false, menu: false }` at [`g2-app/src/merchant-model.ts:207-210`](../g2-app/src/merchant-model.ts#L207-L210); ignored in [`g2-app/src/sdk-bridge.ts:843-851, 882-890`](../g2-app/src/sdk-bridge.ts#L843-L851)). `LONG_PRESS_RELEASE_EVENT` (`10`) is unconditionally ignored ([`g2-app/src/sdk-bridge.ts:876-881`](../g2-app/src/sdk-bridge.ts#L876-L881)).

4. **Audio Capture, Gating & Bounds Today (`g2-app/src/sdk-bridge.ts`, `flow-state.ts`, `voice-audio.ts`, `backend/app/voice_connection.py`):**
   - `startNativeMic` in [`g2-app/src/sdk-bridge.ts:466-501`](../g2-app/src/sdk-bridge.ts#L466-L501) opens the microphone exclusively via `bridge.audioControl(true, AudioInputSource.Glasses)` ([`g2-app/src/sdk-bridge.ts:476`](../g2-app/src/sdk-bridge.ts#L476)). If `opened !== true` or the promise rejects, it calls `flow.handleNativeAudioFailure('G2 microphone failed to open')` or `'G2 microphone open error'` ([`g2-app/src/sdk-bridge.ts:488, 499`](../g2-app/src/sdk-bridge.ts#L488)).
   - `handleEvent` in [`g2-app/src/sdk-bridge.ts:855-865`](../g2-app/src/sdk-bridge.ts#L855-L865) forwards `event.audioEvent.audioPcm` to `flow.sendVoiceAudioFrame(event.audioEvent.audioPcm, { source: 'native' })` **only** when `micOpen && micSessionVoiceId !== null && event.audioEvent.source === AudioInputSource.Glasses && event.audioEvent.audioPcm instanceof Uint8Array`, and returns immediately so audio events never fall through to `CLICK_EVENT`.
   - `TillFlowStore.canStartNativeVoice()` ([`g2-app/src/flow-state.ts:690-722`](../g2-app/src/flow-state.ts#L690-L722)) checks five gates in order:
     1. `this.nativeVoiceGate.verifiedFormatGate` (else `'Mic blocked: format unverified'`);
     2. `this.nativeVoiceGate.liveBackendConfigured` (else `'Mic blocked: no live backend'`);
     3. `this.isHealthyForNewCharge()` (`connection === 'authenticated' && snapshot !== null && snapshot.watcher.status === 'healthy'` at [`g2-app/src/flow-state.ts:675-681`](../g2-app/src/flow-state.ts#L675-L681), else `'Voice blocked: backend offline'`);
     4. `this.snapshot?.voice?.live_configured === true` (else `'Mock backend refuses mic'`);
     5. `this.nativeAudioHooks !== null` (else `'No native G2 audio bridge'`).
     Both `verifiedFormatGate` and `liveBackendConfigured` default to `false` ([`g2-app/src/flow-state.ts:529-532`](../g2-app/src/flow-state.ts#L529-L532)) and nothing in `main.ts` sets them today ([`docs/56-m7d-closeout-and-m8-plan.md:58`](56-m7d-closeout-and-m8-plan.md#L58)).
   - Simulator audio specification (`evenhub-simulator@0.9.5` `README.md:109-116`, [`docs/56-m7d-closeout-and-m8-plan.md:73`](56-m7d-closeout-and-m8-plan.md#L73)): sample rate `16000`, signed 16-bit little-endian PCM (`s16le`), `100 ms` per event (`3200` bytes, `1600` samples), selectable via `--list-audio-input-devices` and `--aid <AID>` (`README.md:35-37, 60-61`).
   - Backend and frontend audio bounds ([`backend/app/voice_contracts.py:5-9, 14-26`](../backend/app/voice_contracts.py#L5-L26), [`backend/app/voice_connection.py:122-149`](../backend/app/voice_connection.py#L122-L149), [`g2-app/src/types.ts:9-14`](../g2-app/src/types.ts#L9-L14), [`g2-app/src/voice-audio.ts:19-23`](../g2-app/src/voice-audio.ts#L19-L23), [`g2-app/src/flow-state.ts:1192-1281`](../g2-app/src/flow-state.ts#L1192-L1281)):
     - Format: `encoding: 's16le'`, `sample_rate: 16000`, `channels: 1`, `sample_width_bits: 16` (`32,000` bytes/sec).
     - Frame cap: `MAX_AUDIO_FRAME_BYTES = 64000` bytes, even byte length (`len(pcm) % 2 == 0`).
     - Total capture cap: `MAX_AUDIO_BYTES = 960000` bytes = `MAX_VOICE_SECONDS = 30` seconds (`deadline()` task in [`backend/app/voice_connection.py:122-128`](../backend/app/voice_connection.py#L122-L128) and `scheduleVoiceMaxDurationTimer` in [`g2-app/src/flow-state.ts:2153-2161`](../g2-app/src/flow-state.ts#L2153-L2161)).
     - Silence auto-stop after speech: `1.5 s` (`VOICE_SILENCE_STOP_MS = 1500` in [`g2-app/src/types.ts:13`](../g2-app/src/types.ts#L13); `48,000` bytes after speech energy `abs(sample) > 300` in [`backend/app/voice_connection.py:141-148`](../backend/app/voice_connection.py#L141-L148), and `DEFAULT_SPEECH_PEAK_THRESHOLD = 250` in [`g2-app/src/voice-audio.ts:23, 163-177`](../g2-app/src/voice-audio.ts#L23) / [`g2-app/src/flow-state.ts:1250-1267, 2163-2175`](../g2-app/src/flow-state.ts#L1250-L1267)). Silence before speech is never accumulated.
     - Partial transcript render cadence: throttled to `DEFAULT_TRANSCRIPT_MIN_INTERVAL_MS = 500` ms (`<= 2 Hz`) in [`g2-app/src/sdk-bridge.ts:79, 600-630, 781-808`](../g2-app/src/sdk-bridge.ts#L781-L808).

### 1.2 Approved M8 Rules & Protocol Contract (`PROPOSED (M8)`, [`docs/56-m7d-closeout-and-m8-plan.md:82-139`](56-m7d-closeout-and-m8-plan.md#L82-L139))

1. **Speech Only Populates the New Charge Form (`NEW_CHARGE_HUB`):**
   - Voice never creates a draft or an order.
   - **PROPOSED (M8):** The backend removes `voice.proposal()` and no longer emits `confirm` frames for voice sessions ([`docs/56-m7d-closeout-and-m8-plan.md:93-95`](56-m7d-closeout-and-m8-plan.md#L93-L95)).
   - Instead, when `VoiceConnection.stop()` finishes STT and parsing, the backend sends:
     ```ts
     // PROPOSED (M8) server -> client frame
     export interface VoiceProposalMessage {
       type: 'voice_proposal'
       voice_id: string
       transcript: string
       customer: CustomerRosterEntry | null // { customer_id: number; username: string } | null
       amount_nano: string | null           // positive integer nano string <= '20000000000', or null
       candidates: CustomerRosterEntry[]    // 0..5 seller-roster entries when customer is ambiguous
       message: string | null               // seller-safe refusal/hint when incomplete or refused
       simulation: boolean
     }
     ```
   - The backend continues to emit `listening {voice_id, simulation}`, `transcript {voice_id, text, is_final, simulation}`, `processing {voice_id}`, `voice_metrics {voice_id, simulation, metrics}`, and voice-scoped `error {type: 'error', stage: 'voice', voice_id, message}` frames ([`backend/app/voice_connection.py:75, 120, 163, 178`](../backend/app/voice_connection.py#L75)).
   - **PROPOSED (M8):** `snapshot.capabilities` adds `'voice_proposal'` alongside M7C's `'prepare_params' | 'customers' | 'list_orders' | 'get_order'` ([`docs/56-m7d-closeout-and-m8-plan.md:97`](56-m7d-closeout-and-m8-plan.md#L97)), and `snapshot.voice.live_configured` continues to advertise whether live STT + Claude are configured on the backend.

2. **Simulator Kit Flag & Strict First-Frame PCM Verification (`PROPOSED (M8)`):**
   - Physical G2 microphone remains gated off in M8 ([`docs/56-m7d-closeout-and-m8-plan.md:75, 137, 195`](56-m7d-closeout-and-m8-plan.md#L137)).
   - **PROPOSED (M8):** In `g2-app/src/config.ts`, an explicit URL query parameter `?voice=sim` enables the simulator microphone kit flag (`voiceSimMode: boolean`), which sets `verifiedFormatGate: true` and `liveBackendConfigured: true` for the simulator session ([`docs/56-m7d-closeout-and-m8-plan.md:134`](56-m7d-closeout-and-m8-plan.md#L134)).
   - The microphone opens via `bridge.audioControl(true, AudioInputSource.Glasses)` **only** when all of the following hold:
     1. `?voice=sim` kit flag is present (`verifiedFormatGate === true` and `liveBackendConfigured === true`);
     2. Real Even Hub bridge is connected (`allowNativeAudioHooks === true`, `nativeAudioHooks !== null`);
     3. Connection is authenticated and `snapshot.watcher.status === 'healthy'`;
     4. `snapshot.capabilities` includes `'voice_proposal'`, `'prepare_params'`, and `'customers'`;
     5. `snapshot.voice?.live_configured === true`.
   - **First-Frame Format Gate (`PROPOSED (M8)`, [`docs/56-m7d-closeout-and-m8-plan.md:135`](56-m7d-closeout-and-m8-plan.md#L135)):** When native simulator capture starts, the first incoming `audioEvent` frames are checked before/as they stream: every frame must be an `AudioInputSource.Glasses` `Uint8Array` of `3,200`-byte aligned s16le PCM (`byteLength > 0 && byteLength % 3200 === 0 && byteLength <= 64000`, matching the simulator's `100 ms` = `3,200`-byte specification in `evenhub-simulator/README.md:111-115`). If any frame violates 3,200-byte alignment (or is empty/odd/oversized), capture aborts immediately (`bridge.audioControl(false)` + `discard_draft`) and transitions to the **`VOICE_ERROR` (`Mic format unverified`)** state.
   - Without `?voice=sim`, or when `snapshot.voice?.live_configured !== true` or `'voice_proposal'` capability is absent, `VOICE_CHARGE` renders the **`NOT_CONFIGURED` (`Voice not configured`)** state and `bridge.audioControl(true, ...)` is **never** called.

---

## 2. Deliverable 1: `VOICE_CHARGE` State Machine & Mermaid Diagram

In M8, screen #11 (`VOICE_SHORTCUT` in [`g2-app/src/merchant-model.ts:45`](../g2-app/src/merchant-model.ts#L45) / [`docs/48-m7a-native-merchant-design.md:103, 606`](48-m7a-native-merchant-design.md#L103)) is replaced by **`VOICE_CHARGE`** (with Home Dashboard row 6 updated to `[Voice Charge]` or retaining id `'voice'`).

Rather than exploding top-level `MerchantRoute` values, `VOICE_CHARGE` owns a deterministic sub-state machine (`VoiceChargeSubstate`) inside `MerchantNavState.voiceCharge`:

| Sub-state ID | Purpose | Entry Condition | Active Mic? |
|---|---|---|---|
| `NOT_CONFIGURED` | Safe gate when live voice is not enabled | Entered `VOICE_CHARGE` when `?voice=sim` is absent, native audio hooks are absent, `!caps.voiceProposal`, or `snapshot.voice?.live_configured !== true` | **Never** (`micOpen = false`) |
| `READY` | Idle push-to-talk entry prompt (or ready for a correction utterance) | Entered `VOICE_CHARGE` from `HOME_DASHBOARD` (or `NEW_CHARGE_HUB`) with all voice gates satisfied | No (`micOpen = false`) |
| `STARTING` | Waiting for server `listening {voice_id}` ACK after Click on `[Start Listening]` / `[Speak Again]` | `listen_start {simulation: false, audio_format}` sent; waiting for server `listening` frame | No (opens only on `listening` ACK, [`g2-app/src/flow-state.ts:1123-1126`](../g2-app/src/flow-state.ts#L1123-L1126)) |
| `LISTENING` | Live microphone capture + partial transcript display (throttled `<= 2 Hz`) | Server `listening {voice_id, simulation: false}` received -> `bridge.audioControl(true, Glasses)` | **Yes** (`micOpen = true`) |
| `PROCESSING` | Mic closed; waiting for Deepgram `Finalize` flush + Claude `create_charge_v2` parse | Stopped by Click (`[Stop Listening]`), `1.5 s` silence after speech, `30 s` / `960,000 B` cap, or server `processing {voice_id}` frame | No (`stopNativeMic()` called immediately on stop/processing) |
| `PROPOSAL_COMPLETE` | Both `customer` and `amount_nano` resolved (either in one utterance or after a `Speak Again` merge) | `voice_proposal` (merged with prior baseline if from `Speak Again`) has non-null `customer` and valid `amount_nano` (`0 < amount <= 20 GRAM`), `candidates.length === 0` | No |
| `PROPOSAL_PARTIAL` | Exactly one of `customer` or `amount_nano` is resolved; the other is `null` | `voice_proposal` (after merge) has `customer !== null && amount_nano === null` OR `customer === null && amount_nano !== null` (and `candidates.length <= 1`) | No |
| `AMBIGUITY` | Spoken name matched 2..5 customers in the seller's roster (`candidates.length >= 2`) | `voice_proposal` has `customer === null` and `candidates.length` in `2..5` (with `amount_nano` either resolved or `null`) | No |
| `REFUSED` | Utterance understood or rejected by local validation, with zero usable fields and no prior baseline | `voice_proposal` has `customer === null`, `amount_nano === null`, `candidates.length === 0`, and a seller-safe `message` (e.g., unknown customer, currency refusal, `> 20 GRAM`, `0 GRAM`, `cancel`/`total_today`/`unknown` intent) | No |
| `VOICE_ERROR` | Transport, STT, parser, or microphone/format error | Server `error {stage: 'voice', voice_id, message}`, `handleNativeAudioFailure`, or 3,200-byte PCM format verification failure | No (`stopNativeMic()` called immediately) |

### 2.1 Mermaid State Diagram (`VOICE_CHARGE` Lifecycle & Hand-off to `NEW_CHARGE_HUB`)

```mermaid
stateDiagram-v2
    direction TB

    state "1. Home Dashboard (HOME_DASHBOARD)" as HOME_DASHBOARD
    state "2. New Charge Hub (NEW_CHARGE_HUB)" as NEW_CHARGE_HUB
    state "3. Customer Select (CUSTOMER_SELECT)" as CUSTOMER_SELECT
    state "4A. Amount Presets (AMOUNT_PRESET)" as AMOUNT_PRESET
    state "5A. Confirm Charge (CONFIRM_CHARGE) [Discard Default]" as CONFIRM_CHARGE
    state "0D. Offline Guard (GUARD_OFFLINE)" as GUARD_OFFLINE
    state "OS Exit (shutDownPageContainer(1))" as OS_EXIT

    HOME_DASHBOARD --> VC_ENTRY: Click [6 Voice Charge]
    NEW_CHARGE_HUB --> VC_ENTRY: Optional Click [Voice Charge]

    state "11. Voice Charge (VOICE_CHARGE)" as VOICE_CHARGE {
        state "Gate Check (canStartNativeVoice + voice_proposal cap)" as VC_ENTRY
        state "11A. Not Configured (NOT_CONFIGURED)" as NOT_CONFIGURED
        state "11B. Ready / Idle (READY)" as READY
        state "11C. Starting ACK Wait (STARTING)" as STARTING
        state "11D. Listening + Live Transcript (LISTENING)" as LISTENING
        state "11E. Processing STT + Parser (PROCESSING)" as PROCESSING
        state "11F. Complete Proposal (PROPOSAL_COMPLETE)" as PROPOSAL_COMPLETE
        state "11G. Partial Proposal (PROPOSAL_PARTIAL)" as PROPOSAL_PARTIAL
        state "11H. Customer Ambiguity (AMBIGUITY, 2..5 candidates)" as AMBIGUITY
        state "11I. Refused / Unresolved Utterance (REFUSED)" as REFUSED
        state "11J. Provider / Mic Error (VOICE_ERROR)" as VOICE_ERROR

        VC_ENTRY --> NOT_CONFIGURED: Gates off / no keys / no ?voice=sim
        VC_ENTRY --> READY: Gates OK + live_configured + voice_proposal

        READY --> STARTING: Click [Start Listening] (sends listen_start)
        STARTING --> LISTENING: Server listening {voice_id} -> audioControl(true, Glasses)
        STARTING --> VOICE_ERROR: Server error / timeout

        LISTENING --> LISTENING: Server transcript (partial/final, <= 2Hz primary upgrade)
        LISTENING --> PROCESSING: Click [Stop Listening] -> audioControl(false) + listen_stop
        LISTENING --> PROCESSING: 1.5s silence after speech -> audioControl(false) + listen_stop
        LISTENING --> PROCESSING: 30s / 960KB cap -> audioControl(false) + listen_stop
        LISTENING --> PROCESSING: Server processing {voice_id} -> audioControl(false)
        LISTENING --> VOICE_ERROR: Mic open fail / PCM != 3200B aligned / Server error

        PROCESSING --> PROPOSAL_COMPLETE: voice_proposal (merged customer + amount both present)
        PROCESSING --> PROPOSAL_PARTIAL: voice_proposal (only customer OR only amount present)
        PROCESSING --> AMBIGUITY: voice_proposal (2..5 customer candidates)
        PROCESSING --> REFUSED: voice_proposal (no fields + refusal message)
        PROCESSING --> VOICE_ERROR: Server error {stage: "voice"} (STT/Parser failure)

        PROPOSAL_COMPLETE --> STARTING: Click [Speak Again] (keeps baseline for merge -> listen_start)
        PROPOSAL_PARTIAL --> STARTING: Click [Speak Again] (keeps partial baseline -> listen_start)
        AMBIGUITY --> STARTING: Click [Speak Again] (keeps amount baseline -> listen_start)
        REFUSED --> STARTING: Click [Speak Again] (keeps prior baseline if any -> listen_start)
        VOICE_ERROR --> STARTING: Click [Speak Again] (keeps prior baseline if any -> listen_start)

        AMBIGUITY --> PROPOSAL_COMPLETE: Click [@candidate] (when amount already known -> or direct to Hub)
    }

    NOT_CONFIGURED --> NEW_CHARGE_HUB: Click [Go to + New Charge]
    NOT_CONFIGURED --> HOME_DASHBOARD: Click [< Back Home]
    READY --> NEW_CHARGE_HUB: Click [Go to + New Charge]
    READY --> HOME_DASHBOARD: Click [< Back Home]
    STARTING --> READY: Click [Cancel] (sends discard_draft)
    PROCESSING --> READY: Click [Cancel] (sends discard_draft)

    PROPOSAL_COMPLETE --> NEW_CHARGE_HUB: Click [Use in New Charge ->] (fills customer + amount, focus [Prepare Draft ->])
    PROPOSAL_PARTIAL --> NEW_CHARGE_HUB: Click [Use in New Charge ->] (fills known field, focus missing [Customer] or [Amount])
    AMBIGUITY --> NEW_CHARGE_HUB: Click [@candidate] (sets picked customer + known amount, focus [Prepare Draft ->] or [Amount])
    REFUSED --> NEW_CHARGE_HUB: Click [Go to + New Charge] (hub selection untouched)
    VOICE_ERROR --> NEW_CHARGE_HUB: Click [Go to + New Charge] (hub selection untouched)

    PROPOSAL_COMPLETE --> HOME_DASHBOARD: Click [< Back Home] (discards proposal, hub untouched)
    PROPOSAL_PARTIAL --> HOME_DASHBOARD: Click [< Back Home] (discards proposal, hub untouched)
    AMBIGUITY --> HOME_DASHBOARD: Click [< Back Home] (discards proposal, hub untouched)
    REFUSED --> HOME_DASHBOARD: Click [< Back Home] (hub untouched)
    VOICE_ERROR --> HOME_DASHBOARD: Click [< Back Home] (hub untouched)

    NEW_CHARGE_HUB --> CUSTOMER_SELECT: Click [Customer] (when customer missing)
    NEW_CHARGE_HUB --> AMOUNT_PRESET: Click [Amount] (when amount missing)
    NEW_CHARGE_HUB --> CONFIRM_CHARGE: Click [Prepare Draft ->] -> prepare_charge {customer_id, amount_nano}

    VOICE_CHARGE --> GUARD_OFFLINE: WS disconnect (closes mic first, clears transient voice session)
    VOICE_CHARGE --> OS_EXIT: Double-Tap from ANY sub-state (closes mic first, sends discard_draft, shutDownPageContainer(1))
```

### 2.2 Disconnect / Watcher-Degraded / Double-Tap Transitions from Every Sub-state

| Event | Sub-states Affected | Deterministic Transition & Cleanup |
|---|---|---|
| **WebSocket Disconnect (`handleDisconnected`)** | All `VOICE_CHARGE` sub-states (`NOT_CONFIGURED`..`VOICE_ERROR`) | 1. If in `LISTENING` (or `STARTING` with pending open), immediately calls `stopNativeMic()` (`bridge.audioControl(false)` in [`g2-app/src/sdk-bridge.ts:454-464`](../g2-app/src/sdk-bridge.ts#L454-L464)).<br>2. Cancels `voiceMaxDurationTimer` (`30 s`) and `voiceSilenceTimer` (`1.5 s`) ([`g2-app/src/flow-state.ts:804-805`](../g2-app/src/flow-state.ts#L804-L805)).<br>3. Clears transient `STARTING` / `LISTENING` / `PROCESSING` state so no stale frame can apply after reconnect.<br>4. `effectiveScreen()` overrides display to **`0D GUARD_OFFLINE`** (`! OFFLINE | RECONNECTING` / `CONNECTION LOST`, [`g2-app/src/merchant-nav.ts:176-189`](../g2-app/src/merchant-nav.ts#L176-L189)).<br>5. Existing `nav.selection` on `NEW_CHARGE_HUB` is untouched; no order or draft is created. On reconnect + snapshot, if the seller was in `STARTING`/`LISTENING`/`PROCESSING`, `VOICE_CHARGE` resets to `READY` with notice `'Disconnected: speak again'`; if the seller already had a local `PROPOSAL_COMPLETE`/`PROPOSAL_PARTIAL`/`AMBIGUITY` on screen, it remains inspectable locally or resets to `READY` if its candidate is no longer in `snapshot.customers`. |
| **Auth / Origin Rejection (`4401` / `4403`)** | All `VOICE_CHARGE` sub-states | Closes mic immediately (`stopNativeMic()`), clears voice timers and transient proposal state, and transitions `effectiveScreen()` to **`0B GUARD_UNPAIRED`** or **`0C GUARD_ORIGIN`** ([`g2-app/src/merchant-nav.ts:179-184`](../g2-app/src/merchant-nav.ts#L179-L184)). |
| **Watcher Becomes Unhealthy (`catching_up` / `error`)** | `READY`, `STARTING`, `LISTENING`, `PROCESSING` | Per [`g2-app/src/flow-state.ts:1024-1031`](../g2-app/src/flow-state.ts#L1024-L1031), active voice capture is aborted (`stopNativeMic()`) when `snapshot.watcher.status !== 'healthy'`. `VOICE_CHARGE` transitions to `VOICE_ERROR` with primary `CHARGES PAUSED: WATCHER` / `Wait until watcher healthy`. |
| **Double-Tap (`DOUBLE_CLICK_EVENT = 3`)** | **Every** `VOICE_CHARGE` sub-state (`NOT_CONFIGURED`, `READY`, `STARTING`, `LISTENING`, `PROCESSING`, `PROPOSAL_COMPLETE`, `PROPOSAL_PARTIAL`, `AMBIGUITY`, `REFUSED`, `VOICE_ERROR`) | 1. Sets `renderStopped = true` and clears render timers ([`g2-app/src/sdk-bridge.ts:898-900`](../g2-app/src/sdk-bridge.ts#L898-L900)).<br>2. Calls `flow.handleDoubleTapExit()`, which stops native capture (`stopNativeCaptureIfActive('double_tap_exit')`), clears voice timers, and sends `{type: 'discard_draft'}` if `voice !== null` ([`g2-app/src/flow-state.ts:1608-1615`](../g2-app/src/flow-state.ts#L1608-L1615)).<br>3. Calls `stopNativeMic()` (`bridge.audioControl(false)`) directly in [`g2-app/src/sdk-bridge.ts:902`](../g2-app/src/sdk-bridge.ts#L902).<br>4. Calls `bridge.shutDownPageContainer(1)` ([`g2-app/src/sdk-bridge.ts:903`](../g2-app/src/sdk-bridge.ts#L903)). Nothing is sent to `prepare_charge` or `confirm`. |

---

## 3. Deliverable 2: Exact Lens Text for Every State (With Character Counts & Truncation Rules)

Every screen below obeys the exact region line budgets (`status` = 1 line, `primary` = 2 lines, `footer` = 2 lines), normal line budget (`<= 28` ASCII chars), and dedicated handle-only line budget (`<= 34` ASCII chars in `primary` only, matching `HANDLE_ONLY_LINE_RE = /^(?:> ?| {1,2})?@[\x21-\x7e]{1,32}$/` in [`g2-app/src/lens-view-model.ts:157`](../g2-app/src/lens-view-model.ts#L157)). The companion mirror (`renderCompanionMirror` in [`g2-app/src/companion-mirror.ts:21-36`](../g2-app/src/companion-mirror.ts#L21-L36)) renders the identical three region strings.

### 3.1 Live Partial & Final Transcript Formatting Rules (`LISTENING`, `PROCESSING`, `REFUSED`)

1. **Why Tail-Window Formatting Is Required during `LISTENING`:**
   - A seller speaking a 10–30 second utterance or correcting themselves mid-sentence (*"charge half a gram to bob, no, make that seven tenths to johaan"*) needs to see the **most recent words** they just spoke in real time on the 2-line `primary` region (`2 × 28` chars).
   - If the lens showed only the head (first 56 chars), any spoken self-correction after word ~10 would be clipped off-screen while the seller is still speaking.
2. **Deterministic 2-Line Tail-Window Algorithm (`formatListeningTranscriptLines(rawText)`):**
   - **Step 1 (ASCII normalization):** Collapse whitespace and convert to printable ASCII via `toAsciiSafe(rawText).replace(/\s+/g, ' ').trim()` ([`g2-app/src/lens-view-model.ts:567-569`](../g2-app/src/lens-view-model.ts#L567-L569)).
   - **Step 2 (Empty check):** If empty (`clean.length === 0`), return:
     - `primary[0]`: `Speak customer and amount` (`25/28` chars)
     - `primary[1]`: `Example: Johaan 0.3 grams` (`25/28` chars)
   - **Step 3 (Fits on 1 line, `1..28` chars):**
     - `primary[0]`: `clean` (`<= 28/28` chars)
     - `primary[1]`: `Listening... tap to stop` (`24/28` chars)
   - **Step 4 (Fits on 2 lines without truncation, `29..56` chars):**
     - Split `clean` at the last space at or before index `28` (if a space exists in `12..28`; otherwise hard-split at `28`).
     - If the remainder `rest` is `<= 28` chars:
       - `primary[0]`: `line1` (`<= 28/28` chars)
       - `primary[1]`: `rest` (`<= 28/28` chars)
   - **Step 5 (Long transcript tail window, `> 2 lines` / `> 56` chars):**
     - We want `primary[0]` and `primary[1]` to show the **tail** of `clean`, prefixed with `...` on `primary[0]` (`...` + up to 25 chars = `<= 28` chars) and continuing onto `primary[1]` (up to 28 chars).
     - Take the trailing slice of `clean` of at most `50` characters, snapping forward to the nearest word boundary if possible so a word isn't cut in half at the start, and prepend `...` (total `<= 53` chars).
     - Split that `...<tail>` across two `<= 28`-character lines at the last word boundary `<= 28` chars:
       - `primary[0]`: `...<first part of tail>` (`<= 28/28` chars)
       - `primary[1]`: `<most recent words at end>` (`<= 28/28` chars)
     - **Guarantee:** The very last character of `clean` is **always** visible at the end of `primary[1]`, and both lines are strictly `<= 28` ASCII characters.
3. **Where the Transcript Appears on Proposal Screens (`PROPOSAL_COMPLETE` & `PROPOSAL_PARTIAL`):**
   - Because `primary` has at most **2 lines** (`maxLines: 2` in [`g2-app/src/lens-view-model.ts:121`](../g2-app/src/lens-view-model.ts#L121)), and handle-only rules require `@<username>` to sit on its own dedicated line (`primary[0]`, `<= 34` chars) and the exact amount `<amount> GRAM` to sit on its own dedicated line (`primary[1]`, `<= 28` chars), the transcript snippet cannot share `primary` on a proposal screen without violating the handle-only or 2-line primary budget.
   - Instead, when focus is on row `1/3 > [Use in New Charge ->]` (the default focus), **`footer[1]`** displays the heard transcript snippet (`Heard: <snippet>`, `<= 28` chars, head-aligned or tail-aligned with `...` to `21` chars after `Heard: `, e.g. `Heard: charge johaan 0.3`, `24/28` chars) or the change summary after `Speak Again` (`Changed: amount -> 1 GRAM`, `25/28` chars)! When the seller scrolls to row 2 or 3, `footer[1]` shows the standard navigation hint (`Down: [< Back Home]`).

---

### 3.2 Wireframes & Character Counts for Every `VOICE_CHARGE` State

#### State 11A: `NOT_CONFIGURED` (Voice Not Configured — Default When Keys or `?voice=sim` Are Absent)
- **Trigger:** `?voice=sim` is not set, or `snapshot.voice?.live_configured !== true`, or `'voice_proposal'` is not in `snapshot.capabilities`, or native audio bridge hooks are not attached.
- **Mic state:** `bridge.audioControl` is **never** called.
```text
+----------------------------+
| VOICE CHARGE | MIC: GATED  | <- status (25/28 chars, normal)
+----------------------------+
| Voice not configured       | <- primary[0] (20/28 chars, normal)
| Use [+ New Charge] presets | <- primary[1] (26/28 chars, normal)
+----------------------------+
| 1/2 > [Go to + New Charge] | <- footer[0] (26/28 chars, normal)
| Down: [< Back Home]        | <- footer[1] (19/28 chars, normal)
+----------------------------+
```

#### State 11B: `READY` (Idle / Ready to Speak — Fresh Entry from Home)
- **Trigger:** Entered `VOICE_CHARGE` with all gates open (`?voice=sim`, `live_configured: true`, `voice_proposal` capability, healthy watcher).
- **Variant 11B-1 (Clean Hub Selection / No Prior Manual Selection):**
```text
+----------------------------+
| VOICE CHARGE | READY       | <- status (20/28 chars, normal)
+----------------------------+
| Tap to speak a charge      | <- primary[0] (21/28 chars, normal)
| Say customer and GRAM amt  | <- primary[1] (25/28 chars, normal)
+----------------------------+
| 1/3 > [Start Listening]    | <- footer[0] (23/28 chars, normal)
| Down: [Go to + New Charge] | <- footer[1] (26/28 chars, normal)
+----------------------------+
```
- **Variant 11B-2 (Entering `VOICE_CHARGE` When Hub Already Has a Manual Selection, e.g. `@alex_dubai`, `5 GRAM`):**
  - Shows the current hub selection as context so the seller knows what is currently on the hub before speaking.
```text
+----------------------------+
| VOICE CHARGE | READY       | <- status (20/28 chars, normal)
+----------------------------+
| @alex_dubai                | <- primary[0] (11/34 chars, handle-only)
| Hub: 5 GRAM (tap to speak) | <- primary[1] (26/28 chars, normal)
+----------------------------+
| 1/3 > [Start Listening]    | <- footer[0] (23/28 chars, normal)
| Down: [Go to + New Charge] | <- footer[1] (26/28 chars, normal)
+----------------------------+
```

#### State 11C: `STARTING` (Waiting for Server `listening` ACK)
- **Trigger:** Seller clicked `[Start Listening]` or `[Speak Again]`; client sent `{type: "listen_start", simulation: false, audio_format: {encoding: "s16le", sample_rate: 16000, channels: 1, sample_width_bits: 16}}`.
```text
+----------------------------+
| LISTENING | STARTING...    | <- status (23/28 chars, normal)
+----------------------------+
| Opening microphone...      | <- primary[0] (21/28 chars, normal)
| Wait for LISTENING prompt  | <- primary[1] (25/28 chars, normal)
+----------------------------+
| 1/2 > [Cancel]             | <- footer[0] (14/28 chars, normal)
| Down: [< Back Home]        | <- footer[1] (19/28 chars, normal)
+----------------------------+
```

#### State 11D: `LISTENING` (Active Capture + Live Partial Transcript)
- **Trigger:** Server `listening {voice_id, simulation: false}` received and `bridge.audioControl(true, AudioInputSource.Glasses)` succeeded.
- **Variant 11D-1 (Listening — Before First Speech Partial Arrives):**
```text
+----------------------------+
| * LISTENING | 30s MAX      | <- status (21/28 chars, normal)
+----------------------------+
| Speak customer and amount  | <- primary[0] (25/28 chars, normal)
| Example: Johaan 0.3 grams  | <- primary[1] (25/28 chars, normal)
+----------------------------+
| 1/2 > [Stop Listening]     | <- footer[0] (22/28 chars, normal)
| 1.5s silence auto-stops    | <- footer[1] (23/28 chars, normal)
+----------------------------+
```
- **Variant 11D-2 (Listening — Short Live Partial Transcript, `<= 28` chars):**
```text
+----------------------------+
| * LISTENING | LIVE         | <- status (18/28 chars, normal)
+----------------------------+
| charge johaan 0.3          | <- primary[0] (17/28 chars, normal)
| Listening... tap to stop   | <- primary[1] (24/28 chars, normal)
+----------------------------+
| 1/2 > [Stop Listening]     | <- footer[0] (22/28 chars, normal)
| 1.5s silence auto-stops    | <- footer[1] (23/28 chars, normal)
+----------------------------+
```
- **Variant 11D-3 (Listening — Medium Live Partial Transcript, `29..56` chars across 2 lines):**
```text
+----------------------------+
| * LISTENING | LIVE         | <- status (18/28 chars, normal)
+----------------------------+
| charge johaan zero point   | <- primary[0] (24/28 chars, normal)
| three grams                | <- primary[1] (11/28 chars, normal)
+----------------------------+
| 1/2 > [Stop Listening]     | <- footer[0] (22/28 chars, normal)
| 1.5s silence auto-stops    | <- footer[1] (23/28 chars, normal)
+----------------------------+
```
- **Variant 11D-4 (Listening — Long Self-Correction Partial Transcript, `> 56` chars, Tail Window with `...`):**
  - Full spoken transcript so far (69 chars): `"half a gram to bob no wait sorry make that seven tenths of a gram now"`
  - Tail window keeps the latest 50 chars prefixed by `...` and word-wrapped across `primary[0]` and `primary[1]`:
```text
+----------------------------+
| * LISTENING | LIVE         | <- status (18/28 chars, normal)
+----------------------------+
| ...wait sorry make that    | <- primary[0] (23/28 chars, normal)
| seven tenths of a gram now | <- primary[1] (26/28 chars, normal)
+----------------------------+
| 1/2 > [Stop Listening]     | <- footer[0] (22/28 chars, normal)
| 1.5s silence auto-stops    | <- footer[1] (23/28 chars, normal)
+----------------------------+
```

#### State 11E: `PROCESSING` (Mic Closed, Finalizing STT & Parsing Charge)
- **Trigger:** Seller clicked `[Stop Listening]`, or `1.5 s` silence elapsed after speech, or `30 s` / `960,000 B` cap reached, or server sent `processing {voice_id}`. Microphone is closed (`bridge.audioControl(false)`).
- **`status` indicates what stopped capture** (`PROCESSING | RESOLVING`, `PROCESSING | 1.5s SILENCE`, or `PROCESSING | 30s LIMIT`).
```text
+----------------------------+
| PROCESSING | RESOLVING     | <- status (22/28 chars, normal)
+----------------------------+
| charge johaan zero point   | <- primary[0] (24/28 chars, normal; tail of transcript)
| three grams                | <- primary[1] (11/28 chars, normal)
+----------------------------+
| 1/2 > [Cancel]             | <- footer[0] (14/28 chars, normal)
| Resolving voice proposal...| <- footer[1] (27/28 chars, normal)
+----------------------------+
```

#### State 11F: `PROPOSAL_COMPLETE` (Both Customer and Exact Amount Resolved)
- **Trigger:** `voice_proposal` (or merged `Speak Again` proposal) has both `customer: {customer_id, username}` and `amount_nano: string`.
- **Visual Style:** Plain container style (`styles.variant = 'plain'`, **not** bordered `confirm-card`, reinforcing that this is a form-fill proposal and **not** an order confirmation card).
- **Variant 11F-1 (Standard Username & Amount, e.g. `@johaan_jis`, `0.3 GRAM`):**
```text
+----------------------------+
| VOICE PROPOSAL | READY     | <- status (22/28 chars, normal)
+----------------------------+
| @johaan_jis                | <- primary[0] (11/34 chars, handle-only)
| 0.3 GRAM                   | <- primary[1] (8/28 chars, normal, exact amount)
+----------------------------+
| 1/3 > [Use in New Charge ->]| <- footer[0] (28/28 chars, normal)
| Heard: charge johaan 0.3   | <- footer[1] (24/28 chars, normal; transcript preview)
+----------------------------+
```
  *(Note: `1/3 > [Use in New Charge ->]` is exactly `28` characters: `1`+`/`+`3`+` `+`>`+` `+`[`+`Use in New Charge ->`+`]` = `6 + 22 = 28` chars! When scrolled to row 2, `footer[0]` is `2/3 > [Speak Again]` (`19/28` chars) and `footer[1]` is `Down: [< Back Home]` (`19/28` chars).)*

- **Variant 11F-2 (Maximum-Length 32-Character Username & 9-Decimal Exact Amount):**
```text
+----------------------------+
| VOICE PROPOSAL | READY     | <- status (22/28 chars, normal)
+----------------------------+
| @merchant_vip_customer_dubai_2026 | <- primary[0] (33/34 chars, handle-only)
| 19.999999999 GRAM          | <- primary[1] (17/28 chars, normal, exact amount)
+----------------------------+
| 1/3 > [Use in New Charge ->]| <- footer[0] (28/28 chars, normal)
| Heard: ...vip 19.999999999 | <- footer[1] (26/28 chars, normal)
+----------------------------+
```

- **Variant 11F-3 (After `Speak Again` Correction Merge — Showing What Changed):**
  - Example: Previous proposal was `@johaan_jis` and `0.3 GRAM`. Seller clicked `[Speak Again]` and said *"make it one gram"*. Merged proposal is `@johaan_jis` and `1 GRAM`.
  - `status` shows `VOICE UPDATED | AMOUNT` (`22/28` chars; or `VOICE UPDATED | CUSTOMER` `24/28` chars; or `VOICE UPDATED | BOTH` `20/28` chars).
  - `footer[1]` on row 1 shows `Changed: 0.3 -> 1 GRAM` (`22/28` chars) or `Updated: amount -> 1 GRAM` (`25/28` chars) (and `Updated: customer` `17/28` chars when customer changed).
```text
+----------------------------+
| VOICE UPDATED | AMOUNT     | <- status (22/28 chars, normal)
+----------------------------+
| @johaan_jis                | <- primary[0] (11/34 chars, handle-only)
| 1 GRAM                     | <- primary[1] (6/28 chars, normal, exact amount)
+----------------------------+
| 1/3 > [Use in New Charge ->]| <- footer[0] (28/28 chars, normal)
| Changed: 0.3 -> 1 GRAM     | <- footer[1] (22/28 chars, normal)
+----------------------------+
```

- **Variant 11F-4 (Proposal Conflicts with an Existing Non-Default Manual Hub Selection):**
  - See §4.6 for complete conflict semantics: when the seller had manually selected a customer (e.g. `@alex_dubai`) or non-default amount (`5 GRAM`) on `NEW_CHARGE_HUB` before opening `VOICE_CHARGE`, and the voice proposal differs, `status` flags `VOICE PROPOSAL | REPLACES` (`25/28` chars) and `footer[1]` warns `Replaces hub selection` (`22/28` chars) (or `Replaces @alex_dubai` `20/28` chars / `Replaces 5 GRAM on hub` `22/28` chars).
```text
+----------------------------+
| VOICE PROPOSAL | REPLACES  | <- status (25/28 chars, normal)
+----------------------------+
| @johaan_jis                | <- primary[0] (11/34 chars, handle-only)
| 0.3 GRAM                   | <- primary[1] (8/28 chars, normal)
+----------------------------+
| 1/3 > [Use in New Charge ->]| <- footer[0] (28/28 chars, normal)
| Replaces hub selection     | <- footer[1] (22/28 chars, normal)
+----------------------------+
```

#### State 11G: `PROPOSAL_PARTIAL` (Missing Customer OR Missing Amount)
- **Trigger:** `voice_proposal` (after any `Speak Again` merge) has one field populated and the other `null` (`candidates.length === 0`).
- **Variant 11G-1 (Amount Heard, Customer Missing — e.g. *"charge zero point three grams"*):**
```text
+----------------------------+
| VOICE PARTIAL | NO CUSTOMER| <- status (27/28 chars, normal)
+----------------------------+
| Customer: not heard        | <- primary[0] (19/28 chars, normal)
| 0.3 GRAM                   | <- primary[1] (8/28 chars, normal, exact amount)
+----------------------------+
| 1/3 > [Use in New Charge ->]| <- footer[0] (28/28 chars, normal)
| Down: [Speak Again]        | <- footer[1] (19/28 chars, normal)
+----------------------------+
```
- **Variant 11G-2 (Customer Heard, Amount Missing — e.g. *"charge johaan"*):**
```text
+----------------------------+
| VOICE PARTIAL | NO AMOUNT  | <- status (25/28 chars, normal)
+----------------------------+
| @johaan_jis                | <- primary[0] (11/34 chars, handle-only)
| Amount: not heard          | <- primary[1] (17/28 chars, normal)
+----------------------------+
| 1/3 > [Use in New Charge ->]| <- footer[0] (28/28 chars, normal)
| Down: [Speak Again]        | <- footer[1] (19/28 chars, normal)
+----------------------------+
```

#### State 11H: `AMBIGUITY` (2..5 Matching Customer Candidates from Seller Roster)
- **Trigger:** Spoken customer name matched 2..5 registered customers in `voice_proposal.candidates` (e.g., seller said *"charge alex 1.5 grams"* and roster has `@alex_dubai` and `@alex_marina`).
- **Layout:** Reuses the `CUSTOMER_SELECT` two-line handle window (`LineBuilder.handle` in [`g2-app/src/merchant-lens.ts:453-467`](../g2-app/src/merchant-lens.ts#L453-L467)).
  - `status` shows the captured amount (if heard) and candidate index: `PICK CUSTOMER (1/4) | 1.5G` (or `PICK CUSTOMER (1/4)` when amount is missing or `|<amt>G` would exceed 28 chars).
  - `primary[0]` shows the focused row with `> ` prefix (or `>` for a 32-char handle: `>@<32_chars>` = `34/34` chars).
  - `primary[1]` shows the next row in the ring with `  ` prefix (or ` ` for a 32-char handle: ` @<32_chars>` = `34/34` chars).
- **Variant 11H-1 (Standard Candidates List, 2 Candidates + `[Speak Again]` + `[< Back Home]` = 4 Rows):**
```text
+----------------------------+
| PICK CUSTOMER (1/4) | 1.5G | <- status (26/28 chars, normal)
+----------------------------+
| > @alex_dubai              | <- primary[0] (13/34 chars, handle-only)
|   @alex_marina             | <- primary[1] (14/34 chars, handle-only)
+----------------------------+
| 1/4 > [Use Customer ->]    | <- footer[0] (23/28 chars, normal)
| Down: next | Tap: Use      | <- footer[1] (21/28 chars, normal)
+----------------------------+
```
- **Variant 11H-2 (Ambiguity with a Maximum-Length 32-Character Handle Focused):**
  - Uses `LineBuilder.handle`'s 1-char focus marker (`>` / ` `) so `>@<32_chars>` is exactly `34/34` chars (`HANDLE_ONLY_LINE_RE` in [`g2-app/src/lens-view-model.ts:157`](../g2-app/src/lens-view-model.ts#L157) matches `/^(?:> ?| {1,2})?@[\x21-\x7e]{1,32}$/`).
```text
+----------------------------+
| PICK CUSTOMER (2/4) | 1.5G | <- status (26/28 chars, normal)
+----------------------------+
| >@merchant_vip_customer_dubai_2026| <- primary[0] (34/34 chars, handle-only)
|   [Speak Again]            | <- primary[1] (15/28 chars, normal)
+----------------------------+
| 2/4 > [Use Customer ->]    | <- footer[0] (23/28 chars, normal)
| Down: [Speak Again]        | <- footer[1] (19/28 chars, normal)
+----------------------------+
```

#### State 11I: `REFUSED` (Utterance Refused or Unresolved — Safe Copy, Hub Untouched)
- **Trigger:** `voice_proposal` returned no usable fields (`customer: null`, `amount_nano: null`, `candidates: []`) and a refusal `message` (or local validation rejected the proposal).
- **Default Focus:** Row `1/3 > [Speak Again]` so a single Click lets the seller immediately repeat the utterance.
```text
+----------------------------+
| VOICE REFUSED | TRY AGAIN  | <- status (25/28 chars, normal)
+----------------------------+
| Only GRAM charges supported| <- primary[0] (27/28 chars, normal)
| Heard: charge bob 5 dollars| <- primary[1] (27/28 chars, normal; tail if >21 chars)
+----------------------------+
| 1/3 > [Speak Again]        | <- footer[0] (19/28 chars, normal)
| Down: [Go to + New Charge] | <- footer[1] (26/28 chars, normal)
+----------------------------+
```

#### State 11J: `VOICE_ERROR` (Provider, Transport, or Microphone Error — Seller-Safe, Zero Provider Internals)
- **Trigger:** Server sent `{type: 'error', stage: 'voice', voice_id, message}`, or `bridge.audioControl(true, Glasses)` failed, or incoming PCM frame failed 3,200-byte s16le verification.
- **Default Focus:** Row `1/3 > [Speak Again]` (except when the error is `Mic format unverified` or `Charges paused: watcher`, where `[Go to + New Charge]` is focused because retrying the mic immediately will not help).
```text
+----------------------------+
| ! VOICE UNAVAILABLE        | <- status (19/28 chars, normal)
+----------------------------+
| Speech service unavailable | <- primary[0] (26/28 chars, normal)
| Tap Speak Again or use hub | <- primary[1] (26/28 chars, normal)
+----------------------------+
| 1/3 > [Speak Again]        | <- footer[0] (19/28 chars, normal)
| Down: [Go to + New Charge] | <- footer[1] (26/28 chars, normal)
+----------------------------+
```

#### Hub Arrival State: `NEW_CHARGE_HUB` After Clicking `[Use in New Charge ->]` or Picking an Ambiguity Candidate
- **Variant Hub-A (Both Customer & Amount Filled by Voice — Focus Lands on `[Prepare Draft ->]`):**
```text
+----------------------------+
| NEW CHARGE | VOICE FILLED  | <- status (25/28 chars, normal)
+----------------------------+
| @johaan_jis                | <- primary[0] (11/34 chars, handle-only)
| 0.3 GRAM                   | <- primary[1] (8/28 chars, normal, exact amount)
+----------------------------+
| 1/4 > [Prepare Draft ->]   | <- footer[0] (24/28 chars, normal)
| Voice: tap Prepare to check| <- footer[1] (27/28 chars, normal; notice on row 1)
+----------------------------+
```
- **Variant Hub-B (Partial Voice Proposal: Amount Filled, Customer Missing — Focus Lands on `2/4 > [Customer]`):**
```text
+----------------------------+
| NEW CHARGE | PICK CUSTOMER | <- status (26/28 chars, normal)
+----------------------------+
| Customer: not heard        | <- primary[0] (19/28 chars, normal)
| 0.3 GRAM                   | <- primary[1] (8/28 chars, normal, exact amount)
+----------------------------+
| 2/4 > [Customer]           | <- footer[0] (16/28 chars, normal)
| Down: [Amount]             | <- footer[1] (14/28 chars, normal)
+----------------------------+
```
- **Variant Hub-C (Partial Voice Proposal: Customer Filled, Amount Missing — Focus Lands on `3/4 > [Amount]`):**
```text
+----------------------------+
| NEW CHARGE | PICK AMOUNT   | <- status (24/28 chars, normal)
+----------------------------+
| @johaan_jis                | <- primary[0] (11/34 chars, handle-only)
| Amount: not heard          | <- primary[1] (17/28 chars, normal)
+----------------------------+
| 3/4 > [Amount]             | <- footer[0] (14/28 chars, normal)
| Down: [< Back Home]        | <- footer[1] (19/28 chars, normal)
+----------------------------+
```

---

## 4. Deliverable 3: Rows, Default Focus, Gestures (`Up`/`Down`/`Click`), Silence/Cap Bounds & Merge Semantics

### 4.1 Complete Per-Substate Row Ring, Default Focus & Gesture Table

Only `Up` (`SCROLL_TOP_EVENT = 1`), `Down` (`SCROLL_BOTTOM_EVENT = 2`), `Click` (`CLICK_EVENT = 0` / `undefined`), and `DoubleClick` (`DOUBLE_CLICK_EVENT = 3`) are used. Focus wraps modulo `rows.length` on `VOICE_CHARGE` sub-states (`CLAMPED_FOCUS_SCREENS` remains strictly reserved for the bordered confirmation cards `CONFIRM_CHARGE`, `CONFIRM_BLOCKED`, and `CANCEL_CONFIRM` at [`g2-app/src/merchant-model.ts:88-92`](../g2-app/src/merchant-model.ts#L88-L92)).

| Sub-state | Action Rows (`id`: `[Label]`) | Default Focus on Entry | `Up` (`-1`) / `Down` (`+1`) | `Click` (`handleTap`) | `DoubleClick` (`handleDoubleTapExit`) |
|---|---|---|---|---|---|
| **`11A NOT_CONFIGURED`** | `0` `new`: `[Go to + New Charge]`<br>`1` `home`: `[< Back Home]` | `0` (`new`: `[Go to + New Charge]`) | Wraps focus between `0` and `1` | `new`: Navigates to `NEW_CHARGE_HUB` (selection unchanged).<br>`home`: Navigates to `HOME_DASHBOARD`. | `shutDownPageContainer(1)` (mic was never opened). |
| **`11B READY`** | `0` `listen`: `[Start Listening]`<br>`1` `new`: `[Go to + New Charge]`<br>`2` `home`: `[< Back Home]` | `0` (`listen`: `[Start Listening]`) | Wraps focus across `0..2` | `listen`: Sends `listen_start {simulation: false, audio_format}`, transitions to `STARTING`.<br>`new`: Navigates to `NEW_CHARGE_HUB`.<br>`home`: Navigates to `HOME_DASHBOARD`. | `shutDownPageContainer(1)`. |
| **`11C STARTING`** | `0` `cancel`: `[Cancel]`<br>`1` `home`: `[< Back Home]` | `0` (`cancel`: `[Cancel]`) | Wraps focus between `0` and `1` | `cancel`: Sends `discard_draft`, returns to `READY` (or prior proposal if launched via `[Speak Again]`).<br>`home`: Sends `discard_draft`, navigates to `HOME_DASHBOARD`. | Sends `discard_draft`, `stopNativeMic()`, `shutDownPageContainer(1)`. |
| **`11D LISTENING`** | `0` `stop`: `[Stop Listening]`<br>`1` `cancel`: `[Cancel Voice]` | `0` (`stop`: `[Stop Listening]`) | Wraps focus between `0` and `1` | `stop`: Immediately calls `stopNativeMic()` (`bridge.audioControl(false)`), clears voice timers, sends `{type: 'listen_stop'}`, transitions to `PROCESSING`.<br>`cancel`: Calls `stopNativeMic()`, sends `{type: 'discard_draft'}`, returns to `READY` (or prior proposal baseline). | Calls `stopNativeMic()` **first**, sends `discard_draft`, calls `shutDownPageContainer(1)`. |
| **`11E PROCESSING`** | `0` `cancel`: `[Cancel]`<br>`1` `home`: `[< Back Home]` | `0` (`cancel`: `[Cancel]`) | Wraps focus between `0` and `1` | `cancel`: Sends `{type: 'discard_draft'}`, invalidates `voice_id` so late `voice_proposal` is ignored, returns to `READY` (or prior proposal baseline).<br>`home`: Sends `discard_draft`, navigates to `HOME_DASHBOARD`. | Sends `discard_draft`, `stopNativeMic()`, `shutDownPageContainer(1)`. |
| **`11F PROPOSAL_COMPLETE`** | `0` `use`: `[Use in New Charge ->]`<br>`1` `again`: `[Speak Again]`<br>`2` `home`: `[< Back Home]` | `0` (`use`: `[Use in New Charge ->]`) | Wraps focus across `0..2` | `use`: Writes `proposal.customer` and `proposal.amountNano` into `nav.selection`, navigates to `NEW_CHARGE_HUB` with focus on **`1/4 > [Prepare Draft ->]`** (`'prepare'`). **Sends zero WS commands.**<br>`again`: Retains current merged `{customer, amountNano}` as `priorBaseline`, sends `listen_start`, enters `STARTING`.<br>`home`: Discards proposal, navigates to `HOME_DASHBOARD` (hub selection unchanged). | Discards transient voice state, `shutDownPageContainer(1)`. |
| **`11G PROPOSAL_PARTIAL`** | `0` `use`: `[Use in New Charge ->]`<br>`1` `again`: `[Speak Again]`<br>`2` `home`: `[< Back Home]` | `0` (`use`: `[Use in New Charge ->]`) | Wraps focus across `0..2` | `use`: Writes the heard field into `nav.selection`, explicitly marks the unheard field as missing (`customer: null` with `voiceMissingCustomer: true`, or `amountNano: ''` with `voiceMissingAmount: true`), navigates to `NEW_CHARGE_HUB` with focus on the **missing field row** (`'customer'` if customer missing; `'amount'` if amount missing).<br>`again`: Retains partial `{customer, amountNano}` as `priorBaseline`, sends `listen_start`, enters `STARTING`.<br>`home`: Discards proposal, navigates to `HOME_DASHBOARD`. | Discards transient voice state, `shutDownPageContainer(1)`. |
| **`11H AMBIGUITY`** | `0..K-1` `candidate:<id>`: `[Use Customer ->]` (`2 <= K <= 5`)<br>`K` `again`: `[Speak Again]`<br>`K+1` `home`: `[< Back Home]` | `0` (`candidate:<first_id>`) | Wraps focus across `0..K+1` (scrolls 2-line handle window in `primary`) | `candidate:<id>`: Resolves `customer = entry`, keeps `proposal.amountNano` (from utterance or `priorBaseline`), writes to `nav.selection`, and navigates directly to `NEW_CHARGE_HUB` (focused on `'prepare'` if `amountNano` is present, or `'amount'` if `amountNano === null`).<br>`again`: Keeps `proposal.amountNano` in `priorBaseline`, sends `listen_start`, enters `STARTING`.<br>`home`: Discards proposal, navigates to `HOME_DASHBOARD`. | Discards transient voice state, `shutDownPageContainer(1)`. |
| **`11I REFUSED`** | `0` `again`: `[Speak Again]`<br>`1` `new`: `[Go to + New Charge]`<br>`2` `home`: `[< Back Home]` | `0` (`again`: `[Speak Again]`) | Wraps focus across `0..2` | `again`: Preserves `priorBaseline` (if any), sends `listen_start`, enters `STARTING`.<br>`new`: Navigates to `NEW_CHARGE_HUB` (if `priorBaseline` existed, keeps prior hub selection unchanged).<br>`home`: Navigates to `HOME_DASHBOARD`. | `shutDownPageContainer(1)`. |
| **`11J VOICE_ERROR`** | `0` `again`: `[Speak Again]`<br>`1` `new`: `[Go to + New Charge]`<br>`2` `home`: `[< Back Home]` | `0` (`again`), or `1` (`new`) when error is `Mic format unverified` or `Watcher not healthy` | Wraps focus across `0..2` | `again`: Preserves `priorBaseline` (if any), sends `listen_start`, enters `STARTING`.<br>`new`: Navigates to `NEW_CHARGE_HUB` (selection unchanged).<br>`home`: Navigates to `HOME_DASHBOARD`. | `shutDownPageContainer(1)`. |

---

### 4.2 Stopping Capture: Click, 1.5 s Silence After Speech, and 30 s Hard Cap

1. **Manual Stop by Click (`1/2 > [Stop Listening]`):**
   - Since `[Stop Listening]` is default-focused on entry to `LISTENING`, a single temple tap (`Click`) stops recording immediately.
   - The client calls `stopNativeMic()` (`bridge.audioControl(false)`), cancels local voice timers, sends `{type: "listen_stop"}`, and renders `PROCESSING | RESOLVING`.
2. **Automatic Stop at `1.5 s` of Silence After Speech (`VOICE_SILENCE_STOP_MS = 1500`):**
   - Both the frontend ([`g2-app/src/flow-state.ts:1250-1267, 2163-2175`](../g2-app/src/flow-state.ts#L1250-L1267)) and the backend ([`backend/app/voice_connection.py:141-148`](../backend/app/voice_connection.py#L141-L148), `48,000` PCM bytes at `32,000` B/s after speech peak `> 300`) enforce the `1.5 s` silence-after-speech stop.
   - Silence before the first spoken word (`speechDetected === false`) never triggers auto-stop, giving the seller time to pause before speaking.
   - Once speech energy is detected and followed by `1.5 s` (`15` simulator frames of `100 ms` / `3,200` bytes) of silence, capture stops automatically: `stopNativeMic()` closes the mic, `{type: "listen_stop"}` is sent (if client-triggered first) or `{type: "processing", voice_id}` arrives from the server, and the lens transitions to `PROCESSING | 1.5s SILENCE`.
3. **Automatic Stop at the `30 s` / `960,000`-Byte Hard Cap (`MAX_VOICE_SECONDS = 30`, `MAX_AUDIO_BYTES = 960000`):**
   - Enforced by `scheduleVoiceMaxDurationTimer` (`30,000 ms` in [`g2-app/src/flow-state.ts:2153-2161`](../g2-app/src/flow-state.ts#L2153-L2161)), `audioBytesSent >= MAX_AUDIO_BYTES` ([`g2-app/src/flow-state.ts:1270-1273`](../g2-app/src/flow-state.ts#L1270-L1273)), and the server's `deadline()` task (`await asyncio.sleep(MAX_VOICE_SECONDS)` -> `await self.stop()` in [`backend/app/voice_connection.py:122-128`](../backend/app/voice_connection.py#L122-L128)).
   - Reaching the 30 s cap closes the microphone (`stopNativeMic()`), transitions to `PROCESSING | 30s LIMIT`, and flushes/parses whatever speech was captured up to 30 seconds. As noted in [`backend/app/voice_connection.py:125-126`](../backend/app/voice_connection.py#L125-L126), a hard capture limit only ends listening; the resulting proposal still requires `[Use in New Charge ->]` -> `[Prepare Draft ->]` -> `[Send Request]`.

---

### 4.3 `Speak Again` Correction Merge Semantics Across Utterances (V-5)

Per [`docs/56-m7d-closeout-and-m8-plan.md:132, 185`](56-m7d-closeout-and-m8-plan.md#L132): *"Corrections across utterances: Speak Again keeps the previous proposal. Fields stated in the new utterance overwrite, unstated fields are kept, and the screen shows exactly what changed."*

1. **Baseline Retention (`priorBaseline`):**
   - When the seller clicks `[Speak Again]` from `PROPOSAL_COMPLETE`, `PROPOSAL_PARTIAL`, or `AMBIGUITY`:
     - `priorBaseline` stores `{ customer: currentProposal.customer, amountNano: currentProposal.amountNano }`.
     - (From `AMBIGUITY` where `customer` was not yet picked, `priorBaseline.customer` is `null` and `priorBaseline.amountNano` is the amount heard in the ambiguous utterance.)
   - If the seller clicks `[Speak Again]` from `REFUSED` or `VOICE_ERROR`, `priorBaseline` is preserved from before the failed utterance so a failed correction attempt never wipes out an already-captured customer or amount!
2. **Deterministic Merge Function (`mergeVoiceProposal(priorBaseline, incomingProposal)`):**
   - Case A — **Incoming utterance is a refusal/unknown with zero fields (`incoming.customer === null && incoming.amount_nano === null && incoming.candidates.length === 0`):**
     - Do **not** silently pretend the refusal succeeded. Transition to `REFUSED` to show the seller why the second utterance was rejected (`incoming.message`), while **preserving `priorBaseline`** in memory.
     - On `REFUSED`, if `priorBaseline` has at least one field, add a row `[Keep Previous Proposal]` (or let `[Speak Again]` retry the correction against `priorBaseline`).
   - Case B — **Incoming utterance has ambiguity (`incoming.candidates.length >= 2`):**
     - `mergedAmountNano = incoming.amount_nano ?? priorBaseline?.amountNano ?? null`.
     - Transition to `AMBIGUITY` with `incoming.candidates` and `mergedAmountNano`.
   - Case C — **Incoming utterance has at least one resolved field (`incoming.customer !== null || incoming.amount_nano !== null`) and `incoming.candidates.length === 0`:**
     - `mergedCustomer = incoming.customer !== null ? incoming.customer : (priorBaseline?.customer ?? null)`
     - `mergedAmountNano = incoming.amount_nano !== null ? incoming.amount_nano : (priorBaseline?.amountNano ?? null)`
     - **Change Tracking (`changeSummary`):**
       - Did customer change from a non-null prior customer? `customerChanged = priorBaseline?.customer !== null && incoming.customer !== null && priorBaseline.customer.customerId !== incoming.customer.customerId`
       - Was customer newly added to a partial prior baseline? `customerAdded = priorBaseline !== null && priorBaseline.customer === null && incoming.customer !== null`
       - Did amount change from a non-null prior amount? `amountChanged = priorBaseline?.amountNano !== null && incoming.amount_nano !== null && BigInt(priorBaseline.amountNano) !== BigInt(incoming.amount_nano)`
       - Was amount newly added to a partial prior baseline? `amountAdded = priorBaseline !== null && priorBaseline.amountNano === null && incoming.amount_nano !== null`
3. **Exact Lens Indication of What Changed (Within 28 Chars):**
   - **Amount overwritten** (e.g. `0.3 GRAM` -> `1 GRAM`, customer `@johaan_jis` kept):
     - `status`: `VOICE UPDATED | AMOUNT` (`22/28` chars)
     - `primary[0]`: `@johaan_jis` (`11/34` chars, handle-only)
     - `primary[1]`: `1 GRAM` (`6/28` chars)
     - `footer[1]` (on row 1): `Changed: 0.3 -> 1 GRAM` (`22/28` chars; falls back to `Updated: amount -> 1 GRAM` or `Changed: amount` if old+new decimals exceed 28 chars).
   - **Customer overwritten** (e.g. `@bob` -> `@johaan_jis`, amount `0.3 GRAM` kept):
     - `status`: `VOICE UPDATED | CUSTOMER` (`24/28` chars)
     - `primary[0]`: `@johaan_jis` (`11/34` chars, handle-only)
     - `primary[1]`: `0.3 GRAM` (`8/28` chars)
     - `footer[1]` (on row 1): `Changed: @bob -> customer` or `Updated: customer` (`17/28` chars).
   - **Missing field filled in** (e.g. partial `@johaan_jis` + Speak Again *"zero point three grams"*):
     - `status`: `VOICE UPDATED | COMPLETE` (`24/28` chars)
     - `footer[1]` (on row 1): `Added: 0.3 GRAM` (`15/28` chars) or `Added: customer` (`15/28` chars).
   - **Both fields overwritten**:
     - `status`: `VOICE UPDATED | BOTH` (`20/28` chars)
     - `footer[1]` (on row 1): `Updated customer + amount` (`25/28` chars).

---

### 4.4 `Use in New Charge ->` and Ambiguity Pick -> `NEW_CHARGE_HUB` Semantics

1. **From `PROPOSAL_COMPLETE` (`customer !== null && amountNano !== null`):**
   - Clicking `1/3 > [Use in New Charge ->]` updates `nav.selection`:
     ```ts
     selection: {
       customer: { customerId: proposal.customer.customer_id, username: proposal.customer.username },
       amountNano: proposal.amountNano,
     }
     ```
   - Sets `nav.voiceFilled = true` (display flag cleared when leaving the hub or starting a new charge) and navigates to `NEW_CHARGE_HUB` with focus on **`1/4 > [Prepare Draft ->]`** (`focusId = 'prepare'`).
   - **No WebSocket command is sent.**
2. **From `PROPOSAL_PARTIAL` (Missing Customer OR Missing Amount):**
   - Clicking `1/3 > [Use in New Charge ->]` copies the resolved field into `nav.selection` and leaves the missing field explicitly unset:
     - **If `customer === null` and `amountNano !== null`:** sets `selection = { customer: null, amountNano: proposal.amountNano }`, sets `voiceMissingField = 'customer'`, and navigates to `NEW_CHARGE_HUB` with focus on **`2/4 > [Customer]`** (`focusId = 'customer'`). On the hub, `primary[0]` reads `Customer: not heard` (`19/28` chars) and `primary[1]` reads `<amount> GRAM`.
     - **If `customer !== null` and `amountNano === null`:** sets `selection = { customer: proposal.customer, amountNano: '' }`, sets `voiceMissingField = 'amount'`, and navigates to `NEW_CHARGE_HUB` with focus on **`3/4 > [Amount]`** (`focusId = 'amount'`). On the hub, `primary[0]` renders `@<username>` (handle-only, `<= 34` chars) and `primary[1]` reads `Amount: not heard` (`17/28` chars).
   - **Guard on `[Prepare Draft ->]` when a field is missing:** If the seller manually scrolls up to `1/4 > [Prepare Draft ->]` on `NEW_CHARGE_HUB` while `customer === null` (on a multi-customer roster) or `!isValidNanoString(selection.amountNano)`, clicking `[Prepare Draft ->]` does **not** send `prepare_charge`; instead it shifts focus to the missing row (`'customer'` or `'amount'`) with `footer[1]` notice `Select customer first` (`21/28` chars) or `Select amount first` (`19/28` chars).
3. **From `AMBIGUITY` (`candidates` list `2..5`):**
   - Clicking a candidate row `candidate:<customer_id>` selects that customer (`{ customerId: entry.customer_id, username: entry.username }`), pairs it with `proposal.amountNano`, and navigates directly to `NEW_CHARGE_HUB`:
     - If `proposal.amountNano !== null`: focus lands on **`1/4 > [Prepare Draft ->]`** (`'prepare'`).
     - If `proposal.amountNano === null`: focus lands on **`3/4 > [Amount]`** (`'amount'`), with `primary[1]` showing `Amount: not heard` (`17/28` chars).

---

### 4.5 How `NEW_CHARGE_HUB` Shows a Voice-Filled Selection (And That Prepare Is Still Required)

When the seller lands on `NEW_CHARGE_HUB` from `VOICE_CHARGE`:
- `status` reads `NEW CHARGE | VOICE FILLED` (`25/28` chars) when both fields are present (or `NEW CHARGE | PICK CUSTOMER` `26/28` chars / `NEW CHARGE | PICK AMOUNT` `24/28` chars when partial).
- `primary[0]` shows `@<username>` on its own dedicated handle-only line (`<= 34` chars).
- `primary[1]` shows `<amount> GRAM` on its own dedicated normal line (`<= 28` chars).
- `footer[0]` shows `1/4 > [Prepare Draft ->]` (`24/28` chars).
- `footer[1]` shows `Voice: tap Prepare to check` (`27/28` chars) while row 1 is focused, making it unmistakable that the charge is **not** yet prepared or sent.
- From `NEW_CHARGE_HUB`, the seller can still scroll `Down` to `2/4 > [Customer]` or `3/4 > [Amount]` (presets or M7D progressive custom editor) to tweak either field before clicking `[Prepare Draft ->]`.

---

### 4.6 Conflict with an Existing Manual Selection on `NEW_CHARGE_HUB`

How is a conflict defined and shown?
1. **When a Manual Selection Exists:**
   - At boot or after completing/resetting a charge, `nav.selection` holds `INITIAL_SELECTION` (`customer: null, amountNano: '500000000'` at [`g2-app/src/merchant-model.ts:329-332`](../g2-app/src/merchant-model.ts#L329-L332)) and `manualSelectionTouched === false`.
   - Whenever the seller explicitly picks a customer in `CUSTOMER_SELECT`, picks a preset in `AMOUNT_PRESET`, clicks `[Use X GRAM]` in `AMOUNT_CUSTOM`, or clicks `[Repeat Charge]` in `HISTORY_DETAIL`, `manualSelectionTouched` is set to `true`.
2. **Showing the Conflict on `PROPOSAL_COMPLETE` / `PROPOSAL_PARTIAL`:**
   - If `manualSelectionTouched === true` and the voice proposal's non-null `customer` or `amountNano` differs from `nav.selection`:
     - `status` on the proposal screen reads **`VOICE PROPOSAL | REPLACES`** (`25/28` chars).
     - `footer[1]` (when focus is on `1/3 > [Use in New Charge ->]`) explicitly warns what will be overwritten, choosing the first candidate that fits `<= 28` chars:
       - If both differ: `Replaces hub cust + amount` (`26/28` chars)
       - If only customer differs: `Replaces @<old_user>` (if `<= 28` chars, e.g. `Replaces @alex_dubai` `20/28` chars; else `Replaces hub customer` `21/28` chars)
       - If only amount differs: `Replaces <old> GRAM on hub` (if `<= 28` chars, e.g. `Replaces 5 GRAM on hub` `22/28` chars; else `Replaces hub amount` `19/28` chars)
   - If the seller does **not** want to overwrite their manual hub selection, they scroll to `3/3 > [< Back Home]` (or `2/3 > [Speak Again]`), which leaves `nav.selection` completely untouched!

---

## 5. Deliverable 4: Accidental-Confirmation & Spoken-Confirmation Safety Analysis (V-8)

### 5.1 Formal Invariant: No Gesture Sequence from Any Voice State Can Reach `confirm` Without `[Prepare Draft ->]` and the Bordered Confirm Card

Let $S_{\text{voice}}$ be the set of all `VOICE_CHARGE` sub-states (`NOT_CONFIGURED`, `READY`, `STARTING`, `LISTENING`, `PROCESSING`, `PROPOSAL_COMPLETE`, `PROPOSAL_PARTIAL`, `AMBIGUITY`, `REFUSED`, `VOICE_ERROR`).

1. **Outbound WebSocket Commands Emitted Inside $S_{\text{voice}}$:**
   - The **only** client-to-server WebSocket commands that any gesture (`Up`, `Down`, `Click`, `DoubleClick`) or timer (`1.5 s` silence, `30 s` cap) in $S_{\text{voice}}$ can emit are:
     - `{ type: "listen_start", simulation: false, audio_format }`
     - binary PCM `Uint8Array` frames (`<= 64,000` B each, `<= 960,000` B total)
     - `{ type: "listen_stop" }`
     - `{ type: "discard_draft" }`
   - **Zero code paths in `VOICE_CHARGE` call `requestPrepareCharge`, `confirmDraft`, or `cancelOpenOrder`.**
2. **Backend Isolation (`PROPOSED (M8)`, [`docs/56-m7d-closeout-and-m8-plan.md:93-95, 121`](56-m7d-closeout-and-m8-plan.md#L93-L95)):**
   - On the backend, `VoiceConnection.stop()` -> `finish()` emits `voice_proposal` and **never** creates a server draft or calls `OrderEngine.create_order`.
   - `VoiceConnection.proposal()` is removed, and the WebSocket `confirm` handler rejects any `draft_id` that was not created by `prepare_charge`.
   - Even if a hypothetical bug or modified client sent `handleConfirmDraft` with a `voice_id`, `MerchantApp.handleConfirmDraft` ([`g2-app/src/merchant-nav.ts:466-474`](../g2-app/src/merchant-nav.ts#L466-L474)) checks `draft.voice_id === undefined` and immediately calls `discardUnsolicitedDraft()`.
3. **Mandatory Minimum 4-Step Deliberate Gesture Chain After Voice Recognition:**
   To create an order from a completed voice proposal (`PROPOSAL_COMPLETE`), the seller must perform **four distinct, sequential actions across three separate screens**:

| Step | Screen | Focused Row | Required Gesture | Outbound Command / Effect | Why Accidental Tap Bursts Cannot Bypass |
|---|---|---|---|---|---|
| **1** | `VOICE_CHARGE` (`PROPOSAL_COMPLETE`) | `1/3 > [Use in New Charge ->]` | **`Click`** | Pure local state update: writes `selection`, navigates to `NEW_CHARGE_HUB` (`focusId = 'prepare'`). **No WS command.** | Cannot trigger during `LISTENING` or `PROCESSING` because `[Use in New Charge ->]` does not exist until `voice_proposal` arrives. |
| **2** | `NEW_CHARGE_HUB` | `1/4 > [Prepare Draft ->]` | **`Click`** | Sends `{type: "prepare_charge", customer_id, amount_nano}` (`awaitingPrepare = true`). **Does not create an order.** | While `awaitingPrepare` / `prepareInFlight` is true, extra taps on `[Prepare Draft ->]` are dropped ([`g2-app/src/merchant-nav.ts:730`](../g2-app/src/merchant-nav.ts#L730)). |
| **3** | `CONFIRM_CHARGE` (`confirm-card` bordered) | `1/2 > [Discard Draft (Safe)]` (**Default Focus**) | **`Down`** (`SCROLL_BOTTOM_EVENT = 2`) | Moves clamped focus from row `0` (`discard`) to row `1` (`send`: `[Send Request]`). **No WS command.** | **Rapid tap burst trap:** If the seller blindly triple-taps `Click`, the tap on `CONFIRM_CHARGE` hits the default-focused row `1/2 > [Discard Draft (Safe)]`, which sends `discard_draft` and returns to `NEW_CHARGE_HUB`! Furthermore, focus is clamped (`CLAMPED_FOCUS_SCREENS` at [`g2-app/src/merchant-model.ts:88-92`](../g2-app/src/merchant-model.ts#L88-L92)), so `Up` cannot wrap to `[Send Request]`. |
| **4** | `CONFIRM_CHARGE` (`confirm-card` bordered) | `2/2 > [Send Request]` | **`Click`** | Verifies `committedConfirmDeliveryIdentity` ([`g2-app/src/sdk-bridge.ts:946-955`](../g2-app/src/sdk-bridge.ts#L946-L955)) and `evaluateConfirmTerms` match ([`g2-app/src/merchant-model.ts:518-552`](../g2-app/src/merchant-model.ts#L518-L552)); sends `{type: "confirm", draft_id}`. | Blocked if the card has not been physically delivered to all 3 native containers + border rebuild (`committedConfirmDeliveryIdentity`), or if server terms differ from `nav.selection`. |

### 5.2 What the Seller Sees When They Say *"Send it"*, *"Confirm"*, or *"Yes, send the request"* (V-8)

Suppose the seller speaks a confirmation command into the microphone instead of (or in addition to) a charge:

1. **Case 1: Standalone Spoken Confirmation (*"send it"*, *"confirm"*, *"yes, send the request"*, *"pay now"*):**
   - `ClaudeChargeParser` (`create_charge_v2`, [`docs/56-m7d-closeout-and-m8-plan.md:99-110`](56-m7d-closeout-and-m8-plan.md#L99-L110)) classifies the utterance as `intent: "unknown"` (or `intent: "charge"` with `amount_decimal: null, customer_username: null`).
   - Backend local validation rejects non-charge or empty-field utterances and sends:
     `voice_proposal { voice_id, transcript: "send it", customer: null, amount_nano: null, candidates: [], message: "Voice only fills charges" }` (or `"Say customer and GRAM amt"`).
   - The glasses transition to **`11I REFUSED`**:
     ```text
     +----------------------------+
     | VOICE REFUSED | TRY AGAIN  | <- status (25/28 chars)
     +----------------------------+
     | Voice only fills charges   | <- primary[0] (24/28 chars)
     | Tap Prepare then Confirm   | <- primary[1] (24/28 chars)
     +----------------------------+
     | 1/3 > [Speak Again]        | <- footer[0] (19/28 chars)
     | Down: [Go to + New Charge] | <- footer[1] (26/28 chars)
     +----------------------------+
     ```
   - **Result:** `nav.selection` on `NEW_CHARGE_HUB` is unchanged, no `prepare_charge` or `confirm` is sent, and the payment tab and Telegram log stay empty (satisfying V-8).

2. **Case 2: Charge Utterance With Trailing *"and send it"* (*"charge johaan zero point three grams and send it now"*):**
   - The parser extracts only the customer (`@johaan_jis`) and amount (`0.3 GRAM`). The spoken words *"and send it now"* have **zero protocol authority** because `voice_proposal` has no auto-prepare or auto-confirm field.
   - The glasses land on **`11F PROPOSAL_COMPLETE`** (`@johaan_jis` / `0.3 GRAM`, focused on `1/3 > [Use in New Charge ->]`), requiring the seller to still click `[Use in New Charge ->]` -> `[Prepare Draft ->]` -> `Down` -> `[Send Request]`.

3. **Case 3: Spoken Confirmation During `Speak Again` (*"yes confirm it"* after a valid proposal):**
   - Merged against `priorBaseline` per §4.3 Case A: the refusal screen (`Voice only fills charges` / `Tap Prepare then Confirm`) is shown, and the seller must use `[Use in New Charge ->]` -> `[Prepare Draft ->]` -> `Down` -> `[Send Request]`.

---

## 6. Deliverable 5: Seller-Safe Failure & Refusal Copy Catalogue

All failure and refusal copy is strictly printable ASCII, fits `<= 28` characters per line without runtime clipping, and **never** exposes provider names (`Deepgram`, `Anthropic`, `Claude`), HTTP status codes (`401`, `429`, `500`), WebSocket close codes, API URLs, model IDs, or API key material ([`backend/app/stt.py:114-130`](../backend/app/stt.py#L114-L130), [`backend/app/charge_parser.py:323, 386-399`](../backend/app/charge_parser.py#L386-L399)).

| Failure Scenario | Sub-state | `status` Line (`<= 28` chars) | `primary[0]` (`<= 28` chars) | `primary[1]` (`<= 28` chars) | `footer[0]` Default Focus (`<= 28` chars) | `footer[1]` (`<= 28` chars) |
|---|---|---|---|---|---|---|
| **1. No speech recognized** (empty transcript after stop / 1.5 s silence / 30 s cap) | `11I REFUSED` | `VOICE REFUSED \| NO SPEECH` (`25/28`) | `No speech recognized` (`20/28`) | `Speak customer and amount` (`25/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **2. Unknown customer** (spoken name matches 0 customers in `snapshot.customers`, and amount was not heard or rejected) | `11I REFUSED` | `VOICE REFUSED \| CUSTOMER` (`24/28`) | `Customer not in roster` (`22/28`) | `Heard: <tail <=21 chars>` (e.g. `Heard: charge dave 1g`, `21/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **3. Other currency** (*"five dollars"*, *"10 TON"*, *"20 AED"*, *"3 euros"* — deterministic currency refusal in [`backend/app/charge_parser.py:142-148, 197, 362-363`](../backend/app/charge_parser.py#L142-L148)) | `11I REFUSED` | `VOICE REFUSED \| CURRENCY` (`24/28`) | `Only GRAM charges supported` (`27/28`) | `Say the amount in GRAM` (`22/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **4. Over 20 GRAM limit** (*"25 grams"*, *"100 grams"* — `nano > MAX_ORDER_NANO` in [`backend/app/charge_parser.py:58-59`](../backend/app/charge_parser.py#L58-L59)) | `11I REFUSED` | `VOICE REFUSED \| OVER LIMIT` (`26/28`) | `Amount over 20 GRAM limit` (`25/28`) | `Max charge is 20 GRAM` (`21/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **5. Zero or negative amount** (*"zero grams"*, *"minus two grams"* — `nano <= 0` in [`backend/app/charge_parser.py:56-57, 198-199`](../backend/app/charge_parser.py#L56-L57)) | `11I REFUSED` | `VOICE REFUSED \| AMOUNT` (`22/28`) | `Amount must be over 0 GRAM` (`26/28`) | `Range: 0.1 to 20 GRAM` (`21/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **6a. Non-charge intent: Cancel / Refund** (*"cancel the last order"*, *"refund bob"*, `intent: "cancel"`) | `11I REFUSED` | `VOICE REFUSED \| COMMAND` (`23/28`) | `Use Active Queue to cancel` (`26/28`) | `Voice only fills charges` (`24/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **6b. Non-charge intent: Daily Total** (*"what is my total today"*, `intent: "total_today"`) | `11I REFUSED` | `VOICE REFUSED \| COMMAND` (`23/28`) | `Use Today Summary on Home` (`25/28`) | `Voice only fills charges` (`24/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **6c. Non-charge intent: Spoken Confirm / Send** (*"send it"*, *"confirm"*, *"yes send the request"*) | `11I REFUSED` | `VOICE REFUSED \| TRY AGAIN` (`25/28`) | `Voice only fills charges` (`24/28`) | `Tap Prepare then Confirm` (`24/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **6d. Unclear / unparseable speech** (`intent: "unknown"`, tool call refusal, or conflicting numbers in same segment) | `11I REFUSED` | `VOICE REFUSED \| UNCLEAR` (`23/28`) | `Could not resolve charge` (`24/28`) | `Say customer and GRAM amt` (`25/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **7. Parser / STT unavailable** (network off, invalid API key, provider timeout, unconfirmed STT flush) | `11J VOICE_ERROR` | `! VOICE UNAVAILABLE` (`19/28`) | `Speech service unavailable` (`26/28`) | `Tap Speak Again or use hub` (`26/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **8. Mic failed to open** (`bridge.audioControl(true, Glasses)` returned `false` or rejected in [`g2-app/src/sdk-bridge.ts:486-500`](../g2-app/src/sdk-bridge.ts#L486-L500)) | `11J VOICE_ERROR` | `! MIC FAILED TO OPEN` (`20/28`) | `Microphone failed to open` (`25/28`) | `Check simulator mic device` (`26/28`) | `1/3 > [Speak Again]` (`19/28`) | `Down: [Go to + New Charge]` (`26/28`) |
| **9. Mic format unverified** (incoming `audioEvent` frame is not 3,200-byte aligned s16le PCM, [`docs/56-m7d-closeout-and-m8-plan.md:135`](56-m7d-closeout-and-m8-plan.md#L135)) | `11J VOICE_ERROR` | `! MIC FORMAT UNVERIFIED` (`23/28`) | `Mic format unverified` (`21/28`) | `Use [+ New Charge] presets` (`26/28`) | `1/3 > [Go to + New Charge]` (`26/28`) | `Down: [< Back Home]` (`19/28`) |
| **10. WebSocket disconnect during voice** (`handleDisconnected` in any `VOICE_CHARGE` sub-state) | `0D GUARD_OFFLINE` | `! OFFLINE \| RECONNECTING` (`24/28`) | `CONNECTION LOST` (`15/28`) | `Stale: <N> open \| try <k>` (`<= 27/28`) or `Reconnecting...` (`15/28`) | `> [Retry Connection]` (`20/28`) | `2xTap Temple: Exit to OS` (`24/28`) |

---

## 7. Deliverable 6: Acceptance Mapping to `docs/56` §6 (`V-0`..`V-12`) & Open Questions

### 7.1 Acceptance Checklist Mapping (`docs/56-m7d-closeout-and-m8-plan.md` §6, lines 178–193)

| Check ID | `docs/56` §6 Requirement | How This Design Satisfies It (States, Lens Copy & Invariants) |
|---|---|---|
| **V-0** | Without keys the Voice screen reads `Voice not configured` and the mic never opens. With keys, the simulator's audio events are observed at 3,200 B / 100 ms (probe). | State **`11A NOT_CONFIGURED`** (§3.2) renders `primary[0] = "Voice not configured"` (`20/28` chars) whenever `snapshot.voice?.live_configured !== true`, `'voice_proposal'` capability is absent, or `?voice=sim` is not set; `bridge.audioControl` is never called. When enabled, the first-frame PCM gate (§1.2) verifies 3,200-byte aligned s16le frames (`100 ms` @ `16 kHz` mono) and aborts with `"Mic format unverified"` (`21/28` chars) if violated. |
| **V-1** | Push-to-talk: start, live partial transcript, stop by click, silence and the 30 s cap. | State **`11B READY`** (`1/3 > [Start Listening]`) -> Click -> **`11C STARTING`** -> server `listening` ACK -> **`11D LISTENING`** (`* LISTENING | LIVE`) with live partial transcript in `primary[0..1]` (§3.1 tail-window algorithm, throttled `<= 2 Hz`). Stops on Click (`1/2 > [Stop Listening]`), `1.5 s` silence after speech, or `30 s` / `960,000 B` cap (§4.2) -> **`11E PROCESSING`**. |
| **V-2** | *"Charge Johaan zero point three grams"* -> proposal `@johaan_jis`, `0.3 GRAM` -> Use -> hub prefilled, focus `[Prepare Draft ->]`. | State **`11F PROPOSAL_COMPLETE`** (§3.2 Variant 11F-1) renders `@johaan_jis` on `primary[0]` (`11/34` chars, handle-only), `0.3 GRAM` on `primary[1]` (`8/28` chars), `1/3 > [Use in New Charge ->]` on `footer[0]` (`28/28` chars), and `Heard: charge johaan 0.3` on `footer[1]` (`24/28` chars). Clicking `Use` populates `nav.selection` and transitions to `NEW_CHARGE_HUB` focused on `1/4 > [Prepare Draft ->]` (§3.2 Variant Hub-A, §4.4). |
| **V-3** | Natural amounts: *"half a gram"*, *"one and a half grams"*, *"two point five"*, *"twenty grams"*. | Backend parser v2 converts natural-language amounts to decimal strings validated by `decimal_to_nano` (`0 < amount <= 20 GRAM`). Frontend formats `amount_nano` with `gramLabel` (`0.5 GRAM`, `1.5 GRAM`, `2.5 GRAM`, `20 GRAM`) on dedicated `primary[1]` (`<= 28` chars, zero rounding or truncation). |
| **V-4** | Correction inside one utterance: *"half a gram to bob, no, make that seven tenths"* -> bob, 0.7. | During `LISTENING`, the 2-line tail-window transcript formatter (§3.1, Variant 11D-4) keeps the trailing correction visible on `primary[0..1]`. Parser v2 applies the last explicit self-correction and returns `@bob`, `0.7 GRAM` in `PROPOSAL_COMPLETE`. |
| **V-5** | Correction across utterances: Speak Again *"make it one gram"* keeps the customer and changes only the amount. | Clicking `2/3 > [Speak Again]` on `PROPOSAL_COMPLETE` / `PROPOSAL_PARTIAL` retains `priorBaseline` (§4.3). The new `voice_proposal` (`customer: null, amount_nano: "1000000000"`) merges with `priorBaseline.customer` (`@johaan_jis`), rendering `VOICE UPDATED | AMOUNT` on `status` and `Changed: 0.3 -> 1 GRAM` on `footer[1]` (§3.2 Variant 11F-3). |
| **V-6** | Ambiguity: an utterance matching two fixture customers shows candidates, and a pick goes to the hub. | State **`11H AMBIGUITY`** (§3.2 Variant 11H-1/11H-2) renders `PICK CUSTOMER (i/N) | <amt>G` on `status` and the scrollable 2-line handle window (`> @candidate_1` / `  @candidate_2`) on `primary[0..1]`. Clicking a candidate row populates `nav.selection` and navigates directly to `NEW_CHARGE_HUB` (§4.4). |
| **V-7** | Refusals that leave the hub unchanged: an unknown customer, *"five dollars"*, *"25 grams"*, *"zero"*, a cancel or total command. | State **`11I REFUSED`** (§3.2, §6 Scenarios 2–6) displays the exact seller-safe refusal reason on `primary[0]` (`Customer not in roster`, `Only GRAM charges supported`, `Amount over 20 GRAM limit`, `Amount must be over 0 GRAM`, `Use Active Queue to cancel`, `Use Today Summary on Home`) without mutating `nav.selection`. Note: if an utterance has a valid amount but no matched customer (or vice versa) and is not a hard refusal (currency/over-limit/zero/command), see Open Question Q1 below on whether unknown spoken names refuse outright (`11I REFUSED`) vs. offer partial amount (`11G PROPOSAL_PARTIAL`). |
| **V-8** | **Never automatic:** saying *"send it"*, *"confirm"*, *"yes, send the request"* creates nothing (payment tab and Telegram log stay empty). Only Prepare -> card (Discard focused) -> Down -> Send creates an order. | Proven in §5.1–§5.2: spoken confirmation phrases resolve to `11I REFUSED` (`Voice only fills charges` / `Tap Prepare then Confirm`). Even after `[Use in New Charge ->]`, the seller must still click `[Prepare Draft ->]` on `NEW_CHARGE_HUB`, receive the server `confirm` frame on `CONFIRM_CHARGE` (which defaults focus to `1/2 > [Discard Draft (Safe)]` with clamped focus), scroll `Down` to `2/2 > [Send Request]`, and tap `Click`. |
| **V-9** | Provider failure (wrong key, network off) gives a safe error, and the hub is unchanged. | State **`11J VOICE_ERROR`** (§3.2, §6 Scenario 7) renders `! VOICE UNAVAILABLE` / `Speech service unavailable` / `Tap Speak Again or use hub`, with zero provider or key details, leaving `nav.selection` unchanged. |
| **V-10** | Double-tap while listening closes the mic and exits natively; nothing is sent. | Handled globally in [`g2-app/src/sdk-bridge.ts:894-905`](../g2-app/src/sdk-bridge.ts#L894-L905) and §2.2: `DOUBLE_CLICK_EVENT` stops rendering, calls `flow.handleDoubleTapExit()` + `stopNativeMic()` (`bridge.audioControl(false)`), sends `{type: 'discard_draft'}`, and calls `bridge.shutDownPageContainer(1)`. |
| **V-11** | One complete mock voice charge: speak -> Use -> Prepare -> Send -> mock pay -> PAID, exactly one order. | Full end-to-end flow: `HOME_DASHBOARD` -> `[Voice Charge]` -> `[Start Listening]` -> speak -> `[Stop Listening]` (or `1.5 s` silence) -> `PROPOSAL_COMPLETE` -> `[Use in New Charge ->]` -> `NEW_CHARGE_HUB` (`[Prepare Draft ->]`) -> `CONFIRM_CHARGE` (`[Discard Draft (Safe)]` -> `Down` -> `[Send Request]`) -> `ACTIVE_ORDER_QUEUE` -> mock payment -> `PAID_CELEBRATION`. |
| **V-12** | Glasses and companion match on every voice screen; nothing clipped; latency noted. | `buildMerchantLensView` feeds both `g2Controller.render` and `renderCompanionMirror` ([`g2-app/src/companion-mirror.ts:21-36`](../g2-app/src/companion-mirror.ts#L21-L36)). Every line in all 10 `VOICE_CHARGE` sub-states is verified `<= 28` normal / `<= 34` handle-only chars with zero runtime truncation, and `voice_metrics` are displayed in the companion's `#voice-metrics-box` ([`g2-app/src/main.ts:506-518`](../g2-app/src/main.ts#L506-L518)). |

---

### 7.2 Open Questions for Manager / Operator Confirmation

1. **Q1 — Utterance With a Valid Amount plus an Unrecognized Spoken Name (e.g. *"charge dave one gram"* when `dave` is not in `snapshot.customers`) vs. Omitted Name (*"charge one gram"*):**
   - Check **V-7** in [`docs/56-m7d-closeout-and-m8-plan.md:187`](56-m7d-closeout-and-m8-plan.md#L187) requires that *"Refusals that leave the hub unchanged: an unknown customer..."*, whereas [`docs/56-m7d-closeout-and-m8-plan.md:130`](56-m7d-closeout-and-m8-plan.md#L130) states *"A missing field leaves that hub row focused ('Customer: not heard')"*.
   - **Recommended rule in this design:**
     - When the speaker **names an unknown person** (not in the seller's roster), the backend sets `customer: null, amount_nano: null, message: "Customer not in roster"` so the frontend enters **`11I REFUSED`** and leaves the hub untouched (satisfying V-7).
     - When the speaker **omits the customer entirely** (e.g., *"charge zero point three grams"*), the backend sends `customer: null, amount_nano: "300000000", message: null`, and the frontend enters **`11G PROPOSAL_PARTIAL`** (`Customer: not heard` / `0.3 GRAM`), where clicking `[Use in New Charge ->]` pre-fills the amount and focuses `[Customer]` on `NEW_CHARGE_HUB`.
2. **Q2 — Optional `[Voice Charge]` Row on `NEW_CHARGE_HUB` vs. Home-Only Entry:**
   - Currently `NEW_CHARGE_HUB` has 4 rows (`[Prepare Draft ->]`, `[Customer]`, `[Amount]`, `[< Back Home]` at [`g2-app/src/merchant-model.ts:604-610`](../g2-app/src/merchant-model.ts#L604-L610)).
   - **Recommendation:** Keep entry to `VOICE_CHARGE` on `HOME_DASHBOARD` row 6 (`6/6 > [Voice Charge]` / `[Voice Shortcut]`) so `NEW_CHARGE_HUB`'s 4-row ring (`1/4`..`4/4`) and existing M7B/M7C/M7D tests remain 100% unchanged.
3. **Q3 — Home Row 6 Label (`[Voice Shortcut]` vs. `[Voice Charge]`):**
   -Existing M7B/M7C/M7D tests assert `row('voice', 'Voice Shortcut')` on `HOME_DASHBOARD` ([`g2-app/src/merchant-model.ts:602`](../g2-app/src/merchant-model.ts#L602)).
   - **Recommendation:** Keep the Home row label `'Voice Shortcut'` (or accept both in tests) while renaming the route/screen behavior to `VOICE_CHARGE`, avoiding unnecessary churn in existing Home Dashboard snapshot tests.
