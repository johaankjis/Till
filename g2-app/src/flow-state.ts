/**
 * Till Milestone 2 G2 frontend state machine and ASCII-safe lens screen formatter.
 *
 * Implements the thin hardcoded charge flow (no voice/STT, no long-press/menu bindings):
 * - OFFLINE: unpaired, connecting, disconnected/retrying (stale data visibly marked), watcher catching_up
 * - IDLE: tap sends `prepare_charge` (when authenticated & watcher healthy)
 * - CONFIRM: shows exact formatted amount/customer (e.g. `0.5 GRAM -> @alex`); tap sends `confirm` with `draft_id` (one-shot + same-draft retry)
 * - WAITING: pending/underpaid open orders with full-code selection, collision-safe suffix display, wrap scroll
 * - PAID: 4-second celebration ONLY for newly observed transitions after hydration; static recognizable settled view on reconnect
 * - PROBLEM: partial (`underpaid` / `partial_closed`), unmatched payments, Telegram `delivery_error`, `watcher_error`, server errors
 */

import { computeDisplayRefs, displayRefForCode, toAsciiSafe } from './codes'
import { formatGram, isPositiveNano, isValidNanoString } from './money'
import type {
  ClientCommandMessage,
  ConfirmDraftMessage,
  FrontendScreen,
  OrderSnapshot,
  ProblemSnapshot,
  ResolvedProblem,
  ServerErrorMessage,
  SnapshotMessage,
} from './types'
import type { TimerScheduler } from './ws-client'

export const DEFAULT_CELEBRATION_DURATION_MS = 4000
export const DEFAULT_CONFIRM_RETRY_TIMEOUT_MS = 5000

export type ConnectionState =
  | 'unpaired'
  | 'connecting'
  | 'authenticating'
  | 'authenticated'
  | 'offline'
  | 'auth_error'

export interface PaidViewState {
  order: OrderSnapshot
  isCelebration: boolean
  expiresAtMs: number | null
}

export interface TillFlowState {
  connection: ConnectionState
  connectionMessage: string | null
  snapshot: SnapshotMessage | null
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
  onChange?: (state: TillFlowState) => void
  now?: () => number
  scheduler?: TimerScheduler
  celebrationDurationMs?: number
  confirmRetryTimeoutMs?: number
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
  const { screen, snapshot, openOrders, displayRefs, draft, paidView, activeProblems } = state

  if (screen === 'OFFLINE') {
    if (state.connection === 'unpaired') {
      return ['Till | Not paired', 'Pair in companion app', 'Waiting for session'].join('\n')
    }
    if (state.connection === 'auth_error') {
      return ['Session expired', 'Re-pair in companion app', 'New charges paused'].join('\n')
    }
    if (state.connection === 'connecting' || state.connection === 'authenticating') {
      return ['Till | Connecting...', 'Authenticating session', 'New charges paused'].join('\n')
    }
    if (state.connection === 'authenticated' && snapshot?.watcher.status === 'catching_up') {
      const staleSummary = snapshot
        ? `Stale: ${pluralSales(snapshot.today.count)} | ${formatGram(snapshot.today.total_nano)}`
        : 'Waiting for watcher'
      return ['Catching up...', 'New charges paused', truncateLine(staleSummary, 28)].join('\n')
    }
    const staleDetail = snapshot
      ? openOrders.length > 0
        ? `Stale: ${openOrders.length} open`
        : `Stale: ${pluralSales(snapshot.today.count)} | ${formatGram(snapshot.today.total_nano)}`
      : 'No cached state'
    return ['Offline | retrying', 'New charges paused', truncateLine(staleDetail, 28)].join('\n')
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
    const line3 = snapshot?.simulation ? 'SIMULATION | Mock mode' : 'Double-tap: exit'
    return [line1, line2, line3].join('\n')
  }

  if (screen === 'PROBLEM' && activeProblems.length > 0) {
    const selected =
      activeProblems.find(p => p.key === state.selectedProblemKey) ?? activeProblems[0]
    const moreSuffix = activeProblems.length > 1 ? ` | +${activeProblems.length - 1} more` : ''

    if (selected.kind === 'watcher_error') {
      return ['Watcher error', 'New charges paused', 'Check backend status'].join('\n')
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
    const middleLines = selected.displayRef
      ? selected.displayRef.length <= 28
        ? [selected.displayRef]
        : [selected.displayRef]
      : ['No valid code']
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
  const titleBase = snapshot?.seller_name
    ? `Till | ${toAsciiSafe(snapshot.seller_name)}`
    : snapshot?.simulation
      ? 'Till | Demo (MOCK)'
      : 'Till'
  const line1 = truncateLine(titleBase, 28)
  const line2 = state.prepareInFlight ? 'Preparing charge...' : 'Tap to charge'
  const todayLine = snapshot
    ? `Today: ${pluralSales(snapshot.today.count)} | ${formatGram(snapshot.today.total_nano, { includeAsset: true })}`
    : 'Today: 0 sales | 0 GRAM'
  return [line1, line2, truncateLine(todayLine, 28)].join('\n')
}

export class TillFlowStore {
  private readonly sendCommand: (command: ClientCommandMessage) => boolean
  private readonly onChange?: (state: TillFlowState) => void
  private readonly now: () => number
  private readonly scheduler: TimerScheduler
  private readonly celebrationDurationMs: number
  private readonly confirmRetryTimeoutMs: number

  private connection: ConnectionState = 'unpaired'
  private connectionMessage: string | null = null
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
  private paidView: PaidViewState | null = null
  private celebratedPaidCodes = new Set<string>()
  private previousOpenOrderCodes = new Set<string>()
  private previousTerminalPaidCodes = new Set<string>()
  private dismissedProblemKeys = new Set<string>()
  private selectedProblemKey: string | null = null
  private transientError: { id: string; message: string } | null = null
  private transientErrorSeq = 0
  private serverClockOffsetMs = 0
  private lastEventLabel = 'init'
  private exited = false

  private celebrationTimer: ReturnType<typeof setTimeout> | null = null
  private confirmRetryTimer: ReturnType<typeof setTimeout> | null = null

  constructor(options: TillFlowOptions) {
    this.sendCommand = options.sendCommand
    this.onChange = options.onChange
    this.now = options.now ?? (() => Date.now())
    this.scheduler = options.scheduler ?? {
      setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
      clearTimeout: handle => globalThis.clearTimeout(handle),
    }
    this.celebrationDurationMs = options.celebrationDurationMs ?? DEFAULT_CELEBRATION_DURATION_MS
    this.confirmRetryTimeoutMs = options.confirmRetryTimeoutMs ?? DEFAULT_CONFIRM_RETRY_TIMEOUT_MS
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
      snapshot: this.snapshot,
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

  setUnpaired(message?: string): void {
    this.clearTimers()
    this.connection = 'unpaired'
    this.connectionMessage = message ?? null
    this.hydratedOnCurrentConnection = false
    this.discardLocalDraftOnly()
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
   * - Enters OFFLINE while keeping last-known snapshot visibly stale.
   * - Discards any unconfirmed draft and clears active celebration replay.
   * - Preserves `selectedOrderCode` (full code) for post-reconnect hydration.
   */
  handleDisconnected(reason: string): void {
    this.clearTimers()
    this.connection = 'offline'
    this.connectionMessage = reason || 'Offline; retrying'
    this.hydratedOnCurrentConnection = false
    this.discardLocalDraftOnly()
    this.paidView = null
    this.lastEventLabel = 'ws:disconnected'
    this.emit()
  }

  handleAuthRejected(reason: string): void {
    this.clearTimers()
    this.connection = 'auth_error'
    this.connectionMessage = reason || 'Session expired; re-pair required'
    this.hydratedOnCurrentConnection = false
    this.discardLocalDraftOnly()
    this.paidView = null
    this.lastEventLabel = 'ws:auth_rejected'
    this.emit()
  }

  /**
   * Applies an authoritative server snapshot.
   * - First snapshot on any connection (`isFirstOnConnection === true`) hydrates state WITHOUT
   *   triggering/replaying a 4-second PAID celebration. If the preserved `selectedOrderCode`
   *   settled to `paid` while offline, surfaces a static recognizable `PAID` settled view.
   * - Subsequent snapshots on the same connection trigger a 4-second `PAID` celebration ONLY
   *   for newly observed `paid` transitions.
   */
  applySnapshot(snapshot: SnapshotMessage, isFirstOnConnection: boolean): void {
    this.connection = 'authenticated'
    this.connectionMessage = null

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
      this.clearCelebrationTimer()
      this.paidView = null
      this.discardLocalDraftOnly()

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
        this.startPaidCelebration(newlyPaid)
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

    // If watcher is no longer healthy, drop unconfirmed draft so seller cannot confirm blindly.
    if (snapshot.watcher.status !== 'healthy' && this.draft) {
      this.discardLocalDraftOnly()
    }

    this.emit()
  }

  handleConfirmDraft(draft: ConfirmDraftMessage): void {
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

    if (state.screen === 'PAID') {
      this.clearCelebrationTimer()
      this.paidView = null
      this.lastEventLabel = 'tap:dismiss_paid'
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
   * Called on root double-tap BEFORE `bridge.shutDownPageContainer(1)`.
   * Discards only transient unconfirmed draft; NEVER cancels persisted backend orders.
   */
  handleDoubleTapExit(): void {
    const hadUnconfirmedDraft = this.draft !== null || this.prepareInFlight
    if (hadUnconfirmedDraft && this.connection === 'authenticated') {
      this.sendCommand({ type: 'discard_draft' })
    }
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
    this.clearTimers()
    this.discardLocalDraftOnly()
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
    this.clearTimers()
  }

  private deriveScreen(activeProblems: readonly ResolvedProblem[]): FrontendScreen {
    if (
      this.connection !== 'authenticated' ||
      this.snapshot === null ||
      this.snapshot.watcher.status === 'catching_up'
    ) {
      return 'OFFLINE'
    }
    if (this.paidView !== null) {
      return 'PAID'
    }
    if (this.draft !== null) {
      return 'CONFIRM'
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

  private clearTimers(): void {
    this.clearCelebrationTimer()
    this.clearConfirmRetryTimer()
  }

  private emit(): void {
    this.onChange?.(this.getState())
  }
}
