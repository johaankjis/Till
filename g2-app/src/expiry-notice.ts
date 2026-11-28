/**
 * M12 glasses expiration notice (docs/88 §4.A): pure state and policy.
 *
 * When an order THIS SESSION saw open (pending or underpaid) becomes `expired`, the
 * merchant briefly sees on the lens:
 *
 * ```
 * ORDER EXPIRED
 * 1 GRAM | @bob
 * Payment not received
 * ```
 *
 * Policy (all pure; `merchant-nav.ts` owns the timer and the gesture consumption):
 * - **Once per order code per session.** A code is deduplicated the moment its expiry is
 *   detected; snapshots, reconnects and repeat terminal copies never re-queue it.
 * - **Only orders the session saw OPEN.** An order that arrives already expired (the first
 *   snapshot, a history page) was never seen open and never produces a notice.
 * - **Oldest-first queue.** Several expiries queue predictably in expiry order (the
 *   terminal timestamp, then the code); each is shown once for the same fixed period.
 *   A collapsed "N ORDERS EXPIRED" was rejected: per-order lines keep the real amount
 *   and customer, which is the point of the notice (docs/87 observation 1).
 * - **Never interrupts** the confirm/cancel/blocked cards, the paid celebration, any Ask
 *   Till voice phase (an active or result-bearing voice state, listening/thinking and
 *   every stored run), New Charge editing (the hub and its sub-screens), or a guard
 *   screen. In those states the notice is deferred until the seller is idle.
 * - **Never stale factually.** `expired` is terminal (an expired order is never reopened,
 *   docs/88 §1), so a deferred notice cannot become false; it is dropped only by the
 *   explicit session exits (double-tap, system exit, dispose, session reset).
 */

import type { OrderSnapshot } from './types'
import type { MerchantRoute } from './merchant-model'

/** Fixed display period; the paid celebration's own 4 s felt right and stays symmetric. */
export const EXPIRY_NOTICE_DURATION_MS = 4000

/** The notice payload: everything the middle lens line needs, from the expired order. */
export interface ExpiryNotice {
  readonly code: string
  readonly amountNano: string
  readonly customer: string
  /** Terminal timestamp (oldest-first ordering); the raw string, never parsed here. */
  readonly terminalAt: string | null
}

/** Session-scoped detection state (created per `MerchantApp`; cleared by the session reset). */
export interface ExpiryNoticeTracker {
  /** Order codes this session has seen open (pending/underpaid), in any snapshot. */
  readonly seenOpen: Set<string>
  /** Order codes whose expiry was already handled (detected) this session. */
  readonly notified: Set<string>
  /** Pending notices, oldest first. */
  readonly queue: ExpiryNotice[]
}

export function createExpiryNoticeTracker(): ExpiryNoticeTracker {
  return { seenOpen: new Set(), notified: new Set(), queue: [] }
}

function toNotice(order: OrderSnapshot): ExpiryNotice {
  return {
    code: order.code,
    amountNano: order.amount_nano,
    customer: order.customer,
    terminalAt: order.terminal_at ?? order.expires_at,
  }
}

/**
 * Feeds one reconciliation pass: first the terminal expired orders this session saw open
 * before are queued (once per code), then the CURRENT open codes join `seenOpen`. Returns
 * the notices queued by THIS pass (oldest first). Pure with respect to its arguments; the
 * tracker is the only mutated state.
 */
export function detectExpiryNotices(
  tracker: ExpiryNoticeTracker,
  openOrders: readonly OrderSnapshot[],
  terminalOrders: readonly OrderSnapshot[],
): ExpiryNotice[] {
  const newly: ExpiryNotice[] = []
  for (const order of terminalOrders) {
    if (order.status !== 'expired') continue
    if (tracker.notified.has(order.code)) continue
    if (!tracker.seenOpen.has(order.code)) continue
    tracker.notified.add(order.code)
    newly.push(toNotice(order))
  }
  newly.sort((a, b) => {
    const ta = a.terminalAt ?? ''
    const tb = b.terminalAt ?? ''
    if (ta !== tb) return ta < tb ? -1 : 1
    return a.code < b.code ? -1 : a.code > b.code ? 1 : 0
  })
  tracker.queue.push(...newly)
  for (const order of openOrders) tracker.seenOpen.add(order.code)
  return newly
}

/** Screens on which the notice must WAIT (deferred), per docs/88 §4.A. */
export const EXPIRY_DEFER_ROUTES: ReadonlySet<MerchantRoute> = new Set<MerchantRoute>([
  // New Charge editing: the hub and every amount/customer sub-screen.
  'NEW_CHARGE_HUB',
  'CUSTOMER_SELECT',
  'AMOUNT_PRESET',
  'AMOUNT_CUSTOM',
  // The financial cards and the paid celebration.
  'CONFIRM_CHARGE',
  'CONFIRM_BLOCKED',
  'CANCEL_CONFIRM',
  'PAID_CELEBRATION',
])

export interface ExpiryBusyInput {
  readonly route: MerchantRoute
  /** True when a guard screen currently replaces the route (disconnected / booting). */
  readonly guardActive: boolean
  /** True while an Ask Till voice phase runs or a result view is on screen. */
  readonly voiceActive: boolean
}

/**
 * True while the notice must be deferred: a guard screen, a financial card or celebration,
 * any Ask Till voice phase, or New Charge editing. Pure; `merchant-nav.ts` maps its state
 * onto this input.
 */
export function expiryNoticeBusy(input: ExpiryBusyInput): boolean {
  if (input.guardActive) return true
  if (input.voiceActive) return true
  return EXPIRY_DEFER_ROUTES.has(input.route)
}
