/**
 * Till Milestone 2 & Milestone 3 G2 frontend state machine and ASCII-safe lens screen formatter.
 *
 * Implements the M2 hardcoded fallback charge flow (default) and M3 voice-to-charge flow
 * (explicit browser simulation or strictly gated native G2 microphone capture; no long-press/menu bindings):
 * - OFFLINE: unpaired, connecting, disconnected/retrying (stale data visibly marked), watcher catching_up
 * - IDLE: tap sends `prepare_charge` (default M2 mode) OR `listen_start` (explicit voice mode)
 * - LISTENING: waits for server `listening` ACK before audio, shows live partial/final transcript & `processing`, next tap sends `listen_stop`
 * - CONFIRM: shows exact formatted amount/customer (e.g. `0.5 GRAM -> @alex` or `12 GRAM -> @alex`); tap sends `confirm` with `draft_id` (one-shot + same-draft retry)
 * - WAITING: pending/underpaid open orders with full-code selection, collision-safe suffix display, wrap scroll
 * - PAID: 4-second celebration ONLY for newly observed transitions after hydration; static recognizable settled view on reconnect
 * - PROBLEM: partial (`underpaid` / `partial_closed`), unmatched payments, Telegram `delivery_error`, `watcher_error`, `voice_error`, server errors
 */

import { isValidNanoString } from './money'
import { computeDisplayRefs, displayRefForCode, toAsciiSafe } from './codes'
import {
  STATIC_MOTION_STATE,
  buildLensViewModel,
  validateConfirmCustomerIdentity,
  type LensMotionState,
  type LensPaidAccentPhase,
  type LensTransitionKind,
  type LensViewModel,
} from './lens-view-model'
import {
  CANDIDATE_AUDIO_FORMAT,
  DEFAULT_SIMULATION_VOICE_TEXT,
  MAX_AUDIO_BYTES,
  MAX_ORDER_NANO,
  MAX_TRANSCRIPT_CHARS,
  MAX_VOICE_SECONDS,
  VOICE_SILENCE_STOP_MS,
  type AssistantAnswerMessage,
  type AssistantClarifyMessage,
  type BackendCapability,
  type BackendVoiceCapability,
  type CaptureStatsMessage,
  type ChargeInputMode,
  type ClientCommandMessage,
  type ConfirmDraftMessage,
  type FrontendScreen,
  type ListenStartCommand,
  type ListeningMessage,
  type NativeVoiceGateConfig,
  type MerchantSummary,
  type OrderSnapshot,
  type PaymentModeKind,
  type PrepareChargeCommand,
  type ProblemSnapshot,
  type ProcessingMessage,
  type ResolvedProblem,
  type ServerErrorMessage,
  type SnapshotMessage,
  type TranscriptMessage,
  type VoiceMetricsMessage,
  type VoiceNavigateMessage,
  type VoicePhase,
  type VoiceProposalMessage,
} from './types'
import {
  PreAckBuffer,
  emptyClientCaptureStats,
  recordSdkFrame,
  splitAlignedPcmFrames,
  type ClientCaptureStats,
} from './voice-audio'
import { TAIL_GRACE_MS, type AssistantListenFields } from './assistant-contract'
import type { TimerScheduler, WsDisconnectMeta } from './ws-client'

export const DEFAULT_CELEBRATION_DURATION_MS = 4000
export const DEFAULT_PAID_ACCENT_REVEAL_DELAY_MS = 150
export const DEFAULT_PAID_FINAL_REVEAL_DELAY_MS = 300
export const DEFAULT_CONFIRM_ACCENT_DELAY_MS = 150
export const DEFAULT_LISTENING_STEP1_DELAY_MS = 150
export const DEFAULT_LISTENING_STEP2_DELAY_MS = 300
export const DEFAULT_WAITING_CREATED_ACCENT_DELAY_MS = 180
export const DEFAULT_UNDERPAID_ACCENT_DELAY_MS = 150
export const DEFAULT_TARGET_SETTLING_DELAY_MS = 150
export const DEFAULT_CONFIRM_RETRY_TIMEOUT_MS = 5000
export const DEFAULT_MAX_VOICE_DURATION_MS = MAX_VOICE_SECONDS * 1000
/** @deprecated M8C: the client has no silence detector (docs/67 §3.5); kept for importers only. */
export const DEFAULT_VOICE_SILENCE_STOP_MS = VOICE_SILENCE_STOP_MS
/** M8C: the mic opens at Start; without a `listening` ACK by then the run is abandoned (mic off). */
export const DEFAULT_VOICE_START_TIMEOUT_MS = 6000

export type ConnectionState =
  | 'unpaired'
  | 'connecting'
  | 'authenticating'
  | 'authenticated'
  | 'offline'
  | 'auth_error'
  | 'origin_error'

/**
 * Derives backend payment mode strictly from authoritative snapshot provenance,
 * independent of frontend SDK transport (`?preview=1`) and voice configuration.
 */
export function derivePaymentMode(snapshot: SnapshotMessage | null): PaymentModeKind {
  if (!snapshot) return 'unknown'
  if (snapshot.mode === 'testnet-demo' || snapshot.simulation === false) {
    return 'testnet-demo'
  }
  if (snapshot.mode === 'mock' || snapshot.simulation === true) {
    return 'mock'
  }
  return 'unknown'
}

/**
 * Derives backend live-voice capability independently of payment simulation provenance
 * (`docs/17-milestone-3-contracts.md`, `docs/19-milestone-4-contracts.md`).
 */
export function deriveBackendVoiceCapability(
  snapshot: SnapshotMessage | null,
): BackendVoiceCapability {
  if (!snapshot) return 'unknown'
  return snapshot.voice?.live_configured === true ? 'live_configured' : 'offline_only'
}

export interface PaidViewState {
  order: OrderSnapshot
  isCelebration: boolean
  expiresAtMs: number | null
  accentPhase?: LensPaidAccentPhase
}

export interface VoiceSessionState {
  phase: VoicePhase
  voiceId: string | null
  requestedSimulation: boolean
  simulation: boolean
  transcriptText: string
  isFinalTranscript: boolean
  audioBytesSent: number
  audioFramesSent: number
  speechDetected: boolean
  silenceAccumulatedMs: number
  nativeMicActive: boolean
  selectedOrderCode: string | null
}

export interface VoiceMetricsState {
  voiceId: string
  simulation: boolean
  metrics: Record<string, number>
  /** M8B: client render delta (ms from receiving the voice result frame to render commit). */
  clientDeltaMs?: number | null
  /** M8B: `eos_to_result_ms + clientDeltaMs` when `eos_to_result_ms` is present (companion only). */
  eosToVisibleMs?: number | null
}

/**
 * M8C (docs/67 §3.2/§3.6): the most recent `capture_stats` frame (companion display only;
 * never rendered on the lens). Accepted for the active run or the last accepted run,
 * because the server sends it right AFTER the result frame ended the session.
 */
export interface CaptureStatsState {
  voiceId: string
  stats: Record<string, number>
}

export interface NativeAudioHooks {
  startCapture(voiceId: string): void
  stopCapture(reason: string): void
}

export interface SendVoiceAudioResult {
  sentBytes: number
  framesSent: number
  stopped: boolean
  rejectedReason?: string
}

export interface TillFlowState {
  connection: ConnectionState
  connectionMessage: string | null
  reconnectAttempt: number
  reconnectDelayMs: number | null
  snapshot: SnapshotMessage | null
  paymentMode: PaymentModeKind
  backendVoiceCapability: BackendVoiceCapability
  stale: boolean
  hydratedOnCurrentConnection: boolean
  /**
   * M9 (docs/72 §5): the session's merchant, derived from `snapshot.merchant`.
   * `null` on pre-M9 servers and while unpaired. Identity display only.
   */
  merchant: MerchantSummary | null
  openOrders: OrderSnapshot[]
  recentTerminalOrders: OrderSnapshot[]
  displayRefs: ReadonlyMap<string, string>
  selectedOrderCode: string | null
  draft: ConfirmDraftMessage | null
  prepareInFlight: boolean
  confirmInFlight: boolean
  confirmTimedOut: boolean
  confirmAttempts: number
  inputMode: ChargeInputMode
  simulationText: string
  nativeVoiceGate: NativeVoiceGateConfig
  voice: VoiceSessionState | null
  lastVoiceMetrics: VoiceMetricsState | null
  /** M8C client capture counters of the latest voice run (docs/67 §3.6; companion only). */
  clientCaptureStats: ClientCaptureStats
  /** M8C: most recent `capture_stats` (companion only). */
  lastCaptureStats: CaptureStatsState | null
  paidView: PaidViewState | null
  animationsEnabled: boolean
  reducedMotion: boolean
  effectiveAnimationsEnabled: boolean
  motion: LensMotionState
  allProblems: ResolvedProblem[]
  activeProblems: ResolvedProblem[]
  selectedProblemKey: string | null
  dismissedProblemKeys: ReadonlySet<string>
  screen: FrontendScreen
  lensView: LensViewModel
  lensText: string
  lastEventLabel: string
  exited: boolean
}

export interface TillFlowOptions {
  sendCommand: (command: ClientCommandMessage) => boolean
  sendBinaryAudio?: (pcm: Uint8Array) => boolean
  onChange?: (state: TillFlowState) => void
  now?: () => number
  scheduler?: TimerScheduler
  celebrationDurationMs?: number
  /**
   * Explicit companion Animations on/off setting (default `false` pending Mac native validation).
   * Applies to all 7 design v1.2 transitions when `reducedMotion` is `false`.
   */
  animationsEnabled?: boolean
  /**
   * Optional PAID accent reveal flag (retained for M5B compatibility; when `animationsEnabled`
   * is omitted, enables PAID accent sequence if true).
   */
  enablePaidAccentReveal?: boolean
  /**
   * When true (default in M5C when animations are enabled), WAITING -> PAID emits 3 discrete frames
   * (`0ms` initial, `150ms` step1 `[+]`, `300ms` final `[OK]`). When false (legacy M5B `enablePaidAccentReveal` only),
   * emits 2 discrete frames (`0ms` initial, `150ms` revealed `[OK]`).
   */
  enableThreeStepPaidReveal?: boolean
  /** When true (OS `prefers-reduced-motion: reduce`), overrides animationsEnabled and forces static final frames. */
  reducedMotion?: boolean
  paidAccentRevealDelayMs?: number
  paidFinalRevealDelayMs?: number
  confirmRetryTimeoutMs?: number
  maxVoiceDurationMs?: number
  /** @deprecated M8C: ignored; the backend endpointer is the only automatic stop. */
  voiceSilenceStopMs?: number
  initialInputMode?: ChargeInputMode
  initialSimulationText?: string
  nativeVoiceGate?: Partial<NativeVoiceGateConfig>
  /**
   * M7B native merchant navigation mode. When true, the legacy single-tap gesture paths
   * (`handleTap`, `handleScroll`, `retryConfirm`) are inert: every financial command must come
   * from the explicit, guarded methods (`requestPrepareCharge`, `confirmDraft`, `cancelOpenOrder`)
   * driven by the merchant navigator (`src/merchant-nav.ts`). Defaults to false (M2-M6 behaviour).
   */
  merchantNavigation?: boolean
}

function compareOpenOrders(a: OrderSnapshot, b: OrderSnapshot): number {
  const timeA = Date.parse(a.created_at)
  const timeB = Date.parse(b.created_at)
  if (Number.isFinite(timeA) && Number.isFinite(timeB) && timeA !== timeB) {
    return timeB - timeA // newest first
  }
  if (a.created_at !== b.created_at) {
    return b.created_at.localeCompare(a.created_at)
  }
  return a.code.localeCompare(b.code) // full code ascending tie-break
}

function compareTerminalOrders(a: OrderSnapshot, b: OrderSnapshot): number {
  const tsA = a.terminal_at ?? a.paid_at ?? a.cancelled_at ?? a.expires_at ?? a.created_at
  const tsB = b.terminal_at ?? b.paid_at ?? b.cancelled_at ?? b.expires_at ?? b.created_at
  const timeA = Date.parse(tsA)
  const timeB = Date.parse(tsB)
  if (Number.isFinite(timeA) && Number.isFinite(timeB) && timeA !== timeB) {
    return timeB - timeA
  }
  return a.code.localeCompare(b.code)
}

function buildProblemKey(problem: ProblemSnapshot): string {
  if (problem.kind === 'delivery_error') {
    const code = problem.code ?? problem.referenced_code ?? 'unknown'
    return `delivery_error:${code}:${problem.message ?? ''}`
  }
  if (problem.kind === 'partial_closed') {
    const code = problem.code ?? problem.referenced_code ?? 'unknown'
    return `partial_closed:${code}`
  }
  if (problem.kind === 'watcher_error') {
    return 'watcher_error'
  }
  if (problem.payment_id !== undefined && problem.payment_id !== null) {
    return `payment:${String(problem.payment_id)}`
  }
  return `problem:${problem.kind}:${problem.code ?? problem.referenced_code ?? 'none'}:${problem.amount_nano ?? ''}:${problem.observed_at ?? ''}`
}

function collectAllSnapshotCodes(snapshot: SnapshotMessage): string[] {
  const codes: string[] = []
  for (const order of snapshot.open_orders) {
    if (order.code) codes.push(order.code)
  }
  for (const order of snapshot.recent_terminal_orders) {
    if (order.code) codes.push(order.code)
  }
  for (const problem of snapshot.problems) {
    if (problem.code) codes.push(problem.code)
    if (problem.referenced_code) codes.push(problem.referenced_code)
  }
  return codes
}

export function resolveProblemsFromSnapshot(
  snapshot: SnapshotMessage,
  openOrders: readonly OrderSnapshot[],
  displayRefs: ReadonlyMap<string, string>,
  transientError: { id: string; message: string } | null,
  voiceError: { id: string; message: string } | null = null,
  selectedOrderCode: string | null = null,
): ResolvedProblem[] {
  const list: ResolvedProblem[] = []
  const seenKeys = new Set<string>()
  const deliveryCodesPresent = new Set<string>()

  const pushUnique = (item: ResolvedProblem): void => {
    if (seenKeys.has(item.key)) return
    seenKeys.add(item.key)
    list.push(item)
  }

  if (snapshot.watcher.status === 'error') {
    pushUnique({
      key: 'watcher_error',
      kind: 'watcher_error',
      dismissible: false,
      fullCode: null,
      displayRef: null,
      customer: null,
      amountNano: null,
      receivedNano: null,
      remainingNano: null,
      message: 'Chain watcher error; new charges paused',
      observedAt: snapshot.watcher.last_checked_at,
    })
  }

  if (voiceError) {
    pushUnique({
      key: `voice_error:${voiceError.id}`,
      kind: 'voice_error',
      dismissible: true,
      fullCode: null,
      displayRef: null,
      customer: null,
      amountNano: null,
      receivedNano: null,
      remainingNano: null,
      message: voiceError.message,
      observedAt: snapshot.server_time,
    })
  }

  if (transientError) {
    pushUnique({
      key: `server_error:${transientError.id}`,
      kind: 'server_error',
      dismissible: true,
      fullCode: null,
      displayRef: null,
      customer: null,
      amountNano: null,
      receivedNano: null,
      remainingNano: null,
      message: transientError.message,
      observedAt: snapshot.server_time,
    })
  }

  // Deterministic underpaid priority: prefer the currently selected open order when underpaid,
  // followed by remaining underpaid orders in authoritative open-order order (newest first, code asc).
  const underpaidOrders = openOrders.filter(order => order.status === 'underpaid')
  const orderedUnderpaid =
    selectedOrderCode !== null
      ? [
          ...underpaidOrders.filter(order => order.code === selectedOrderCode),
          ...underpaidOrders.filter(order => order.code !== selectedOrderCode),
        ]
      : underpaidOrders

  for (const order of orderedUnderpaid) {
    const ref = displayRefForCode(order.code, displayRefs, order.display_ref)
    pushUnique({
      key: `underpaid:${order.code}:${order.received_nano}`,
      kind: 'underpaid',
      dismissible: true,
      fullCode: order.code,
      displayRef: ref,
      customer: order.customer,
      amountNano: order.amount_nano,
      receivedNano: order.received_nano,
      remainingNano: order.remaining_nano,
      message: null,
      observedAt: snapshot.server_time,
    })
  }

  for (const raw of snapshot.problems) {
    const fullCode = raw.code ?? raw.referenced_code ?? null
    const ref = displayRefForCode(fullCode, displayRefs, raw.display_ref)
    if (raw.kind === 'delivery_error' && fullCode) {
      deliveryCodesPresent.add(fullCode)
    }
    pushUnique({
      key: buildProblemKey(raw),
      kind: raw.kind,
      dismissible: raw.kind !== 'watcher_error',
      fullCode,
      displayRef: ref,
      customer: raw.customer ?? null,
      amountNano: raw.amount_nano ?? raw.received_nano ?? null,
      receivedNano: raw.received_nano ?? null,
      remainingNano: null,
      message: raw.message ?? null,
      observedAt: raw.observed_at ?? null,
    })
  }

  // Also surface unresolved telegram_error attached directly to orders if not already in snapshot.problems.
  for (const order of [...openOrders, ...snapshot.recent_terminal_orders]) {
    if (order.telegram_error && !deliveryCodesPresent.has(order.code)) {
      const ref = displayRefForCode(order.code, displayRefs, order.display_ref)
      pushUnique({
        key: `delivery_error:${order.code}:${order.telegram_error}`,
        kind: 'delivery_error',
        dismissible: true,
        fullCode: order.code,
        displayRef: ref,
        customer: order.customer,
        amountNano: order.amount_nano,
        receivedNano: order.received_nano,
        remainingNano: order.remaining_nano,
        message: order.telegram_error,
        observedAt: snapshot.server_time,
      })
    }
  }

  return list
}

export function formatLensScreen(
  state: Omit<TillFlowState, 'lensText' | 'lensView'>,
  referenceNowMs: number,
): string {
  return buildLensViewModel(state, referenceNowMs).combinedText
}

export class TillFlowStore {
  private readonly sendCommand: (command: ClientCommandMessage) => boolean
  private readonly sendBinaryAudio: (pcm: Uint8Array) => boolean
  private readonly onChange?: (state: TillFlowState) => void
  private readonly now: () => number
  private readonly scheduler: TimerScheduler
  private readonly celebrationDurationMs: number
  private readonly enablePaidAccentReveal: boolean
  private readonly enableThreeStepPaidRevealOption: boolean | undefined
  private readonly paidAccentRevealDelayMs: number
  private readonly paidFinalRevealDelayMs: number
  private readonly confirmRetryTimeoutMs: number
  private readonly maxVoiceDurationMs: number
  private readonly merchantNavigation: boolean

  private animationsEnabled: boolean
  private reducedMotion: boolean
  private motion: LensMotionState = STATIC_MOTION_STATE
  private motionGeneration = 0
  private motionTimers: Array<ReturnType<typeof setTimeout>> = []

  private connection: ConnectionState = 'unpaired'
  private connectionMessage: string | null = null
  private reconnectAttempt = 0
  private reconnectDelayMs: number | null = null
  private snapshot: SnapshotMessage | null = null
  private hydratedOnCurrentConnection = false
  /**
   * M9 (docs/72 §8): the merchant id the current client state was built on. Set from the
   * first snapshot that carries `merchant` (or from the `/pair` response via
   * `notePairedMerchant`); a snapshot for a DIFFERENT id must trigger the full reset
   * (defensive rule) before anything renders. `null` while unknown/unpaired.
   */
  private sessionMerchantId: number | null = null
  private openOrders: OrderSnapshot[] = []
  private recentTerminalOrders: OrderSnapshot[] = []
  private displayRefs: Map<string, string> = new Map()
  private selectedOrderCode: string | null = null
  private draft: ConfirmDraftMessage | null = null
  private prepareInFlight = false
  private confirmInFlight = false
  private confirmTimedOut = false
  private confirmAttempts = 0
  private knownOrderCodesAtDraft = new Set<string>()
  private inputMode: ChargeInputMode
  private simulationText: string
  private nativeVoiceGate: NativeVoiceGateConfig
  private nativeAudioHooks: NativeAudioHooks | null = null
  private voice: VoiceSessionState | null = null
  private lastAcceptedVoiceId: string | null = null
  private lastVoiceMetrics: VoiceMetricsState | null = null
  private lastCaptureStats: CaptureStatsState | null = null
  private lastVoiceResultId: string | null = null
  private lastVoiceResultReceivedAtMs: number | null = null
  private lastVoiceClientDeltaMs: number | null = null
  private paidView: PaidViewState | null = null
  private celebratedPaidCodes = new Set<string>()
  private previousOpenOrderCodes = new Set<string>()
  private previousTerminalPaidCodes = new Set<string>()
  private previousUnderpaidReceivedByCode = new Map<string, string>()
  private dismissedProblemKeys = new Set<string>()
  private selectedProblemKey: string | null = null
  private transientError: { id: string; message: string } | null = null
  private voiceError: { id: string; message: string } | null = null
  private transientErrorSeq = 0
  private serverClockOffsetMs = 0
  private lastEventLabel = 'init'
  private exited = false
  private lastTimedLensText: string | null = null

  private celebrationTimer: ReturnType<typeof setTimeout> | null = null
  private paidAccentTimer: ReturnType<typeof setTimeout> | null = null
  private confirmRetryTimer: ReturnType<typeof setTimeout> | null = null
  private voiceMaxDurationTimer: ReturnType<typeof setTimeout> | null = null
  /** M8C tail grace after a manual Stop (docs/67 §3.5): frames keep flowing until it fires. */
  private voiceTailTimer: ReturnType<typeof setTimeout> | null = null
  private voiceTailActive = false
  private readonly voicePreAck = new PreAckBuffer()
  private clientCaptureStats: ClientCaptureStats = emptyClientCaptureStats()

  constructor(options: TillFlowOptions) {
    this.sendCommand = options.sendCommand
    this.sendBinaryAudio = options.sendBinaryAudio ?? (() => false)
    this.onChange = options.onChange
    this.now = options.now ?? (() => Date.now())
    this.scheduler = options.scheduler ?? {
      setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
      clearTimeout: handle => globalThis.clearTimeout(handle),
    }
    this.celebrationDurationMs = options.celebrationDurationMs ?? DEFAULT_CELEBRATION_DURATION_MS
    this.animationsEnabled = options.animationsEnabled === true
    this.enablePaidAccentReveal = options.enablePaidAccentReveal === true
    this.enableThreeStepPaidRevealOption = options.enableThreeStepPaidReveal
    this.reducedMotion = options.reducedMotion === true
    this.paidAccentRevealDelayMs = Math.max(
      0,
      options.paidAccentRevealDelayMs ?? DEFAULT_PAID_ACCENT_REVEAL_DELAY_MS,
    )
    this.paidFinalRevealDelayMs = Math.max(
      this.paidAccentRevealDelayMs,
      options.paidFinalRevealDelayMs ?? DEFAULT_PAID_FINAL_REVEAL_DELAY_MS,
    )
    this.confirmRetryTimeoutMs = options.confirmRetryTimeoutMs ?? DEFAULT_CONFIRM_RETRY_TIMEOUT_MS
    this.maxVoiceDurationMs = options.maxVoiceDurationMs ?? DEFAULT_MAX_VOICE_DURATION_MS
    this.merchantNavigation = options.merchantNavigation === true
    this.inputMode = options.initialInputMode ?? 'hardcoded_m2'
    this.simulationText = (options.initialSimulationText ?? DEFAULT_SIMULATION_VOICE_TEXT)
      .trim()
      .slice(0, MAX_TRANSCRIPT_CHARS)
    this.nativeVoiceGate = {
      verifiedFormatGate: options.nativeVoiceGate?.verifiedFormatGate === true,
      liveBackendConfigured: options.nativeVoiceGate?.liveBackendConfigured === true,
    }
  }

  attachNativeAudioHooks(hooks: NativeAudioHooks | null): void {
    if (this.nativeAudioHooks && this.voice?.nativeMicActive) {
      this.stopNativeCaptureIfActive('hooks_replaced')
    }
    this.nativeAudioHooks = hooks
  }

  /** M8 mic gate input: a native audio bridge (real Even Hub SDK) is attached. */
  hasNativeAudioHooks(): boolean {
    return this.nativeAudioHooks !== null
  }

  private isEffectiveAllMotionEnabled(): boolean {
    return this.animationsEnabled && !this.reducedMotion
  }

  private isEffectivePaidMotionEnabled(): boolean {
    return (this.animationsEnabled || this.enablePaidAccentReveal) && !this.reducedMotion
  }

  private useThreeStepPaidReveal(): boolean {
    if (this.enableThreeStepPaidRevealOption !== undefined) {
      return this.enableThreeStepPaidRevealOption
    }
    return this.animationsEnabled
  }

  setAnimationsEnabled(enabled: boolean): void {
    const next = enabled === true
    if (this.animationsEnabled === next) return
    this.animationsEnabled = next
    if (!this.isEffectiveAllMotionEnabled()) {
      this.cancelMotionSequence()
      if (this.paidView?.isCelebration && !this.isEffectivePaidMotionEnabled()) {
        this.paidView = {
          ...this.paidView,
          accentPhase: 'static',
        }
      }
    }
    this.lastEventLabel = `animations:${this.animationsEnabled ? 'on' : 'off'}`
    this.emit()
  }

  setReducedMotion(reduced: boolean): void {
    const next = reduced === true
    if (this.reducedMotion === next) return
    this.reducedMotion = next
    if (this.reducedMotion) {
      this.cancelMotionSequence()
      if (this.paidView?.isCelebration) {
        this.paidView = {
          ...this.paidView,
          accentPhase: 'static',
        }
      }
    }
    this.lastEventLabel = `reduced_motion:${this.reducedMotion ? 'reduce' : 'no-preference'}`
    this.emit()
  }

  getState(): TillFlowState {
    const stale =
      this.connection !== 'authenticated' ||
      this.snapshot === null ||
      this.snapshot.watcher.status !== 'healthy'

    const allProblems = this.snapshot
      ? resolveProblemsFromSnapshot(
          this.snapshot,
          this.openOrders,
          this.displayRefs,
          this.transientError,
          this.voiceError,
          this.selectedOrderCode,
        )
      : []

    const activeProblems = allProblems.filter(
      problem => !problem.dismissible || !this.dismissedProblemKeys.has(problem.key),
    )

    if (
      activeProblems.length > 0 &&
      (!this.selectedProblemKey || !activeProblems.some(p => p.key === this.selectedProblemKey))
    ) {
      this.selectedProblemKey = activeProblems[0].key
    } else if (activeProblems.length === 0) {
      this.selectedProblemKey = null
    }

    const screen = this.deriveScreen(activeProblems)
    const effectiveAnimationsEnabled = this.isEffectiveAllMotionEnabled()
    const baseState: Omit<TillFlowState, 'lensText' | 'lensView'> = {
      connection: this.connection,
      connectionMessage: this.connectionMessage,
      reconnectAttempt: this.reconnectAttempt,
      reconnectDelayMs: this.reconnectDelayMs,
      snapshot: this.snapshot,
      paymentMode: derivePaymentMode(this.snapshot),
      backendVoiceCapability: deriveBackendVoiceCapability(this.snapshot),
      stale,
      hydratedOnCurrentConnection: this.hydratedOnCurrentConnection,
      merchant: this.snapshot?.merchant ?? null,
      openOrders: [...this.openOrders],
      recentTerminalOrders: [...this.recentTerminalOrders],
      displayRefs: new Map(this.displayRefs),
      selectedOrderCode: this.selectedOrderCode,
      draft: this.draft ? { ...this.draft } : null,
      prepareInFlight: this.prepareInFlight,
      confirmInFlight: this.confirmInFlight,
      confirmTimedOut: this.confirmTimedOut,
      confirmAttempts: this.confirmAttempts,
      inputMode: this.inputMode,
      simulationText: this.simulationText,
      nativeVoiceGate: { ...this.nativeVoiceGate },
      voice: this.voice ? { ...this.voice } : null,
      clientCaptureStats: { ...this.clientCaptureStats },
      lastVoiceMetrics: this.lastVoiceMetrics
        ? {
            ...this.lastVoiceMetrics,
            metrics: { ...this.lastVoiceMetrics.metrics },
          }
        : null,
      lastCaptureStats: this.lastCaptureStats
        ? { voiceId: this.lastCaptureStats.voiceId, stats: { ...this.lastCaptureStats.stats } }
        : null,
      paidView: this.paidView ? { ...this.paidView } : null,
      animationsEnabled: this.animationsEnabled,
      reducedMotion: this.reducedMotion,
      effectiveAnimationsEnabled,
      motion: { ...this.motion },
      allProblems,
      activeProblems,
      selectedProblemKey: this.selectedProblemKey,
      dismissedProblemKeys: new Set(this.dismissedProblemKeys),
      screen,
      lastEventLabel: this.lastEventLabel,
      exited: this.exited,
    }

    const referenceNowMs = this.now() + this.serverClockOffsetMs
    const lensView = buildLensViewModel(baseState, referenceNowMs)
    return {
      ...baseState,
      lensView,
      lensText: lensView.combinedText,
    }
  }

  isHealthyForNewCharge(): boolean {
    return (
      this.connection === 'authenticated' &&
      this.snapshot !== null &&
      this.snapshot.watcher.status === 'healthy'
    )
  }

  /**
   * Fail-closed native G2 microphone gate check (docs/17-milestone-3-contracts.md):
   * - Physical G2 PCM format/cadence must be explicitly verified (`verifiedFormatGate === true`).
   * - Live backend must be explicitly configured (`liveBackendConfigured === true`).
   * - Backend must explicitly advertise voice.live_configured; payment simulation is independent.
   * - Real native audio hooks must be attached and connection/watcher must be healthy.
   */
  canStartNativeVoice(): { allowed: boolean; reason: string } {
    if (!this.nativeVoiceGate.verifiedFormatGate) {
      return {
        allowed: false,
        reason: 'Mic blocked: format unverified',
      }
    }
    if (!this.nativeVoiceGate.liveBackendConfigured) {
      return {
        allowed: false,
        reason: 'Mic blocked: no live backend',
      }
    }
    if (!this.isHealthyForNewCharge()) {
      return {
        allowed: false,
        reason: 'Voice blocked: backend offline',
      }
    }
    if (this.snapshot?.voice?.live_configured !== true) {
      return {
        allowed: false,
        reason: 'Mock backend refuses mic',
      }
    }
    if (!this.nativeAudioHooks) {
      return {
        allowed: false,
        reason: 'No native G2 audio bridge',
      }
    }
    return { allowed: true, reason: 'ok' }
  }

  /**
   * M8 merchant live-mic gate (docs/58 §1.2, manager decision 6): every native gate above PLUS
   * the backend's `voice_proposal` capability (a pre-M8 backend would answer voice with a
   * `confirm` draft, which the merchant navigator refuses). The `?voice=sim` kit flag is what
   * sets `verifiedFormatGate` + `liveBackendConfigured` for one simulator session.
   */
  canStartMerchantVoice(): { allowed: boolean; reason: string } {
    if (!Array.isArray(this.snapshot?.capabilities) || !this.snapshot.capabilities.includes('voice_proposal')) {
      return { allowed: false, reason: 'Backend has no voice form' }
    }
    return this.canStartNativeVoice()
  }

  /**
   * M8 merchant voice start (only in merchant navigation mode). `simulation: true` is the
   * offline `listen_start {simulation:true, simulation_text}` path (companion `?preview=1` only;
   * it never opens a microphone). Native starts are refused unless every mic gate passes.
   * Never sends `prepare_charge` or `confirm`.
   */
  startMerchantVoice(params: { simulation: boolean; simulationText?: string }): { started: boolean; reason: string } {
    if (!this.merchantNavigation || this.exited) return { started: false, reason: 'Voice unavailable' }
    if (this.voice !== null) return { started: false, reason: 'Voice already active' }
    if (params.simulation) {
      if (!this.isHealthyForNewCharge()) return { started: false, reason: 'Charges paused: not ready' }
      if (!Array.isArray(this.snapshot?.capabilities) || !this.snapshot.capabilities.includes('voice_proposal')) {
        return { started: false, reason: 'Backend has no voice form' }
      }
      const text = (params.simulationText ?? this.simulationText).trim().slice(0, MAX_TRANSCRIPT_CHARS)
      if (text.length === 0) return { started: false, reason: 'Enter simulated speech text' }
      this.startVoiceListen({ simulation: true, simulationText: text })
    } else {
      const gate = this.canStartMerchantVoice()
      if (!gate.allowed) return { started: false, reason: gate.reason }
      this.startVoiceListen({ simulation: false })
    }
    const started = this.voice !== null
    return { started, reason: started ? 'ok' : 'Voice start not sent' }
  }

  /** M8: explicit stop (Click `[Stop Listening]`): closes the mic first, then `listen_stop`. */
  stopMerchantVoice(): void {
    if (!this.merchantNavigation) return
    this.stopListeningInternal('tap')
  }

  /** M8: Cancel / Back during a voice run: closes the mic, sends `discard_draft`, drops the session. */
  cancelMerchantVoice(): void {
    if (!this.merchantNavigation) return
    this.abortVoiceSession('cancel', this.connection === 'authenticated')
    this.voiceError = null
    this.lastEventLabel = 'voice:cancelled'
    this.emit()
  }

  /** Seller-safe text of the most recent voice failure (cleared on a new listen), or `null`. */
  getVoiceErrorMessage(): string | null {
    return this.voiceError?.message ?? null
  }

  /**
   * M8 `voice_proposal`: accepted ONLY for the active voice session (same `voice_id`, after the
   * `listening` ACK). Ends the session (mic already closed on `processing`; closed again here).
   * Never creates a draft, never sends anything. Returns whether the frame was accepted.
   */
  handleVoiceProposal(message: VoiceProposalMessage): boolean {
    if (!this.voice || this.voice.phase === 'starting' || this.voice.voiceId !== message.voice_id) {
      return false
    }
    this.recordVoiceResultReceived(message.voice_id)
    this.cancelMotionSequence()
    this.stopNativeCaptureIfActive('proposal')
    this.clearVoiceTimers()
    this.lastAcceptedVoiceId = message.voice_id
    this.voice = null
    this.voiceError = null
    this.lastEventLabel = `voice:proposal(${message.voice_id})`
    this.emit()
    return true
  }

  /**
   * M8B `voice_navigate` (docs/61 §3 C-7): accepted ONLY when its `voice_id` matches the active
   * run AND the run is in the `processing` phase. Ends the session cleanly without sending any
   * order-mutating message (`prepare_charge`, `confirm`, `cancel`, `discard_draft`).
   */
  handleVoiceNavigate(message: VoiceNavigateMessage): boolean {
    if (!this.voice || this.voice.phase !== 'processing' || this.voice.voiceId !== message.voice_id) {
      return false
    }
    this.recordVoiceResultReceived(message.voice_id)
    this.cancelMotionSequence()
    this.stopNativeCaptureIfActive('navigate')
    this.clearVoiceTimers()
    this.lastAcceptedVoiceId = message.voice_id
    this.voice = null
    this.voiceError = null
    this.lastEventLabel = `voice:navigate(${message.voice_id},${message.target})`
    this.emit()
    return true
  }

  /**
   * M8C `assistant_answer` (docs/67 §3.2): accepted ONLY for the active run (same `voice_id`,
   * after the `listening` ACK). Ends the session exactly like `voice_proposal` (the mic is
   * closed if the result raced a `processing` frame). Never sends anything. Returns whether
   * the frame was accepted; anything else is stale and dropped by the caller.
   */
  handleAssistantAnswer(message: AssistantAnswerMessage): boolean {
    if (!this.voice || this.voice.phase === 'starting' || this.voice.voiceId !== message.voice_id) {
      return false
    }
    this.recordVoiceResultReceived(message.voice_id)
    this.cancelMotionSequence()
    this.stopNativeCaptureIfActive('assistant_answer')
    this.clearVoiceTimers()
    this.lastAcceptedVoiceId = message.voice_id
    this.voice = null
    this.voiceError = null
    this.lastEventLabel = `assistant:answer(${message.voice_id},${message.query})`
    this.emit()
    return true
  }

  /**
   * M8C `assistant_clarify` (docs/67 §3.2): accepted ONLY for the active run (same
   * `voice_id`). Ends the session; the navigator replaces the shown proposal with a
   * clarification state that never keeps an unconfirmed customer. Never sends anything.
   */
  handleAssistantClarify(message: AssistantClarifyMessage): boolean {
    if (!this.voice || this.voice.phase === 'starting' || this.voice.voiceId !== message.voice_id) {
      return false
    }
    this.recordVoiceResultReceived(message.voice_id)
    this.cancelMotionSequence()
    this.stopNativeCaptureIfActive('assistant_clarify')
    this.clearVoiceTimers()
    this.lastAcceptedVoiceId = message.voice_id
    this.voice = null
    this.voiceError = null
    this.lastEventLabel = `assistant:clarify(${message.voice_id},${message.reason})`
    this.emit()
    return true
  }

  /**
   * M8C `capture_stats` (docs/67 §3.2/§3.6): diagnostics for the active run or the last
   * accepted run (the server sends it right after the result frame). Display only.
   */
  handleCaptureStats(message: CaptureStatsMessage): void {
    const matchesActive = this.voice !== null && this.voice.voiceId === message.voice_id
    const matchesAccepted = this.lastAcceptedVoiceId === message.voice_id
    if (!matchesActive && !matchesAccepted) return
    this.lastCaptureStats = { voiceId: message.voice_id, stats: { ...message.stats } }
    this.lastEventLabel = `capture_stats(${message.voice_id})`
    this.emit()
  }

  /**
   * M8B latency instrumentation: records when the voice result frame (`voice_proposal`,
   * `voice_navigate`, or voice `error`) was received so `recordVoiceResultVisible()` can
   * compute the client render-commit delta (`eos->visible = eos_to_result_ms + clientDeltaMs`).
   */
  recordVoiceResultReceived(voiceId: string): void {
    this.lastVoiceResultId = voiceId
    this.lastVoiceResultReceivedAtMs = this.now()
    this.lastVoiceClientDeltaMs = null
  }

  /**
   * M8B latency instrumentation: records when the rendered voice result was committed to the
   * display/companion for `voiceId` (or the latest accepted voice run). Updates `lastVoiceMetrics`
   * in-place if metrics already arrived, or stores the delta for when `voice_metrics` arrives next.
   */
  recordVoiceResultVisible(voiceId?: string, visibleAtMs?: number): number | null {
    const targetId = voiceId ?? this.lastVoiceResultId ?? this.lastAcceptedVoiceId
    if (!targetId || this.lastVoiceResultId !== targetId || this.lastVoiceResultReceivedAtMs === null) {
      return this.lastVoiceClientDeltaMs
    }
    const nowMs = visibleAtMs ?? this.now()
    const delta = Math.max(0, Math.round(nowMs - this.lastVoiceResultReceivedAtMs))
    this.lastVoiceClientDeltaMs = delta
    if (this.lastVoiceMetrics && this.lastVoiceMetrics.voiceId === targetId) {
      const eosToResult = this.lastVoiceMetrics.metrics.eos_to_result_ms
      this.lastVoiceMetrics = {
        ...this.lastVoiceMetrics,
        clientDeltaMs: delta,
        eosToVisibleMs:
          typeof eosToResult === 'number' && Number.isFinite(eosToResult)
            ? Math.round(eosToResult + delta)
            : null,
      }
    }
    return delta
  }

  setInputMode(mode: ChargeInputMode): void {
    if (this.inputMode === mode) return
    if (this.voice !== null) {
      this.abortVoiceSession('mode_change', this.connection === 'authenticated')
    }
    this.inputMode = mode
    this.lastEventLabel = `input_mode:${mode}`
    this.emit()
  }

  setSimulationText(text: string): void {
    this.simulationText = text.trim().slice(0, MAX_TRANSCRIPT_CHARS)
    this.lastEventLabel = 'voice:sim_text_updated'
    this.emit()
  }

  setNativeVoiceGate(gate: Partial<NativeVoiceGateConfig>): void {
    this.nativeVoiceGate = {
      verifiedFormatGate:
        gate.verifiedFormatGate !== undefined
          ? gate.verifiedFormatGate === true
          : this.nativeVoiceGate.verifiedFormatGate,
      liveBackendConfigured:
        gate.liveBackendConfigured !== undefined
          ? gate.liveBackendConfigured === true
          : this.nativeVoiceGate.liveBackendConfigured,
    }
    if (
      this.voice !== null &&
      !this.voice.requestedSimulation &&
      (!this.nativeVoiceGate.verifiedFormatGate || !this.nativeVoiceGate.liveBackendConfigured)
    ) {
      this.abortVoiceSession('gate_revoked', this.connection === 'authenticated')
    }
    this.lastEventLabel = 'voice:native_gate_updated'
    this.emit()
  }

  setUnpaired(message?: string): void {
    this.abortVoiceSession('unpaired', false)
    this.clearTimers()
    this.connection = 'unpaired'
    this.connectionMessage = message ?? null
    this.reconnectAttempt = 0
    this.reconnectDelayMs = null
    this.hydratedOnCurrentConnection = false
    this.discardLocalDraftOnly()
    this.voiceError = null
    this.lastAcceptedVoiceId = null
    this.lastVoiceMetrics = null
    this.lastCaptureStats = null
    this.lastVoiceResultId = null
    this.lastVoiceResultReceivedAtMs = null
    this.lastVoiceClientDeltaMs = null
    this.paidView = null
    this.lastEventLabel = 'unpaired'
    this.emit()
  }

  /** M9 (docs/72 §8): the merchant id the current client state was built on, or `null`. */
  getSessionMerchantId(): number | null {
    return this.sessionMerchantId
  }

  /**
   * M9 (docs/72 §5): records the merchant the `/pair` response bound this session to, so a
   * mismatching first snapshot already triggers the defensive reset. Display-only baseline;
   * the authoritative identity is always the snapshot's `merchant` field.
   */
  notePairedMerchant(summary: MerchantSummary | null): void {
    this.sessionMerchantId = summary?.id ?? null
  }

  /**
   * M9 (docs/72 §8): the FULL session reset (switch merchant / defensive merchant-change
   * rule). Unlike `setUnpaired` (transient voice + draft state) this clears EVERYTHING the
   * client built on the paired merchant: snapshot and order lists, selection, celebration and
   * problem bookkeeping, history/detail caches inputs (open orders, terminal list, display
   * refs), Ask Till answer/clarification/metrics state, client capture counters and the
   * merchant identity baseline. The client returns to Unpaired with no stale render possible.
   */
  resetAllSessionState(message?: string): void {
    this.abortVoiceSession('unpaired', false)
    this.clearTimers()
    this.connection = 'unpaired'
    this.connectionMessage = message ?? null
    this.reconnectAttempt = 0
    this.reconnectDelayMs = null
    this.hydratedOnCurrentConnection = false
    this.snapshot = null
    this.sessionMerchantId = null
    this.openOrders = []
    this.recentTerminalOrders = []
    this.displayRefs = new Map()
    this.selectedOrderCode = null
    this.discardLocalDraftOnly()
    this.voiceError = null
    this.lastAcceptedVoiceId = null
    this.lastVoiceMetrics = null
    this.lastCaptureStats = null
    this.lastVoiceResultId = null
    this.lastVoiceResultReceivedAtMs = null
    this.lastVoiceClientDeltaMs = null
    this.clientCaptureStats = emptyClientCaptureStats()
    this.paidView = null
    this.celebratedPaidCodes = new Set()
    this.previousOpenOrderCodes = new Set()
    this.previousTerminalPaidCodes = new Set()
    this.previousUnderpaidReceivedByCode = new Map()
    this.dismissedProblemKeys = new Set()
    this.selectedProblemKey = null
    this.transientError = null
    this.serverClockOffsetMs = 0
    this.lastEventLabel = 'session_reset'
    this.emit()
  }

  setConnecting(): void {
    this.cancelMotionSequence()
    this.connection = this.snapshot ? 'offline' : 'connecting'
    this.connectionMessage = this.snapshot ? 'Offline; reconnecting...' : 'Connecting...'
    this.hydratedOnCurrentConnection = false
    this.lastEventLabel = 'ws:connecting'
    this.emit()
  }

  setAuthenticating(): void {
    this.cancelMotionSequence()
    this.connection = this.snapshot ? 'offline' : 'authenticating'
    this.connectionMessage = 'Authenticating session...'
    this.lastEventLabel = 'ws:authenticating'
    this.emit()
  }

  /**
   * Handles socket disconnect:
   * - Stops any active microphone capture immediately.
   * - Discards unfinished transient voice state and unconfirmed draft.
   * - Enters OFFLINE while keeping last-known snapshot visibly stale.
   * - Preserves `selectedOrderCode` (full code) for post-reconnect hydration.
   */
  handleDisconnected(reason: string, meta?: WsDisconnectMeta): void {
    this.abortVoiceSession('disconnected', false)
    this.clearTimers()
    this.connection = 'offline'
    this.connectionMessage = reason || 'Offline; retrying'
    this.reconnectAttempt = meta?.attempt ?? this.reconnectAttempt + 1
    this.reconnectDelayMs = meta?.retryInMs ?? null
    this.hydratedOnCurrentConnection = false
    this.discardLocalDraftOnly()
    this.voiceError = null
    this.lastAcceptedVoiceId = null
    this.paidView = null
    this.lastEventLabel = 'ws:disconnected'
    this.emit()
  }

  handleAuthRejected(reason: string): void {
    this.abortVoiceSession('auth_rejected', false)
    this.clearTimers()
    this.connection = 'auth_error'
    this.connectionMessage = reason || 'Session expired; re-pair required'
    this.reconnectAttempt = 0
    this.reconnectDelayMs = null
    this.hydratedOnCurrentConnection = false
    this.discardLocalDraftOnly()
    this.voiceError = null
    this.lastAcceptedVoiceId = null
    this.paidView = null
    this.lastEventLabel = 'ws:auth_rejected'
    this.emit()
  }

  /**
   * Handles backend WebSocket origin rejection (HTTP/WS 4403 / 4003).
   * Stops active voice capture and discards transient draft without clearing the saved token,
   * because fixing ALLOWED_ORIGINS on the backend resolves the block without re-pairing.
   */
  handleOriginRejected(reason: string): void {
    this.abortVoiceSession('origin_rejected', false)
    this.clearTimers()
    this.connection = 'origin_error'
    this.connectionMessage =
      reason || 'WebSocket origin rejected (4403); verify backend ALLOWED_ORIGINS'
    this.reconnectAttempt = 0
    this.reconnectDelayMs = null
    this.hydratedOnCurrentConnection = false
    this.discardLocalDraftOnly()
    this.voiceError = null
    this.lastAcceptedVoiceId = null
    this.paidView = null
    this.lastEventLabel = 'ws:origin_rejected'
    this.emit()
  }

  /**
   * Applies an authoritative server snapshot.
   * - First snapshot on any connection (`isFirstOnConnection === true`) hydrates state WITHOUT
   *   triggering/replaying a 4-second PAID celebration. If the preserved `selectedOrderCode`
   *   settled to `paid` while offline, surfaces a static recognizable `PAID` settled view.
   * - Subsequent snapshots on the same connection trigger a 4-second `PAID` celebration ONLY
   *   for newly observed `paid` transitions, and NEVER clobber active LISTENING/processing/CONFIRM UI.
   */
  applySnapshot(snapshot: SnapshotMessage, isFirstOnConnection: boolean): void {
    this.connection = 'authenticated'
    this.connectionMessage = null
    this.reconnectAttempt = 0
    this.reconnectDelayMs = null

    // M9 (docs/72 §8): the authoritative merchant baseline. The navigator performs the
    // defensive full reset BEFORE applying when this id differs from the one the state was
    // built on; here the snapshot's identity simply becomes the new baseline.
    if (snapshot.merchant) {
      this.sessionMerchantId = snapshot.merchant.id
    }

    const serverMs = Date.parse(snapshot.server_time)
    if (Number.isFinite(serverMs)) {
      this.serverClockOffsetMs = serverMs - this.now()
    }

    const sortedOpen = [...snapshot.open_orders].sort(compareOpenOrders)
    const sortedTerminal = [...snapshot.recent_terminal_orders].sort(compareTerminalOrders)
    const newDisplayRefs = computeDisplayRefs(collectAllSnapshotCodes(snapshot))

    const openCodes = new Set(sortedOpen.map(o => o.code))
    const terminalPaidOrders = sortedTerminal.filter(o => o.status === 'paid')
    const terminalPaidByCode = new Map(terminalPaidOrders.map(o => [o.code, o]))

    const prevSelectedUnderpaidReceived =
      this.selectedOrderCode !== null
        ? (this.openOrders.find(
            o => o.code === this.selectedOrderCode && o.status === 'underpaid',
          )?.received_nano ?? null)
        : null

    let newlyCreatedCode: string | null = null
    let newlyPaid: OrderSnapshot | undefined
    let updatedUnderpaidOrder: OrderSnapshot | undefined

    if (isFirstOnConnection || !this.hydratedOnCurrentConnection) {
      // Fresh connection / reconnect hydration: NEVER replay 4s PAID celebration or motion reveal.
      this.abortVoiceSession('hydrated', false)
      this.clearCelebrationTimer()
      this.cancelMotionSequence()
      this.paidView = null
      this.discardLocalDraftOnly()
      this.voiceError = null
      this.lastAcceptedVoiceId = null
      // Re-surface authoritative underpaid shortages after reconnect so lens matches backend truth.
      for (const key of Array.from(this.dismissedProblemKeys)) {
        if (key.startsWith('underpaid:')) {
          this.dismissedProblemKeys.delete(key)
        }
      }
      this.selectedProblemKey = null

      for (const paidOrder of terminalPaidOrders) {
        this.celebratedPaidCodes.add(paidOrder.code)
      }

      // If the seller's previously selected open order settled to PAID while disconnected,
      // surface a static settled PAID view so already-paid state is immediately recognizable.
      if (
        this.selectedOrderCode &&
        !openCodes.has(this.selectedOrderCode) &&
        terminalPaidByCode.has(this.selectedOrderCode)
      ) {
        const settledOrder = terminalPaidByCode.get(this.selectedOrderCode)!
        this.paidView = {
          order: settledOrder,
          isCelebration: false,
          expiresAtMs: null,
        }
      }

      this.hydratedOnCurrentConnection = true
      this.lastEventLabel = 'ws:hydrated'
    } else {
      // Live update on current connection: resolve confirm-in-flight & detect newly observed PAID transitions.
      if (this.confirmInFlight && this.draft) {
        const allCurrentCodes = [
          ...sortedOpen.map(o => o.code),
          ...sortedTerminal.map(o => o.code),
        ]
        const freshCode = allCurrentCodes.find(code => !this.knownOrderCodesAtDraft.has(code))
        if (freshCode) {
          newlyCreatedCode = freshCode
          this.discardLocalDraftOnly()
        } else if (this.confirmAttempts > 1) {
          // Idempotent retry response where the server returned current snapshot with already-created order.
          const matchingOpen = sortedOpen.find(
            o => o.customer === this.draft?.customer && o.amount_nano === this.draft?.amount_nano,
          )
          if (matchingOpen) {
            newlyCreatedCode = matchingOpen.code
          }
          this.discardLocalDraftOnly()
        }
      }

      // Detect newly observed PAID transition during this live connection.
      newlyPaid = terminalPaidOrders.find(
        order =>
          !this.celebratedPaidCodes.has(order.code) &&
          (!this.previousTerminalPaidCodes.has(order.code) ||
            this.previousOpenOrderCodes.has(order.code) ||
            order.code === newlyCreatedCode),
      )

      // Detect newly observed or updated underpaid shortage on this live connection.
      updatedUnderpaidOrder = sortedOpen.find(
        order =>
          order.status === 'underpaid' &&
          this.previousUnderpaidReceivedByCode.get(order.code) !== order.received_nano,
      )

      if (newlyPaid) {
        this.celebratedPaidCodes.add(newlyPaid.code)
        // Background snapshots must not clobber active LISTENING/processing/CONFIRM UI.
        if (this.voice === null && this.draft === null) {
          this.startPaidCelebration(newlyPaid)
        }
      }

      if (newlyCreatedCode && openCodes.has(newlyCreatedCode)) {
        this.selectedOrderCode = newlyCreatedCode
      }

      this.lastEventLabel = newlyPaid ? `paid:${newlyPaid.code}` : 'ws:snapshot'
    }

    this.snapshot = snapshot
    this.openOrders = sortedOpen
    this.recentTerminalOrders = sortedTerminal
    this.displayRefs = newDisplayRefs

    // Preserve full-code selection if still open; otherwise select newest open order.
    if (this.selectedOrderCode && openCodes.has(this.selectedOrderCode)) {
      // keep existing full-code selection
    } else {
      if (this.motion.transition === 'confirm_to_waiting') {
        this.cancelMotionSequence()
      }
      this.selectedOrderCode = sortedOpen[0]?.code ?? null
    }

    const nextSelectedUnderpaid =
      this.selectedOrderCode !== null
        ? sortedOpen.find(o => o.code === this.selectedOrderCode && o.status === 'underpaid')
        : undefined
    if (
      nextSelectedUnderpaid &&
      nextSelectedUnderpaid.received_nano !== prevSelectedUnderpaidReceived
    ) {
      this.selectedProblemKey = null
    }

    const nextUnderpaidByCode = new Map<string, string>()
    for (const order of sortedOpen) {
      if (order.status === 'underpaid') {
        nextUnderpaidByCode.set(order.code, order.received_nano)
      }
    }
    this.previousUnderpaidReceivedByCode = nextUnderpaidByCode
    this.previousOpenOrderCodes = openCodes
    this.previousTerminalPaidCodes = new Set(terminalPaidOrders.map(o => o.code))

    // If watcher is no longer healthy, stop active voice capture and drop unconfirmed draft.
    if (snapshot.watcher.status !== 'healthy') {
      this.cancelMotionSequence()
      if (this.voice !== null) {
        this.abortVoiceSession('watcher_unhealthy', false)
      }
      if (this.draft !== null) {
        this.discardLocalDraftOnly()
      }
    } else if (!isFirstOnConnection && this.hydratedOnCurrentConnection && !newlyPaid) {
      // Schedule live CONFIRM -> WAITING or WAITING -> PROBLEM (underpaid) transitions when enabled.
      if (
        updatedUnderpaidOrder &&
        this.voice === null &&
        this.draft === null &&
        this.paidView === null
      ) {
        const current = this.getState()
        const activeProblem =
          current.activeProblems.find(p => p.key === current.selectedProblemKey) ??
          current.activeProblems[0]
        if (current.screen === 'PROBLEM' && activeProblem?.kind === 'underpaid') {
          if (this.isEffectiveAllMotionEnabled()) {
            const targetCode = updatedUnderpaidOrder.code
            this.startMotionSequence(
              'underpaid_update',
              [DEFAULT_UNDERPAID_ACCENT_DELAY_MS],
              () => {
                const s = this.getState()
                const prob =
                  s.activeProblems.find(p => p.key === s.selectedProblemKey) ?? s.activeProblems[0]
                if (s.screen !== 'PROBLEM' || prob?.kind !== 'underpaid') {
                  return false
                }
                this.lastEventLabel = `underpaid_accent:${targetCode}`
                return true
              },
            )
          } else {
            this.cancelMotionSequence()
          }
        }
      } else if (
        newlyCreatedCode &&
        openCodes.has(newlyCreatedCode) &&
        this.voice === null &&
        this.draft === null &&
        this.paidView === null
      ) {
        const current = this.getState()
        if (current.screen === 'WAITING') {
          if (this.isEffectiveAllMotionEnabled()) {
            const createdCode = newlyCreatedCode
            this.startMotionSequence(
              'confirm_to_waiting',
              [DEFAULT_WAITING_CREATED_ACCENT_DELAY_MS],
              () => {
                if (
                  this.selectedOrderCode !== createdCode ||
                  this.getState().screen !== 'WAITING'
                ) {
                  return false
                }
                this.lastEventLabel = `waiting_created_accent:${createdCode}`
                return true
              },
            )
          } else {
            this.cancelMotionSequence()
          }
        }
      }
    }

    this.emit()
  }

  /**
   * Handles server `{type:'listening', voice_id, simulation}` ACK.
   * Only accepted while waiting for start ACK (`voice.phase === 'starting'`).
   * Refuses mock/simulation responses when client requested native live capture.
   */
  handleVoiceListening(message: ListeningMessage): void {
    if (!this.voice || this.voice.phase !== 'starting') {
      return
    }
    if (!this.voice.requestedSimulation && message.simulation) {
      this.abortVoiceSession('mock_backend_refused', this.connection === 'authenticated')
      this.setVoiceError('Backend is in mock mode; native mic refused')
      this.lastEventLabel = 'voice:refused(mock_backend)'
      this.emit()
      return
    }

    this.voice.voiceId = message.voice_id
    this.voice.simulation = message.simulation
    this.voice.phase = 'listening'
    this.lastEventLabel = `voice:listening(${message.voice_id})`
    this.scheduleVoiceMaxDurationTimer(message.voice_id)

    if (!this.voice.requestedSimulation) {
      // M8 defence in depth: re-check every mic gate at the moment the mic would open.
      const gate = this.merchantNavigation ? this.canStartMerchantVoice() : this.canStartNativeVoice()
      if (!gate.allowed) {
        this.abortVoiceSession('gate_closed', this.connection === 'authenticated')
        this.setVoiceError(gate.reason)
        this.lastEventLabel = 'voice:blocked(native_gate)'
        this.emit()
        return
      }
      this.ensureNativeCaptureStarted()
    }
    this.flushPreAckAudio()

    this.emit()
  }

  /**
   * Handles server `{type:'transcript', voice_id, text, is_final, simulation}`.
   * Ignores stale events whose `voice_id` does not match the active voice session.
   */
  handleVoiceTranscript(message: TranscriptMessage): void {
    if (!this.voice || this.voice.phase === 'starting' || this.voice.voiceId !== message.voice_id) {
      return
    }
    if (this.motion.transition === 'idle_to_listening') {
      this.cancelMotionSequence()
    }
    this.voice.transcriptText = message.text.slice(0, MAX_TRANSCRIPT_CHARS)
    this.voice.isFinalTranscript = message.is_final
    this.lastEventLabel = `voice:transcript(${message.voice_id},${message.is_final ? 'final' : 'partial'})`
    this.emit()
  }

  /**
   * Handles server `{type:'processing', voice_id}`.
   * Stops active microphone capture immediately and ignores stale `voice_id`s.
   */
  handleVoiceProcessing(message: ProcessingMessage): void {
    if (!this.voice || this.voice.phase === 'starting' || this.voice.voiceId !== message.voice_id) {
      return
    }
    this.cancelMotionSequence()
    this.stopNativeCaptureIfActive('processing')
    this.clearVoiceTimers()
    this.voice.phase = 'processing'
    this.lastEventLabel = `voice:processing(${message.voice_id})`
    this.emit()
  }

  /**
   * Handles server `{type:'voice_metrics', voice_id, simulation, metrics}`.
   * Ignores stale metrics belonging to older/discarded voice sessions.
   */
  handleVoiceMetrics(message: VoiceMetricsMessage): void {
    const matchesActiveVoice = this.voice !== null && this.voice.voiceId === message.voice_id
    const matchesCurrentDraft = this.draft !== null && this.draft.voice_id === message.voice_id
    const matchesLastAccepted =
      this.lastAcceptedVoiceId !== null && this.lastAcceptedVoiceId === message.voice_id

    if (!matchesActiveVoice && !matchesCurrentDraft && !matchesLastAccepted) {
      return
    }

    const clientDeltaMs =
      this.lastVoiceResultId === message.voice_id ? this.lastVoiceClientDeltaMs : null
    const eosToResult = message.metrics.eos_to_result_ms
    const eosToVisibleMs =
      clientDeltaMs !== null && typeof eosToResult === 'number' && Number.isFinite(eosToResult)
        ? Math.round(eosToResult + clientDeltaMs)
        : null

    const nextMetrics: VoiceMetricsState = {
      voiceId: message.voice_id,
      simulation: message.simulation,
      metrics: { ...message.metrics },
    }
    if (clientDeltaMs !== null || eosToVisibleMs !== null) {
      nextMetrics.clientDeltaMs = clientDeltaMs
      nextMetrics.eosToVisibleMs = eosToVisibleMs
    }
    this.lastVoiceMetrics = nextMetrics
    this.lastEventLabel = `voice:metrics(${message.voice_id})`
    this.emit()
  }

  /**
   * M8C capture path (docs/67 §3.5). Frames are sent only for the active run:
   * - `starting` (Start tapped, no ACK yet): kept in order in the pre-ACK buffer (at most 1.5 s;
   *   later frames are dropped and counted) and flushed right after the `listening` ACK;
   * - `listening`: sent;
   * - `stopping` during the 250 ms tail grace after a manual Stop: sent (the last words);
   * - anything else: counted as post-stop and never sent.
   * Enforces s16le even alignment, <= 64,000 bytes/frame and <= 960,000 total bytes. There is NO
   * client silence detector: the backend endpointer is the only automatic stop.
   */
  sendVoiceAudioFrame(
    pcm: Uint8Array,
    options?: { source?: 'simulated' | 'native' },
  ): SendVoiceAudioResult {
    if (options?.source === 'native' && pcm instanceof Uint8Array) {
      recordSdkFrame(this.clientCaptureStats, pcm.byteLength)
    }
    const reject = (reason: string): SendVoiceAudioResult => ({
      sentBytes: 0,
      framesSent: 0,
      stopped: false,
      rejectedReason: reason,
    })
    if (!this.voice) {
      this.clientCaptureStats.post_stop_frames_dropped += 1
      return reject('Cannot send PCM audio outside active listening ACK state')
    }
    if (options?.source === 'native' && this.voice.requestedSimulation) {
      return reject('Native audio frames are ignored during simulated voice preview')
    }
    if (this.voice.phase === 'starting') {
      if (!(pcm instanceof Uint8Array) || pcm.byteLength % 2 !== 0) {
        return this.failVoiceAudio(splitAlignedPcmFrames(pcm).error ?? 'Invalid PCM audio frame')
      }
      if (this.voicePreAck.push(pcm)) {
        this.clientCaptureStats.pre_ack_frames_buffered += 1
        return { sentBytes: 0, framesSent: 0, stopped: false }
      }
      this.clientCaptureStats.pre_ack_frames_dropped += 1
      return reject('Pre-ACK audio buffer is full')
    }
    const inTail = this.voice.phase === 'stopping' && this.voiceTailActive
    if ((this.voice.phase !== 'listening' && !inTail) || !this.voice.voiceId) {
      this.clientCaptureStats.post_stop_frames_dropped += 1
      return reject('Cannot send PCM audio outside active listening ACK state')
    }
    const result = this.forwardVoiceAudio(pcm, inTail)
    if (!result.stopped && result.framesSent > 0) {
      this.lastEventLabel = `voice:pcm(${this.voice?.audioBytesSent ?? 0}B)`
      this.emit()
    }
    return result
  }

  /** Sends one SDK frame (split into <= 64,000-byte frames) for the active run; the byte cap stops. */
  private forwardVoiceAudio(pcm: Uint8Array, inTail: boolean): SendVoiceAudioResult {
    const voice = this.voice
    if (!voice) return { sentBytes: 0, framesSent: 0, stopped: true }
    const split = splitAlignedPcmFrames(pcm, MAX_AUDIO_BYTES - voice.audioBytesSent)
    if (!split.ok) {
      return this.failVoiceAudio(split.error ?? 'Invalid PCM audio frame')
    }
    let sentBytes = 0
    let framesSent = 0
    for (const frame of split.frames) {
      if (!this.sendBinaryAudio(frame)) {
        this.abortVoiceSession('binary_send_failed', false)
        this.setVoiceError('Audio send failed; repeat charge')
        this.lastEventLabel = 'voice:error(binary_send_failed)'
        this.emit()
        return { sentBytes, framesSent, stopped: true, rejectedReason: 'WebSocket binary audio send failed' }
      }
      sentBytes += frame.byteLength
      framesSent += 1
      voice.audioBytesSent += frame.byteLength
      voice.audioFramesSent += 1
    }
    if (inTail && framesSent > 0) this.clientCaptureStats.tail_frames_sent += 1
    if (!inTail && (voice.audioBytesSent >= MAX_AUDIO_BYTES || split.limitReached)) {
      this.stopListeningInternal('max_bytes')
      return { sentBytes, framesSent, stopped: true }
    }
    return { sentBytes, framesSent, stopped: false }
  }

  private failVoiceAudio(reason: string): SendVoiceAudioResult {
    this.abortVoiceSession('unaligned_pcm', this.connection === 'authenticated')
    this.setVoiceError(reason)
    this.lastEventLabel = 'voice:error(unaligned_pcm)'
    this.emit()
    return { sentBytes: 0, framesSent: 0, stopped: true, rejectedReason: reason }
  }

  /**
   * Called by the native SDK bridge controller if `audioControl(true, Glasses)` fails or throws.
   */
  handleNativeAudioFailure(message: string): void {
    const hadActiveVoice = this.voice !== null
    this.abortVoiceSession('native_mic_error', hadActiveVoice && this.connection === 'authenticated')
    this.setVoiceError(message || 'G2 microphone unavailable')
    this.lastEventLabel = 'voice:native_mic_error'
    this.emit()
  }

  handleConfirmDraft(draft: ConfirmDraftMessage): void {
    // Voice-scoped confirm frames MUST match the active voice_id (ignore stale/discarded voice results).
    if (draft.voice_id !== undefined) {
      if (!this.voice || this.voice.phase === 'starting' || this.voice.voiceId !== draft.voice_id) {
        return
      }
      this.stopNativeCaptureIfActive('confirm')
      this.clearVoiceTimers()
      this.lastAcceptedVoiceId = draft.voice_id
      this.voice = null
      this.voiceError = null
    }

    this.cancelMotionSequence()
    this.prepareInFlight = false
    this.clearConfirmRetryTimer()
    this.draft = {
      ...draft,
      alternatives: [...(draft.alternatives ?? [])],
    }
    this.confirmInFlight = false
    this.confirmTimedOut = false
    this.confirmAttempts = 0
    this.knownOrderCodesAtDraft = new Set([
      ...this.openOrders.map(o => o.code),
      ...this.recentTerminalOrders.map(o => o.code),
    ])
    this.lastEventLabel = `confirm_draft:${draft.draft_id}`

    if (this.isEffectiveAllMotionEnabled() && !this.getState().lensView.confirmationBlocked) {
      const targetDraftId = draft.draft_id
      this.startMotionSequence('idle_to_confirm', [DEFAULT_CONFIRM_ACCENT_DELAY_MS], () => {
        if (
          this.draft?.draft_id !== targetDraftId ||
          this.confirmInFlight ||
          this.getState().screen !== 'CONFIRM'
        ) {
          return false
        }
        this.lastEventLabel = `confirm_accent:${targetDraftId}`
        return true
      })
    }

    this.emit()
  }

  handleServerError(error: ServerErrorMessage): void {
    const msg = error.message || 'Backend error'
    const lower = msg.toLowerCase()

    // Voice-scoped errors: ignore when stale, otherwise stop capture & surface safe repeat recovery.
    if (error.voice_id !== undefined) {
      const matchesStarting = this.voice?.phase === 'starting' && this.voice.voiceId === null
      if (!this.voice || (!matchesStarting && this.voice.voiceId !== error.voice_id)) {
        return
      }
      this.recordVoiceResultReceived(error.voice_id)
      this.lastAcceptedVoiceId = error.voice_id
      this.cancelMotionSequence()
      this.abortVoiceSession('server_voice_error', false)
      this.setVoiceError(msg)
      this.lastEventLabel = `voice_error:${toAsciiSafe(msg)}`
      this.emit()
      return
    }

    if (error.stage === 'voice') {
      if (!this.voice) {
        return
      }
      if (this.voice.voiceId) {
        this.recordVoiceResultReceived(this.voice.voiceId)
        this.lastAcceptedVoiceId = this.voice.voiceId
      }
      this.cancelMotionSequence()
      this.abortVoiceSession('server_voice_error', false)
      this.setVoiceError(msg)
      this.lastEventLabel = `voice_error:${toAsciiSafe(msg)}`
      this.emit()
      return
    }

    this.cancelMotionSequence()

    // Non-voice error while a voice session is active (e.g. command rejected): stop capture cleanly.
    if (this.voice !== null) {
      this.abortVoiceSession('server_error', false)
    }

    this.prepareInFlight = false

    if (this.confirmInFlight) {
      this.confirmInFlight = false
      this.clearConfirmRetryTimer()
      // If server explicitly rejects the draft as stale/invalid/unknown, discard it;
      // otherwise retain draft with confirmTimedOut=true so seller can retry with same draft_id.
      if (
        lower.includes('draft') &&
        (lower.includes('invalid') ||
          lower.includes('expired') ||
          lower.includes('unknown') ||
          lower.includes('stale') ||
          lower.includes('not found'))
      ) {
        this.discardLocalDraftOnly()
      } else {
        this.confirmTimedOut = true
      }
    }

    this.transientErrorSeq += 1
    this.transientError = {
      id: String(this.transientErrorSeq),
      message: toAsciiSafe(msg),
    }
    this.lastEventLabel = `error:${toAsciiSafe(msg)}`
    this.emit()
  }

  handleTap(): void {
    if (this.exited || this.merchantNavigation) return
    const state = this.getState()

    if (state.screen === 'OFFLINE') {
      this.lastEventLabel = 'tap:ignored(offline)'
      this.emit()
      return
    }

    if (state.screen === 'LISTENING' && this.voice) {
      if (this.voice.phase === 'listening') {
        this.stopListeningInternal('tap')
        return
      }
      this.lastEventLabel = `tap:ignored(voice_${this.voice.phase})`
      this.emit()
      return
    }

    if (state.screen === 'CONFIRM' && this.draft) {
      if (state.lensView.confirmationBlocked) {
        this.lastEventLabel = 'confirm:blocked(ambiguous_identity)'
        this.emit()
        return
      }
      if (!this.isHealthyForNewCharge()) {
        this.lastEventLabel = 'tap:blocked(unhealthy)'
        this.emit()
        return
      }
      // One-shot guard while confirm is in-flight; allow retry with exact same draft_id after timeout.
      if (this.confirmInFlight && !this.confirmTimedOut) {
        this.lastEventLabel = 'tap:ignored(confirm_in_flight)'
        this.emit()
        return
      }
      this.cancelMotionSequence()
      const sent = this.sendCommand({ type: 'confirm', draft_id: this.draft.draft_id })
      if (sent) {
        this.confirmInFlight = true
        this.confirmTimedOut = false
        this.confirmAttempts += 1
        this.scheduleConfirmRetryTimeout(this.draft.draft_id)
        this.lastEventLabel = `confirm:${this.draft.draft_id}#${this.confirmAttempts}`
      } else {
        this.lastEventLabel = 'confirm:blocked(not_authenticated)'
      }
      this.emit()
      return
    }

    if (state.screen === 'PAID') {
      this.clearCelebrationTimer()
      this.cancelMotionSequence()
      this.paidView = null
      this.lastEventLabel = 'tap:dismiss_paid'
      this.emit()
      return
    }

    if (state.screen === 'PROBLEM' && state.activeProblems.length > 0) {
      const selected =
        state.activeProblems.find(p => p.key === this.selectedProblemKey) ??
        state.activeProblems[0]
      if (!selected.dismissible) {
        this.lastEventLabel = `tap:non_dismissible(${selected.kind})`
        this.emit()
        return
      }
      this.cancelMotionSequence()
      this.dismissedProblemKeys.add(selected.key)
      if (selected.kind === 'server_error') {
        this.transientError = null
      }
      if (selected.kind === 'voice_error') {
        this.voiceError = null
      }
      this.lastEventLabel = `tap:dismiss(${selected.kind})`
      this.emit()
      return
    }

    if (state.screen === 'IDLE' || state.screen === 'WAITING') {
      if (!this.isHealthyForNewCharge()) {
        this.lastEventLabel = 'tap:blocked(unhealthy)'
        this.emit()
        return
      }

      if (this.inputMode === 'hardcoded_m2') {
        if (this.prepareInFlight) {
          this.lastEventLabel = 'tap:ignored(prepare_in_flight)'
          this.emit()
          return
        }
        this.cancelMotionSequence()
        const sent = this.sendCommand({ type: 'prepare_charge' })
        if (sent) {
          this.prepareInFlight = true
          this.lastEventLabel = 'prepare_charge'
        } else {
          this.lastEventLabel = 'prepare_charge:blocked(not_authenticated)'
        }
        this.emit()
        return
      }

      const selectedCodeContext =
        state.screen === 'WAITING' && this.selectedOrderCode ? this.selectedOrderCode : undefined

      if (this.inputMode === 'voice_simulation') {
        const text = this.simulationText.trim().slice(0, MAX_TRANSCRIPT_CHARS)
        if (text.length === 0) {
          this.cancelMotionSequence()
          this.setVoiceError('Enter simulated speech text')
          this.lastEventLabel = 'voice:blocked(empty_simulation_text)'
          this.emit()
          return
        }
        this.startVoiceListen({
          simulation: true,
          simulationText: text,
          selectedOrderCode: selectedCodeContext,
        })
        return
      }

      // voice_native: strictly gated; refuse mock backend or unverified hardware PCM format.
      const gate = this.canStartNativeVoice()
      if (!gate.allowed) {
        this.cancelMotionSequence()
        this.setVoiceError(gate.reason)
        this.lastEventLabel = 'voice:blocked(native_gate)'
        this.emit()
        return
      }
      this.startVoiceListen({
        simulation: false,
        selectedOrderCode: selectedCodeContext,
      })
    }
  }

  handleScroll(direction: -1 | 1): void {
    if (this.exited || this.merchantNavigation) return
    const state = this.getState()

    if (state.screen === 'WAITING' && this.openOrders.length > 1) {
      this.cancelMotionSequence()
      const currentIdx = Math.max(
        0,
        this.openOrders.findIndex(o => o.code === this.selectedOrderCode),
      )
      const nextIdx = (currentIdx + direction + this.openOrders.length) % this.openOrders.length
      this.selectedOrderCode = this.openOrders[nextIdx].code
      this.lastEventLabel = `scroll:order(${this.selectedOrderCode})`
      this.emit()
      return
    }

    if (state.screen === 'PROBLEM' && state.activeProblems.length > 1) {
      this.cancelMotionSequence()
      const currentIdx = Math.max(
        0,
        state.activeProblems.findIndex(p => p.key === this.selectedProblemKey),
      )
      const nextIdx =
        (currentIdx + direction + state.activeProblems.length) % state.activeProblems.length
      this.selectedProblemKey = state.activeProblems[nextIdx].key
      this.lastEventLabel = `scroll:problem(${state.activeProblems[nextIdx].kind})`
      this.emit()
    }
  }

  /**
   * Explicitly cancels active voice recording/parsing or discards an unconfirmed draft
   * so the seller can repeat or correct a charge without mutating any persisted order.
   */
  discardDraft(): void {
    const hadTransient = this.voice !== null || this.draft !== null || this.prepareInFlight
    this.stopNativeCaptureIfActive('discard_draft')
    this.clearVoiceTimers()
    this.cancelMotionSequence()
    if (hadTransient && this.connection === 'authenticated') {
      this.sendCommand({ type: 'discard_draft' })
    }
    this.voice = null
    this.lastAcceptedVoiceId = null
    this.voiceError = null
    this.discardLocalDraftOnly()
    this.lastEventLabel = 'discard_draft'
    this.emit()
  }

  /**
   * Called on root double-tap BEFORE `bridge.shutDownPageContainer(1)`.
   * Stops active recording first, discards transient voice/draft state only;
   * NEVER cancels persisted backend orders.
   */
  handleDoubleTapExit(): void {
    this.stopNativeCaptureIfActive('double_tap_exit')
    this.clearVoiceTimers()
    this.cancelMotionSequence()
    const hadTransient = this.draft !== null || this.prepareInFlight || this.voice !== null
    if (hadTransient && this.connection === 'authenticated') {
      this.sendCommand({ type: 'discard_draft' })
    }
    this.voice = null
    this.lastAcceptedVoiceId = null
    this.voiceError = null
    this.discardLocalDraftOnly()
    this.lastEventLabel = 'DOUBLE_CLICK_EVENT -> shutDownPageContainer(1)'
    this.emit()
  }

  /**
   * Explicit helper for companion/preview UI or tests to retry confirming the active draft
   * using the exact same `draft_id`.
   */
  retryConfirm(): boolean {
    if (this.merchantNavigation) return false
    if (!this.draft || !this.isHealthyForNewCharge()) return false
    if (this.getState().lensView.confirmationBlocked) return false
    this.cancelMotionSequence()
    const sent = this.sendCommand({ type: 'confirm', draft_id: this.draft.draft_id })
    if (sent) {
      this.confirmInFlight = true
      this.confirmTimedOut = false
      this.confirmAttempts += 1
      this.scheduleConfirmRetryTimeout(this.draft.draft_id)
      this.lastEventLabel = `confirm_retry:${this.draft.draft_id}#${this.confirmAttempts}`
      this.emit()
    }
    return sent
  }

  /**
   * True only when the CURRENT authoritative snapshot advertises the M7C capability
   * (`snapshot.capabilities`). A pre-M7C server (no marker) never receives M7C commands.
   */
  hasBackendCapability(capability: BackendCapability): boolean {
    const caps = this.snapshot?.capabilities
    return Array.isArray(caps) && caps.includes(capability)
  }

  /**
   * Sends `prepare_charge`. With no `params` this is exactly the M7B parameterless command.
   * M7C: `params` (customer id and/or exact amount) are sent ONLY when the snapshot advertises
   * `prepare_params`; otherwise the request is refused (never silently sent without them).
   * Refused when unhealthy, already in flight, or exited.
   */
  requestPrepareCharge(params?: { customer_id?: number; amount_nano?: string }): boolean {
    if (this.exited || !this.isHealthyForNewCharge() || this.prepareInFlight) return false
    const command: PrepareChargeCommand = { type: 'prepare_charge' }
    if (params !== undefined) {
      if (!this.hasBackendCapability('prepare_params')) return false
      if (params.customer_id !== undefined) {
        if (!Number.isSafeInteger(params.customer_id) || params.customer_id <= 0) return false
        command.customer_id = params.customer_id
      }
      if (params.amount_nano !== undefined) {
        // Canonical positive decimal only (no leading zeros): the server rejects anything else.
        if (
          !isValidNanoString(params.amount_nano) ||
          !/^[1-9][0-9]*$/.test(params.amount_nano) ||
          BigInt(params.amount_nano) > BigInt(MAX_ORDER_NANO)
        ) {
          return false
        }
        command.amount_nano = params.amount_nano
      }
    }
    this.cancelMotionSequence()
    const sent = this.sendCommand(command)
    if (sent) {
      this.prepareInFlight = true
      this.lastEventLabel = 'prepare_charge'
    } else {
      this.lastEventLabel = 'prepare_charge:blocked(not_authenticated)'
    }
    this.emit()
    return sent
  }

  /**
   * M7B: sends `confirm {draft_id}` for the CURRENT server draft only.
   * Refused unless `draftId` is exactly the active draft on this connection, the backend is
   * healthy, the draft's identity renders unambiguously, and no confirm is already in flight
   * (a timed-out confirm may be retried with the same draft id; the backend is idempotent by id).
   * The merchant navigator calls this only from a Click on the focused `[Send Request]` row.
   */
  confirmDraft(draftId: string): boolean {
    if (this.exited || !this.draft || this.draft.draft_id !== draftId) return false
    if (!this.isHealthyForNewCharge()) return false
    if (this.confirmInFlight && !this.confirmTimedOut) return false
    const identity = validateConfirmCustomerIdentity(this.draft.customer)
    if (!identity.valid) return false
    this.cancelMotionSequence()
    const sent = this.sendCommand({ type: 'confirm', draft_id: draftId })
    if (sent) {
      this.confirmInFlight = true
      this.confirmTimedOut = false
      this.confirmAttempts += 1
      this.scheduleConfirmRetryTimeout(draftId)
      this.lastEventLabel = `confirm:${draftId}#${this.confirmAttempts}`
    } else {
      this.lastEventLabel = 'confirm:blocked(not_authenticated)'
    }
    this.emit()
    return sent
  }

  /**
   * M7B: sends `cancel {code}` for an order that is currently open in the authoritative snapshot.
   * The merchant navigator calls this only from the focused cancel row of the cancel-confirm card.
   */
  cancelOpenOrder(code: string): boolean {
    if (this.exited || this.connection !== 'authenticated') return false
    if (!this.openOrders.some(o => o.code === code)) return false
    const sent = this.sendCommand({ type: 'cancel', code })
    this.lastEventLabel = sent ? `cancel:${code}` : 'cancel:blocked(not_authenticated)'
    this.emit()
    return sent
  }

  /**
   * M7C (c): read-only `list_orders` page request. Sent only when authenticated and the
   * snapshot advertises `list_orders`; works while the watcher is unhealthy.
   */
  requestOrdersPage(before: string | null, limit: number): boolean {
    if (this.exited || this.connection !== 'authenticated' || !this.hasBackendCapability('list_orders')) {
      return false
    }
    const command: ClientCommandMessage =
      before === null ? { type: 'list_orders', limit } : { type: 'list_orders', before, limit }
    const sent = this.sendCommand(command)
    if (sent) {
      this.lastEventLabel = 'list_orders'
      this.emit()
    }
    return sent
  }

  /**
   * M7C (d): read-only `get_order` request (detail + reconciliation provenance). Sent only when
   * authenticated and the snapshot advertises `get_order`; works while the watcher is unhealthy.
   */
  requestOrderDetail(code: string): boolean {
    if (this.exited || this.connection !== 'authenticated' || !this.hasBackendCapability('get_order')) {
      return false
    }
    const sent = this.sendCommand({ type: 'get_order', code })
    if (sent) {
      this.lastEventLabel = `get_order:${code}`
      this.emit()
    }
    return sent
  }

  /** Sends `request_snapshot` (read-only refresh). */
  requestSnapshot(): boolean {
    if (this.exited || this.connection !== 'authenticated') return false
    const sent = this.sendCommand({ type: 'request_snapshot' })
    if (sent) {
      this.lastEventLabel = 'request_snapshot'
      this.emit()
    }
    return sent
  }

  /**
   * Discards a server-side draft the client never asked to show (e.g. a late `confirm`
   * frame after the seller left the hub). Never touches persisted orders.
   */
  discardUnsolicitedDraft(): void {
    if (this.connection === 'authenticated') {
      this.sendCommand({ type: 'discard_draft' })
    }
    // The server holds one draft per connection: any locally shown draft is now void too.
    this.discardLocalDraftOnly()
    this.lastEventLabel = 'discard_draft:unsolicited'
    this.emit()
  }

  /** Backend-aligned "now" (server clock offset applied), for countdown rendering. */
  getServerNowMs(): number {
    return this.now() + this.serverClockOffsetMs
  }

  /**
   * Explicit helper to re-show locally dismissed problems (proving local dismissal never deletes ledger evidence).
   */
  restoreDismissedProblems(): void {
    this.cancelMotionSequence()
    this.dismissedProblemKeys.clear()
    this.lastEventLabel = 'problems:restored'
    this.emit()
  }

  /**
   * Explicit helper to select an open order by full code (used by preview/companion UI).
   */
  selectOrderByFullCode(fullCode: string): void {
    if (this.openOrders.some(o => o.code === fullCode)) {
      this.cancelMotionSequence()
      this.selectedOrderCode = fullCode
      this.lastEventLabel = `select:${fullCode}`
      this.emit()
    }
  }

  markSystemExit(label: string): void {
    this.abortVoiceSession(label, false)
    this.clearTimers()
    this.discardLocalDraftOnly()
    this.voiceError = null
    this.lastAcceptedVoiceId = null
    this.exited = true
    this.lastEventLabel = label
    this.emit()
  }

  refreshCountdown(): void {
    if (this.exited || this.openOrders.length === 0 || !this.isHealthyForNewCharge()) {
      return
    }
    const state = this.getState()
    if (state.screen !== 'WAITING' && state.screen !== 'PROBLEM') {
      return
    }
    if (state.lensText === this.lastTimedLensText) {
      return
    }
    this.lastTimedLensText = state.lensText
    this.onChange?.(state)
  }

  dispose(): void {
    this.abortVoiceSession('dispose', false)
    this.clearTimers()
    this.nativeAudioHooks = null
  }

  private startVoiceListen(params: {
    simulation: boolean
    simulationText?: string
    selectedOrderCode?: string
    /** M8C Ask Till opt-in (docs/67 §3.1); only when the backend advertises `assistant`. */
    assistant?: boolean
    context?: AssistantListenFields['context']
  }): void {
    // New listen replaces any prior unconfirmed draft or voice error, and cancels any pending motion sequence.
    this.cancelMotionSequence()
    this.discardLocalDraftOnly()
    this.voiceError = null
    this.lastAcceptedVoiceId = null

    const cmd: ListenStartCommand & Partial<AssistantListenFields> = {
      type: 'listen_start',
      simulation: params.simulation,
      audio_format: { ...CANDIDATE_AUDIO_FORMAT },
    }
    if (params.assistant === true) {
      cmd.assistant = true
      if (params.context !== undefined) cmd.context = { ...params.context }
    }
    if (params.simulation && params.simulationText !== undefined) {
      cmd.simulation_text = params.simulationText
    }
    if (params.selectedOrderCode) {
      cmd.selected_order_code = params.selectedOrderCode
    }

    const sent = this.sendCommand(cmd)
    if (!sent) {
      this.lastEventLabel = 'listen_start:blocked(not_authenticated)'
      this.emit()
      return
    }

    this.voice = {
      phase: 'starting',
      voiceId: null,
      requestedSimulation: params.simulation,
      simulation: params.simulation,
      transcriptText: '',
      isFinalTranscript: false,
      audioBytesSent: 0,
      audioFramesSent: 0,
      speechDetected: false,
      silenceAccumulatedMs: 0,
      nativeMicActive: false,
      selectedOrderCode: params.selectedOrderCode ?? null,
    }
    this.lastEventLabel = params.simulation ? 'listen_start:sim' : 'listen_start:native'
    // M8C (E-3): the mic opens at Start, not at the ACK; frames until the ACK are buffered.
    this.voicePreAck.clear()
    this.voiceTailActive = false
    this.clientCaptureStats = emptyClientCaptureStats()
    this.scheduleVoiceStartTimer()
    if (!params.simulation) this.ensureNativeCaptureStarted()

    if (this.isEffectiveAllMotionEnabled()) {
      this.startMotionSequence(
        'idle_to_listening',
        [DEFAULT_LISTENING_STEP1_DELAY_MS, DEFAULT_LISTENING_STEP2_DELAY_MS],
        stepIdx => {
          if (
            !this.voice ||
            (this.voice.phase !== 'starting' && this.voice.phase !== 'listening') ||
            this.voice.transcriptText.trim().length > 0
          ) {
            return false
          }
          this.lastEventLabel = `listening_accent:step${stepIdx}`
          return true
        },
      )
    }

    this.emit()
  }

  /**
   * M8C (E-4): a manual Stop shows PROCESSING at once (phase `stopping`), keeps forwarding frames
   * for `TAIL_GRACE_MS`, then closes the mic and sends `listen_stop`. Other stops (the hard maximum,
   * the byte cap, a simulated run) close the mic and send `listen_stop` immediately. A server
   * `processing` frame arriving during the tail closes the mic and ends the tail without a
   * `listen_stop` (the server has already stopped).
   */
  private stopListeningInternal(reason: string): void {
    if (!this.voice || this.voice.phase !== 'listening') return
    this.cancelMotionSequence()
    this.clearVoiceTimers()
    this.voice.phase = 'stopping'
    if (reason === 'tap' && this.voice.nativeMicActive && TAIL_GRACE_MS > 0) {
      const voiceId = this.voice.voiceId
      this.voiceTailActive = true
      this.voiceTailTimer = this.scheduler.setTimeout(() => {
        this.voiceTailTimer = null
        if (this.voice?.phase === 'stopping' && this.voice.voiceId === voiceId && this.voiceTailActive) {
          this.completeListenStop(reason)
        }
      }, TAIL_GRACE_MS)
      this.lastEventLabel = `listen_stop:tail(${reason})`
      this.emit()
      return
    }
    this.completeListenStop(reason)
  }

  /** Closes the mic (first), then sends `listen_stop`. */
  private completeListenStop(reason: string): void {
    this.stopNativeCaptureIfActive(reason)
    if (!this.voice) return
    const sent = this.sendCommand({ type: 'listen_stop' })
    if (sent) {
      this.lastEventLabel = `listen_stop:${reason}`
    } else {
      this.voice = null
      this.lastEventLabel = 'listen_stop:blocked(not_authenticated)'
    }
    this.emit()
  }

  private abortVoiceSession(reason: string, notifyServer: boolean): void {
    const hadVoice = this.voice !== null
    if (this.motion.transition === 'idle_to_listening') {
      this.cancelMotionSequence()
    }
    this.stopNativeCaptureIfActive(reason)
    this.clearVoiceTimers()
    this.voice = null
    if (hadVoice && notifyServer && this.connection === 'authenticated') {
      this.sendCommand({ type: 'discard_draft' })
    }
  }

  /**
   * Closes the native mic if open. Every exit path goes through here (tap after the tail, the hard
   * maximum, processing, a result, cancel, double-tap, errors, disconnect, leaving the screen); it
   * also ends any tail grace and drops buffered pre-ACK audio.
   */
  private stopNativeCaptureIfActive(reason: string): void {
    this.clearVoiceTailTimer()
    this.voicePreAck.clear()
    if (this.voice?.nativeMicActive) {
      this.voice.nativeMicActive = false
      this.nativeAudioHooks?.stopCapture(reason)
    }
  }

  /** Opens the native mic for the active run (at Start; again at the ACK if it is not open). */
  private ensureNativeCaptureStarted(): void {
    if (!this.voice || this.voice.requestedSimulation || this.voice.nativeMicActive || !this.nativeAudioHooks) return
    this.voice.nativeMicActive = true
    this.nativeAudioHooks.startCapture(this.voice.voiceId ?? 'pending-ack')
  }

  /** After the `listening` ACK: send the frames buffered since Start, in order. */
  private flushPreAckAudio(): void {
    const frames = this.voicePreAck.drain()
    for (const frame of frames) {
      if (!this.voice || this.voice.phase !== 'listening') {
        this.clientCaptureStats.pre_ack_frames_dropped += 1
        continue
      }
      const result = this.forwardVoiceAudio(frame, false)
      if (result.stopped) break
    }
  }

  private setVoiceError(message: string): void {
    this.transientErrorSeq += 1
    const id = String(this.transientErrorSeq)
    this.voiceError = {
      id,
      message: toAsciiSafe(message),
    }
    this.selectedProblemKey = `voice_error:${id}`
  }

  private deriveScreen(activeProblems: readonly ResolvedProblem[]): FrontendScreen {
    if (
      this.connection !== 'authenticated' ||
      this.snapshot === null ||
      this.snapshot.watcher.status === 'catching_up'
    ) {
      return 'OFFLINE'
    }
    // Active LISTENING / processing and CONFIRM take precedence over background snapshots & PAID celebrations.
    if (this.voice !== null) {
      return 'LISTENING'
    }
    if (this.draft !== null) {
      return 'CONFIRM'
    }
    if (this.paidView !== null) {
      return 'PAID'
    }
    if (activeProblems.length > 0) {
      return 'PROBLEM'
    }
    if (this.openOrders.length > 0) {
      return 'WAITING'
    }
    return 'IDLE'
  }

  private startPaidCelebration(order: OrderSnapshot): void {
    this.clearCelebrationTimer()
    this.cancelMotionSequence()
    const expiresAtMs = this.now() + this.celebrationDurationMs
    const shouldRevealAccent =
      this.isEffectivePaidMotionEnabled() &&
      this.paidAccentRevealDelayMs > 0 &&
      this.paidAccentRevealDelayMs < this.celebrationDurationMs
    const useThreeStep =
      shouldRevealAccent &&
      this.useThreeStepPaidReveal() &&
      this.paidFinalRevealDelayMs > this.paidAccentRevealDelayMs &&
      this.paidFinalRevealDelayMs < this.celebrationDurationMs

    this.paidView = {
      order,
      isCelebration: true,
      expiresAtMs,
      accentPhase: shouldRevealAccent ? 'initial' : 'static',
    }

    if (useThreeStep) {
      this.startMotionSequence(
        'waiting_to_paid',
        [this.paidAccentRevealDelayMs, this.paidFinalRevealDelayMs],
        stepIdx => {
          if (
            this.exited ||
            !this.paidView?.isCelebration ||
            this.paidView.order.code !== order.code
          ) {
            return false
          }
          const current = this.getState()
          if (current.screen !== 'PAID') {
            return false
          }
          const nextPhase: LensPaidAccentPhase = stepIdx === 1 ? 'step1' : 'revealed'
          this.paidView = {
            ...this.paidView,
            accentPhase: nextPhase,
          }
          this.lastEventLabel =
            stepIdx === 1
              ? `paid_accent_step1:${order.code}`
              : `paid_accent_reveal:${order.code}`
          return true
        },
      )
    } else if (shouldRevealAccent) {
      this.startMotionSequence('waiting_to_paid', [this.paidAccentRevealDelayMs], () => {
        if (
          this.exited ||
          !this.paidView?.isCelebration ||
          this.paidView.order.code !== order.code ||
          this.paidView.accentPhase !== 'initial'
        ) {
          return false
        }
        const current = this.getState()
        if (current.screen !== 'PAID') {
          return false
        }
        this.paidView = {
          ...this.paidView,
          accentPhase: 'revealed',
        }
        this.lastEventLabel = `paid_accent_reveal:${order.code}`
        return true
      })
    }

    this.celebrationTimer = this.scheduler.setTimeout(() => {
      this.celebrationTimer = null
      this.cancelMotionSequence()
      if (this.paidView?.isCelebration && this.paidView.order.code === order.code) {
        this.paidView = null
        this.lastEventLabel = `paid_celebration_end:${order.code}`
        const targetScreen = this.getState().screen
        if (
          this.isEffectiveAllMotionEnabled() &&
          (targetScreen === 'IDLE' || targetScreen === 'WAITING')
        ) {
          this.startMotionSequence('paid_to_target', [DEFAULT_TARGET_SETTLING_DELAY_MS], () => {
            if (this.getState().screen !== targetScreen) {
              return false
            }
            this.lastEventLabel = `paid_return_settled:${order.code}`
            return true
          })
        }
        this.emit()
      }
    }, this.celebrationDurationMs)
  }

  private startMotionSequence(
    transition: LensTransitionKind,
    stepDelaysMs: readonly number[],
    onStep?: (stepIndex: number) => boolean,
  ): void {
    this.cancelMotionSequence()
    if (stepDelaysMs.length === 0) {
      return
    }
    const gen = this.motionGeneration
    const totalFrames = stepDelaysMs.length + 1
    this.motion = {
      transition,
      generation: gen,
      frameIndex: 0,
      totalFrames,
      active: true,
    }

    stepDelaysMs.forEach((delayMs, idx) => {
      const frameIndex = idx + 1
      const isLast = frameIndex === stepDelaysMs.length
      const handle = this.scheduler.setTimeout(() => {
        if (this.exited || this.motionGeneration !== gen) {
          return
        }
        if (onStep && !onStep(frameIndex)) {
          this.cancelMotionSequence()
          return
        }
        this.motion = {
          transition,
          generation: gen,
          frameIndex,
          totalFrames,
          active: !isLast,
        }
        this.emit()
      }, Math.max(0, delayMs))
      this.motionTimers.push(handle)
    })
  }

  private cancelMotionSequence(): void {
    this.motionGeneration += 1
    for (const handle of this.motionTimers) {
      this.scheduler.clearTimeout(handle)
    }
    this.motionTimers = []
    this.clearPaidAccentTimer()
    this.motion = STATIC_MOTION_STATE
  }

  private scheduleConfirmRetryTimeout(draftId: string): void {
    this.clearConfirmRetryTimer()
    this.confirmRetryTimer = this.scheduler.setTimeout(() => {
      this.confirmRetryTimer = null
      if (this.confirmInFlight && this.draft?.draft_id === draftId) {
        this.confirmTimedOut = true
        this.lastEventLabel = `confirm_timeout:${draftId}`
        this.emit()
      }
    }, this.confirmRetryTimeoutMs)
  }

  /** The client's only automatic stop: the hard maximum (a safety net behind the backend endpointer). */
  private scheduleVoiceMaxDurationTimer(voiceId: string): void {
    this.clearVoiceMaxDurationTimer()
    this.voiceMaxDurationTimer = this.scheduler.setTimeout(() => {
      this.voiceMaxDurationTimer = null
      if (this.voice?.phase === 'listening' && this.voice.voiceId === voiceId) {
        this.stopListeningInternal('max_duration')
      }
    }, this.maxVoiceDurationMs)
  }

  /** The mic is open from Start: a run whose ACK never comes is abandoned with the mic closed. */
  private scheduleVoiceStartTimer(): void {
    this.clearVoiceMaxDurationTimer()
    const voice = this.voice
    this.voiceMaxDurationTimer = this.scheduler.setTimeout(() => {
      this.voiceMaxDurationTimer = null
      if (this.voice !== null && this.voice === voice && this.voice.phase === 'starting') {
        this.abortVoiceSession('start_timeout', this.connection === 'authenticated')
        this.setVoiceError('Voice did not start; try again')
        this.lastEventLabel = 'voice:error(start_timeout)'
        this.emit()
      }
    }, Math.min(DEFAULT_VOICE_START_TIMEOUT_MS, this.maxVoiceDurationMs))
  }

  private discardLocalDraftOnly(): void {
    this.clearConfirmRetryTimer()
    if (this.motion.transition === 'idle_to_confirm') {
      this.cancelMotionSequence()
    }
    this.draft = null
    this.prepareInFlight = false
    this.confirmInFlight = false
    this.confirmTimedOut = false
    this.confirmAttempts = 0
    this.knownOrderCodesAtDraft.clear()
  }

  private clearPaidAccentTimer(): void {
    if (this.paidAccentTimer !== null) {
      this.scheduler.clearTimeout(this.paidAccentTimer)
      this.paidAccentTimer = null
    }
  }

  private clearCelebrationTimer(): void {
    this.clearPaidAccentTimer()
    if (this.celebrationTimer !== null) {
      this.scheduler.clearTimeout(this.celebrationTimer)
      this.celebrationTimer = null
    }
  }

  private clearConfirmRetryTimer(): void {
    if (this.confirmRetryTimer !== null) {
      this.scheduler.clearTimeout(this.confirmRetryTimer)
      this.confirmRetryTimer = null
    }
  }

  private clearVoiceMaxDurationTimer(): void {
    if (this.voiceMaxDurationTimer !== null) {
      this.scheduler.clearTimeout(this.voiceMaxDurationTimer)
      this.voiceMaxDurationTimer = null
    }
  }

  private clearVoiceTailTimer(): void {
    this.voiceTailActive = false
    if (this.voiceTailTimer !== null) {
      this.scheduler.clearTimeout(this.voiceTailTimer)
      this.voiceTailTimer = null
    }
  }

  /** Capture timers except the tail grace (ended only by `stopNativeCaptureIfActive`). */
  private clearVoiceTimers(): void {
    this.clearVoiceMaxDurationTimer()
  }

  private clearTimers(): void {
    this.cancelMotionSequence()
    this.clearCelebrationTimer()
    this.clearConfirmRetryTimer()
    this.clearVoiceTimers()
    this.clearVoiceTailTimer()
  }

  private emit(): void {
    const state = this.getState()
    this.lastTimedLensText = state.screen === 'WAITING' || state.screen === 'PROBLEM' ? state.lensText : null
    this.onChange?.(state)
  }
}
