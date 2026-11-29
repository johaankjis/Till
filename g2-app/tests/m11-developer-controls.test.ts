/**
 * M11 developer-only payment scenario tests (docs/84 § "Client and wire interface").
 *
 * "Keep developer-only late and excess payment controls explicitly labelled and separate
 * from default outstanding-order selection." These tests pin the PURE target derivation
 * behind the two [SIMULATION]-labelled developer buttons (the click handlers in main.ts
 * gate the actual POST /demo/transactions on the same verified-simulation gate as every
 * other mock action):
 * - LATE: the target is the NEWEST EXPIRED order of the merchant, for the amount still
 *   owed (the watcher classifies the payment late; nothing is reopened);
 * - EXCESS: the target is the SELECTED outstanding order (falling back to the newest
 *   outstanding one), overpaid by an exact +25% of what is still due;
 * - every amount is exact BigInt math on decimal-string nano values, capped to the
 *   backend's positive signed-64-bit bound, and `null` (never a guess) without a target.
 */
import { describe, expect, it } from 'vitest'
import {
  excessPaymentNano,
  excessPaymentTarget,
  latePaymentTarget,
  MAX_DEMO_AMOUNT_NANO,
} from '../src/ui/developer-controls'
import { mergeOrders } from '../src/ui/dashboard-model'
import { iso, order, paidOrder, T0 } from './m7b-helpers'
import type { OrderSnapshot } from '../src/types'

const GRAM = 1_000_000_000
const MAX_I64 = (2n ** 63n - 1n).toString(10)

/** An expired order: nothing pending, terminal some time ago. */
const expiredOrder = (code: string, overrides: Partial<OrderSnapshot> = {}): OrderSnapshot =>
  order(code, {
    status: 'expired',
    created_at: iso(T0 - 3_600_000),
    expires_at: iso(T0 - 60_000),
    terminal_at: iso(T0 - 60_000),
    ...overrides,
  })

describe('M11 EXCESS amount: exact +25% over what is due (BigInt only)', () => {
  it('overpays a quarter of the remaining figure', () => {
    expect(excessPaymentNano(`${200_000_000}`)).toBe(`${250_000_000}`)
    expect(excessPaymentNano(`${4 * GRAM}`)).toBe(`${5 * GRAM}`)
    expect(excessPaymentNano(`${12 * GRAM}`)).toBe(`${15 * GRAM}`) // the M8 correction example
  })

  it('bumps at least +1 nano for tiny remainders', () => {
    expect(excessPaymentNano('1')).toBe('2')
    expect(excessPaymentNano('3')).toBe('4')
    expect(excessPaymentNano('5')).toBe('6')
  })

  it('returns null (never a guess) for malformed, zero or negative input', () => {
    for (const bad of ['', 'abc', '0', '-1', '1.5', null, undefined]) {
      expect(excessPaymentNano(bad as string | null | undefined)).toBeNull()
    }
  })

  it('caps to the backend positive signed-64-bit bound', () => {
    // A remaining figure whose +25% would exceed 2^63-1 has no representable excess.
    expect(excessPaymentNano(MAX_I64)).toBeNull()
    expect(excessPaymentNano(`${8 * GRAM * 1_000_000_000}`)).toBeNull() // far over the bound
    // Just under the bound still works (exact math, no overflow).
    const justUnder = (2n ** 63n - 2n).toString(10)
    expect(excessPaymentNano(justUnder)).toBeNull() // +25% overshoots the cap
    const smallUnderCap = (2n ** 62n).toString(10)
    expect(excessPaymentNano(smallUnderCap)).toBe((2n ** 62n + 2n ** 62n / 4n).toString(10))
  })

  it('exports the backend amount bound verbatim', () => {
    expect(MAX_DEMO_AMOUNT_NANO).toBe(MAX_I64)
  })
})

describe('M11 LATE target: the newest expired order, for what was still owed', () => {
  it('picks the newest expired order from the merged newest-first lists', () => {
    const merged = mergeOrders(
      [order('TILL-AAAA1111222233')],
      [
        expiredOrder('TILL-EEEE1111222244', { terminal_at: iso(T0 - 60_000), remaining_nano: `${2 * GRAM}`, received_nano: `${GRAM}` }),
        expiredOrder('TILL-EEEE5555666677', { terminal_at: iso(T0 - 3_600_000), remaining_nano: `${GRAM}`, received_nano: '0' }),
        paidOrder('TILL-PPPP1111222288'),
      ],
      [],
    )
    const target = latePaymentTarget(merged)
    expect(target).toEqual({
      scenario: 'late',
      code: 'TILL-EEEE1111222244',
      amountNano: `${2 * GRAM}`,
    })
  })

  it('uses the full original figure when nothing was received before expiry', () => {
    // Nothing received: remaining == the original amount (the backend's invariant).
    const merged = [expiredOrder('TILL-EEEE1111222244')]
    expect(latePaymentTarget(merged)).toEqual({
      scenario: 'late',
      code: 'TILL-EEEE1111222244',
      amountNano: '500000000',
    })
  })

  it('never targets live, paid or cancelled orders', () => {
    const merged = [
      order('TILL-AAAA1111222233'), // pending
      paidOrder('TILL-PPPP1111222288'),
      order('TILL-CCCC1111222299', { status: 'cancelled', cancelled_at: iso(T0) }),
    ]
    expect(latePaymentTarget(merged)).toBeNull()
    expect(latePaymentTarget([])).toBeNull()
  })

  it('returns null for a malformed expired order (never a guessed amount)', () => {
    const broken = [expiredOrder('TILL-EEEE1111222244', { remaining_nano: 'x', amount_nano: '' })]
    expect(latePaymentTarget(broken)).toBeNull()
  })
})

describe('M11 EXCESS target: the selected outstanding order, overpaid +25%', () => {
  const openA = order('TILL-AAAA1111222233', { created_at: iso(T0 - 60_000) })
  const openB = order('TILL-BBBB1111222244', { created_at: iso(T0 - 30_000), remaining_nano: `${2 * GRAM}` })

  it('prefers the selected order while it is still awaiting payment', () => {
    expect(excessPaymentTarget('TILL-AAAA1111222233', [openA, openB])).toEqual({
      scenario: 'excess',
      code: 'TILL-AAAA1111222233',
      amountNano: `${(500_000_000 * 5) / 4}`,
    })
    // An underpaid order is still awaiting: its remainder is overpaid instead.
    const underpaid = order('TILL-AAAA1111222233', {
      status: 'underpaid',
      received_nano: `${GRAM}`,
      remaining_nano: `${4 * GRAM}`,
    })
    expect(excessPaymentTarget('TILL-AAAA1111222233', [underpaid])).toEqual({
      scenario: 'excess',
      code: 'TILL-AAAA1111222233',
      amountNano: `${5 * GRAM}`,
    })
  })

  it('falls back to the newest outstanding order without a selection', () => {
    expect(excessPaymentTarget(null, [openA, openB])).toEqual({
      scenario: 'excess',
      code: 'TILL-BBBB1111222244',
      amountNano: `${(2 * GRAM * 5) / 4}`,
    })
  })

  it('ignores a stale selection that is no longer awaiting (settlement invalidation)', () => {
    // The selected code settled: the fallback target is the newest outstanding order.
    expect(excessPaymentTarget('TILL-AAAA1111222233', [openB])).toEqual({
      scenario: 'excess',
      code: 'TILL-BBBB1111222244',
      amountNano: `${(2 * GRAM * 5) / 4}`,
    })
    // A paid order is never targeted, selected or not.
    expect(excessPaymentTarget('TILL-PPPP1111222288', [paidOrder('TILL-PPPP1111222288'), openB])).toEqual({
      scenario: 'excess',
      code: 'TILL-BBBB1111222244',
      amountNano: `${(2 * GRAM * 5) / 4}`,
    })
  })

  it('returns null without any outstanding order', () => {
    expect(excessPaymentTarget(null, [])).toBeNull()
    expect(excessPaymentTarget('TILL-AAAA1111222233', [])).toBeNull()
    // Only expired/paid orders in view: nothing to overpay.
    expect(excessPaymentTarget(null, [expiredOrder('TILL-EEEE1111222244'), paidOrder('TILL-PPPP1111222288')])).toBeNull()
  })
})