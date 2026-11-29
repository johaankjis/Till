/**
 * M11 developer-only payment scenarios (docs/84 § "Client and wire interface").
 *
 * Pure helpers for the explicitly labelled developer controls that are SEPARATE from the
 * default outstanding-order selection (the existing "Simulate customer payment" action):
 * - LATE: enqueue a mock payment to the newest EXPIRED order - the backend watcher
 *   classifies a payment referencing a settled/expired order as `late`, which surfaces as
 *   a `late` problem (nothing is reopened or settled by it).
 * - EXCESS: overpay the selected (or newest) outstanding order by an exact +25% of what
 *   is still due, so the settled order keeps its exact `+extra` figure.
 *
 * All arithmetic is exact BigInt on decimal-string nano values; every amount is capped to
 * the backend's positive signed-64-bit limit. Nothing here performs IO - the caller gates
 * the actual `POST /demo/transactions` call on the verified-simulation gate.
 */

import { isValidNanoString } from '../money'
import type { OrderSnapshot } from '../types'

/** The backend `/demo/transactions` amount bound (`[1-9][0-9]{0,18}` <= 2^63-1). */
export const MAX_DEMO_AMOUNT_NANO = (2n ** 63n - 1n).toString(10)

/** +25% over what is still due (exact BigInt math, never floating point). */
const EXCESS_DENOMINATOR = 4n

export type PaymentScenario = 'late' | 'excess'

export interface PaymentScenarioTarget {
  readonly scenario: PaymentScenario
  readonly code: string
  readonly amountNano: string
}

const isAwaiting = (order: OrderSnapshot): boolean =>
  order.status === 'pending' || order.status === 'underpaid'

/** Newest-first ordering (the flow store's open-order convention): created_at desc, code asc. */
function compareNewestFirst(a: OrderSnapshot, b: OrderSnapshot): number {
  const ta = Date.parse(a.created_at)
  const tb = Date.parse(b.created_at)
  if (Number.isFinite(ta) && Number.isFinite(tb) && ta !== tb) return tb - ta
  if (a.created_at !== b.created_at) return b.created_at.localeCompare(a.created_at)
  return a.code.localeCompare(b.code)
}

const positiveNano = (value: string | null | undefined): bigint | null => {
  if (!value || !isValidNanoString(value)) return null
  const parsed = BigInt(value)
  return parsed > 0n && parsed <= 2n ** 63n - 1n ? parsed : null
}

/**
 * The EXCESS amount: what is still due plus 25% (at least +1 nano), exact BigInt math,
 * capped to the backend's positive signed-64-bit limit. `null` when nothing is due (or the
 * value is malformed/over budget) - the caller never sends a guess.
 */
export function excessPaymentNano(remainingNano: string | null | undefined): string | null {
  const remaining = positiveNano(remainingNano)
  if (remaining === null) return null
  const quarter = remaining / EXCESS_DENOMINATOR
  const bump = quarter > 0n ? quarter : 1n
  const excess = remaining + bump
  return excess <= 2n ** 63n - 1n ? excess.toString(10) : null
}

/**
 * The LATE scenario target: the newest EXPIRED order of this merchant (sorted newest-first
 * here, whatever order the caller's list carries). A late payment is what the customer
 * still owed: the remaining figure when something was received, else the original amount.
 * `null` without an expired order in view - the control never targets a live or paid order.
 */
export function latePaymentTarget(orders: readonly OrderSnapshot[]): PaymentScenarioTarget | null {
  const expired = [...orders]
    .sort(compareNewestFirst)
    .find(order => order.code.length > 0 && order.status === 'expired')
  if (!expired) return null
  const due =
    positiveNano(expired.remaining_nano) ?? positiveNano(expired.amount_nano) ?? null
  if (due === null) return null
  return { scenario: 'late', code: expired.code, amountNano: due.toString(10) }
}

/**
 * The EXCESS scenario target: the SELECTED outstanding order when it is still awaiting
 * payment, else the newest awaiting order. The amount overpays what is due by +25%.
 * `null` when nothing is outstanding (or the excess would exceed the backend bound).
 */
export function excessPaymentTarget(
  selectedCode: string | null,
  openOrders: readonly OrderSnapshot[],
): PaymentScenarioTarget | null {
  const awaiting = openOrders.filter(isAwaiting).sort(compareNewestFirst)
  const selected =
    selectedCode !== null ? awaiting.find(order => order.code === selectedCode) : undefined
  const target = selected ?? awaiting[0]
  if (!target) return null
  const amountNano = excessPaymentNano(target.remaining_nano)
  return amountNano !== null ? { scenario: 'excess', code: target.code, amountNano } : null
}

// ---------------------------------------------------------------------------
// Settlement invalidates a stale default-selection mirror (docs/84)
// ---------------------------------------------------------------------------

/**
 * The demo transfer form mirrors the default outstanding-order selection (auto-filled
 * from `selectedOrderCode`, or copied by [Use Selected Order Code]). The mirror is
 * invalidated the moment the mirrored code is no longer an awaiting open order - a
 * settled/expired/cancelled selection must never keep targeting a mock transfer. A code
 * the seller typed by hand is NOT the selection and is never touched here.
 */
export interface DemoSelectionMirror {
  readonly code: string
  readonly source: 'selection'
}

export interface DemoSelectionInvalidation {
  readonly mirror: DemoSelectionMirror | null
  readonly invalidated: boolean
  /** The code that settled (shown in the honest companion status line). */
  readonly settledCode: string | null
}

export function invalidateSettledSelection(
  mirror: DemoSelectionMirror | null,
  openOrders: readonly OrderSnapshot[],
): DemoSelectionInvalidation {
  if (mirror === null) {
    return { mirror: null, invalidated: false, settledCode: null }
  }
  if (openOrders.some(order => order.code === mirror.code && isAwaiting(order))) {
    return { mirror, invalidated: false, settledCode: null }
  }
  return { mirror: null, invalidated: true, settledCode: mirror.code }
}