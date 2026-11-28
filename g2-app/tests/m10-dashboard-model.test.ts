/**
 * M10 dashboard model tests (docs/77 §3.2/§3.3/§4.3) — the pure view-model layer.
 *
 * Every figure in these tests comes from snapshot-shaped fixtures (the authenticated
 * backend data); the assertions pin the status pill mapping (including underpaid with
 * the remaining amount), the overview numbers with exact BigInt nano sums, the
 * recent-activity merge, the transaction filters, the customer search and the honest
 * per-customer "today" figure, plus time zone formatting and reconciliation copy.
 */
import { describe, expect, it } from 'vitest'
import {
  buildOverview,
  connectionHealth,
  displayConnectionText,
  filterCustomers,
  formatTimeInZone,
  mergeOrders,
  paidTodayGramByCustomer,
  recentActivity,
  reconciliationLabel,
  statusPill,
  sumNano,
  transactionRows,
  transactionsEmptyText,
  DASHBOARD_FILTERS,
  type DashboardFilter,
} from '../src/ui/dashboard-model'
import { iso, order, paidOrder, snapshot, T0, OPEN_CODE, PAID_CODE } from './m7b-helpers'
import type { OrderSnapshot, ResolvedProblem } from '../src/types'

const GRAM = 1_000_000_000

describe('M10 status pill mapping (§3.2)', () => {
  it('maps every backend status', () => {
    expect(statusPill('paid')).toEqual({ label: 'Paid', tone: 'success', remainingNano: null })
    expect(statusPill('pending')).toEqual({ label: 'Awaiting payment', tone: 'accent', remainingNano: null })
    expect(statusPill('expired')).toEqual({ label: 'Expired', tone: 'neutral', remainingNano: null })
    expect(statusPill('cancelled')).toEqual({ label: 'Cancelled', tone: 'neutral', remainingNano: null })
  })

  it('maps underpaid to Partial and carries the remaining amount', () => {
    expect(statusPill('underpaid', '200000000')).toEqual({
      label: 'Partial',
      tone: 'warning',
      remainingNano: '200000000',
    })
    expect(statusPill('underpaid').remainingNano).toBeNull()
  })

  it('shows an unknown value verbatim as neutral, never mislabelled', () => {
    expect(statusPill('held')).toEqual({ label: 'held', tone: 'neutral', remainingNano: null })
  })
})

describe('M10 connection health mapping', () => {
  it('maps every connection state to a tone', () => {
    expect(connectionHealth('authenticated').tone).toBe('success')
    expect(connectionHealth('offline').label).toBe('Reconnecting')
    expect(connectionHealth('unpaired').label).toBe('Not paired')
    expect(connectionHealth('auth_error').tone).toBe('danger')
    expect(connectionHealth('origin_error').label).toBe('Origin blocked')
    expect(connectionHealth('connecting').tone).toBe('accent')
    expect(connectionHealth('authenticating').label).toBe('Connecting')
  })
})

describe('M10 money helpers (BigInt only)', () => {
  it('sums nano decimal strings exactly (no floating point)', () => {
    expect(sumNano(['1', '999999999', '2'])).toBe(String(1_000_000_002))
    expect(sumNano([])).toBe('0')
    expect(sumNano(['not-a-number', '5'])).toBe('5')
    const huge = [`${12 * GRAM}`, `${34 * GRAM}`, '500000001']
    expect(sumNano(huge)).toBe(String(46 * GRAM + 500_000_001))
  })
})

describe('M10 overview (§4.3)', () => {
  it('derives every figure from the snapshot; unknown without one', () => {
    const view = buildOverview({
      snapshot: snapshot({
        today: { count: 3, total_nano: String(2 * GRAM) },
        business_date: '2026-11-26',
        timezone: 'Asia/Dubai',
        open_orders: [order(OPEN_CODE), order('TILL-C2', { remaining_nano: '300000000' })],
        problems: [],
      }),
      openOrders: [
        order(OPEN_CODE),
        order('TILL-C2', { remaining_nano: '300000000', status: 'underpaid', received_nano: '200000000' }),
      ],
      activeProblems: [],
    })
    expect(view.hasSnapshot).toBe(true)
    expect(view.todayNano).toBe(String(2 * GRAM))
    expect(view.todayGram).toBe('2 GRAM')
    expect(view.paidCount).toBe(3)
    expect(view.awaitingCount).toBe(2)
    expect(view.awaitingRemainingGram).toBe('0.8 GRAM') // 0.5 + 0.3, exact BigInt sum
    expect(view.attentionCount).toBe(0)
    expect(view.businessDate).toBe('2026-11-26')
    expect(view.timezone).toBe('Asia/Dubai')
  })

  it('returns explicit unknowns when no snapshot exists (never fabricated)', () => {
    const view = buildOverview({ snapshot: null, openOrders: [], activeProblems: [] })
    expect(view.hasSnapshot).toBe(false)
    expect(view.todayNano).toBeNull()
    expect(view.todayGram).toBeNull()
    expect(view.paidCount).toBeNull()
  })

  it('counts only active problems for Needs attention', () => {
    const problems = [
      { key: 'p1', kind: 'underpaid', dismissible: true } as unknown as ResolvedProblem,
      { key: 'p2', kind: 'watcher_error', dismissible: false } as unknown as ResolvedProblem,
    ]
    const view = buildOverview({ snapshot: snapshot(), openOrders: [], activeProblems: problems })
    expect(view.attentionCount).toBe(2)
  })
})

describe('M10 order merge and recent activity', () => {
  it('merges open and terminal orders newest first, deduped by code, snapshot copy wins', () => {
    const open = [order(OPEN_CODE, { created_at: iso(T0 - 30_000) })]
    const terminal = [paidOrder(PAID_CODE, { paid_at: iso(T0 - 10_000), terminal_at: iso(T0 - 10_000) })]
    const olderPage = [paidOrder('TILL-OLD1', { paid_at: iso(T0 - 86_400_000), terminal_at: iso(T0 - 86_400_000) })]
    const duplicate = paidOrder(PAID_CODE, { received_nano: '999' })
    const merged = mergeOrders(open, terminal, olderPage, [duplicate])
    // Newest first: the paid order (10s ago) precedes the open order (30s ago).
    expect(merged.map(o => o.code)).toEqual([PAID_CODE, OPEN_CODE, 'TILL-OLD1'])
    // The first list (live snapshot) wins for a duplicate code.
    expect(merged[0].received_nano).toBe(paidOrder(PAID_CODE).received_nano)
  })

  it('caps recent activity at 6, newest first', () => {
    const many: OrderSnapshot[] = Array.from({ length: 9 }, (_, i) =>
      order(`TILL-R${i}`, { created_at: iso(T0 - (i + 1) * 60_000) }),
    )
    const recent = recentActivity(many.slice(0, 5), many.slice(5))
    expect(recent.length).toBe(6)
    expect(recent[0].code).toBe('TILL-R0')
    expect(recent[5].code).toBe('TILL-R5')
  })
})

describe('M10 transaction filters (§4.3 Transactions)', () => {
  const orders = [
    order('TILL-A', { status: 'pending' }),
    order('TILL-B', { status: 'underpaid' }),
    paidOrder('TILL-C'),
    order('TILL-D', { status: 'expired' }),
    order('TILL-E', { status: 'cancelled' }),
  ]
  const problems: ResolvedProblem[] = [
    {
      key: 'underpaid:TILL-B:100',
      kind: 'underpaid',
      dismissible: true,
      fullCode: 'TILL-B',
      displayRef: 'B',
      customer: 'alex',
      amountNano: '500000000',
      receivedNano: '100',
      remainingNano: '499999900',
      message: null,
      observedAt: iso(T0),
    },
    {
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
      observedAt: iso(T0),
    },
  ]

  it('offers exactly the six documented filters', () => {
    expect(DASHBOARD_FILTERS.map(f => f.id)).toEqual([
      'all',
      'awaiting',
      'paid',
      'expired',
      'cancelled',
      'attention',
    ])
  })

  it('filters orders per the segmented control (Awaiting = pending + underpaid)', () => {
    const codes = (filter: DashboardFilter) =>
      transactionRows({ orders, problems: [], filter })
        .map(row => (row.kind === 'order' ? row.order.code : row.problem.key))
    expect(codes('all')).toEqual(['TILL-A', 'TILL-B', 'TILL-C', 'TILL-D', 'TILL-E'])
    expect(codes('awaiting')).toEqual(['TILL-A', 'TILL-B'])
    expect(codes('paid')).toEqual(['TILL-C'])
    expect(codes('expired')).toEqual(['TILL-D'])
    expect(codes('cancelled')).toEqual(['TILL-E'])
  })

  it('shows the problems under Needs attention, with kind and message preserved', () => {
    const rows = transactionRows({ orders, problems, filter: 'attention' })
    expect(rows.every(row => row.kind === 'problem')).toBe(true)
    expect(rows.map(row => (row.kind === 'problem' ? row.problem.kind : ''))).toEqual([
      'underpaid',
      'watcher_error',
    ])
    const watcher = rows[1]
    if (watcher.kind === 'problem') {
      expect(watcher.problem.message).toBe('Chain watcher error; new charges paused')
    }
  })

  it('gives every filter an honest empty-state sentence', () => {
    for (const filter of DASHBOARD_FILTERS) {
      expect(transactionsEmptyText(filter.id).length).toBeGreaterThan(0)
    }
  })
})

describe('M10 customers (§4.3)', () => {
  const roster = [
    { customer_id: 1, username: 'alex' },
    { customer_id: 2, username: 'mariam' },
    { customer_id: 3, username: 'Carol' },
  ]

  it('searches the roster by name, case-insensitively, without altering it', () => {
    expect(filterCustomers(null, 'a')).toBeNull() // no roster capability: stays null
    expect(filterCustomers(roster, 'car')!.map(c => c.username)).toEqual(['Carol'])
    expect(filterCustomers(roster, 'ALEX')!.map(c => c.username)).toEqual(['alex'])
    expect(filterCustomers(roster, 'a')!.length).toBe(3) // a is a substring of all three
    expect(filterCustomers(roster, '  ')!.length).toBe(3) // blank query: the whole roster
    expect(filterCustomers(roster, 'zzz')).toEqual([])
  })

  it('computes the optional per-customer today figure only from paid snapshot orders', () => {
    const paid = [
      paidOrder('TILL-P1', { customer: 'alex' }),
      paidOrder('TILL-P2', { customer: 'alex', amount_nano: String(GRAM) }),
      order('TILL-OPEN', { customer: 'alex' }), // pending: not counted
      paidOrder('TILL-P3', { customer: 'mariam', amount_nano: '300000000' }),
      order('TILL-X', { customer: 'zoe', status: 'cancelled' }), // not paid: not counted
    ]
    const figures = paidTodayGramByCustomer(paid)
    expect(figures.get('alex')).toBe('1.5 GRAM')
    expect(figures.get('mariam')).toBe('0.3 GRAM')
    expect(figures.has('zoe')).toBe(false)
    expect(figures.size).toBe(2)
  })
})

describe('M10 time formatting (§3.2 Time)', () => {
  it('formats an ISO stamp in the business time zone and never throws', () => {
    const text = formatTimeInZone(iso(T0), 'Asia/Dubai')
    expect(text.length).toBeGreaterThan(0)
    expect(text).not.toContain('Invalid')
  })

  it('falls back to the raw string for an invalid stamp or an invalid zone', () => {
    expect(formatTimeInZone('not-a-date', 'Asia/Dubai')).toBe('not-a-date')
    expect(formatTimeInZone(iso(T0), 'Not/AZone')).toBe(iso(T0))
  })
})

describe('M10 glasses view copy (§4.3)', () => {
  it('uses the exact plain-language display connection sentences', () => {
    expect(displayConnectionText('native_connected').label).toBe('Connected through Even Hub')
    expect(displayConnectionText('preview_sim').label).toBe('Simulated in this browser (developer mode)')
    expect(displayConnectionText('preview_sim').tone).toBe('warning')
    expect(displayConnectionText('native_unavailable').explanation).toBe(
      'Open Till from the Even Hub app to use your glasses. This browser can still manage your account.',
    )
  })
})

describe('M10 reconciliation label (§4.3 detail panel)', () => {
  it('labels every reconciliation kind from the payment watcher', () => {
    expect(reconciliationLabel({ kind: 'standard' })).toBe('Standard settlement')
    expect(reconciliationLabel({ kind: 'delayed_confirmation', chain_time: 'c', processed_at: 'p' })).toBe(
      'Delayed confirmation (chain c, processed p)',
    )
    expect(
      reconciliationLabel({
        kind: 'allocation_correction',
        chain_time: 'c',
        observed_at: 'o',
        corrected_at: 'r',
      }),
    ).toBe('Offline allocation correction (chain c, observed o, corrected r)')
  })
})
