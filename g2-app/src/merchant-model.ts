/**
 * M7B native merchant navigation model (docs/48 screens 0A-0D, 1-11; docs/49 §3 M7B).
 *
 * Pure data: screen ids, constants, the per-screen action rows, default focus, and the
 * confirm-terms evaluation shared by the navigator (`merchant-nav.ts`) and the lens
 * formatter (`merchant-lens.ts`). Nothing here sends commands or mutates state.
 *
 * Backend capability boundary (owner decision, docs/49 §2):
 * - (a) parameterised `prepare_charge` is NOT implemented: `PARAMETERIZED_PREPARE_SUPPORTED`
 *   is a compile-time `false`, and `ClientCommandMessage` only allows `{type:'prepare_charge'}`.
 * - (b) `snapshot.customers` is read only when present (capability check).
 * - (c)/(d) history pagination and order detail are not requested; history is today's snapshot.
 */

import { displayRefForCode, toAsciiSafe } from './codes'
import type { TillFlowState } from './flow-state'
import { validateConfirmCustomerIdentity } from './lens-view-model'
import { formatGram, isValidNanoString } from './money'
import {
  MAX_ORDER_NANO,
  type ConfirmDraftMessage,
  type CustomerRosterEntry,
  type OrderSnapshot,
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
  | 'VOICE_SHORTCUT'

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
  'VOICE_SHORTCUT',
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
export const STEPPER_STEPS_NANO: readonly string[] = Object.freeze([
  '100000000',
  '500000000',
  '1000000000',
  '5000000000',
])

/** docs/49 (b): the lens shows at most 20 customers and directs the seller to the companion beyond. */
export const MAX_LENS_CUSTOMERS = 20

/**
 * M7B: backend addition (a) is NOT implemented, so `prepare_charge` is always parameterless.
 * M7C flips this behind a server-advertised capability; until then the confirm card blocks
 * any server terms that differ from the seller's local selection.
 */
export const PARAMETERIZED_PREPARE_SUPPORTED = false as const

export interface MerchantGateFlags {
  readonly longPress: boolean
  readonly menu: boolean
}

/** Long press and the native menu stay off until docs50 PROBE-LP / PROBE-MENU pass. */
export const DEFAULT_MERCHANT_GATES: MerchantGateFlags = Object.freeze({
  longPress: false,
  menu: false,
})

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
  readonly stepIndex: number
  readonly editing: boolean
}

export interface DetailContext {
  readonly code: string
  readonly page: 1 | 2
  readonly returnTo: 'HISTORY_LIST' | 'ACTIVE_ORDER_QUEUE'
  /** Last snapshot copy; detail stays readable if the order leaves today's snapshot. */
  readonly order: OrderSnapshot
}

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
  readonly detail: DetailContext | null
  readonly queueCode: string | null
  readonly cancel: CancelContext | null
  readonly celebration: OrderSnapshot | null
  readonly confirm: ConfirmContext | null
  readonly block: BlockContext | null
  readonly settingsPage: 1 | 2
  readonly awaitingPrepare: boolean
  readonly notice: string | null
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
    stepper: { valueNano: '1000000000', stepIndex: 1, editing: true },
    historyFilter: 'ALL',
    detail: null,
    queueCode: null,
    cancel: null,
    celebration: null,
    confirm: null,
    block: null,
    settingsPage: 1,
    awaitingPrepare: false,
    notice: null,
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

/** Compact step label (`0.1G`, `0.5G`, `1G`, `5G`). */
export function stepLabel(stepNano: string): string {
  return `${formatGram(stepNano)}G`
}

export function orderRef(order: OrderSnapshot, flow: Pick<TillFlowState, 'displayRefs'>): string {
  return displayRefForCode(order.code, flow.displayRefs, order.display_ref) ?? toAsciiSafe(order.code)
}

/** Seller customers from PROPOSED (M7C) `snapshot.customers`, or `null` when the capability is absent. */
export function customerRoster(flow: Pick<TillFlowState, 'snapshot'>): CustomerRosterEntry[] | null {
  const roster = flow.snapshot?.customers
  if (!Array.isArray(roster)) return null
  return roster
    .filter(
      entry =>
        entry !== null &&
        typeof entry === 'object' &&
        typeof entry.customer_id === 'number' &&
        typeof entry.username === 'string' &&
        entry.username.trim().length > 0,
    )
    .slice(0, MAX_LENS_CUSTOMERS)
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

/** Today's history only: snapshot `open_orders` + `recent_terminal_orders`. */
export function historyOrders(
  flow: Pick<TillFlowState, 'openOrders' | 'recentTerminalOrders' | 'snapshot'>,
  filter: HistoryFilter,
): OrderSnapshot[] {
  const seen = new Set<string>()
  const merged: OrderSnapshot[] = []
  for (const order of [...flow.openOrders, ...flow.recentTerminalOrders]) {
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
  switch (screen) {
    case 'BOOT_CONNECTING':
      return [row('retry', 'Retry Handshake')]
    case 'GUARD_UNPAIRED':
    case 'GUARD_ORIGIN':
    case 'GUARD_OFFLINE':
      return [row('retry', 'Retry Connection')]
    case 'HOME_DASHBOARD':
      return [
        row('new', '+ New Charge'),
        row('queue', `Active Queue (${flow.openOrders.length})`, 'Active Queue'),
        row('history', 'History'),
        row('summary', 'Today Summary'),
        row('status', 'System Status'),
        row('voice', 'Voice Shortcut'),
      ]
    case 'NEW_CHARGE_HUB':
      return [
        row('prepare', 'Prepare Draft ->'),
        row('customer', 'Customer'),
        row('amount', 'Amount'),
        row('home', '< Back Home'),
      ]
    case 'CUSTOMER_SELECT': {
      const roster = customerRoster(flow)
      if (roster === null) {
        return [row('server', 'Use Server Customer'), row('back', '< Back')]
      }
      if (roster.length === 0) {
        return [row('refresh', 'Refresh Snapshot'), row('back', '< Back')]
      }
      return [
        ...roster.map(entry => row(customerRowId(entry.customer_id), 'Select Customer')),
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
      const value = gramNumber(nav.stepper.valueNano) ?? '?'
      const step = STEPPER_STEPS_NANO[nav.stepper.stepIndex] ?? STEPPER_STEPS_NANO[0]
      return [
        row('adjust', 'Adjust + / -'),
        row('step', `Step: ${stepLabel(step)}`),
        row('use', `Use ${value} GRAM`, 'Use Amount ->'),
        row('back', '< Back to Presets'),
      ]
    }
    case 'CONFIRM_CHARGE': {
      const sendLabels = flow.confirmInFlight && !flow.confirmTimedOut
        ? ['Sending...']
        : flow.confirmTimedOut || flow.confirmAttempts > 0
          ? ['Retry Send']
          : ['Send Request']
      return [row('discard', 'Discard Draft (Safe)'), row('send', ...sendLabels)]
    }
    case 'CONFIRM_BLOCKED':
      return [row('reprepare', 'Re-Prepare Draft'), row('home', '< Back Home')]
    case 'ACTIVE_ORDER_QUEUE': {
      const order = resolveQueueOrder(nav, flow)
      if (!order) {
        return [row('new', '+ New Charge'), row('home', '< Back Home')]
      }
      const ref = orderRef(order, flow)
      const total = flow.openOrders.length
      const idx = Math.max(0, flow.openOrders.findIndex(o => o.code === order.code)) + 1
      const cancel = row('cancel', `Cancel ${ref}`, 'Cancel Order')
      const inspect = row('inspect', `Inspect ${ref}`, 'Inspect Order')
      const next = total > 1 ? [row('next', `Next (${(idx % total) + 1}/${total})`, 'Next Order')] : []
      const newCharge = row('new', '+ New Charge')
      const home = row('home', '< Back Home')
      return order.status === 'underpaid'
        ? [inspect, cancel, ...next, newCharge, home]
        : [newCharge, cancel, inspect, ...next, home]
    }
    case 'CANCEL_CONFIRM': {
      const cancel = nav.cancel
      const rows = [row('keep', 'Keep Order (Safe)')]
      if (cancel && cancelCardRenderable(cancel.order)) {
        rows.push(row('cancel', `Cancel ${orderRef(cancel.order, flow)}`, 'Cancel Order'))
      }
      return rows
    }
    case 'PAID_CELEBRATION':
      return [
        flow.openOrders.length > 0
          ? row('done', 'Next Open Order')
          : row('done', 'Done -> Home'),
        row('new', '+ New Charge'),
      ]
    case 'HISTORY_LIST': {
      const all = historyOrders(flow, 'ALL')
      if (all.length === 0) {
        return [row('new', '+ New Charge'), row('home', '< Back Home')]
      }
      const filtered = historyOrders(flow, nav.historyFilter)
      return [
        row('filter', `Filter: ${nav.historyFilter}`),
        ...filtered.map(order => {
          const ref = orderRef(order, flow)
          return row(orderRowId(order.code), `Inspect ${ref}`, 'Inspect Order')
        }),
        row('home', '< Back Home'),
      ]
    }
    case 'HISTORY_DETAIL':
      return [
        row('page', nav.detail?.page === 2 ? 'Page 1: Summary' : 'Page 2: Audit Info'),
        row('repeat', 'Repeat Charge'),
        row('list', nav.detail?.returnTo === 'ACTIVE_ORDER_QUEUE' ? '< Back to Queue' : '< Back to List'),
        row('home', '< Back Home'),
      ]
    case 'DAILY_SUMMARY':
      return [row('orders', 'View Today Orders'), row('new', '+ New Charge'), row('home', '< Back Home')]
    case 'SETTINGS_STATUS':
      return [
        row('page', nav.settingsPage === 2 ? 'Page 1: Status' : 'Page 2: Gates'),
        row('sync', 'Request Snapshot'),
        row('home', '< Back Home'),
      ]
    case 'VOICE_SHORTCUT':
      return [row('new', 'Go to + New Charge'), row('home', '< Back Home')]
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
      return 'adjust'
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
    case 'VOICE_SHORTCUT':
      return 'new'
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
