/**
 * M12 transaction exception tests (docs/88 §2.1 + §4.B; docs/87 observation 2).
 *
 * Covers:
 * - the strict `order_detail.exceptions` decode (`parseOrderExceptions`): a full valid
 *   object, an older server that OMITS it (M11 detail kept), and malformed objects that
 *   fail closed (dropped entirely, never partially trusted);
 * - the companion copy (`ui/dashboard-model.ts`): distinct merchant-facing copy for
 *   normal settlement, partial, excess, expired-with-late (count + total + "The order
 *   stays expired"), after-paid and both; the payments list (kind, amount, time, tx_ref);
 *   visually distinct requested/applied/extra amounts; and the neutral refund line -
 *   never implying an automatic refund;
 * - `settlementCaption`: "Standard settlement" is REPLACED when late/after-paid money
 *   exists, and kept verbatim otherwise (including the whole M11 no-exceptions case);
 * - the lens order detail page 1 short line (within budgets, zero violations, rows and
 *   focus unchanged), and the exact M11 detail when the server sends no exceptions.
 */
import { describe, expect, it } from 'vitest'
import { parseOrderExceptions, parseServerMessage } from '../src/ws-client'
import {
  buildExceptionDetail,
  exceptionState,
  REFUND_NOTE,
  settlementCaption,
  type ExceptionDetailView,
} from '../src/ui/dashboard-model'
import { fitLensLine } from '../src/lens-view-model'
import { exceptionShortLine, expiryNoticeMidCandidates } from '../src/merchant-lens'
import { answerPageCount } from '../src/merchant-model'
import { click, createHarness, iso, open, order, snapshot, T0, type Harness } from './m7b-helpers'
import type { OrderDetailMessage, OrderExceptions, OrderSnapshot } from '../src/types'

const OPEN_CODE = 'TILL-7F3K9Q2M6R8X'
const HANDLE_32 = 'merchant_vip_customer_dubai_2026'
const GRAM = 1_000_000_000

const exceptions = (overrides: Partial<OrderExceptions> = {}): OrderExceptions => ({
  requested_nano: `${4 * GRAM}`,
  applied_nano: `${4 * GRAM}`,
  extra_nano: '0',
  late_nano: '0',
  late_count: 0,
  after_paid_nano: '0',
  after_paid_count: 0,
  payments: [
    {
      kind: 'allocated',
      amount_nano: `${4 * GRAM}`,
      chain_time: '2026-11-28T10:00:00Z',
      observed_at: '2026-11-28T10:00:05Z',
      tx_ref: 'a1b2c3d4',
    },
  ],
  truncated: false,
  ...overrides,
})

// ---------------------------------------------------------------------------
// §2.1 decoding (strict, fail closed)
// ---------------------------------------------------------------------------

describe('M12 parseOrderExceptions: optional, strict, fail closed', () => {
  it('parses the docs/88 §2.1 example object exactly', () => {
    const parsed = parseOrderExceptions({
      requested_nano: '4000000000',
      applied_nano: '5000000000',
      extra_nano: '1000000000',
      late_nano: '0',
      late_count: 0,
      after_paid_nano: '0',
      after_paid_count: 0,
      payments: [
        { kind: 'allocated', amount_nano: '5000000000', chain_time: '2026-11-28T10:00:00Z', observed_at: '2026-11-28T10:00:05Z', tx_ref: 'a1b2c3d4' },
      ],
      truncated: false,
    })
    expect(parsed).toEqual({
      requested_nano: '4000000000',
      applied_nano: '5000000000',
      extra_nano: '1000000000',
      late_nano: '0',
      late_count: 0,
      after_paid_nano: '0',
      after_paid_count: 0,
      payments: [
        { kind: 'allocated', amount_nano: '5000000000', chain_time: '2026-11-28T10:00:00Z', observed_at: '2026-11-28T10:00:05Z', tx_ref: 'a1b2c3d4' },
      ],
      truncated: false,
    })
  })

  it('treats an ABSENT object as an older server (null, the M11 detail is kept)', () => {
    expect(parseOrderExceptions(undefined)).toBeNull()
    const message = parseServerMessage(
      JSON.stringify({
        type: 'order_detail',
        order: {
          code: OPEN_CODE,
          customer: 'alex',
          amount_nano: '500000000',
          received_nano: '500000000',
          remaining_nano: '0',
          extra_nano: '0',
          status: 'paid',
          created_at: '2026-11-26T07:00:00Z',
          expires_at: '2026-11-26T07:10:00Z',
        },
        reconciliation: { kind: 'standard' },
      }),
    )
    expect(message).toMatchObject({ type: 'order_detail' })
    expect((message as OrderDetailMessage).exceptions).toBeUndefined()
  })

  it('keeps a present, valid exceptions object on the parsed order_detail', () => {
    const message = parseServerMessage(
      JSON.stringify({
        type: 'order_detail',
        order: {
          code: OPEN_CODE,
          customer: 'alex',
          amount_nano: '500000000',
          received_nano: '500000000',
          remaining_nano: '0',
          extra_nano: '0',
          status: 'paid',
          created_at: '2026-11-26T07:00:00Z',
          expires_at: '2026-11-26T07:10:00Z',
        },
        reconciliation: { kind: 'standard' },
        exceptions: exceptions({ late_count: 2, late_nano: `${0.5 * GRAM}` }),
      }),
    )
    expect((message as OrderDetailMessage).exceptions).toMatchObject({ late_count: 2, truncated: false })
  })

  it('drops a malformed object entirely (fail closed, never partially trusted)', () => {
    // A bad amount, a negative/fractional count, an unknown kind, a bad timestamp and a
    // missing payments array each fail the WHOLE object.
    expect(parseOrderExceptions({ ...exceptions(), requested_nano: '4.5' })).toBeNull()
    expect(parseOrderExceptions({ ...exceptions(), late_count: -1 })).toBeNull()
    expect(parseOrderExceptions({ ...exceptions(), late_count: 1.5 })).toBeNull()
    expect(parseOrderExceptions({ ...exceptions(), truncated: 'no' })).toBeNull()
    expect(parseOrderExceptions({ ...exceptions(), payments: [{ kind: 'weird', amount_nano: '1', chain_time: '2026-11-28T10:00:00Z', tx_ref: 'a1b2c3d4' }] })).toBeNull()
    expect(parseOrderExceptions({ ...exceptions(), payments: [{ kind: 'late', amount_nano: 'x', chain_time: '2026-11-28T10:00:00Z', tx_ref: 'a1b2c3d4' }] })).toBeNull()
    expect(parseOrderExceptions({ ...exceptions(), payments: [{ kind: 'late', amount_nano: '1', chain_time: 'not-a-time', tx_ref: 'a1b2c3d4' }] })).toBeNull()
    expect(parseOrderExceptions({ ...exceptions(), payments: [{ kind: 'late', amount_nano: '1', chain_time: '2026-11-28T10:00:00Z', tx_ref: 'no spaces!' }] })).toBeNull()
    expect(parseOrderExceptions('nope')).toBeNull()
    expect(parseOrderExceptions(null)).toBeNull()
  })

  it('accepts a payment without observed_at (optional) and any closed kind', () => {
    const parsed = parseOrderExceptions(
      exceptions({
        payments: [
          { kind: 'allocated', amount_nano: '1', chain_time: '2026-11-28T10:00:00Z', tx_ref: 'aaaaaaaa' },
          { kind: 'late', amount_nano: '2', chain_time: '2026-11-28T11:00:00Z', tx_ref: 'bbbbbbbb' },
          { kind: 'after_paid', amount_nano: '3', chain_time: '2026-11-28T12:00:00Z', tx_ref: 'cccccccc' },
        ],
      }),
    )
    expect(parsed?.payments.map(p => p.kind)).toEqual(['allocated', 'late', 'after_paid'])
    expect(parsed?.payments.every(p => p.observed_at === undefined)).toBe(true)
  })
})

// ---------------------------------------------------------------------------
// Companion copy (ui/dashboard-model.ts)
// ---------------------------------------------------------------------------

const detail = (ex: OrderExceptions, orderState: Partial<OrderSnapshot> = {}): ExceptionDetailView =>
  buildExceptionDetail(ex, { status: orderState.status ?? 'paid' }, 'Asia/Dubai')

describe('M12 exceptionState: priority order', () => {
  it('ranks late/after-paid money first, then excess, then partial, else normal', () => {
    expect(exceptionState(exceptions())).toBe('normal')
    expect(exceptionState(exceptions({ extra_nano: `${GRAM}` }))).toBe('excess')
    expect(exceptionState(exceptions({ requested_nano: `${5 * GRAM}`, applied_nano: `${4 * GRAM}` }))).toBe('partial')
    expect(exceptionState(exceptions({ late_count: 1, late_nano: '1' }))).toBe('late')
    expect(exceptionState(exceptions({ after_paid_count: 1, after_paid_nano: '1' }))).toBe('after_paid')
    expect(exceptionState(exceptions({ late_count: 1, late_nano: '1', after_paid_count: 2, after_paid_nano: '2' }))).toBe('late_and_after_paid')
    // Late money outranks an excess/partial combination.
    expect(exceptionState(exceptions({ late_count: 1, late_nano: '1', extra_nano: `${GRAM}` }))).toBe('late')
  })
})

describe('M12 companion copy: distinct text per state, never an automatic refund', () => {  it('normal settlement: requested and applied, nothing exceptional', () => {
    const v = detail(exceptions())
    expect(v.state).toBe('normal')
    expect(v.title).toBe('Settled in full')
    expect(v.lines).toEqual(['Requested 4 GRAM; applied 4 GRAM.', 'No exceptional payments.'])
    expect(v.refundNote).toBe(false)
    expect(v.requestedGram).toBe('4 GRAM')
    expect(v.appliedGram).toBe('4 GRAM')
    expect(v.extraGram).toBe('0 GRAM')
    expect(v.attentionCount).toBe(0)
  })

  it('partial payment: what was applied and what is still due', () => {
    const v = detail(
      exceptions({
        requested_nano: `${1.5 * GRAM}`,
        applied_nano: `${GRAM}`,
        payments: [{ kind: 'allocated', amount_nano: `${GRAM}`, chain_time: '2026-11-28T10:00:00Z', tx_ref: 'a1b2c3d4' }],
      }),
      { status: 'underpaid' },
    )
    expect(v.state).toBe('partial')
    expect(v.title).toBe('Partial payment')
    expect(v.lines).toEqual(['Applied 1 GRAM of the requested 1.5 GRAM.', '0.5 GRAM is still due.'])
    expect(v.refundNote).toBe(false)
  })

  it('partial payment on an expired order: the order stays closed', () => {
    const v = detail(
      exceptions({
        requested_nano: `${1.5 * GRAM}`,
        applied_nano: `${GRAM}`,
        payments: [{ kind: 'allocated', amount_nano: `${GRAM}`, chain_time: '2026-11-28T10:00:00Z', tx_ref: 'a1b2c3d4' }],
      }),
      { status: 'expired' },
    )
    expect(v.state).toBe('partial')
    expect(v.lines).toEqual(['Applied 1 GRAM of the requested 1.5 GRAM.', 'The order stays closed; the remainder was never received.'])
    expect(v.refundNote).toBe(false)
  })

  it('excess: requested / applied / extra kept distinct, with the neutral refund note', () => {
    const v = detail(
      exceptions({
        requested_nano: `${4 * GRAM}`,
        applied_nano: `${5 * GRAM}`,
        extra_nano: `${GRAM}`,
      }),
    )
    expect(v.state).toBe('excess')
    expect(v.title).toBe('Overpaid')
    expect(v.lines).toEqual(['Requested 4 GRAM; applied 5 GRAM.', '1 GRAM extra was received above the requested amount.'])
    expect(v.refundNote).toBe(true)
    expect(v.requestedGram).toBe('4 GRAM')
    expect(v.appliedGram).toBe('5 GRAM')
    expect(v.extraGram).toBe('1 GRAM')
  })

  it('expired with late payments: count, total, and "The order stays expired"', () => {
    const v = detail(
      exceptions({
        requested_nano: `${2 * GRAM}`,
        applied_nano: '0',
        payments: [{ kind: 'allocated', amount_nano: '0', chain_time: '2026-11-28T10:00:00Z', tx_ref: 'a1b2c3d4' }],
        late_nano: `${0.7 * GRAM}`,
        late_count: 2,
      }),
      { status: 'expired' },
    )
    expect(v.state).toBe('late')
    expect(v.title).toBe('Late payment after expiry')
    expect(v.lines).toEqual([
      '2 late payments totalling 0.7 GRAM arrived after the order expired.',
      'The order stays expired.',
    ])
    expect(v.refundNote).toBe(true)
  })

  it('after-paid money: count and total, neutral refund note', () => {
    const v = detail(
      exceptions({
        after_paid_nano: `${0.2 * GRAM}`,
        after_paid_count: 1,
      }),
    )
    expect(v.state).toBe('after_paid')
    expect(v.title).toBe('Payment after paid')
    expect(v.lines).toEqual(['1 payment totalling 0.2 GRAM arrived after the order was already paid.'])
    expect(v.refundNote).toBe(true)
  })

  it('both late and after-paid: each count and total, and the order stays expired', () => {
    const v = detail(
      exceptions({
        requested_nano: `${GRAM}`,
        applied_nano: `${GRAM}`,
        late_nano: `${0.5 * GRAM}`,
        late_count: 1,
        after_paid_nano: `${0.2 * GRAM}`,
        after_paid_count: 1,
      }),
      { status: 'expired' },
    )
    expect(v.state).toBe('late_and_after_paid')
    expect(v.title).toBe('Late and after-paid payments')
    expect(v.lines).toEqual([
      '1 late payment totalling 0.5 GRAM arrived after the order expired.',
      '1 payment totalling 0.2 GRAM arrived after the order was already paid.',
      'The order stays expired.',
    ])
    expect(v.refundNote).toBe(true)
  })

  it('never promises a refund: the only refund copy is the neutral outside-Till line', () => {
    for (const state of ['excess', 'late', 'after_paid', 'late_and_after_paid'] as const) {
      const ex = exceptions({
        extra_nano: state === 'excess' ? `${GRAM}` : '0',
        late_nano: state.includes('late') ? '1' : '0',
        late_count: state.includes('late') ? 1 : 0,
        after_paid_nano: state !== 'excess' && state !== 'late' ? '1' : '0',
        after_paid_count: state !== 'excess' && state !== 'late' ? 1 : 0,
      })
      const v = buildExceptionDetail(ex, { status: state.includes('after') && !state.includes('late') ? 'paid' : 'expired' }, 'UTC')
      const text = [...v.lines].join(' ').toLowerCase()
      expect(text, state).not.toContain('refund will')
      expect(text, state).not.toContain('automatic')
      expect(text, state).not.toContain('sent back')
      expect(text, state).not.toContain('returned to')
    }
    // The refund copy itself is exactly the neutral outside-Till note.
    expect(REFUND_NOTE).toBe('Handle any refund outside Till.')
    expect(detail(exceptions({ extra_nano: `${GRAM}` })).refundNote).toBe(true)
    expect(detail(exceptions()).refundNote).toBe(false)
  })
})

describe('M12 payments list: kind, amount, time and tx_ref; attention flags', () => {
  it('marks late and after-paid rows as needing attention, allocated rows in order', () => {
    const v = detail(
      exceptions({
        payments: [
          { kind: 'allocated', amount_nano: `${4 * GRAM}`, chain_time: '2026-11-28T10:00:00Z', tx_ref: 'a1b2c3d4' },
          { kind: 'late', amount_nano: `${0.5 * GRAM}`, chain_time: '2026-11-28T11:00:00Z', tx_ref: 'deadbeef' },
          { kind: 'after_paid', amount_nano: `${0.2 * GRAM}`, chain_time: '2026-11-28T12:00:00Z', tx_ref: 'cafe1234' },
        ],
        late_nano: `${0.5 * GRAM}`,
        late_count: 1,
        after_paid_nano: `${0.2 * GRAM}`,
        after_paid_count: 1,
      }),
    )
    expect(v.payments.map(p => [p.kindLabel, p.amountGram, p.txRef, p.needsAttention])).toEqual([
      ['Allocated', '4 GRAM', 'a1b2c3d4', false],
      ['Late', '0.5 GRAM', 'deadbeef', true],
      ['After paid', '0.2 GRAM', 'cafe1234', true],
    ])
    expect(v.attentionCount).toBe(2)
    expect(v.payments.every(p => p.time.length > 0)).toBe(true)
  })

  it('reports truncation honestly', () => {
    const v = detail(exceptions({ truncated: true, payments: [] }))
    expect(v.truncated).toBe(true)
  })
})

describe('M12 settlementCaption: "Standard settlement" replaced only when misleading', () => {
  it('keeps the exact M11 caption without exceptions (older server)', () => {
    expect(settlementCaption({ kind: 'standard' }, null)).toBe('From the payment watcher: Standard settlement')
    expect(settlementCaption(
      { kind: 'delayed_confirmation', chain_time: '2026-11-28T10:00:00Z', processed_at: '2026-11-28T10:05:00Z' },
      null,
    )).toBe('From the payment watcher: Delayed confirmation (chain 2026-11-28T10:00:00Z, processed 2026-11-28T10:05:00Z)')
  })

  it('replaces "Standard settlement" when late or after-paid money exists', () => {
    expect(settlementCaption({ kind: 'standard' }, exceptions({ late_count: 1, late_nano: '1' }))).toBe(
      'From the payment watcher: exceptional payments recorded — see the payment exceptions below.',
    )
    expect(settlementCaption({ kind: 'standard' }, exceptions({ after_paid_count: 1, after_paid_nano: '1' }))).toBe(
      'From the payment watcher: exceptional payments recorded — see the payment exceptions below.',
    )
  })

  it('keeps a non-standard provenance label even with exceptions, and normal exceptions alone', () => {
    const delayed = { kind: 'delayed_confirmation' as const, chain_time: '2026-11-28T10:00:00Z', processed_at: '2026-11-28T10:05:00Z' }
    expect(settlementCaption(delayed, exceptions({ late_count: 1, late_nano: '1' }))).toBe(
      'From the payment watcher: Delayed confirmation (chain 2026-11-28T10:00:00Z, processed 2026-11-28T10:05:00Z)',
    )
    // A normal settlement with NO late/after money keeps "Standard settlement".
    expect(settlementCaption({ kind: 'standard' }, exceptions())).toBe('From the payment watcher: Standard settlement')
  })
})

// ---------------------------------------------------------------------------
// Lens: the short exception line on the order detail page (docs/88 §4.B)
// ---------------------------------------------------------------------------

describe('M12 exceptionShortLine: within the 28-char budget, longest first', () => {
  it('returns null without exceptions and for an unexceptional order', () => {
    expect(exceptionShortLine(null, 'WAITING')).toBeNull()
    expect(exceptionShortLine(exceptions(), 'PAID')).toBeNull()
  })

  it('late payments: count + total when it fits, else the stays-expired line', () => {
    const fits = exceptionShortLine(exceptions({ late_count: 1, late_nano: `${0.5 * GRAM}` }), 'EXPIRED')
    expect(fits).not.toBeNull()
    expect(fits![0]).toBe('1 LATE 0.5 GRAM')
    // The exact 19.999999999 total still fits with the count.
    expect(fitLensLine(exceptionShortLine(exceptions({ late_count: 2, late_nano: `${19.999999999 * GRAM}` }), 'EXPIRED')!, 28)).toBe('2 LATE 19.999999999 GRAM')
    // An 8-integer-digit total no longer fits with the count: the stays-expired line wins.
    expect(fitLensLine(exceptionShortLine(exceptions({ late_count: 12, late_nano: '99999999999999999' }), 'EXPIRED')!, 28)).toBe('12 LATE | STAYS EXPIRED')
  })

  it('after-paid, both, and extra-only variants', () => {
    expect(exceptionShortLine(exceptions({ after_paid_count: 1, after_paid_nano: `${0.2 * GRAM}` }), 'PAID')![0]).toBe('1 AFTER PAID 0.2 GRAM')
    expect(exceptionShortLine(exceptions({ late_count: 1, late_nano: '1', after_paid_count: 2, after_paid_nano: '2' }), 'EXPIRED')![0]).toBe('1 LATE +2 AFTER PAID')
    // Extra on a non-paid order shows; on a PAID order the hero line already carries it.
    expect(exceptionShortLine(exceptions({ extra_nano: `${0.1 * GRAM}` }), 'EXPIRED')![0]).toBe('+0.1 EXTRA RECEIVED')
    expect(exceptionShortLine(exceptions({ extra_nano: `${0.1 * GRAM}` }), 'PAID')).toBeNull()
  })

  it('the longest candidate that fits the 28-char budget is printable ASCII', () => {
    const cases: Array<OrderExceptions> = [
      exceptions({ late_count: 1, late_nano: `${0.5 * GRAM}` }),
      exceptions({ late_count: 12, late_nano: `${19.999999999 * GRAM}` }),
      exceptions({ after_paid_count: 3, after_paid_nano: `${19.999999999 * GRAM}` }),
      exceptions({ late_count: 9, late_nano: '1', after_paid_count: 9, after_paid_nano: '2' }),
      exceptions({ extra_nano: `${19.999999999 * GRAM}` }),
    ]
    for (const ex of cases) {
      const line = exceptionShortLine(ex, 'EXPIRED')
      expect(line, 'an exceptional order always has a fitting line').not.toBeNull()
      const picked = fitLensLine(line!, 28)
      expect(picked, 'a candidate always fits 28 chars').not.toBeNull()
      expect(picked!.length).toBeLessThanOrEqual(28)
      expect(picked!).toMatch(/^[\x20-\x7e]*$/)
    }
  })
})

describe('M12 lens order detail page 1: the short line renders in the real app', () => {
  const expiredTerminal = (customer = 'alex', amountNano = '2000000000'): OrderSnapshot =>
    order(OPEN_CODE, {
      customer,
      amount_nano: amountNano,
      status: 'expired',
      expires_at: iso(T0 - 60_000),
      terminal_at: iso(T0 - 60_000),
      remaining_nano: amountNano,
    })

  const openDetail = (h: Harness, o: OrderSnapshot): void => {
    h.app.applySnapshot(
      snapshot({ capabilities: ['get_order'], open_orders: [], recent_terminal_orders: [o] }),
      true,
    )
    open(h, 'history')
    click(h) // the first history row
  }

  const detailReply = (o: OrderSnapshot, ex: OrderExceptions | null): OrderDetailMessage => ({
    type: 'order_detail',
    order: o,
    reconciliation: { kind: 'standard' },
    ...(ex !== null ? { exceptions: ex } : {}),
  })

  const lens = (h: Harness) => {
    const v = h.app.getState().lensView
    return {
      status: v.regions.status,
      primary: v.regions.primary.split('\n'),
      footer: v.regions.footer.split('\n'),
      rows: v.rowIds as readonly string[],
      focus: v.focusedRowId,
      violations: v.budgetViolations as readonly string[],
    }
  }

  it('shows the late line with the count and total, within budgets and without touching rows', () => {
    const o = expiredTerminal()
    const h = createHarness()
    openDetail(h, o)
    const before = lens(h)
    expect(before.footer[1]).toBe('Down: [Repeat Charge]')
    h.app.handleOrderDetail(detailReply(o, exceptions({
      requested_nano: '2000000000',
      applied_nano: '0',
      payments: [],
      late_nano: '500000000',
      late_count: 1,
    })))
    const during = lens(h)
    expect(during.status).toBe('...2M6R8X EXPIRED P1/2')
    expect(during.primary).toEqual(['UNPAID 2 GRAM', '@alex'])
    expect(during.footer[1]).toBe('1 LATE 0.5 GRAM')
    expect(during.violations).toEqual([])
    expect(during.rows).toEqual(before.rows)
    expect(during.focus).toBe(before.focus)
    // An unrelated server error leaves the exception line in place (only a seller
    // navigation notice outranks it, per the frozen footer grammar).
    h.app.handleServerError({ type: 'error', message: 'Some other error' })
    expect(lens(h).footer[1]).toBe('1 LATE 0.5 GRAM')
  })

  it('keeps the exact M11 detail when the server sends no exceptions (older server)', () => {
    const o = expiredTerminal()
    const h = createHarness()
    openDetail(h, o)
    h.app.handleOrderDetail(detailReply(o, null))
    const view = lens(h)
    expect(view.footer[1]).toBe('Down: [Repeat Charge]') // the ordinary row footer hint
    expect(view.violations).toEqual([])
  })

  it('resets the exceptions when the detail is reopened (no stale exceptions)', () => {
    const o = expiredTerminal()
    const h = createHarness()
    openDetail(h, o)
    h.app.handleOrderDetail(detailReply(o, exceptions({ late_count: 1, late_nano: '500000000', payments: [] })))
    expect(lens(h).footer[1]).toBe('1 LATE 0.5 GRAM')
    // Leaving the detail drops it; reopening shows the M11 detail until a fresh reply.
    open(h, 'home')
    open(h, 'history')
    click(h)
    expect(lens(h).footer[1]).toBe('Down: [Repeat Charge]')
    h.app.handleOrderDetail(detailReply(o, exceptions({ late_count: 1, late_nano: '500000000', payments: [] })))
    expect(lens(h).footer[1]).toBe('1 LATE 0.5 GRAM')
  })
})

describe('M12 notice mid-line candidates stay pure and bounded', () => {
  it('lists the amount|handle candidates longest first, never truncated', () => {
    expect(expiryNoticeMidCandidates({ code: OPEN_CODE, amountNano: '1000000000', customer: 'bob' })).toEqual([
      '1 GRAM | @bob',
      '1G | @bob',
      '1 | @bob',
      '1 GRAM',
      '1 GRAM',
      'Amount: see companion',
    ])
    // With a 32-char handle no combined line fits 28; the fitter degrades to the amount.
    const longHandle = expiryNoticeMidCandidates({ code: OPEN_CODE, amountNano: '1000000000', customer: HANDLE_32 })
    expect(fitLensLine(longHandle, 28)).toBe('1 GRAM')
  })
})

describe('M12 answerPageCount regression pin (concise pages untouched by M12)', () => {
  it('still counts only actual line pages and item pairs', () => {
    const base = {
      voiceId: 'v1',
      query: 'TODAY_SALES' as const,
      title: 'TODAY',
      lines: ['3 sales', '4.5 GRAM'],
      items: [] as never[],
      transcript: '',
      simulation: false,
    }
    expect(answerPageCount(base)).toBe(1)
    expect(answerPageCount({ ...base, lines: [] })).toBe(0)
  })
})
