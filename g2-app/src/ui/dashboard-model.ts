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
