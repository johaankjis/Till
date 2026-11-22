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

import { computeDisplayRefs, displayRefForCode, toAsciiSafe } from './codes'
import { formatGram, isPositiveNano, isValidNanoString } from './money'
import {
  CANDIDATE_AUDIO_FORMAT,
  DEFAULT_SIMULATION_VOICE_TEXT,
  MAX_AUDIO_BYTES,
  MAX_TRANSCRIPT_CHARS,
  MAX_VOICE_SECONDS,
  VOICE_SILENCE_STOP_MS,
  type BackendVoiceCapability,
  type ChargeInputMode,
  type ClientCommandMessage,
  type ConfirmDraftMessage,
  type FrontendScreen,
  type ListenStartCommand,
  type ListeningMessage,
  type NativeVoiceGateConfig,
  type OrderSnapshot,
  type PaymentModeKind,
  type ProblemSnapshot,
  type ProcessingMessage,
  type ResolvedProblem,
  type ServerErrorMessage,
  type SnapshotMessage,
  type TranscriptMessage,
  type VoiceMetricsMessage,
  type VoicePhase,
} from './types'
import {
  pcmByteLengthToDurationMs,
  pcmHasSpeechEnergy,
  splitAlignedPcmFrames,
} from './voice-audio'
import type { TimerScheduler, WsDisconnectMeta } from './ws-client'

export const DEFAULT_CELEBRATION_DURATION_MS = 4000
export const DEFAULT_CONFIRM_RETRY_TIMEOUT_MS = 5000
export const DEFAULT_MAX_VOICE_DURATION_MS = MAX_VOICE_SECONDS * 1000
export const DEFAULT_VOICE_SILENCE_STOP_MS = VOICE_SILENCE_STOP_MS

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
  paidView: PaidViewState | null
  allProblems: ResolvedProblem[]
  activeProblems: ResolvedProblem[]
  selectedProblemKey: string | null
  dismissedProblemKeys: ReadonlySet<string>
  screen: FrontendScreen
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
  confirmRetryTimeoutMs?: number
  maxVoiceDurationMs?: number
  voiceSilenceStopMs?: number
  initialInputMode?: ChargeInputMode
  initialSimulationText?: string
  nativeVoiceGate?: Partial<NativeVoiceGateConfig>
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

function safeFormatNano(nano: string | null | undefined, asset = 'GRAM'): string | null {
  if (!nano || !isValidNanoString(nano)) return null
  return formatGram(nano, { includeAsset: true, asset })
}

function safeFormatNanoNumber(nano: string | null | undefined): string | null {
  if (!nano || !isValidNanoString(nano)) return null
  return formatGram(nano)
}

function truncateLine(text: string, maxChars = 28): string {
  const ascii = toAsciiSafe(text).replace(/\s+/g, ' ').trim()
  if (ascii.length <= maxChars) return ascii
  if (maxChars <= 3) return ascii.slice(0, maxChars)
  return `${ascii.slice(0, maxChars - 3)}...`
}

function formatCountdown(expiresAtIso: string, referenceNowMs: number): string {
  const expiresMs = Date.parse(expiresAtIso)
  if (!Number.isFinite(expiresMs)) return 'Active'
  const remainingSec = Math.max(0, Math.floor((expiresMs - referenceNowMs) / 1000))
  if (remainingSec === 0) return 'Expiring'
  const mins = Math.floor(remainingSec / 60)
  const secs = remainingSec % 60
  return `${mins}:${secs.toString().padStart(2, '0')} left`
}

function pluralSales(count: number): string {
  return count === 1 ? '1 sale' : `${count} sales`
}

function formatCustomerAndRef(customer: string | null, ref: string | null): string[] {
  const handle = customer ? `@${toAsciiSafe(customer.replace(/^@+/, ''))}` : null
  const safeRef = ref ? toAsciiSafe(ref) : null
  if (handle && safeRef) {
    const combined = `${handle} | ${safeRef}`
    // Never truncate an extended/full code ambiguously; wrap to a second line instead.
    if (combined.length <= 28) {
      return [combined]
    }
    return [truncateLine(handle, 28), safeRef]
  }
  if (safeRef) return [safeRef]
  if (handle) return [truncateLine(handle, 28)]
  return ['No order ref']
}

function problemKindShortLabel(kind: string): string {
  switch (kind) {
    case 'late':
      return 'Late'
    case 'after_paid':
      return 'After paid'
    case 'unknown_code':
      return 'Unknown code'
    case 'invalid_comment':
      return 'Bad comment'
    case 'predates_order':
      return 'Predates'
    default:
      return truncateLine(kind.replace(/_/g, ' '), 14)
  }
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
      remainingNano: null,
      message: transientError.message,
      observedAt: snapshot.server_time,
    })
  }

  for (const order of openOrders) {
    if (order.status === 'underpaid') {
      const ref = displayRefForCode(order.code, displayRefs, order.display_ref)
      pushUnique({
        key: `underpaid:${order.code}:${order.received_nano}`,
        kind: 'underpaid',
        dismissible: true,
        fullCode: order.code,
        displayRef: ref,
        customer: order.customer,
        amountNano: order.amount_nano,
        remainingNano: order.remaining_nano,
        message: 'Requesting remainder',
        observedAt: snapshot.server_time,
      })
    }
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
        remainingNano: order.remaining_nano,
        message: order.telegram_error,
        observedAt: snapshot.server_time,
      })
    }
  }

  return list
}

export function formatLensScreen(
  state: Omit<TillFlowState, 'lensText'>,
  referenceNowMs: number,
): string {
  const { screen, snapshot, openOrders, displayRefs, draft, voice, paidView, activeProblems } =
    state

  if (screen === 'OFFLINE') {
    if (state.connection === 'unpaired') {
      return ['Till | Not paired', 'Pair in companion app', 'Waiting for session'].join('\n')
    }
    if (state.connection === 'auth_error') {
      return ['Session expired', 'Re-pair in companion app', 'New charges paused'].join('\n')
    }
    if (state.connection === 'origin_error') {
      return ['Origin blocked (4403)', 'Check backend allowlist', 'New charges paused'].join('\n')
    }
    if (state.connection === 'connecting') {
      return ['Till | Connecting...', 'Connecting to backend', 'New charges paused'].join('\n')
    }
    if (state.connection === 'authenticating') {
      return ['Till | Connecting...', 'Authenticating session', 'New charges paused'].join('\n')
    }
    if (state.connection === 'authenticated' && snapshot?.watcher.status === 'catching_up') {
      const staleSummary = snapshot
        ? `Stale: ${pluralSales(snapshot.today.count)} | ${formatGram(snapshot.today.total_nano, { includeAsset: true })}`
        : 'Waiting for watcher'
      return ['Catching up...', 'New charges paused', truncateLine(staleSummary, 28)].join('\n')
    }
    const staleDetail = snapshot
      ? openOrders.length > 0
        ? `Stale: ${openOrders.length} open`
        : `Stale: ${pluralSales(snapshot.today.count)} | ${formatGram(snapshot.today.total_nano, { includeAsset: true })}`
      : 'No cached state'
    return ['Offline | retrying', 'New charges paused', truncateLine(staleDetail, 28)].join('\n')
  }

  if (screen === 'LISTENING' && voice) {
    if (voice.phase === 'starting') {
      return [
        voice.requestedSimulation ? 'Starting voice (SIM)...' : 'Starting mic...',
        'Wait for listening ACK',
        'Double-tap: exit',
      ].join('\n')
    }
    if (voice.phase === 'stopping' || voice.phase === 'processing') {
      const line1 = voice.phase === 'processing' ? 'Parsing...' : 'Finishing...'
      const line2 = voice.transcriptText
        ? truncateLine(`"${voice.transcriptText}"`, 28)
        : 'Processing voice'
      const line3 = voice.simulation ? 'Voice:SIM | Please wait' : 'Voice:LIVE | Please wait'
      return [line1, line2, line3].join('\n')
    }
    const line1 = voice.simulation ? 'Listening (SIM)...' : 'Listening...'
    const line2 = voice.transcriptText
      ? truncateLine(`"${voice.transcriptText}"`, 28)
      : voice.simulation
        ? 'Simulated voice ready'
        : 'Speak charge...'
    return [line1, line2, 'Tap: stop & parse'].join('\n')
  }

  if (screen === 'CONFIRM' && draft) {
    const amountLabel = safeFormatNano(draft.amount_nano, draft.asset) ?? `${draft.amount_nano} ${draft.asset}`
    const customerHandle = `@${toAsciiSafe(draft.customer.replace(/^@+/, ''))}`
    const line1 = truncateLine(`${amountLabel} -> ${customerHandle}`, 28)
    const line2 = state.confirmInFlight
      ? state.confirmTimedOut
        ? 'Tap: retry send'
        : 'Sending...'
      : state.confirmTimedOut || state.confirmAttempts > 0
        ? 'Tap: retry send'
        : 'Tap: send'
    const payTag =
      state.paymentMode === 'mock'
        ? 'Pay:MOCK'
        : state.paymentMode === 'testnet-demo'
          ? 'Pay:TESTNET'
          : null
    const inputTag =
      draft.simulation === true
        ? 'Voice:SIM'
        : draft.simulation === false
          ? 'Voice:LIVE'
          : 'M2 default'
    const line3 = payTag
      ? truncateLine(`${payTag} | ${inputTag}`, 28)
      : draft.simulation === true
        ? 'Voice:SIM | Double-tap: exit'
        : 'Double-tap: exit'
    return [line1, line2, line3].join('\n')
  }

  if (screen === 'PAID' && paidView) {
    const order = paidView.order
    const ref = displayRefForCode(order.code, displayRefs, order.display_ref) ?? order.code
    const amountLabel = safeFormatNano(order.amount_nano) ?? `${order.amount_nano} nano`
    const customerHandle = `@${toAsciiSafe(order.customer.replace(/^@+/, ''))}`
    const hasExtra = isValidNanoString(order.extra_nano) && isPositiveNano(order.extra_nano)
    const extraLabel = hasExtra ? `Extra +${formatGram(order.extra_nano)} GRAM` : null

    const headerPrefix = paidView.isCelebration ? 'PAID' : 'PAID settled'
    const headerCombined = `${headerPrefix} | ${ref}`
    const headerLines =
      headerCombined.length <= 28 ? [headerCombined] : [headerPrefix, toAsciiSafe(ref)]

    const line2 = truncateLine(`${amountLabel} | ${customerHandle}`, 28)
    let line3: string
    if (paidView.isCelebration) {
      if (extraLabel) {
        line3 = truncateLine(extraLabel, 28)
      } else if (snapshot) {
        line3 = truncateLine(
          `Today: ${snapshot.today.count} | ${formatGram(snapshot.today.total_nano, { includeAsset: true })}`,
          28,
        )
      } else {
        line3 = 'Settled'
      }
    } else {
      line3 = extraLabel
        ? truncateLine(`Extra +${formatGram(order.extra_nano)} | Tap: ok`, 28)
        : 'Already paid | Tap: ok'
    }

    return [...headerLines, line2, line3].join('\n')
  }

  if (screen === 'PROBLEM' && activeProblems.length > 0) {
    const selected =
      activeProblems.find(p => p.key === state.selectedProblemKey) ?? activeProblems[0]
    const moreSuffix = activeProblems.length > 1 ? ` | +${activeProblems.length - 1} more` : ''

    if (selected.kind === 'watcher_error') {
      return ['Watcher error', 'New charges paused', 'Check backend status'].join('\n')
    }

    if (selected.kind === 'voice_error') {
      return [
        'Voice error',
        truncateLine(selected.message ?? 'Repeat charge', 28),
        truncateLine(`Tap: ok to repeat${moreSuffix}`, 28),
      ].join('\n')
    }

    if (selected.kind === 'server_error') {
      return [
        'Error',
        truncateLine(selected.message ?? 'Request failed', 28),
        truncateLine(`Tap: dismiss${moreSuffix}`, 28),
      ].join('\n')
    }

    if (selected.kind === 'underpaid') {
      const shortLabel = safeFormatNano(selected.remainingNano) ?? 'partial'
      const line1 = truncateLine(`Short ${shortLabel}`, 28)
      const refLines = formatCustomerAndRef(selected.customer, selected.displayRef)
      const line3 =
        activeProblems.length > 1
          ? truncateLine(`Remainder${moreSuffix}`, 28)
          : 'Requesting remainder'
      return [line1, ...refLines, line3].join('\n')
    }

    if (selected.kind === 'partial_closed') {
      const received = safeFormatNanoNumber(selected.amountNano)
      const line1 = truncateLine(
        received ? `Closed partial | ${received}` : 'Closed partial funds',
        28,
      )
      const refLines = formatCustomerAndRef(selected.customer, selected.displayRef)
      const line3 = truncateLine(`Needs review${moreSuffix}`, 28)
      return [line1, ...refLines, line3].join('\n')
    }

    if (selected.kind === 'delivery_error') {
      const ref = selected.displayRef ?? 'Order'
      const line1 = 'Telegram delivery error'
      const refLine = `${ref} | retrying`
      const middleLines = refLine.length <= 28 ? [refLine] : [ref, 'Retrying delivery']
      const line3 = truncateLine(`Tap: hide${moreSuffix}`, 28)
      return [line1, ...middleLines, line3].join('\n')
    }

    // Unallocated / unmatched payment problems (`late`, `after_paid`, `unknown_code`, `invalid_comment`, `predates_order`)
    const amountShort = safeFormatNanoNumber(selected.amountNano)
    const kindLabel = problemKindShortLabel(selected.kind)
    const line1 = truncateLine(
      amountShort ? `${kindLabel} | ${amountShort} GRAM` : `Unmatched: ${kindLabel}`,
      28,
    )
    const middleLines = selected.displayRef ? [toAsciiSafe(selected.displayRef)] : ['No valid code']
    const line3 = truncateLine(`Tap: hide${moreSuffix}`, 28)
    return [line1, ...middleLines, line3].join('\n')
  }

  if (screen === 'WAITING' && openOrders.length > 0) {
    const selected =
      openOrders.find(order => order.code === state.selectedOrderCode) ?? openOrders[0]
    const ref = displayRefForCode(selected.code, displayRefs, selected.display_ref) ?? selected.code
    const line1 =
      selected.status === 'underpaid'
        ? truncateLine(`Partial | ${safeFormatNanoNumber(selected.remaining_nano) ?? '?'} left`, 28)
        : truncateLine(`Waiting | ${safeFormatNano(selected.amount_nano) ?? '?'}`, 28)

    const middleLines = formatCustomerAndRef(selected.customer, ref)
    const countdown = formatCountdown(selected.expires_at, referenceNowMs)
    const moreText = openOrders.length > 1 ? ` | +${openOrders.length - 1} more` : ''
    const line3 = truncateLine(`${countdown}${moreText}`, 28)
    return [line1, ...middleLines, line3].join('\n')
  }

  // IDLE
  const modeTag =
    state.paymentMode === 'mock'
      ? '[MOCK]'
      : state.paymentMode === 'testnet-demo'
        ? '[TESTNET]'
        : ''
  let line1: string
  if (snapshot?.seller_name) {
    const sellerPrefix = `Till | ${toAsciiSafe(snapshot.seller_name)}`
    if (modeTag) {
      const maxPrefix = Math.max(4, 28 - modeTag.length - 1)
      line1 = `${truncateLine(sellerPrefix, maxPrefix)} ${modeTag}`
    } else {
      line1 = truncateLine(sellerPrefix, 28)
    }
  } else if (modeTag) {
    line1 = `Till ${modeTag}`
  } else {
    line1 = 'Till'
  }
  const line2 =
    state.inputMode === 'voice_simulation'
      ? 'Tap to speak (SIM)'
      : state.inputMode === 'voice_native'
        ? 'Tap to speak'
        : state.prepareInFlight
          ? 'Preparing charge...'
          : 'Tap to charge'
  const todayLine = snapshot
    ? `Today: ${pluralSales(snapshot.today.count)} | ${formatGram(snapshot.today.total_nano, { includeAsset: true })}`
    : 'Today: 0 sales | 0 GRAM'
  return [line1, line2, truncateLine(todayLine, 28)].join('\n')
}

export class TillFlowStore {
  private readonly sendCommand: (command: ClientCommandMessage) => boolean
  private readonly sendBinaryAudio: (pcm: Uint8Array) => boolean
  private readonly onChange?: (state: TillFlowState) => void
  private readonly now: () => number
  private readonly scheduler: TimerScheduler
  private readonly celebrationDurationMs: number
  private readonly confirmRetryTimeoutMs: number
  private readonly maxVoiceDurationMs: number
  private readonly voiceSilenceStopMs: number

  private connection: ConnectionState = 'unpaired'
  private connectionMessage: string | null = null
  private reconnectAttempt = 0
  private reconnectDelayMs: number | null = null
  private snapshot: SnapshotMessage | null = null
  private hydratedOnCurrentConnection = false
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
  private paidView: PaidViewState | null = null
  private celebratedPaidCodes = new Set<string>()
  private previousOpenOrderCodes = new Set<string>()
  private previousTerminalPaidCodes = new Set<string>()
  private dismissedProblemKeys = new Set<string>()
  private selectedProblemKey: string | null = null
  private transientError: { id: string; message: string } | null = null
  private voiceError: { id: string; message: string } | null = null
  private transientErrorSeq = 0
  private serverClockOffsetMs = 0
  private lastEventLabel = 'init'
  private exited = false

  private celebrationTimer: ReturnType<typeof setTimeout> | null = null
  private confirmRetryTimer: ReturnType<typeof setTimeout> | null = null
  private voiceMaxDurationTimer: ReturnType<typeof setTimeout> | null = null
  private voiceSilenceTimer: ReturnType<typeof setTimeout> | null = null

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
    this.confirmRetryTimeoutMs = options.confirmRetryTimeoutMs ?? DEFAULT_CONFIRM_RETRY_TIMEOUT_MS
    this.maxVoiceDurationMs = options.maxVoiceDurationMs ?? DEFAULT_MAX_VOICE_DURATION_MS
    this.voiceSilenceStopMs = options.voiceSilenceStopMs ?? DEFAULT_VOICE_SILENCE_STOP_MS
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
    const baseState: Omit<TillFlowState, 'lensText'> = {
      connection: this.connection,
      connectionMessage: this.connectionMessage,
      reconnectAttempt: this.reconnectAttempt,
      reconnectDelayMs: this.reconnectDelayMs,
      snapshot: this.snapshot,
      paymentMode: derivePaymentMode(this.snapshot),
      backendVoiceCapability: deriveBackendVoiceCapability(this.snapshot),
      stale,
      hydratedOnCurrentConnection: this.hydratedOnCurrentConnection,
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
      lastVoiceMetrics: this.lastVoiceMetrics
        ? {
            ...this.lastVoiceMetrics,
            metrics: { ...this.lastVoiceMetrics.metrics },
          }
        : null,
      paidView: this.paidView ? { ...this.paidView } : null,
      allProblems,
      activeProblems,
      selectedProblemKey: this.selectedProblemKey,
      dismissedProblemKeys: new Set(this.dismissedProblemKeys),
      screen,
      lastEventLabel: this.lastEventLabel,
      exited: this.exited,
    }

    const referenceNowMs = this.now() + this.serverClockOffsetMs
    return {
      ...baseState,
      lensText: formatLensScreen(baseState, referenceNowMs),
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
    this.paidView = null
    this.lastEventLabel = 'unpaired'
    this.emit()
  }

  setConnecting(): void {
    this.connection = this.snapshot ? 'offline' : 'connecting'
    this.connectionMessage = this.snapshot ? 'Offline; reconnecting...' : 'Connecting...'
    this.hydratedOnCurrentConnection = false
    this.lastEventLabel = 'ws:connecting'
    this.emit()
  }

  setAuthenticating(): void {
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

    if (isFirstOnConnection || !this.hydratedOnCurrentConnection) {
      // Fresh connection / reconnect hydration: NEVER replay 4s PAID celebration.
      this.abortVoiceSession('hydrated', false)
      this.clearCelebrationTimer()
      this.paidView = null
      this.discardLocalDraftOnly()
      this.voiceError = null
      this.lastAcceptedVoiceId = null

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
      let newlyCreatedCode: string | null = null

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
      const newlyPaid = terminalPaidOrders.find(
        order =>
          !this.celebratedPaidCodes.has(order.code) &&
          (!this.previousTerminalPaidCodes.has(order.code) ||
            this.previousOpenOrderCodes.has(order.code) ||
            order.code === newlyCreatedCode),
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
      this.selectedOrderCode = sortedOpen[0]?.code ?? null
    }

    this.previousOpenOrderCodes = openCodes
    this.previousTerminalPaidCodes = new Set(terminalPaidOrders.map(o => o.code))

    // If watcher is no longer healthy, stop active voice capture and drop unconfirmed draft.
    if (snapshot.watcher.status !== 'healthy') {
      if (this.voice !== null) {
        this.abortVoiceSession('watcher_unhealthy', false)
      }
      if (this.draft !== null) {
        this.discardLocalDraftOnly()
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
      this.voice.nativeMicActive = true
      this.nativeAudioHooks?.startCapture(message.voice_id)
    }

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

    this.lastVoiceMetrics = {
      voiceId: message.voice_id,
      simulation: message.simulation,
      metrics: { ...message.metrics },
    }
    this.lastEventLabel = `voice:metrics(${message.voice_id})`
    this.emit()
  }

  /**
   * Streams raw PCM audio frames ONLY between `listening` ACK and `listen_stop`.
   * Enforces s16le even alignment, <= 64,000 bytes/frame, <= 960,000 total bytes,
   * and 1.5s PCM silence-after-speech automatic capture stop.
   */
  sendVoiceAudioFrame(
    pcm: Uint8Array,
    options?: { source?: 'simulated' | 'native' },
  ): SendVoiceAudioResult {
    if (!this.voice || this.voice.phase !== 'listening' || !this.voice.voiceId) {
      return {
        sentBytes: 0,
        framesSent: 0,
        stopped: false,
        rejectedReason: 'Cannot send PCM audio outside active listening ACK state',
      }
    }
    if (options?.source === 'native' && this.voice.requestedSimulation) {
      return {
        sentBytes: 0,
        framesSent: 0,
        stopped: false,
        rejectedReason: 'Native audio frames are ignored during simulated voice preview',
      }
    }

    const remainingBytes = MAX_AUDIO_BYTES - this.voice.audioBytesSent
    const split = splitAlignedPcmFrames(pcm, remainingBytes)
    if (!split.ok) {
      const reason = split.error ?? 'Invalid PCM audio frame'
      this.abortVoiceSession('unaligned_pcm', this.connection === 'authenticated')
      this.setVoiceError(reason)
      this.lastEventLabel = 'voice:error(unaligned_pcm)'
      this.emit()
      return {
        sentBytes: 0,
        framesSent: 0,
        stopped: true,
        rejectedReason: reason,
      }
    }

    let sentBytes = 0
    let framesSent = 0
    let hadSpeech = false
    for (const frame of split.frames) {
      const ok = this.sendBinaryAudio(frame)
      if (!ok) {
        this.abortVoiceSession('binary_send_failed', false)
        this.setVoiceError('Audio send failed; repeat charge')
        this.lastEventLabel = 'voice:error(binary_send_failed)'
        this.emit()
        return {
          sentBytes,
          framesSent,
          stopped: true,
          rejectedReason: 'WebSocket binary audio send failed',
        }
      }
      sentBytes += frame.byteLength
      framesSent += 1
      this.voice.audioBytesSent += frame.byteLength
      this.voice.audioFramesSent += 1
      if (pcmHasSpeechEnergy(frame)) {
        hadSpeech = true
      }
    }

    let stopped = false
    if (sentBytes > 0) {
      if (hadSpeech) {
        this.voice.speechDetected = true
        this.voice.silenceAccumulatedMs = 0
        this.scheduleVoiceSilenceTimer(this.voice.voiceId)
      } else if (this.voice.speechDetected) {
        this.voice.silenceAccumulatedMs += pcmByteLengthToDurationMs(sentBytes)
        if (this.voice.silenceAccumulatedMs >= this.voiceSilenceStopMs) {
          this.stopListeningInternal('silence_pcm')
          stopped = true
        }
      }
    }

    if (!stopped && (this.voice.audioBytesSent >= MAX_AUDIO_BYTES || split.limitReached)) {
      this.stopListeningInternal('max_bytes')
      stopped = true
    }

    if (!stopped && framesSent > 0) {
      this.lastEventLabel = `voice:pcm(${this.voice.audioBytesSent}B)`
      this.emit()
    }

    return { sentBytes, framesSent, stopped }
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
      this.abortVoiceSession('server_voice_error', false)
      this.setVoiceError(msg)
      this.lastEventLabel = `voice_error:${toAsciiSafe(msg)}`
      this.emit()
      return
    }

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
    if (this.exited) return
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
    if (this.exited) return
    const state = this.getState()

    if (state.screen === 'WAITING' && this.openOrders.length > 1) {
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
    if (!this.draft || !this.isHealthyForNewCharge()) return false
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
   * Explicit helper to re-show locally dismissed problems (proving local dismissal never deletes ledger evidence).
   */
  restoreDismissedProblems(): void {
    this.dismissedProblemKeys.clear()
    this.lastEventLabel = 'problems:restored'
    this.emit()
  }

  /**
   * Explicit helper to select an open order by full code (used by preview/companion UI).
   */
  selectOrderByFullCode(fullCode: string): void {
    if (this.openOrders.some(o => o.code === fullCode)) {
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
    if (this.openOrders.length > 0 && !this.exited) {
      this.emit()
    }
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
  }): void {
    // New listen replaces any prior unconfirmed draft or voice error.
    this.discardLocalDraftOnly()
    this.voiceError = null
    this.lastAcceptedVoiceId = null

    const cmd: ListenStartCommand = {
      type: 'listen_start',
      simulation: params.simulation,
      audio_format: { ...CANDIDATE_AUDIO_FORMAT },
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
    this.emit()
  }

  private stopListeningInternal(reason: string): void {
    if (!this.voice || this.voice.phase !== 'listening') return
    this.stopNativeCaptureIfActive(reason)
    this.clearVoiceTimers()
    const sent = this.sendCommand({ type: 'listen_stop' })
    if (sent) {
      this.voice.phase = 'stopping'
      this.lastEventLabel = `listen_stop:${reason}`
    } else {
      this.voice = null
      this.lastEventLabel = 'listen_stop:blocked(not_authenticated)'
    }
    this.emit()
  }

  private abortVoiceSession(reason: string, notifyServer: boolean): void {
    const hadVoice = this.voice !== null
    this.stopNativeCaptureIfActive(reason)
    this.clearVoiceTimers()
    this.voice = null
    if (hadVoice && notifyServer && this.connection === 'authenticated') {
      this.sendCommand({ type: 'discard_draft' })
    }
  }

  private stopNativeCaptureIfActive(reason: string): void {
    if (this.voice?.nativeMicActive) {
      this.voice.nativeMicActive = false
      this.nativeAudioHooks?.stopCapture(reason)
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
    const expiresAtMs = this.now() + this.celebrationDurationMs
    this.paidView = {
      order,
      isCelebration: true,
      expiresAtMs,
    }
    this.celebrationTimer = this.scheduler.setTimeout(() => {
      this.celebrationTimer = null
      if (this.paidView?.isCelebration && this.paidView.order.code === order.code) {
        this.paidView = null
        this.lastEventLabel = `paid_celebration_end:${order.code}`
        this.emit()
      }
    }, this.celebrationDurationMs)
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

  private scheduleVoiceMaxDurationTimer(voiceId: string): void {
    this.clearVoiceMaxDurationTimer()
    this.voiceMaxDurationTimer = this.scheduler.setTimeout(() => {
      this.voiceMaxDurationTimer = null
      if (this.voice?.phase === 'listening' && this.voice.voiceId === voiceId) {
        this.stopListeningInternal('max_duration')
      }
    }, this.maxVoiceDurationMs)
  }

  private scheduleVoiceSilenceTimer(voiceId: string): void {
    this.clearVoiceSilenceTimer()
    this.voiceSilenceTimer = this.scheduler.setTimeout(() => {
      this.voiceSilenceTimer = null
      if (
        this.voice?.phase === 'listening' &&
        this.voice.voiceId === voiceId &&
        this.voice.speechDetected
      ) {
        this.stopListeningInternal('silence_timeout')
      }
    }, this.voiceSilenceStopMs)
  }

  private discardLocalDraftOnly(): void {
    this.clearConfirmRetryTimer()
    this.draft = null
    this.prepareInFlight = false
    this.confirmInFlight = false
    this.confirmTimedOut = false
    this.confirmAttempts = 0
    this.knownOrderCodesAtDraft.clear()
  }

  private clearCelebrationTimer(): void {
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

  private clearVoiceSilenceTimer(): void {
    if (this.voiceSilenceTimer !== null) {
      this.scheduler.clearTimeout(this.voiceSilenceTimer)
      this.voiceSilenceTimer = null
    }
  }

  private clearVoiceTimers(): void {
    this.clearVoiceMaxDurationTimer()
    this.clearVoiceSilenceTimer()
  }

  private clearTimers(): void {
    this.clearCelebrationTimer()
    this.clearConfirmRetryTimer()
    this.clearVoiceTimers()
  }

  private emit(): void {
    this.onChange?.(this.getState())
  }
}
