/**
 * M10 companion dashboard pure model (docs/77 §3.2/§3.3/§4.3).
 *
 * NO DOM: every function here maps authenticated backend data (the WS snapshot, the
 * merchant console profile) to view models, or manages the dashboard's own request
 * caches. Every monetary value is a decimal-string nano amount; sums use BigInt and
 * display uses `formatGram` (docs/77 §3.2 "Money"). Nothing is ever synthesised: when
 * data is missing the model returns explicit nulls / empty states (§2.9 honesty).
 *
 * Session isolation (§2.6): `DashboardCache` holds every new companion cache (history
 * pages, the open detail panel, the transactions filter, the customer search). It is
 * keyed by the session's merchant id; `rebindDashboardCache` returns a FRESH, EMPTY
 * cache whenever the id changes (switch merchant, logout, auth rejection, defensive
 * merchant-id reset, or any fresh pair). `orders_page` / `order_detail` replies are
 * accepted only while a request THIS dashboard itself made is outstanding, matched by
 * the echoed `before` cursor / the open code.
 */

import { formatGram, isValidNanoString } from '../money'
import type {
  CustomerRosterEntry,
  OrderDetailMessage,
  OrderExceptions,
  OrderReconciliation,
  OrderSnapshot,
  OrdersPageMessage,
  ResolvedProblem,
  SnapshotMessage,
} from '../types'
import type { ConnectionState } from '../flow-state'
import type { VoiceGate } from '../merchant-model'

// ---------------------------------------------------------------------------
// Pills (§3.2)
// ---------------------------------------------------------------------------

export type PillTone = 'success' | 'accent' | 'warning' | 'neutral' | 'danger'

export interface StatusPillView {
  readonly label: string
  readonly tone: PillTone
  /** `underpaid` only: the remaining amount to show beside the pill (nano string). */
  readonly remainingNano: string | null
}

/**
 * Backend `status` -> pill. `pending | underpaid | paid | expired | cancelled` per the
 * contract; an unknown value is shown verbatim as neutral (never mislabelled).
 */
export function statusPill(status: string, remainingNano?: string | null): StatusPillView {
  switch (status) {
    case 'paid':
      return { label: 'Paid', tone: 'success', remainingNano: null }
    case 'pending':
      return { label: 'Awaiting payment', tone: 'accent', remainingNano: null }
    case 'underpaid':
      return {
        label: 'Partial',
        tone: 'warning',
        remainingNano: remainingNano !== undefined && remainingNano !== null ? remainingNano : null,
      }
    case 'expired':
      return { label: 'Expired', tone: 'neutral', remainingNano: null }
    case 'cancelled':
      return { label: 'Cancelled', tone: 'neutral', remainingNano: null }
    default:
      return { label: status, tone: 'neutral', remainingNano: null }
  }
}

export interface EnvPillView {
  readonly label: string
  readonly tone: PillTone
}

/**
 * The ONE environment pill (§3.3), derived only from the authoritative snapshot and
 * the WS connection state. It is always visible in the app bar.
 */
export function envPill(input: {
  snapshot: Pick<SnapshotMessage, 'simulation' | 'mode'> | null
  connected: boolean
}): EnvPillView {
  const s = input.snapshot
  if (s && s.simulation === true && s.mode === 'mock') {
    return { label: 'Simulation · mock payments', tone: 'warning' }
  }
  if (s && s.mode === 'testnet-demo') {
    return { label: 'Testnet demo', tone: 'accent' }
  }
  if (!input.connected) {
    return { label: 'Offline', tone: 'neutral' }
  }
  // Connected but the snapshot does not state a payment mode (pre-M7 backend): honest.
  return { label: 'Connecting…', tone: 'neutral' }
}

export interface ConnectionHealthView {
  readonly label: string
  readonly tone: PillTone
}

/** Connection dot copy for the app bar and the Overview health card. */
export function connectionHealth(connection: ConnectionState): ConnectionHealthView {
  switch (connection) {
    case 'authenticated':
      return { label: 'Connected', tone: 'success' }
    case 'connecting':
    case 'authenticating':
      return { label: 'Connecting', tone: 'accent' }
    case 'offline':
      return { label: 'Reconnecting', tone: 'warning' }
    case 'unpaired':
      return { label: 'Not paired', tone: 'neutral' }
    case 'auth_error':
      return { label: 'Session ended', tone: 'danger' }
    case 'origin_error':
      return { label: 'Origin blocked', tone: 'danger' }
  }
}

// ---------------------------------------------------------------------------
// Money helpers (BigInt only)
// ---------------------------------------------------------------------------

/** Exact sum of decimal-string nano values; malformed entries are ignored. */
export function sumNano(values: readonly string[]): string {
  let total = 0n
  for (const value of values) {
    if (isValidNanoString(value)) total += BigInt(value)
  }
  return total.toString(10)
}

/** `true` when the value is a valid positive nano decimal string. */
export function isAwaitingStatus(status: string): boolean {
  return status === 'pending' || status === 'underpaid'
}

// ---------------------------------------------------------------------------
// Overview (§4.3)
// ---------------------------------------------------------------------------

export interface OverviewView {
  readonly hasSnapshot: boolean
  /** `today.total_nano` (nano string) or null without a snapshot — never fabricated. */
  readonly todayNano: string | null
  readonly todayGram: string | null
  readonly paidCount: number | null
  readonly awaitingCount: number
  readonly awaitingRemainingGram: string
  readonly attentionCount: number
  readonly businessDate: string | null
  readonly timezone: string | null
}

export function buildOverview(input: {
  snapshot: SnapshotMessage | null
  openOrders: readonly OrderSnapshot[]
  activeProblems: readonly ResolvedProblem[]
}): OverviewView {
  const snapshot = input.snapshot
  const remaining = sumNano(input.openOrders.map(order => order.remaining_nano))
  return {
    hasSnapshot: snapshot !== null,
    todayNano: snapshot ? snapshot.today.total_nano : null,
    todayGram:
      snapshot && isValidNanoString(snapshot.today.total_nano)
        ? formatGram(snapshot.today.total_nano, { includeAsset: true })
        : null,
    paidCount: snapshot ? snapshot.today.count : null,
    awaitingCount: input.openOrders.length,
    awaitingRemainingGram: formatGram(remaining, { includeAsset: true }),
    attentionCount: input.activeProblems.length,
    businessDate: snapshot?.business_date ?? null,
    timezone: snapshot?.timezone ?? null,
  }
}

/** Newest-first sort time for an order (terminal time preferred over creation). */
export function activityTimeMs(order: OrderSnapshot): number {
  const stamp = order.terminal_at ?? order.paid_at ?? order.cancelled_at ?? order.created_at
  const ms = Date.parse(stamp)
  return Number.isFinite(ms) ? ms : 0
}

function compareByActivity(a: OrderSnapshot, b: OrderSnapshot): number {
  const diff = activityTimeMs(b) - activityTimeMs(a)
  if (diff !== 0) return diff
  return a.code.localeCompare(b.code)
}

/**
 * Merge order lists, deduped by code; entries from EARLIER lists win over later ones
 * (callers pass the live snapshot lists first, loaded history pages last), then the
 * merged result is sorted newest first.
 */
export function mergeOrders(...lists: readonly (readonly OrderSnapshot[])[]): OrderSnapshot[] {
  const seen = new Set<string>()
  const merged: OrderSnapshot[] = []
  for (const list of lists) {
    for (const order of list) {
      if (seen.has(order.code)) continue
      seen.add(order.code)
      merged.push(order)
    }
  }
  merged.sort(compareByActivity)
  return merged
}

/** Overview "Recent activity": up to `limit` (default 6) newest orders (§4.3). */
export function recentActivity(
  openOrders: readonly OrderSnapshot[],
  terminalOrders: readonly OrderSnapshot[],
  limit = 6,
): OrderSnapshot[] {
  return mergeOrders(openOrders, terminalOrders).slice(0, limit)
}

// ---------------------------------------------------------------------------
// Transactions filters + rows (§4.3)
// ---------------------------------------------------------------------------

export type DashboardFilter = 'all' | 'awaiting' | 'paid' | 'expired' | 'cancelled' | 'attention'

export const DASHBOARD_FILTERS: readonly { id: DashboardFilter; label: string }[] = Object.freeze([
  { id: 'all', label: 'All' },
  { id: 'awaiting', label: 'Awaiting' },
  { id: 'paid', label: 'Paid' },
  { id: 'expired', label: 'Expired' },
  { id: 'cancelled', label: 'Cancelled' },
  { id: 'attention', label: 'Needs attention' },
])

export type TransactionRow =
  | { readonly kind: 'order'; readonly order: OrderSnapshot }
  | { readonly kind: 'problem'; readonly problem: ResolvedProblem }

/**
 * The transactions list rows for the active filter. Orders come from open orders,
 * today's terminal orders and the loaded history pages (merged, deduped, newest
 * first). The `attention` filter shows the backend/client problems instead (they
 * already cover every underpaid / delivery / watcher issue, so no order is duplicated).
 */
export function transactionRows(input: {
  orders: readonly OrderSnapshot[]
  problems: readonly ResolvedProblem[]
  filter: DashboardFilter
}): TransactionRow[] {
  if (input.filter === 'attention') {
    return input.problems.map(problem => ({ kind: 'problem' as const, problem }))
  }
  const orders = input.orders.filter(order => {
    switch (input.filter) {
      case 'awaiting':
        return isAwaitingStatus(order.status)
      case 'paid':
        return order.status === 'paid'
      case 'expired':
        return order.status === 'expired'
      case 'cancelled':
        return order.status === 'cancelled'
      case 'all':
        return true
    }
  })
  return orders.map(order => ({ kind: 'order' as const, order }))
}

/** Honest empty-state sentence per filter (§3.2 empty states). */
export function transactionsEmptyText(filter: DashboardFilter): string {
  switch (filter) {
    case 'all':
      return 'No transactions in this view yet.'
    case 'awaiting':
      return 'No payments awaiting.'
    case 'paid':
      return 'No paid orders in this view yet.'
    case 'expired':
      return 'No expired orders in this view yet.'
    case 'cancelled':
      return 'No cancelled orders in this view yet.'
    case 'attention':
      return 'Nothing needs attention.'
  }
}

// ---------------------------------------------------------------------------
// Customers (§4.3)
// ---------------------------------------------------------------------------

/** Case-insensitive substring search over the roster; a null roster stays null. */
export function filterCustomers(
  roster: readonly CustomerRosterEntry[] | null,
  query: string,
): CustomerRosterEntry[] | null {
  if (roster === null) return null
  const needle = query.trim().toLowerCase()
  if (needle.length === 0) return [...roster]
  return roster.filter(entry => entry.username.toLowerCase().includes(needle))
}

/**
 * Optional per-customer "today" figure, computed ONLY from terminal orders already in
 * the snapshot (status paid). Returns username -> formatted GRAM sum of `amount_nano`.
 */
export function paidTodayGramByCustomer(
  terminalOrders: readonly OrderSnapshot[],
): Map<string, string> {
  const nanoByCustomer = new Map<string, string[]>()
  for (const order of terminalOrders) {
    if (order.status !== 'paid') continue
    const list = nanoByCustomer.get(order.customer) ?? []
    list.push(order.amount_nano)
    nanoByCustomer.set(order.customer, list)
  }
  const result = new Map<string, string>()
  for (const [customer, values] of nanoByCustomer) {
    result.set(customer, formatGram(sumNano(values), { includeAsset: true }))
  }
  return result
}

// ---------------------------------------------------------------------------
// Time (§3.2 "Time")
// ---------------------------------------------------------------------------

/**
 * Formats an ISO timestamp in the merchant's business time zone. Pure and defensive:
 * an unparseable stamp or an invalid zone falls back to the raw string; never throws.
 */
export function formatTimeInZone(iso: string, timeZone: string): string {
  try {
    const date = new Date(iso)
    if (Number.isNaN(date.getTime())) return iso
    return new Intl.DateTimeFormat('en-GB', {
      timeZone,
      dateStyle: 'medium',
      timeStyle: 'short',
    }).format(date)
  } catch {
    return iso
  }
}

// ---------------------------------------------------------------------------
// Glasses view (§4.3)
// ---------------------------------------------------------------------------

export type DisplayConnectionKind = 'native_connected' | 'preview_sim' | 'native_unavailable'

/** Plain-language display connection copy (exact sentences from docs/77 §4.3). */
export function displayConnectionText(kind: DisplayConnectionKind): {
  label: string
  tone: PillTone
  explanation: string
} {
  switch (kind) {
    case 'native_connected':
      return {
        label: 'Connected through Even Hub',
        tone: 'success',
        explanation: 'The glasses display runs through the Even Hub companion bridge.',
      }
    case 'preview_sim':
      return {
        label: 'Simulated in this browser (developer mode)',
        tone: 'warning',
        explanation:
          'The lens preview is a browser SDK simulation, not a physical device or the desktop simulator.',
      }
    case 'native_unavailable':
      return {
        label: 'Not connected',
        tone: 'neutral',
        explanation:
          'Open Till from the Even Hub app to use your glasses. This browser can still manage your account.',
      }
  }
}

export type VoiceReadinessState = 'ready' | 'simulated' | 'unavailable'

export interface VoiceReadinessView {
  readonly state: VoiceReadinessState
  readonly label: string
  readonly reason: string
}

/** Voice readiness from `voiceGate()` + the developer-mode preview flag (§4.3 Glasses). */
/** Companion wording for the lens voice-gate reasons (the lens keeps its short forms). */
const VOICE_REASON_COPY: Readonly<Record<string, string>> = {
  'Backend has no voice form': 'This server does not offer voice charges.',
  'Backend voice is offline': 'Live speech recognition is not configured on the server (offline simulated voice only).',
  'Needs ?voice=sim kit flag': 'The glasses microphone is only enabled in the simulator kit.',
  'No glasses mic bridge': 'No glasses microphone connection in this browser.',
}

export function voiceReadiness(input: {
  previewMode: boolean
  gate: VoiceGate
}): VoiceReadinessView {
  const gate = { ...input.gate, reason: VOICE_REASON_COPY[input.gate.reason] ?? input.gate.reason }
  input = { ...input, gate }
  if (input.gate.configured) {
    return { state: 'ready', label: 'Voice is ready on this device', reason: 'ok' }
  }
  if (input.previewMode) {
    return {
      state: 'simulated',
      label: 'Simulated voice only (developer mode)',
      reason: input.gate.reason,
    }
  }
  return { state: 'unavailable', label: 'Voice unavailable', reason: input.gate.reason }
}

// ---------------------------------------------------------------------------
// Reconciliation label (§4.3 Transactions detail)
// ---------------------------------------------------------------------------

/** Human copy for a `get_order` reconciliation, labelled "From the payment watcher". */
export function reconciliationLabel(r: OrderReconciliation): string {
  switch (r.kind) {
    case 'standard':
      return 'Standard settlement'
    case 'delayed_confirmation':
      return `Delayed confirmation (chain ${r.chain_time}, processed ${r.processed_at})`
    case 'allocation_correction':
      return `Offline allocation correction (chain ${r.chain_time}, observed ${r.observed_at}, corrected ${r.corrected_at})`
  }
}

/**
 * M12 (docs/88 §4.B): the reconciliation caption with the optional `exceptions` (docs/88
 * §2.1). `Standard settlement` is REPLACED on an order whose late or after-paid count is
 * greater than 0 (docs/87 observation 2: it was misleading); every other provenance label
 * stays, and without `exceptions` (an older server) the M11 caption is kept verbatim.
 */
export function settlementCaption(r: OrderReconciliation, exceptions: OrderExceptions | null): string {
  const exceptional =
    exceptions !== null && exceptions.late_count + exceptions.after_paid_count > 0
  if (exceptional && r.kind === 'standard') {
    return 'From the payment watcher: exceptional payments recorded — see the payment exceptions below.'
  }
  return `From the payment watcher: ${reconciliationLabel(r)}`
}

// ---------------------------------------------------------------------------
// M12 transaction exceptions (docs/88 §2.1 + §4.B)
// ---------------------------------------------------------------------------

/** The distinct merchant-facing exception states (docs/88 §4.B). */
export type ExceptionState =
  | 'normal'
  | 'partial'
  | 'excess'
  | 'late'
  | 'after_paid'
  | 'late_and_after_paid'

function nanoGt(value: string, than: bigint): boolean {
  return isValidNanoString(value) && BigInt(value) > than
}

function nanoOf(value: string): bigint | null {
  return isValidNanoString(value) ? BigInt(value) : null
}

/** Gram text (`4 GRAM`) or `null` for a malformed amount (never a guess). */
function gramText(value: string): string | null {
  return isValidNanoString(value) ? formatGram(value, { includeAsset: true }) : null
}

/**
 * The exception state of an order, in priority order: late/after-paid money first (it
 * REPLACES the misleading normal copy), then excess, then a partial application, else a
 * normal settlement.
 */
export function exceptionState(ex: OrderExceptions): ExceptionState {
  if (ex.late_count > 0 && ex.after_paid_count > 0) return 'late_and_after_paid'
  if (ex.late_count > 0) return 'late'
  if (ex.after_paid_count > 0) return 'after_paid'
  if (nanoGt(ex.extra_nano, 0n)) return 'excess'
  const requested = nanoOf(ex.requested_nano)
  const applied = nanoOf(ex.applied_nano)
  if (requested !== null && applied !== null && applied < requested) return 'partial'
  return 'normal'
}

/** One referenced ledger row, merchant-facing (kind, amount, time, `tx_ref`; display only). */
export interface ExceptionPaymentView {
  readonly kind: string
  readonly kindLabel: string
  readonly amountNano: string
  readonly amountGram: string
  readonly time: string
  readonly txRef: string
  /** Late and after-paid rows arrived outside the sale: they need the merchant's attention. */
  readonly needsAttention: boolean
}

export interface ExceptionDetailView {
  readonly state: ExceptionState
  /** The pill tone of the exceptions block (success / warning / danger). */
  readonly tone: PillTone
  readonly title: string
  /** Neutral sentences; NEVER implies an automatic refund. */
  readonly lines: readonly string[]
  /** True when money outside the sale was received: the neutral refund note is shown. */
  readonly refundNote: boolean
  readonly requestedGram: string | null
  readonly appliedGram: string | null
  readonly extraGram: string | null
  readonly payments: readonly ExceptionPaymentView[]
  readonly truncated: boolean
  readonly attentionCount: number
}

/** The neutral refund line (docs/88 §4.B): never implies an automatic refund. */
export const REFUND_NOTE = 'Handle any refund outside Till.'

const PAYMENT_KIND_LABELS: Readonly<Record<string, string>> = {
  allocated: 'Allocated',
  late: 'Late',
  after_paid: 'After paid',
}

/**
 * The merchant-facing exceptions block for the companion detail panel (docs/88 §4.B).
 * Pure: distinct copy per state, requested/applied/extra kept separate, the payments list
 * (kind, amount, time, `tx_ref`), and the neutral refund line for money outside the sale.
 */
export function buildExceptionDetail(
  ex: OrderExceptions,
  order: Pick<OrderSnapshot, 'status'>,
  timeZone: string,
): ExceptionDetailView {
  const state = exceptionState(ex)
  const requested = gramText(ex.requested_nano)
  const applied = gramText(ex.applied_nano)
  const extra = gramText(ex.extra_nano)
  const lateGram = gramText(ex.late_nano)
  const afterGram = gramText(ex.after_paid_nano)
  const requestedNano = nanoOf(ex.requested_nano)
  const appliedNano = nanoOf(ex.applied_nano)
  const remaining =
    requestedNano !== null && appliedNano !== null && requestedNano > appliedNano
      ? formatGram((requestedNano - appliedNano).toString(10), { includeAsset: true })
      : null
  const terminal = order.status === 'expired' || order.status === 'cancelled'
  const plural = (n: number): string => (n === 1 ? '' : 's')
  const lines: string[] = []
  let refundNote = false
  switch (state) {
    case 'late':
      lines.push(
        `${ex.late_count} late payment${plural(ex.late_count)} totalling ${lateGram ?? 'an unreadable amount'} arrived after the order expired.`,
      )
      lines.push('The order stays expired.')
      refundNote = true
      break
    case 'after_paid':
      lines.push(
        `${ex.after_paid_count} payment${plural(ex.after_paid_count)} totalling ${afterGram ?? 'an unreadable amount'} arrived after the order was already paid.`,
      )
      refundNote = true
      break
    case 'late_and_after_paid':
      lines.push(
        `${ex.late_count} late payment${plural(ex.late_count)} totalling ${lateGram ?? 'an unreadable amount'} arrived after the order expired.`,
        `${ex.after_paid_count} payment${plural(ex.after_paid_count)} totalling ${afterGram ?? 'an unreadable amount'} arrived after the order was already paid.`,
      )
      lines.push('The order stays expired.')
      refundNote = true
      break
    case 'excess':
      lines.push(
        `Requested ${requested ?? '?'}; applied ${applied ?? '?'}.`,
        `${extra ?? '?'} extra was received above the requested amount.`,
      )
      refundNote = true
      break
    case 'partial':
      lines.push(`Applied ${applied ?? '?'} of the requested ${requested ?? '?'}.`)
      lines.push(
        terminal
          ? 'The order stays closed; the remainder was never received.'
          : `${remaining ?? '?'} is still due.`,
      )
      break
    case 'normal':
      lines.push(`Requested ${requested ?? '?'}; applied ${applied ?? '?'}.`, 'No exceptional payments.')
      break
  }
  const payments: ExceptionPaymentView[] = ex.payments.map(p => ({
    kind: p.kind,
    kindLabel: PAYMENT_KIND_LABELS[p.kind] ?? p.kind,
    amountNano: p.amount_nano,
    amountGram: formatGram(p.amount_nano, { includeAsset: true }),
    time: formatTimeInZone(p.chain_time, timeZone),
    txRef: p.tx_ref,
    needsAttention: p.kind === 'late' || p.kind === 'after_paid',
  }))
  return {
    state,
    tone: state === 'normal' ? 'success' : state === 'partial' ? 'warning' : state === 'excess' ? 'warning' : 'danger',
    title:
      state === 'normal'
        ? 'Settled in full'
        : state === 'partial'
          ? 'Partial payment'
          : state === 'excess'
            ? 'Overpaid'
            : state === 'late'
              ? 'Late payment after expiry'
              : state === 'after_paid'
                ? 'Payment after paid'
                : 'Late and after-paid payments',
    lines,
    refundNote,
    requestedGram: requested,
    appliedGram: applied,
    extraGram: extra,
    payments,
    truncated: ex.truncated,
    attentionCount: payments.filter(p => p.needsAttention).length,
  }
}

// ---------------------------------------------------------------------------
// Developer-mode mock payment gate (§2.8 / §4.3)
// ---------------------------------------------------------------------------

export interface MockPaymentGateInput {
  readonly previewMode: boolean
  readonly simulation: boolean
  readonly mode: string
  readonly hasSession: boolean
}

/**
 * The ONLY developer-mode addition to merchant views (§4.3): the "Simulate customer
 * payment (mock chain)" action on an awaiting order. Requires ?preview=1 AND a
 * snapshot with simulation === true AND mode === 'mock' AND an active glasses session.
 */
export function canSimulateCustomerPayment(input: MockPaymentGateInput): boolean {
  return (
    input.previewMode === true &&
    input.simulation === true &&
    input.mode === 'mock' &&
    input.hasSession === true
  )
}

/** First failing reason (for titles / tests); 'ok' when every gate passes. */
export function mockPaymentGateReason(input: MockPaymentGateInput): string {
  if (!input.previewMode) return 'Requires developer mode (?preview=1)'
  if (input.mode !== 'mock') return 'Mock transfers are disabled outside mock payment mode'
  if (!input.simulation) return 'Backend snapshot is not simulated'
  if (!input.hasSession) return 'Pair with the backend first'
  return 'ok'
}

// ---------------------------------------------------------------------------
// Dashboard history cache (list_orders pages) — §4.3 Transactions "Load earlier"
// ---------------------------------------------------------------------------

export interface DashboardHistory {
  /** Orders received from `orders_page` replies, deduped by code, arrival order. */
  readonly orders: readonly OrderSnapshot[]
  readonly nextBefore: string | null
  readonly loaded: boolean
  /** The outstanding request (`before` it was sent with); replies must echo it. */
  readonly pending: { readonly before: string | null } | null
}

export const EMPTY_DASHBOARD_HISTORY: DashboardHistory = Object.freeze({
  orders: Object.freeze([]),
  nextBefore: null,
  loaded: false,
  pending: null,
})

/** Records a just-sent `list_orders` request (or a refused one, leaving state as-is). */
export function requestDashboardHistory(
  history: DashboardHistory,
  before: string | null,
  sent: boolean,
): DashboardHistory {
  if (!sent) return history
  return { ...history, pending: { before } }
}

/**
 * Accepts an `orders_page` reply ONLY while a request from this dashboard is
 * outstanding and the reply echoes its `before` cursor. Stale, unsolicited or
 * cross-session pages are ignored; accepted pages are merged, deduped by code.
 */
export function acceptDashboardOrdersPage(
  history: DashboardHistory,
  page: OrdersPageMessage,
): { history: DashboardHistory; accepted: boolean } {
  if (history.pending === null || history.pending.before !== page.before) {
    return { history, accepted: false }
  }
  const known = new Set(history.orders.map(order => order.code))
  const added = page.orders.filter(order => !known.has(order.code))
  return {
    history: {
      orders: [...history.orders, ...added.map(order => ({ ...order }))],
      nextBefore: page.next_before,
      loaded: true,
      pending: null,
    },
    accepted: true,
  }
}

/** `Load earlier` is offered until the server reports the oldest page was received. */
export function canLoadEarlierHistory(history: DashboardHistory): boolean {
  return !history.loaded || history.nextBefore !== null
}

// ---------------------------------------------------------------------------
// Dashboard detail cache (get_order) — §4.3 Transactions detail panel
// ---------------------------------------------------------------------------

export type DetailAuditState = 'snapshot' | 'loading' | 'loaded' | 'unavailable'

export interface DashboardDetail {
  readonly code: string
  readonly order: OrderSnapshot
  readonly audit: DetailAuditState
  readonly reconciliation: OrderReconciliation | null
  /** M12 (docs/88 §2.1): the optional exceptions of the accepted `order_detail`; null on older servers. */
  readonly exceptions: OrderExceptions | null
  /** Set when the panel was opened from a problem row (kind + message shown verbatim). */
  readonly problem: ResolvedProblem | null
}

/**
 * Opens the detail panel for `order`. `getOrderSent` is `null` when the backend has no
 * `get_order` capability (audit `snapshot`), `true` when the request went out
 * (`loading`) and `false` when it was refused (`unavailable`).
 */
export function openDashboardDetail(
  order: OrderSnapshot,
  getOrderSent: boolean | null,
  problem: ResolvedProblem | null = null,
): DashboardDetail {
  return {
    code: order.code,
    order,
    audit: getOrderSent === null ? 'snapshot' : getOrderSent ? 'loading' : 'unavailable',
    reconciliation: null,
    exceptions: null,
    problem,
  }
}

/**
 * Accepts an `order_detail` reply only for the code this dashboard has open and while
 * a `get_order` request is outstanding for it. The freshest snapshot copy of the order
 * wins over the reply's copy when one exists.
 */
export function acceptDashboardOrderDetail(
  detail: DashboardDetail,
  message: OrderDetailMessage,
  freshOrder: OrderSnapshot | null,
): { detail: DashboardDetail; accepted: boolean } {
  if (detail.code !== message.order.code) return { detail, accepted: false }
  if (detail.audit !== 'loading') return { detail, accepted: false }
  return {
    detail: {
      ...detail,
      order: freshOrder ?? message.order,
      audit: 'loaded',
      reconciliation: message.reconciliation,
      // M12 (docs/88 §2.1): optional; null keeps the exact M11 detail (older server).
      exceptions: message.exceptions ?? null,
    },
    accepted: true,
  }
}

// ---------------------------------------------------------------------------
// Dashboard cache: session isolation container (§2.6)
// ---------------------------------------------------------------------------

export interface DashboardCache {
  readonly history: DashboardHistory
  readonly detail: DashboardDetail | null
  readonly filter: DashboardFilter
  readonly customerQuery: string
  readonly merchantId: number | null
}

export function emptyDashboardCache(merchantId: number | null): DashboardCache {
  return {
    history: EMPTY_DASHBOARD_HISTORY,
    detail: null,
    filter: 'all',
    customerQuery: '',
    merchantId,
  }
}

/**
 * Rebinds the cache to the CURRENT session merchant id. When the id changes — switch
 * merchant, logout, auth rejection, the defensive merchant-id reset, or any fresh
 * pair — EVERY cache (loaded pages, open detail, filter, search) is discarded so a
 * page loaded for merchant A can never appear for merchant B. Same id: unchanged.
 */
export function rebindDashboardCache(cache: DashboardCache, merchantId: number | null): DashboardCache {
  if (cache.merchantId === merchantId) return cache
  return emptyDashboardCache(merchantId)
}

export function withDashboardFilter(cache: DashboardCache, filter: DashboardFilter): DashboardCache {
  return { ...cache, filter }
}

export function withCustomerQuery(cache: DashboardCache, query: string): DashboardCache {
  return { ...cache, customerQuery: query }
}

export function withDashboardHistory(cache: DashboardCache, history: DashboardHistory): DashboardCache {
  return { ...cache, history }
}

export function withDashboardDetail(cache: DashboardCache, detail: DashboardDetail | null): DashboardCache {
  return { ...cache, detail }
}
