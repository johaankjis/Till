/**
 * M7B native merchant navigation model (docs/48 screens 0A-0D, 1-11; docs/49 §3 M7B).
 *
 * Pure data: screen ids, constants, the per-screen action rows, default focus, and the
 * confirm-terms evaluation shared by the navigator (`merchant-nav.ts`) and the lens
 * formatter (`merchant-lens.ts`). Nothing here sends commands or mutates state.
 *
 * Backend capability boundary (docs/49 §2, docs/52 M7C): runtime capability detection.
 * - The server advertises `snapshot.capabilities` (`prepare_params`, `customers`, `list_orders`,
 *   `get_order`). `backendCapabilities()` reads the CURRENT snapshot only; a pre-M7C server
 *   (e.g. the deployed fe29b70 backend) sends no marker, so the client keeps exactly the M7B
 *   behaviour: parameterless `prepare_charge`, honest single-customer / 0.5 GRAM / today-only.
 * - (b) `snapshot.customers` is read only when present (roster support).
 * - The confirm card always shows the server's terms and blocks (5C) if they differ from the
 *   local selection, with or without the capability (defence in depth).
 */

import { displayRefForCode, toAsciiSafe } from './codes'
import type { TillFlowState } from './flow-state'
import { LENS_SINGLE_LINE_BUDGET, validateConfirmCustomerIdentity } from './lens-view-model'
import { formatGram, isValidNanoString } from './money'
import { DEFAULT_SILENCE_MS, type AssistantItem, type ClarifyReason, type QueryKind } from './assistant-contract'
import {
  MAX_ORDER_NANO,
  type ConfirmDraftMessage,
  type CustomerRosterEntry,
  type OrderExceptions,
  type OrderReconciliation,
  type OrderSnapshot,
  type VoiceNavigateTarget,
  type VoiceProposalMessage,
} from './types'

export type MerchantRoute =
  | 'HOME_DASHBOARD'
  | 'NEW_CHARGE_HUB'
  | 'CUSTOMER_SELECT'
  | 'AMOUNT_PRESET'
  | 'AMOUNT_CUSTOM'
  | 'CONFIRM_CHARGE'
  | 'CONFIRM_BLOCKED'
  | 'ACTIVE_ORDER_QUEUE'
  | 'CANCEL_CONFIRM'
  | 'PAID_CELEBRATION'
  | 'HISTORY_LIST'
  | 'HISTORY_DETAIL'
  | 'DAILY_SUMMARY'
  | 'SETTINGS_STATUS'
  | 'VOICE_CHARGE'

export type MerchantGuardScreen =
  | 'BOOT_CONNECTING'
  | 'GUARD_UNPAIRED'
  | 'GUARD_ORIGIN'
  | 'GUARD_OFFLINE'

export type MerchantScreenId = MerchantRoute | MerchantGuardScreen

export const MERCHANT_ROUTES: readonly MerchantRoute[] = Object.freeze([
  'HOME_DASHBOARD',
  'NEW_CHARGE_HUB',
  'CUSTOMER_SELECT',
  'AMOUNT_PRESET',
  'AMOUNT_CUSTOM',
  'CONFIRM_CHARGE',
  'CONFIRM_BLOCKED',
  'ACTIVE_ORDER_QUEUE',
  'CANCEL_CONFIRM',
  'PAID_CELEBRATION',
  'HISTORY_LIST',
  'HISTORY_DETAIL',
  'DAILY_SUMMARY',
  'SETTINGS_STATUS',
  'VOICE_CHARGE',
])

export const MERCHANT_GUARD_SCREENS: readonly MerchantGuardScreen[] = Object.freeze([
  'BOOT_CONNECTING',
  'GUARD_UNPAIRED',
  'GUARD_ORIGIN',
  'GUARD_OFFLINE',
])

/** Bordered confirm-card screens; native clicks are accepted only once fully delivered. */
export const CARD_SCREENS: ReadonlySet<MerchantScreenId> = new Set<MerchantScreenId>([
  'CONFIRM_CHARGE',
  'CONFIRM_BLOCKED',
  'CANCEL_CONFIRM',
])

/** Financial confirmation cards clamp focus (no wrap): only `Down` reaches the action row. */
export const CLAMPED_FOCUS_SCREENS: ReadonlySet<MerchantScreenId> = new Set<MerchantScreenId>([
  'CONFIRM_CHARGE',
  'CONFIRM_BLOCKED',
  'CANCEL_CONFIRM',
])

/** Owner decision 2: presets 0.5 / 1 / 2 / 5 / 10 GRAM. */
export const AMOUNT_PRESETS_NANO: readonly string[] = Object.freeze([
  '500000000',
  '1000000000',
  '2000000000',
  '5000000000',
  '10000000000',
])

/** Today's backend always proposes 0.5 GRAM (`backend/app/main.py` prepare_charge). */
export const BACKEND_DEFAULT_AMOUNT_NANO = '500000000'
export const STEPPER_MIN_NANO = '100000000'
export const STEPPER_MAX_NANO = MAX_ORDER_NANO
/** Value the custom editor opens at when the selection holds no valid amount. */
export const STEPPER_DEFAULT_NANO = '1000000000'

/**
 * M7D progressive custom-amount editor (docs/53 §2.2, docs/54): Click moves
 * COARSE (5 GRAM) -> WHOLE (1 GRAM) -> TENTHS (0.1 GRAM) -> done (locked).
 */
export type EditorStage = 'COARSE' | 'WHOLE' | 'TENTHS'
export const EDITOR_STAGES: readonly EditorStage[] = Object.freeze(['COARSE', 'WHOLE', 'TENTHS'])
export const EDITOR_STAGE_STEP_NANO: Readonly<Record<EditorStage, string>> = Object.freeze({
  COARSE: '5000000000',
  WHOLE: '1000000000',
  TENTHS: '100000000',
})
const TENTH_NANO = 100000000n

/** The stage after `stage`, or `null` when the next click locks the value (done). */
export function nextEditorStage(stage: EditorStage): EditorStage | null {
  const idx = EDITOR_STAGES.indexOf(stage)
  return EDITOR_STAGES[idx + 1] ?? null
}

/** Clamp to 0.1..20 GRAM (BigInt nano; never wraps). */
export function clampStepperNano(value: bigint): bigint {
  const min = BigInt(STEPPER_MIN_NANO)
  const max = BigInt(STEPPER_MAX_NANO)
  return value < min ? min : value > max ? max : value
}

/**
 * Editor start value: the selection amount floored to tenths and clamped to 0.1..20 GRAM, or
 * 1.0 GRAM when the selection is not a valid nano string. (Only a repeat charge can hold a
 * non-tenths amount, e.g. 19.999999999 -> 19.9; flooring never raises the amount.)
 */
export function editorStartNano(selectionNano: string | null | undefined): string {
  if (!selectionNano || !isValidNanoString(selectionNano)) return STEPPER_DEFAULT_NANO
  const floored = (BigInt(selectionNano) / TENTH_NANO) * TENTH_NANO
  return clampStepperNano(floored).toString(10)
}

/**
 * One Up (`direction = -1`) / Down (`+1`) in `stage`. Up snaps to the next multiple of the stage
 * step strictly above the value; Down to the previous multiple strictly below it. The result is
 * clamped to 0.1..20 GRAM, so Down below the first multiple lands on the 0.1 GRAM minimum
 * (e.g. COARSE 4 -> 0.1, WHOLE 0.7 -> 0.1) and nothing ever wraps.
 */
export function stepEditorValue(valueNano: string, stage: EditorStage, direction: -1 | 1): string {
  const value = BigInt(valueNano)
  const step = BigInt(EDITOR_STAGE_STEP_NANO[stage])
  const below = value % step === 0n ? value - step : (value / step) * step
  const above = (value / step) * step + step
  return clampStepperNano(direction < 0 ? above : below).toString(10)
}

export function atStepperMax(valueNano: string): boolean {
  return isValidNanoString(valueNano) && BigInt(valueNano) >= BigInt(STEPPER_MAX_NANO)
}

export function atStepperMin(valueNano: string): boolean {
  return isValidNanoString(valueNano) && BigInt(valueNano) <= BigInt(STEPPER_MIN_NANO)
}

/** docs/49 (b): the lens shows at most 20 customers and directs the seller to the companion beyond. */
export const MAX_LENS_CUSTOMERS = 20

/** docs/49 (c): `list_orders` page size requested by the lens (server clamps to 1..20). */
export const HISTORY_PAGE_LIMIT = 20

export interface BackendCapabilities {
  /** (a) `prepare_charge {customer_id?, amount_nano?}`. */
  readonly prepareParams: boolean
  /** (b) `snapshot.customers` roster is present. */
  readonly roster: boolean
  /** (c) `list_orders` -> `orders_page`. */
  readonly listOrders: boolean
  /** (d) `get_order` -> `order_detail`. */
  readonly getOrder: boolean
  /** M8B: `voice_navigate` capability advertised in `snapshot.capabilities`. */
  readonly voiceNavigate: boolean
  /** M8C (docs/67 §3.1): `assistant` capability; Ask Till runs and `assistant_*` frames. */
  readonly assistant: boolean
  /** M9 (docs/72 §5): multi-merchant backend (`merchants` capability, snapshot `merchant`). */
  readonly merchants: boolean
}

/**
 * Runtime capability detection from the CURRENT snapshot (never cached across connections):
 * a client talking to a pre-M7C server sees every flag `false` except a roster it actually sent.
 */
export function backendCapabilities(flow: Pick<TillFlowState, 'snapshot'>): BackendCapabilities {
  const caps = flow.snapshot?.capabilities
  const has = (name: string): boolean => Array.isArray(caps) && caps.includes(name)
  return {
    prepareParams: has('prepare_params'),
    roster: Array.isArray(flow.snapshot?.customers),
    listOrders: has('list_orders'),
    getOrder: has('get_order'),
    voiceNavigate: has('voice_navigate'),
    assistant: has('assistant'),
    merchants: has('merchants'),
  }
}

/**
 * M8C (docs/67 §3.5/§3.7): the configured silence window in ms. The backend endpointer is
 * the ONLY automatic stop; the fallbacks keep pre-M8C snapshots honest (`endpoint_ms` from
 * M8B, then the contract default 700 ms).
 */
export function endpointSilenceMs(
  flow: Pick<TillFlowState, 'snapshot'>,
  ackEndpoint?: { silence_ms: number } | null,
): number {
  if (ackEndpoint && Number.isSafeInteger(ackEndpoint.silence_ms) && ackEndpoint.silence_ms > 0) {
    return ackEndpoint.silence_ms
  }
  const endpoint = flow.snapshot?.voice?.endpoint
  if (endpoint && Number.isSafeInteger(endpoint.silence_ms) && endpoint.silence_ms > 0) {
    return endpoint.silence_ms
  }
  const legacy = flow.snapshot?.voice?.endpoint_ms
  if (typeof legacy === 'number' && Number.isSafeInteger(legacy) && legacy > 0) return legacy
  return DEFAULT_SILENCE_MS
}

/** `Stops after 0.7s quiet` (docs/67 §3.7); always <= 28 printable-ASCII chars. */
export function silenceLine(silenceMs: number): string {
  const seconds = silenceMs / 1000
  const text = Number.isInteger(seconds) ? String(seconds) : seconds.toFixed(1)
  return `Stops after ${text}s quiet`
}

export interface MerchantGateFlags {
  readonly longPress: boolean
  readonly menu: boolean
}

/** Long press and the native menu stay off until docs50 PROBE-LP / PROBE-MENU pass. */
export const DEFAULT_MERCHANT_GATES: MerchantGateFlags = Object.freeze({
  longPress: false,
  menu: false,
})

/**
 * M8C (docs/67 §5): the designed-but-disabled Ask Till long press NEVER fires on the
 * financial cards, the celebration screen, or any guard screen. `ASSISTANT_LONG_PRESS_ENABLED`
 * (assistant-contract.ts, manager-owned) stays false until the input event is verified on
 * the simulator.
 */
export const ASSISTANT_LONG_PRESS_BLOCKED_SCREENS: ReadonlySet<MerchantScreenId> = new Set<MerchantScreenId>([
  'CONFIRM_CHARGE',
  'CONFIRM_BLOCKED',
  'CANCEL_CONFIRM',
  'PAID_CELEBRATION',
  'BOOT_CONNECTING',
  'GUARD_UNPAIRED',
  'GUARD_ORIGIN',
  'GUARD_OFFLINE',
])

export interface SelectedCustomer {
  readonly customerId: number | null
  readonly username: string
}

export interface ChargeSelection {
  /** `null` = the server picks (today's single-customer backend). */
  readonly customer: SelectedCustomer | null
  readonly amountNano: string
}

export type HistoryFilter = 'ALL' | 'PAID' | 'ALERTS'
export const HISTORY_FILTERS: readonly HistoryFilter[] = Object.freeze(['ALL', 'PAID', 'ALERTS'])

export type BlockReason =
  | 'connection_lost'
  | 'confirm_outcome_unknown'
  | 'watcher_unhealthy'
  | 'draft_invalid'
  | 'identity_unrenderable'
  | 'over_limit'
  | 'terms_mismatch'
  | 'delivery_failed'

export interface TermsMismatch {
  readonly amount: boolean
  readonly customer: boolean
}

export interface ConfirmContext {
  readonly draftId: string
  /** Exactly the terms the server returned in its `confirm` frame (never the local selection). */
  readonly terms: ConfirmDraftMessage
  readonly sent: boolean
  readonly knownCodes: readonly string[]
}

export interface BlockContext {
  readonly reason: BlockReason
  readonly draftId: string | null
  readonly terms: ConfirmDraftMessage | null
  readonly mismatch: TermsMismatch | null
  readonly selection: ChargeSelection | null
}

export interface StepperState {
  readonly valueNano: string
  /** Current editing stage (meaningful while `editing`); every visit starts at COARSE. */
  readonly stage: EditorStage
  /** `true` while Up/Down adjust the value; `false` once locked (Use / Edit Again / Back). */
  readonly editing: boolean
}

/** Where the detail's audit (page 2) information comes from. */
export type DetailAudit = 'snapshot' | 'loading' | 'loaded' | 'unavailable'

export interface DetailContext {
  readonly code: string
  readonly page: 1 | 2
  readonly returnTo: 'HISTORY_LIST' | 'ACTIVE_ORDER_QUEUE'
  /** Last known copy (snapshot, history page or `order_detail`); stays readable if it leaves the snapshot. */
  readonly order: OrderSnapshot
  /** M7C (d): `snapshot` = no capability (M7B); otherwise the `get_order` request state. */
  readonly audit: DetailAudit
  /** M7C (d) read-only provenance; `null` until `order_detail` for THIS code arrives. */
  readonly reconciliation: OrderReconciliation | null
  /**
   * M12 (docs/88 §2.1): the optional `exceptions` object of the latest `order_detail` for
   * this code; `null` on an older server (the lens then keeps the exact M11 detail).
   */
  readonly exceptions: OrderExceptions | null
}

/** M7C (c) cross-day history paging state (only used with the `list_orders` capability). */
export interface HistoryPaging {
  /** Orders received from `orders_page` replies, in arrival order (deduped by code). */
  readonly orders: readonly OrderSnapshot[]
  /** Server cursor for the next older page; `null` once the oldest page was received. */
  readonly nextBefore: string | null
  /** At least one page has been received. */
  readonly loaded: boolean
  /** The outstanding request (`before` it was sent with), or `null`. Replies must match it. */
  readonly pending: { readonly before: string | null } | null
}

export const EMPTY_HISTORY_PAGING: HistoryPaging = Object.freeze({
  orders: Object.freeze([]) as readonly OrderSnapshot[],
  nextBefore: null,
  loaded: false,
  pending: null,
})

export interface CancelContext {
  readonly code: string
  readonly order: OrderSnapshot
}

export interface MerchantNavState {
  readonly route: MerchantRoute
  readonly focusId: string | null
  readonly focusIndexHint: number
  readonly selection: ChargeSelection
  readonly stepper: StepperState
  readonly historyFilter: HistoryFilter
  readonly history: HistoryPaging
  readonly detail: DetailContext | null
  readonly queueCode: string | null
  readonly cancel: CancelContext | null
  readonly celebration: OrderSnapshot | null
  readonly confirm: ConfirmContext | null
  readonly block: BlockContext | null
  readonly settingsPage: 1 | 2
  readonly awaitingPrepare: boolean
  readonly notice: string | null
  /** M8 VOICE_CHARGE state (docs/58 §2); transient, never sent anywhere. */
  readonly voice: VoiceChargeState
  /** M8: which hub fields the last `[Use in New Charge ->]` filled (display only; cleared off-hub). */
  readonly voiceFilled: VoiceFilled | null
  /**
   * M8C (docs/67 §3.1): the `endpoint` object from the most recent `listening` ACK (it
   * overrides the snapshot's `voice.endpoint` for the silence hint); null until heard.
   */
  readonly voiceEndpoint: { silence_ms: number; no_speech_ms: number; max_ms: number; mode: 'rms-adaptive' } | null
}

// ---------------------------------------------------------------------------
// M8 VOICE_CHARGE (docs/58 + manager decisions in docs/59)
// ---------------------------------------------------------------------------

/**
 * Stored voice phase. `ACTIVE` means a store voice session is running; its STARTING /
 * LISTENING / PROCESSING sub-state comes from `flow.voice.phase`. `IDLE` renders as READY or
 * NOT_CONFIGURED depending on the mic gate. M8C adds the two assistant result phases:
 * `ANSWER` (a read-only `assistant_answer`) and `CLARIFY` (an `assistant_clarify` pick list,
 * which never keeps a previously shown unknown customer).
 */
export type VoiceChargePhase =
  | 'IDLE'
  | 'ACTIVE'
  | 'PROPOSAL'
  | 'AMBIGUITY'
  | 'ANSWER'
  | 'CLARIFY'
  | 'REFUSED'
  | 'ERROR'

export type VoiceChargeSubstate =
  | 'NOT_CONFIGURED'
  | 'READY'
  | 'STARTING'
  | 'LISTENING'
  | 'PROCESSING'
  | 'PROPOSAL_COMPLETE'
  | 'PROPOSAL_PARTIAL'
  | 'AMBIGUITY'
  | 'ANSWER'
  | 'CLARIFY'
  | 'REFUSED'
  | 'VOICE_ERROR'

export const VOICE_CHARGE_SUBSTATES: readonly VoiceChargeSubstate[] = Object.freeze([
  'NOT_CONFIGURED',
  'READY',
  'STARTING',
  'LISTENING',
  'PROCESSING',
  'PROPOSAL_COMPLETE',
  'PROPOSAL_PARTIAL',
  'AMBIGUITY',
  'ANSWER',
  'CLARIFY',
  'REFUSED',
  'VOICE_ERROR',
])

/** The values a voice result is merged onto: hub selection or the prior proposal. */
export interface VoiceBase {
  readonly customer: SelectedCustomer | null
  readonly amountNano: string | null
}

/**
 * A merged proposal (manager decision 4): a field the voice result STATES overwrites; a field
 * it does not state keeps the base value. `customerSet` / `amountSet` record which fields any
 * utterance of this chain stated (cumulative across Speak Again), so the lens and `Use` know
 * exactly what voice changed.
 */
export interface VoiceProposalView {
  readonly voiceId: string
  readonly transcript: string
  readonly customer: SelectedCustomer | null
  readonly amountNano: string | null
  readonly customerSet: boolean
  readonly amountSet: boolean
  /** Fields stated by the LATEST utterance only (what this result changed). */
  readonly customerStated: boolean
  readonly amountStated: boolean
  /** The prior proposal's values when this result came from Speak Again, else `null`. */
  readonly previous: VoiceBase | null
  /** 2..5 roster entries when the spoken name was ambiguous (AMBIGUITY), else empty. */
  readonly candidates: readonly CustomerRosterEntry[]
  readonly message: string | null
  readonly simulation: boolean
}

export type VoiceErrorKind = 'format' | 'mic' | 'service' | 'limit' | 'no_speech' | 'watcher' | 'other'

export interface VoiceChargeState {
  readonly phase: VoiceChargePhase
  /** Merge base captured when the current run started (hub selection or prior proposal). */
  readonly base: VoiceBase | null
  /** The current merged proposal; kept across REFUSED/ERROR so Speak Again merges onto it. */
  readonly proposal: VoiceProposalView | null
  /** M8C: the read-only assistant answer on screen (phase ANSWER). */
  readonly answer: AssistantAnswerView | null
  /** M8C: the clarification on screen (phase CLARIFY); never keeps an unknown customer. */
  readonly clarify: AssistantClarifyView | null
  /** Whether the CURRENT/last run is a simulated one (companion preview only). */
  readonly simulation: boolean
  readonly refusal: { readonly transcript: string; readonly message: string } | null
  readonly error: { readonly kind: VoiceErrorKind; readonly message: string } | null
}

export interface VoiceFilled {
  readonly customer: boolean
  readonly amount: boolean
  readonly simulation: boolean
}

// ---------------------------------------------------------------------------
// M8C Ask Till assistant results (docs/67 §3.2, §5)
// ---------------------------------------------------------------------------

/** A stored `assistant_answer`: read-only; lines/items render exactly as the server sent them. */
export interface AssistantAnswerView {
  readonly voiceId: string
  readonly query: QueryKind
  readonly title: string
  readonly lines: readonly string[]
  readonly items: readonly AssistantItem[]
  readonly transcript: string
  readonly simulation: boolean
}

/**
 * A stored `assistant_clarify`. `amountNano` is the amount Ask Till already showed when the
 * run started (kept per docs/67 §3.4 rule 2); the customer is always cleared — the seller
 * must pick one of `candidates` before any proposal is complete.
 */
export interface AssistantClarifyView {
  readonly voiceId: string
  readonly reason: ClarifyReason
  readonly question: string
  readonly heard: string | null
  readonly candidates: readonly CustomerRosterEntry[]
  readonly amountNano: string | null
  readonly transcript: string
  readonly simulation: boolean
}

/**
 * Answer rows: page 0..(linesPages-1) show the sent lines, then one row per 2-item page.
 * M11 (docs/84 "concise lens answer pages"): line pages exist only for ACTUAL sent
 * lines, so an answer with no lines never pads a blank first page - items start at page 0
 * and an answer that fits shows no redundant pagination at all.
 * M12 (docs/88 §4.C, manager order on 8f124d1): answer lines up to the shared contract's
 * MAX_LINE_CHARS (44) are WRAPPED at the 28-char lens line budget (word boundaries, a
 * single over-long token hard-split), so the pages count WRAPPED lens lines, never raw
 * answer lines. A 31-44 char line therefore takes the two lines of its page instead of
 * degrading to the '(see companion)' placeholder (docs/87 observation 4, kit rehearsal).
 */
export function answerPageCount(answer: AssistantAnswerView | null): number {
  if (answer === null) return 0
  const wrapped = wrappedAnswerLines(answer)
  const linesPages = wrapped.length > 0 ? Math.ceil(wrapped.length / 2) : 0
  const itemPages = Math.ceil(answer.items.length / 2)
  return linesPages + itemPages
}

/**
 * M12: wraps one answer line onto 1 or 2 lens lines of at most `LENS_SINGLE_LINE_BUDGET`
 * (28) printable characters. Word boundaries are preferred; a single over-long token is
 * hard-split. Any line up to 56 chars (the whole contract range is 44) fits with ZERO
 * character loss. Only a line even two lens lines cannot hold (defensive; the wire parse
 * caps lines at 44) drops its tail, and then only with an explicit trailing `..`.
 * Pure; never truncates silently and never renders a placeholder.
 */
export function wrapAnswerLine(text: string): readonly string[] {
  const budget = LENS_SINGLE_LINE_BUDGET
  if (text.length === 0) return []
  if (text.length <= budget) return [text]
  if (text.length <= 2 * budget) {
    // A word boundary p fits BOTH halves when p <= budget and the rest after it <= budget.
    const minP = Math.max(0, text.length - budget - 1)
    for (let p = Math.min(budget, text.length - 1); p >= minP; p -= 1) {
      if (text[p] === ' ') return [text.slice(0, p), text.slice(p + 1)]
    }
    // No usable space (a single over-long token, or a comma-run with no break that fits):
    // hard-split at the budget - the second line is then <= budget; nothing is dropped.
    return [text.slice(0, budget), text.slice(budget)]
  }
  // Even two lines cannot hold it: keep the leading 56 characters and say so with '..'.
  return [text.slice(0, budget), `${text.slice(budget, budget + budget - 2)}..`]
}

/** The flattened lens lines of an answer (every line wrapped at the 28-char budget). */
export function wrappedAnswerLines(answer: Pick<AssistantAnswerView, 'lines'>): readonly string[] {
  const out: string[] = []
  for (const raw of answer.lines) {
    if (raw.length === 0) continue // M11: an empty line carries nothing to read
    out.push(...wrapAnswerLine(raw))
  }
  return out
}

export function answerPageRowId(page: number): string {
  return `page:${page}`
}

export function isAnswerPageRowId(rowId: string): boolean {
  return rowId.startsWith('page:')
}

export const IDLE_VOICE_CHARGE: VoiceChargeState = Object.freeze({
  phase: 'IDLE',
  base: null,
  proposal: null,
  answer: null,
  clarify: null,
  simulation: false,
  refusal: null,
  error: null,
})

/** Max candidates a proposal may carry (docs/57 §1); more is refused as unusable. */
export const MAX_VOICE_CANDIDATES = 5

export interface VoiceGate {
  /** The live mic may open (every gate of manager decision 6). */
  readonly configured: boolean
  /** Short lens reason when not configured (<= 28 chars). */
  readonly reason: string
}

/**
 * Manager decision 6: the mic may open only with the backend `voice_proposal` capability,
 * `voice.live_configured === true`, the explicit `?voice=sim` kit flag (which sets both native
 * gate flags for that session), and an attached native audio bridge. Pure (no side effects).
 */
export function voiceGate(
  flow: Pick<TillFlowState, 'snapshot' | 'nativeVoiceGate'>,
  nativeAudioAttached: boolean,
): VoiceGate {
  const caps = flow.snapshot?.capabilities
  if (!Array.isArray(caps) || !caps.includes('voice_proposal')) {
    return { configured: false, reason: 'Backend has no voice form' }
  }
  if (flow.snapshot?.voice?.live_configured !== true) {
    return { configured: false, reason: 'Backend voice is offline' }
  }
  if (!flow.nativeVoiceGate.verifiedFormatGate || !flow.nativeVoiceGate.liveBackendConfigured) {
    return { configured: false, reason: 'Needs ?voice=sim kit flag' }
  }
  if (!nativeAudioAttached) {
    return { configured: false, reason: 'No glasses mic bridge' }
  }
  return { configured: true, reason: 'ok' }
}

/** Hub selection as a merge base (an invalid amount counts as no current value). */
export function selectionAsBase(selection: ChargeSelection): VoiceBase {
  return {
    customer: selection.customer,
    amountNano: isValidNanoString(selection.amountNano) ? selection.amountNano : null,
  }
}

/** The merged values of a proposal as the base for Speak Again. */
export function proposalAsBase(proposal: VoiceProposalView): VoiceBase {
  return { customer: proposal.customer, amountNano: proposal.amountNano }
}

export type VoiceProposalOutcome =
  | { readonly kind: 'proposal'; readonly proposal: VoiceProposalView }
  | { readonly kind: 'refused'; readonly message: string }

/**
 * Validates a `voice_proposal` against the CURRENT roster and the 20 GRAM limit and merges it
 * onto `base` (manager decision 4). Anything the client cannot verify becomes a refusal that
 * leaves the hub unchanged. Pure.
 */
export function mergeVoiceProposal(
  message: VoiceProposalMessage,
  base: VoiceBase,
  prior: VoiceProposalView | null,
  roster: readonly CustomerRosterEntry[] | null,
): VoiceProposalOutcome {
  const known = (entry: CustomerRosterEntry): CustomerRosterEntry | null => {
    if (roster === null) return null
    const match = roster.find(c => c.customer_id === entry.customer_id && c.username === entry.username)
    return match && lensHandle(match.username) !== null ? match : null
  }
  const refusalMessage = message.message && message.message.trim().length > 0
    ? message.message.trim()
    : 'Could not understand the charge'
  let customer: CustomerRosterEntry | null = null
  if (message.customer !== null) {
    customer = known(message.customer)
    if (customer === null) return { kind: 'refused', message: "Customer is not one of this seller's customers" }
  }
  let amountNano: string | null = null
  if (message.amount_nano !== null) {
    if (!isValidNanoString(message.amount_nano)) return { kind: 'refused', message: 'Could not understand the amount' }
    const nano = BigInt(message.amount_nano)
    if (nano <= 0n) return { kind: 'refused', message: 'Amount must be greater than zero' }
    if (nano > BigInt(MAX_ORDER_NANO)) return { kind: 'refused', message: 'Amount exceeds the voice charge limit' }
    if ((gramLabel(message.amount_nano)?.length ?? 99) > 28) {
      return { kind: 'refused', message: 'Could not understand the amount' }
    }
    amountNano = nano.toString(10)
  }
  const ids = new Set<number>()
  const candidates: CustomerRosterEntry[] = []
  for (const raw of message.candidates) {
    const entry = known(raw)
    if (entry === null || ids.has(entry.customer_id)) {
      return { kind: 'refused', message: "Customer is not one of this seller's customers" }
    }
    ids.add(entry.customer_id)
    candidates.push({ customer_id: entry.customer_id, username: entry.username })
  }
  if (candidates.length > MAX_VOICE_CANDIDATES || (customer !== null && candidates.length > 0)) {
    return { kind: 'refused', message: 'Could not understand the charge' }
  }
  if (customer === null && amountNano === null && candidates.length === 0) {
    return { kind: 'refused', message: refusalMessage }
  }
  // A single candidate is still a pick: the seller confirms it explicitly.
  const proposal: VoiceProposalView = {
    voiceId: message.voice_id,
    transcript: message.transcript,
    customer: customer !== null ? { customerId: customer.customer_id, username: customer.username } : base.customer,
    amountNano: amountNano ?? base.amountNano,
    // `prior` is passed only when `base` is that prior proposal (Speak Again): a field an
    // earlier utterance stated and this one did not is still a voice value.
    customerSet: customer !== null || prior?.customerSet === true,
    amountSet: amountNano !== null || prior?.amountSet === true,
    customerStated: customer !== null,
    amountStated: amountNano !== null,
    previous: prior !== null ? { customer: prior.customer, amountNano: prior.amountNano } : null,
    candidates,
    message: message.message,
    simulation: message.simulation,
  }
  return { kind: 'proposal', proposal }
}

/** Which voice fields `Use` writes: stated ones take the proposal value, the rest keep the hub. */
export function applyProposalToSelection(proposal: VoiceProposalView, selection: ChargeSelection): ChargeSelection {
  return {
    customer: proposal.customerSet ? proposal.customer : selection.customer,
    amountNano: proposal.amountSet && proposal.amountNano !== null ? proposal.amountNano : selection.amountNano,
  }
}

export function voiceCandidateRowId(customerId: number): string {
  return `candidate:${customerId}`
}

/**
 * M8B (docs/61 §3 C-7): closed-enum `voice_navigate.target` -> `MerchantRoute` mapping.
 * CUSTOMERS lands on CUSTOMER_SELECT (view only; tapping a customer sets the form customer).
 */
export const VOICE_NAVIGATE_ROUTE_MAP: Readonly<Record<VoiceNavigateTarget, MerchantRoute>> = Object.freeze({
  HOME: 'HOME_DASHBOARD',
  TODAY: 'DAILY_SUMMARY',
  PENDING: 'ACTIVE_ORDER_QUEUE',
  HISTORY: 'HISTORY_LIST',
  CUSTOMERS: 'CUSTOMER_SELECT',
  STATUS: 'SETTINGS_STATUS',
})

/**
 * M8B brief destination acknowledgement shown on `footer[1]` (`<= 22` chars):
 * `VOICE -> HOME`..`VOICE -> CUSTOMERS` (or `SIM VOICE -> ...` for simulated runs).
 */
export function voiceNavigateAckLabel(target: VoiceNavigateTarget, simulation = false): string {
  return `${simulation ? 'SIM VOICE' : 'VOICE'} -> ${target}`
}

export interface MerchantRow {
  readonly id: string
  /** Label candidates, longest first; the formatter picks the first that fits. */
  readonly labels: readonly string[]
}

export const INITIAL_SELECTION: ChargeSelection = Object.freeze({
  customer: null,
  amountNano: BACKEND_DEFAULT_AMOUNT_NANO,
})

export function initialNavState(): MerchantNavState {
  return {
    route: 'HOME_DASHBOARD',
    focusId: null,
    focusIndexHint: 0,
    selection: INITIAL_SELECTION,
    stepper: { valueNano: STEPPER_DEFAULT_NANO, stage: 'COARSE', editing: true },
    historyFilter: 'ALL',
    history: EMPTY_HISTORY_PAGING,
    detail: null,
    queueCode: null,
    cancel: null,
    celebration: null,
    confirm: null,
    block: null,
    settingsPage: 1,
    awaitingPrepare: false,
    notice: null,
    voice: IDLE_VOICE_CHARGE,
    voiceFilled: null,
    voiceEndpoint: null,
  }
}

// ---------------------------------------------------------------------------
// Snapshot-derived helpers (read-only; nothing is synthesised)
// ---------------------------------------------------------------------------

export function gramLabel(nano: string | null | undefined, asset = 'GRAM'): string | null {
  if (!nano || !isValidNanoString(nano)) return null
  return formatGram(nano, { includeAsset: true, asset })
}

export function gramNumber(nano: string | null | undefined): string | null {
  if (!nano || !isValidNanoString(nano)) return null
  return formatGram(nano)
}

/** Stage step label (`5 GRAM`, `1 GRAM`, `0.1 GRAM`). */
export function stageStepLabel(stage: EditorStage): string {
  return `${formatGram(EDITOR_STAGE_STEP_NANO[stage])} GRAM`
}

export function orderRef(order: OrderSnapshot, flow: Pick<TillFlowState, 'displayRefs'>): string {
  return displayRefForCode(order.code, flow.displayRefs, order.display_ref) ?? toAsciiSafe(order.code)
}

/** Every well-formed `snapshot.customers` entry (server bound: 50), or `null` without the roster. */
export function fullCustomerRoster(flow: Pick<TillFlowState, 'snapshot'>): CustomerRosterEntry[] | null {
  const roster = flow.snapshot?.customers
  if (!Array.isArray(roster)) return null
  return roster.filter(
    entry =>
      entry !== null &&
      typeof entry === 'object' &&
      Number.isSafeInteger(entry.customer_id) &&
      entry.customer_id > 0 &&
      typeof entry.username === 'string' &&
      entry.username.trim().length > 0,
  )
}

/** The lens roster: at most 20 customers (docs/49 (b)), or `null` when the roster is absent. */
export function customerRoster(flow: Pick<TillFlowState, 'snapshot'>): CustomerRosterEntry[] | null {
  const roster = fullCustomerRoster(flow)
  return roster === null ? null : roster.slice(0, MAX_LENS_CUSTOMERS)
}

/** Roster entries beyond the lens limit (shown as "+N more on phone"). */
export function rosterOverflow(flow: Pick<TillFlowState, 'snapshot'>): number {
  const roster = fullCustomerRoster(flow)
  return roster === null ? 0 : Math.max(0, roster.length - MAX_LENS_CUSTOMERS)
}

export function isWatcherHealthy(flow: Pick<TillFlowState, 'snapshot'>): boolean {
  return flow.snapshot?.watcher.status === 'healthy'
}

export function isConnected(flow: Pick<TillFlowState, 'connection' | 'snapshot'>): boolean {
  return flow.connection === 'authenticated' && flow.snapshot !== null
}

/** Authoritative alerts: underpaid open orders + snapshot problems. */
export function alertCount(flow: Pick<TillFlowState, 'openOrders' | 'snapshot'>): number {
  const underpaid = flow.openOrders.filter(o => o.status === 'underpaid').length
  return underpaid + (flow.snapshot?.problems.length ?? 0)
}

function orderIsAlert(order: OrderSnapshot, flow: Pick<TillFlowState, 'snapshot'>): boolean {
  if (order.status === 'underpaid') return true
  if (order.telegram_error) return true
  return (flow.snapshot?.problems ?? []).some(
    p => p.code === order.code || p.referenced_code === order.code,
  )
}

function compareHistory(a: OrderSnapshot, b: OrderSnapshot): number {
  const ta = Date.parse(a.created_at)
  const tb = Date.parse(b.created_at)
  if (Number.isFinite(ta) && Number.isFinite(tb) && ta !== tb) return tb - ta
  if (a.created_at !== b.created_at) return b.created_at.localeCompare(a.created_at)
  return a.code.localeCompare(b.code)
}

/**
 * History rows: today's snapshot (`open_orders` + `recent_terminal_orders`) plus, with the M7C
 * `list_orders` capability, every order received from `orders_page` (cross-day). The live
 * snapshot copy wins over a page copy of the same order.
 */
export function historyOrders(
  flow: Pick<TillFlowState, 'openOrders' | 'recentTerminalOrders' | 'snapshot'>,
  filter: HistoryFilter,
  paged: readonly OrderSnapshot[] = [],
): OrderSnapshot[] {
  const seen = new Set<string>()
  const merged: OrderSnapshot[] = []
  for (const order of [...flow.openOrders, ...flow.recentTerminalOrders, ...paged]) {
    if (seen.has(order.code)) continue
    seen.add(order.code)
    merged.push(order)
  }
  merged.sort(compareHistory)
  if (filter === 'PAID') return merged.filter(o => o.status === 'paid')
  if (filter === 'ALERTS') return merged.filter(o => orderIsAlert(o, flow))
  return merged
}

export function findSnapshotOrder(
  flow: Pick<TillFlowState, 'openOrders' | 'recentTerminalOrders'>,
  code: string,
): OrderSnapshot | null {
  return (
    flow.openOrders.find(o => o.code === code) ??
    flow.recentTerminalOrders.find(o => o.code === code) ??
    null
  )
}

/** The queue's current order, anchored by code; falls back to the newest open order. */
export function resolveQueueOrder(
  nav: Pick<MerchantNavState, 'queueCode'>,
  flow: Pick<TillFlowState, 'openOrders'>,
): OrderSnapshot | null {
  if (nav.queueCode) {
    const match = flow.openOrders.find(o => o.code === nav.queueCode)
    if (match) return match
  }
  return flow.openOrders[0] ?? null
}

/**
 * Strict lens handle: `@` + a 1..32 character printable-ASCII Telegram username (Telegram's
 * maximum), so `@` + handle is at most 33 characters and fits the 34-character handle line
 * even with no truncation. Anything else returns `null` (never shortened).
 */
export function lensHandle(raw: string | null | undefined): string | null {
  const identity = validateConfirmCustomerIdentity(raw ?? '')
  if (!identity.valid) return null
  return identity.handle.length <= 33 ? identity.handle : null
}

// ---------------------------------------------------------------------------
// Confirm-card evaluation (zero truncation; server terms only)
// ---------------------------------------------------------------------------

const ASSET_RE = /^[A-Z0-9]{1,8}$/

export interface ConfirmTermsEvaluation {
  /** Exact amount line, or `null` when it cannot be shown without truncation. */
  readonly amountLine: string | null
  /** Exact `@handle`, or `null` when it cannot be shown unambiguously. */
  readonly handle: string | null
  readonly blockReason: BlockReason | null
  readonly mismatch: TermsMismatch | null
}

function normalizeUsername(name: string): string {
  return name.trim().replace(/^@+/, '').toLowerCase()
}

/**
 * Evaluates the server's `confirm` terms for display and confirmability:
 * - The amount must be a valid positive nano string <= MAX_ORDER_NANO, in a plain ASCII asset,
 *   and fit one 28-char line exactly; the handle must be an unambiguous `@` + 1..32 ASCII chars.
 * - If they differ from the seller's local selection (amount, or an explicitly chosen customer),
 *   the card is blocked: the backend (without addition (a)) will charge the server's terms.
 */
export function evaluateConfirmTerms(
  terms: ConfirmDraftMessage,
  selection: ChargeSelection | null,
): ConfirmTermsEvaluation {
  const assetOk = typeof terms.asset === 'string' && ASSET_RE.test(terms.asset)
  const amountValid =
    isValidNanoString(terms.amount_nano) && BigInt(terms.amount_nano) > 0n && assetOk
  const overLimit = amountValid && BigInt(terms.amount_nano) > BigInt(MAX_ORDER_NANO)
  const amountText = amountValid ? gramLabel(terms.amount_nano, terms.asset) : null
  const amountLine = amountText !== null && amountText.length <= 28 ? amountText : null
  const handle = lensHandle(terms.customer)

  let blockReason: BlockReason | null = null
  if (overLimit) {
    blockReason = 'over_limit'
  } else if (amountLine === null || handle === null) {
    blockReason = 'identity_unrenderable'
  }

  let mismatch: TermsMismatch | null = null
  if (selection && amountValid) {
    const amountDiffers =
      !isValidNanoString(selection.amountNano) ||
      BigInt(selection.amountNano) !== BigInt(terms.amount_nano)
    const customerDiffers =
      selection.customer !== null &&
      normalizeUsername(selection.customer.username) !== normalizeUsername(terms.customer ?? '')
    if (amountDiffers || customerDiffers) {
      mismatch = { amount: amountDiffers, customer: customerDiffers }
      if (blockReason === null) blockReason = 'terms_mismatch'
    }
  }

  return { amountLine, handle, blockReason, mismatch }
}

/** Four-character ASCII draft tag for the status line (display only). */
export function draftTag(draftId: string | null | undefined): string | null {
  if (!draftId) return null
  const clean = toAsciiSafe(draftId).replace(/[^A-Za-z0-9_-]/g, '')
  return clean.length > 0 ? clean.slice(0, 4) : null
}

// ---------------------------------------------------------------------------
// Rows per screen
// ---------------------------------------------------------------------------

export interface RowContext {
  readonly nav: MerchantNavState
  readonly flow: TillFlowState
  /** M8: a native audio bridge is attached to the store (mic gate input). */
  readonly nativeAudioAttached?: boolean
}

function row(id: string, ...labels: string[]): MerchantRow {
  return { id, labels }
}

export function presetRowId(nano: string): string {
  return `preset:${nano}`
}

export function customerRowId(customerId: number): string {
  return `customer:${customerId}`
}

export function orderRowId(code: string): string {
  return `order:${code}`
}

export function computeRows(screen: MerchantScreenId, ctx: RowContext): MerchantRow[] {
  const { nav, flow } = ctx
  const caps = backendCapabilities(flow)
  switch (screen) {
    case 'BOOT_CONNECTING':
      return [row('retry', 'Retry Connection')]
    case 'GUARD_UNPAIRED':
    case 'GUARD_ORIGIN':
    case 'GUARD_OFFLINE':
      return [row('retry', 'Retry Connection')]
    case 'HOME_DASHBOARD':
      // M8C (docs/67 §5): Ask Till is row 1 and the ONLY voice entry point; the M8B voice
      // rows on every other screen are gone. Default focus rules are unchanged (docs/48):
      // Active Queue when alerts exist, otherwise New Charge (see defaultFocusId).
      return [
        row('voice', 'Ask Till'),
        row('new', '+ New Charge'),
        row('queue', `Active Queue (${flow.openOrders.length})`, 'Active Queue'),
        row('history', 'History'),
        row('summary', 'Today Summary'),
        row('status', 'System Status'),
      ]
    case 'NEW_CHARGE_HUB':
      // M8C: no voice row on the hub; Ask Till is reached from Home row 1 only.
      return [
        row('prepare', 'Prepare Draft ->'),
        row('customer', 'Customer'),
        row('amount', 'Amount'),
        row('home', '< Home'),
      ]
    case 'CUSTOMER_SELECT': {
      const roster = customerRoster(flow)
      if (roster === null) {
        return [row('server', 'Use Server Customer'), row('back', '< Back')]
      }
      if (roster.length === 0) {
        return [row('refresh', 'Refresh Snapshot'), row('back', '< Back')]
      }
      const overflow = rosterOverflow(flow)
      return [
        ...roster.map(entry => row(customerRowId(entry.customer_id), 'Select Customer')),
        // docs/49 (b): beyond 20 customers the lens only points to the companion (no action).
        ...(overflow > 0 ? [row('more', `+${overflow} more on phone`, 'More on phone')] : []),
        row('back', '< Back'),
      ]
    }
    case 'AMOUNT_PRESET':
      return [
        ...AMOUNT_PRESETS_NANO.map(nano =>
          row(presetRowId(nano), `Select ${formatGram(nano)} GRAM`, 'Select Amount'),
        ),
        row('custom', 'Custom Stepper...'),
        row('back', '< Back'),
      ]
    case 'AMOUNT_CUSTOM': {
      // While editing there is one row: Up/Down adjust the value, Click advances the stage.
      if (nav.stepper.editing) return [row('adjust', 'Click: finer step')]
      const value = gramNumber(nav.stepper.valueNano) ?? '?'
      return [
        row('use', `Use ${value} GRAM`, 'Use Amount ->'),
        row('edit', 'Edit Again'),
        row('back', '< Back'),
      ]
    }
    case 'CONFIRM_CHARGE': {
      const sendLabels = flow.confirmInFlight && !flow.confirmTimedOut
        ? ['Sending...']
        : flow.confirmTimedOut || flow.confirmAttempts > 0
          ? ['Retry Send']
          : ['Send Request']
      return [row('discard', 'Discard'), row('send', ...sendLabels)]
    }
    case 'CONFIRM_BLOCKED':
      return [row('reprepare', 'Re-Prepare Draft'), row('home', '< Home')]
    case 'ACTIVE_ORDER_QUEUE': {
      const order = resolveQueueOrder(nav, flow)
      if (!order) {
        return [row('new', '+ New Charge'), row('home', '< Home')]
      }
      const ref = orderRef(order, flow)
      const total = flow.openOrders.length
      const idx = Math.max(0, flow.openOrders.findIndex(o => o.code === order.code)) + 1
      const cancel = row('cancel', `Cancel ${ref}`, 'Cancel Order')
      const inspect = row('inspect', `Inspect ${ref}`, 'Inspect Order')
      const next = total > 1 ? [row('next', `Next (${(idx % total) + 1}/${total})`, 'Next Order')] : []
      const newCharge = row('new', '+ New Charge')
      const home = row('home', '< Home')
      return order.status === 'underpaid'
        ? [inspect, cancel, ...next, newCharge, home]
        : [newCharge, cancel, inspect, ...next, home]
    }
    case 'CANCEL_CONFIRM': {
      const cancel = nav.cancel
      const rows = [row('keep', 'Keep Order')]
      if (cancel && cancelCardRenderable(cancel.order)) {
        rows.push(row('cancel', `Cancel ${orderRef(cancel.order, flow)}`, 'Cancel Order'))
      }
      return rows
    }
    case 'PAID_CELEBRATION':
      return [
        flow.openOrders.length > 0
          ? row('done', 'Next Open Order')
          : row('done', '< Home'),
        row('new', '+ New Charge'),
      ]
    case 'HISTORY_LIST': {
      const paged = caps.listOrders ? nav.history.orders : []
      // [Load Older] only with the capability, until the server reports the oldest page.
      const older =
        caps.listOrders && (!nav.history.loaded || nav.history.nextBefore !== null)
          ? [row('older', ...(nav.history.pending ? ['Loading older...'] : ['Load Older']))]
          : []
      const all = historyOrders(flow, 'ALL', paged)
      if (all.length === 0) {
        return [row('new', '+ New Charge'), ...older, row('home', '< Home')]
      }
      const filtered = historyOrders(flow, nav.historyFilter, paged)
      return [
        row('filter', `Filter: ${nav.historyFilter}`),
        ...filtered.map(order => {
          const ref = orderRef(order, flow)
          return row(orderRowId(order.code), `Inspect ${ref}`, 'Inspect Order')
        }),
        ...older,
        row('home', '< Home'),
      ]
    }
    case 'HISTORY_DETAIL':
      return [
        row('page', nav.detail?.page === 2 ? 'Page 1: Summary' : 'Page 2: Audit Info'),
        row('repeat', 'Repeat Charge'),
        row('list', '< Back'),
        row('home', '< Home'),
      ]
    case 'DAILY_SUMMARY':
      return [
        row('orders', 'View Today Orders'),
        row('new', '+ New Charge'),
        row('home', '< Home'),
      ]
    case 'SETTINGS_STATUS':
      return [
        row('page', nav.settingsPage === 2 ? 'Page 1: Status' : 'Page 2: Gates'),
        row('sync', 'Request Snapshot'),
        row('home', '< Home'),
      ]
    case 'VOICE_CHARGE':
      return voiceChargeRows(ctx)
  }
}

/**
 * The VOICE_CHARGE sub-state (docs/58 §2). `nativeAudioAttached` comes from the store; the
 * gate only decides READY vs NOT_CONFIGURED: results of a simulated run render either way.
 */
export function voiceChargeSubstate(ctx: RowContext): VoiceChargeSubstate {
  const { nav, flow } = ctx
  const v = nav.voice
  switch (v.phase) {
    case 'ACTIVE':
      if (flow.voice === null) return v.proposal ? proposalSubstate(v.proposal) : 'READY'
      if (flow.voice.phase === 'starting') return 'STARTING'
      if (flow.voice.phase === 'listening') return 'LISTENING'
      return 'PROCESSING'
    case 'PROPOSAL':
      return v.proposal ? proposalSubstate(v.proposal) : 'READY'
    case 'AMBIGUITY':
      return 'AMBIGUITY'
    case 'ANSWER':
      return v.answer ? 'ANSWER' : 'READY'
    case 'CLARIFY':
      return v.clarify ? 'CLARIFY' : 'READY'
    case 'REFUSED':
      return 'REFUSED'
    case 'ERROR':
      return 'VOICE_ERROR'
    case 'IDLE':
      return voiceGate(flow, ctx.nativeAudioAttached === true).configured ? 'READY' : 'NOT_CONFIGURED'
  }
}

function proposalSubstate(p: VoiceProposalView): VoiceChargeSubstate {
  if (p.candidates.length > 0) return 'AMBIGUITY'
  return p.customer !== null && p.amountNano !== null ? 'PROPOSAL_COMPLETE' : 'PROPOSAL_PARTIAL'
}

function voiceChargeRows(ctx: RowContext): MerchantRow[] {
  const sub = voiceChargeSubstate(ctx)
  // Speak Again needs the live mic; a simulated run is restarted from the companion only.
  const canSpeak = voiceGate(ctx.flow, ctx.nativeAudioAttached === true).configured
  const again = canSpeak ? [row('again', 'Speak Again')] : []
  const previous = ctx.nav.voice.proposal && ctx.nav.voice.proposal.candidates.length === 0
    ? [row('previous', 'Back to Proposal')]
    : []
  switch (sub) {
    case 'NOT_CONFIGURED':
      return [row('new', '+ New Charge'), row('home', '< Home')]
    case 'READY':
      return [row('listen', 'Start Listening'), row('new', '+ New Charge'), row('home', '< Home')]
    case 'STARTING':
    case 'PROCESSING':
      return [row('cancel', 'Cancel Voice'), row('home', '< Home')]
    case 'LISTENING':
      return [row('stop', 'Stop Listening'), row('cancel', 'Cancel Voice')]
    case 'PROPOSAL_COMPLETE':
    case 'PROPOSAL_PARTIAL':
      return [row('use', 'Use in New Charge ->', 'Use in New Charge'), ...again, row('home', '< Home')]
    case 'AMBIGUITY':
      return [
        ...(ctx.nav.voice.proposal?.candidates ?? []).map(c =>
          row(voiceCandidateRowId(c.customer_id), 'Use Customer ->', 'Use Customer'),
        ),
        ...again,
        row('home', '< Home'),
      ]
    case 'ANSWER': {
      // M8C: read-only pages (answer lines, then 2-item pages); Click on a page does nothing.
      const answer = ctx.nav.voice.answer
      const pages = answerPageCount(answer)
      const pageRows =
        answer !== null
          ? Array.from({ length: pages }, (_, i) =>
              row(answerPageRowId(i), `Page ${i + 1}/${pages}`),
            )
          : []
      return [...pageRows, ...again, row('new', '+ New Charge'), row('home', '< Home')]
    }
    case 'CLARIFY': {
      // M8C: the candidates are a pick list, plus Speak Again and Back (docs/67 §5).
      const clarify = ctx.nav.voice.clarify
      const candidateRows = (clarify?.candidates ?? []).map(c =>
        row(voiceCandidateRowId(c.customer_id), 'Use Customer ->', 'Use Customer'),
      )
      return [...candidateRows, ...again, row('home', '< Home')]
    }
    case 'REFUSED':
    case 'VOICE_ERROR':
      return [...again, ...previous, row('new', '+ New Charge'), row('home', '< Home')]
  }
}

/** A cancel card is only actionable when amount and handle render exactly. */
export function cancelCardRenderable(order: OrderSnapshot): boolean {
  const amount = gramLabel(order.amount_nano)
  return amount !== null && amount.length <= 28 && lensHandle(order.customer) !== null
}

/** Default focused row on entry to a screen (docs/48 §4 "Default Focused Row on Entry"). */
export function defaultFocusId(screen: MerchantScreenId, ctx: RowContext): string | null {
  const { nav, flow } = ctx
  switch (screen) {
    case 'HOME_DASHBOARD':
      return alertCount(flow) > 0 ? 'queue' : 'new'
    case 'NEW_CHARGE_HUB': {
      const roster = customerRoster(flow)
      if (roster !== null && roster.length > 1 && nav.selection.customer === null) return 'customer'
      return 'prepare'
    }
    case 'CUSTOMER_SELECT': {
      const roster = customerRoster(flow)
      const selectedId = nav.selection.customer?.customerId
      if (roster && selectedId !== null && selectedId !== undefined) {
        if (roster.some(c => c.customer_id === selectedId)) return customerRowId(selectedId)
      }
      return computeRows(screen, ctx)[0]?.id ?? null
    }
    case 'AMOUNT_PRESET': {
      const amount = nav.selection.amountNano
      const match = AMOUNT_PRESETS_NANO.find(
        nano => isValidNanoString(amount) && BigInt(nano) === BigInt(amount),
      )
      return match ? presetRowId(match) : 'custom'
    }
    case 'AMOUNT_CUSTOM':
      return nav.stepper.editing ? 'adjust' : 'use'
    case 'CONFIRM_CHARGE':
      return 'discard'
    case 'CONFIRM_BLOCKED':
      return 'reprepare'
    case 'ACTIVE_ORDER_QUEUE': {
      const order = resolveQueueOrder(nav, flow)
      return order?.status === 'underpaid' ? 'inspect' : 'new'
    }
    case 'CANCEL_CONFIRM':
      return 'keep'
    case 'PAID_CELEBRATION':
      return 'done'
    case 'HISTORY_LIST': {
      const rows = computeRows(screen, ctx)
      return rows.find(r => r.id.startsWith('order:'))?.id ?? rows[0]?.id ?? null
    }
    case 'HISTORY_DETAIL':
      return 'page'
    case 'DAILY_SUMMARY':
      return 'orders'
    case 'SETTINGS_STATUS':
      return isWatcherHealthy(flow) ? 'page' : 'sync'
    case 'VOICE_CHARGE': {
      const rows = computeRows(screen, ctx)
      const sub = voiceChargeSubstate(ctx)
      const preferred =
        sub === 'READY' ? 'listen'
          : sub === 'LISTENING' ? 'stop'
            : sub === 'STARTING' || sub === 'PROCESSING' ? 'cancel'
              : sub === 'PROPOSAL_COMPLETE' || sub === 'PROPOSAL_PARTIAL' ? 'use'
                : sub === 'ANSWER' ? answerPageRowId(0)
                  : sub === 'CLARIFY' ? rows[0]?.id ?? 'home'
                    : sub === 'VOICE_ERROR' && (nav.voice.error?.kind === 'format' || nav.voice.error?.kind === 'watcher' || nav.voice.error?.kind === 'limit')
                      ? 'new'
                      : sub === 'REFUSED' || sub === 'VOICE_ERROR' ? 'again'
                        : sub === 'AMBIGUITY' ? rows[0]?.id ?? 'home'
                          : 'new'
      return rows.some(r => r.id === preferred) ? preferred : rows[0]?.id ?? null
    }
    default:
      return 'retry'
  }
}

/** Resolves the focused row index from the anchored id (falls back to the index hint). */
export function resolveFocusIndex(
  rows: readonly MerchantRow[],
  focusId: string | null,
  hint: number,
): number {
  if (rows.length === 0) return 0
  if (focusId !== null) {
    const idx = rows.findIndex(r => r.id === focusId)
    if (idx >= 0) return idx
  }
  return Math.min(Math.max(0, hint), rows.length - 1)
}
