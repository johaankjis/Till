/**
 * M7C client (docs/49 §2, docs/52): runtime capability detection, parameterised prepare,
 * multi-customer roster, cross-day history paging, read-only detail provenance, and
 * mixed-version safety against a pre-M7C (fe29b70) backend.
 */
import { describe, expect, it } from 'vitest'
import { MAX_LENS_CUSTOMERS } from '../src/merchant-model'
import { TillFlowStore } from '../src/flow-state'
import { TillWsClient, parseServerMessage, type WebSocketLike } from '../src/ws-client'
import type {
  ClientCommandMessage,
  CustomerRosterEntry,
  OrderDetailMessage,
  OrderSnapshot,
  OrdersPageMessage,
  SnapshotMessage,
} from '../src/types'
import {
  HANDLE_32,
  OPEN_CODE,
  PAID_CODE,
  T0,
  boot,
  click,
  confirmFrame,
  createHarness,
  down,
  driveTo,
  focusOf,
  focusRow,
  iso,
  lockEditor,
  open,
  order,
  paidOrder,
  screenOf,
  standardSnapshot,
  up,
  type Harness,
} from './m7b-helpers'

const CAPS = ['prepare_params', 'customers', 'list_orders', 'get_order']
const ROSTER: CustomerRosterEntry[] = [
  { customer_id: 1001, username: 'alex' },
  { customer_id: 1003, username: 'bob' },
  { customer_id: 1002, username: 'maria_coffee_roasters' },
  { customer_id: 1004, username: HANDLE_32 },
]

function capable(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return standardSnapshot({ capabilities: [...CAPS], customers: ROSTER.map(c => ({ ...c })), ...overrides })
}

const OLD_1 = 'TILL-HST222222222'
const OLD_2 = 'TILL-HST333333333'
const OLD_3 = 'TILL-HST444444444'
const DAY = 86_400_000

function pastPaid(code: string, daysAgo: number, overrides: Partial<OrderSnapshot> = {}): OrderSnapshot {
  const created = T0 - daysAgo * DAY
  return paidOrder(code, {
    created_at: iso(created),
    paid_at: iso(created + 60_000),
    terminal_at: iso(created + 60_000),
    ...overrides,
  })
}

function page(before: string | null, orders: OrderSnapshot[], nextBefore: string | null): OrdersPageMessage {
  return { type: 'orders_page', before, orders, next_before: nextBefore }
}

function detail(o: OrderSnapshot, reconciliation: OrderDetailMessage['reconciliation']): OrderDetailMessage {
  return { type: 'order_detail', order: o, reconciliation }
}

const m7cCommands = (h: Harness): ClientCommandMessage[] =>
  h.sent.filter(
    c => c.type === 'list_orders' || c.type === 'get_order' || (c.type === 'prepare_charge' && Object.keys(c).length > 1),
  )

function prepareFrom(h: Harness): ClientCommandMessage | undefined {
  return h.sent.filter(c => c.type === 'prepare_charge').at(-1)
}

function pickCustomer(h: Harness, id: number): void {
  open(h, 'customer')
  focusRow(h, `customer:${id}`)
  click(h)
}

function pickPreset(h: Harness, nano: string): void {
  open(h, 'amount')
  focusRow(h, `preset:${nano}`)
  click(h)
}

// ---------------------------------------------------------------------------

describe('M7C capability detection and mixed-version safety', () => {
  it('pre-M7C snapshot (no capabilities): exactly the M7B protocol and honest notes', () => {
    const h = createHarness()
    boot(h, standardSnapshot())
    open(h, 'new')
    pickPreset(h, '2000000000')
    expect(h.app.getState().lensView.regions.footer).toContain('Server offers 0.5 GRAM only')
    open(h, 'customer')
    expect(h.app.getState().lensView.regions.primary).toBe('SINGLE CUSTOMER MODE\nServer picks the customer')
    open(h, 'server')
    open(h, 'prepare')
    expect(prepareFrom(h)).toEqual({ type: 'prepare_charge' })
    // Today-only history: no [Load Older]; detail never requests get_order.
    h.app.handleConfirmDraft(confirmFrame('d-old'))
    click(h) // discard (safe default)
    open(h, 'home')
    open(h, 'history')
    expect(h.app.getState().lensView.rowIds).not.toContain('older')
    click(h)
    expect(screenOf(h)).toBe('HISTORY_DETAIL')
    expect(h.app.getState().nav.detail?.audit).toBe('snapshot')
    expect(m7cCommands(h)).toEqual([])
  })

  it('new client + old server that only sends a roster (no capability marker) never sends params, list_orders or get_order', () => {
    const h = createHarness()
    boot(h, standardSnapshot({ customers: ROSTER }))
    open(h, 'new')
    pickCustomer(h, 1002)
    pickPreset(h, '5000000000')
    open(h, 'prepare')
    expect(prepareFrom(h)).toEqual({ type: 'prepare_charge' })
    // The old server answers with its fixed terms: blocked as SERVER TERMS DIFFER (5C).
    h.app.handleConfirmDraft(confirmFrame('d-fixed'))
    expect(screenOf(h)).toBe('CONFIRM_BLOCKED')
    expect(h.app.getState().lensView.regions.primary.split('\n')[0]).toBe('SERVER TERMS DIFFER')
    open(h, 'home')
    open(h, 'history')
    expect(h.app.getState().lensView.rowIds).not.toContain('older')
    click(h)
    expect(m7cCommands(h)).toEqual([])
    expect(h.app.store.requestOrdersPage(null, 20)).toBe(false)
    expect(h.app.store.requestOrderDetail(OPEN_CODE)).toBe(false)
    expect(h.app.store.requestPrepareCharge({ amount_nano: '1000000000' })).toBe(false)
    expect(m7cCommands(h)).toEqual([])
  })

  it('capability is read from the CURRENT snapshot: reconnecting to an old server reverts to M7B behaviour', () => {
    const h = createHarness()
    boot(h, capable())
    open(h, 'new')
    pickPreset(h, '1000000000')
    h.connected = false
    h.app.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 })
    h.connected = true
    h.app.setConnecting()
    h.app.setAuthenticating()
    h.app.applySnapshot(standardSnapshot(), true) // downgraded server: no marker
    h.sent.length = 0
    focusRow(h, 'prepare')
    expect(h.app.getState().lensView.regions.footer).toContain('Server offers 0.5 GRAM only')
    click(h)
    expect(h.sent.filter(c => c.type === 'prepare_charge')).toEqual([{ type: 'prepare_charge' }])
  })

  it('store-level guards refuse M7C commands without the marker and malformed params with it', () => {
    const sent: ClientCommandMessage[] = []
    const store = new TillFlowStore({ sendCommand: c => (sent.push(c), true) })
    store.setConnecting()
    store.setAuthenticating()
    store.applySnapshot(standardSnapshot(), true)
    expect(store.requestPrepareCharge({ customer_id: 1002 })).toBe(false)
    expect(store.requestOrdersPage(null, 20)).toBe(false)
    expect(store.requestOrderDetail(OPEN_CODE)).toBe(false)
    store.applySnapshot(capable(), false)
    for (const bad of [
      { customer_id: 0 },
      { customer_id: -1 },
      { customer_id: 1.5 },
      { amount_nano: '0' },
      { amount_nano: '20000000001' },
      { amount_nano: '01' },
      { amount_nano: '1.5' },
    ]) {
      expect(store.requestPrepareCharge(bad)).toBe(false)
    }
    expect(sent).toEqual([])
    expect(store.requestPrepareCharge({ customer_id: 1002, amount_nano: '20000000000' })).toBe(true)
    expect(sent).toEqual([{ type: 'prepare_charge', customer_id: 1002, amount_nano: '20000000000' }])
  })
})

describe('M7C parameterised prepare (owner scope 1-3)', () => {
  it('a non-default customer and a preset reach prepare_charge exactly; server terms are confirmed with Down+Click', () => {
    const h = createHarness()
    boot(h, capable())
    open(h, 'new')
    expect(focusOf(h)).toBe('customer') // several customers, none chosen yet (docs48 hub default)
    pickCustomer(h, 1002)
    pickPreset(h, '2000000000')
    const hub = h.app.getState().lensView
    expect(hub.regions.primary).toBe('@maria_coffee_roasters\n2 GRAM')
    expect(hub.combinedText).not.toContain('0.5 GRAM only')
    click(h) // [Prepare Draft ->]
    expect(prepareFrom(h)).toEqual({ type: 'prepare_charge', customer_id: 1002, amount_nano: '2000000000' })
    h.app.handleConfirmDraft(confirmFrame('d-m', { customer: 'maria_coffee_roasters', amount_nano: '2000000000' }))
    const card = h.app.getState().lensView
    expect(card.merchantScreen).toBe('CONFIRM_CHARGE')
    expect(card.regions.primary).toBe('2 GRAM\n@maria_coffee_roasters')
    expect(focusOf(h)).toBe('discard')
    click(h) // first click on a fresh card discards
    expect(h.sent.at(-1)).toEqual({ type: 'discard_draft' })
    click(h)
    h.app.handleConfirmDraft(confirmFrame('d-m2', { customer: 'maria_coffee_roasters', amount_nano: '2000000000' }))
    down(h)
    click(h)
    expect(h.sent.filter(c => c.type === 'confirm')).toEqual([{ type: 'confirm', draft_id: 'd-m2' }])
  })

  it('custom stepper amounts reach prepare_charge as exact nano strings', () => {
    const h = createHarness()
    boot(h, capable())
    open(h, 'new')
    open(h, 'amount')
    open(h, 'custom') // editing, value starts at the selection (0.5 GRAM), coarse stage
    click(h) // -> WHOLE (1 GRAM)
    up(h)
    up(h) // 2 GRAM
    click(h) // -> TENTHS (0.1 GRAM)
    for (let i = 0; i < 5; i += 1) up(h) // 2.5 GRAM
    click(h) // done: lock -> [Use 2.5 GRAM]
    expect(focusOf(h)).toBe('use')
    expect(h.app.getState().lensView.regions.primary).toBe('2.5 GRAM\nRange: 0.1 to 20 GRAM')
    click(h)
    focusRow(h, 'prepare')
    click(h)
    // No customer chosen: the field is omitted (server default), the amount is exact.
    expect(prepareFrom(h)).toEqual({ type: 'prepare_charge', amount_nano: '2500000000' })
  })

  it('maximum stepper amount and the 32-character handle render without truncation on the card', () => {
    const h = createHarness()
    boot(h, capable())
    open(h, 'new')
    pickCustomer(h, 1004)
    open(h, 'amount')
    open(h, 'custom')
    for (let i = 0; i < 60; i += 1) up(h) // clamped at 20 GRAM
    lockEditor(h)
    click(h) // [Use 20 GRAM]
    focusRow(h, 'prepare')
    click(h)
    expect(prepareFrom(h)).toEqual({ type: 'prepare_charge', customer_id: 1004, amount_nano: '20000000000' })
    h.app.handleConfirmDraft(confirmFrame('d-max', { customer: HANDLE_32, amount_nano: '20000000000' }))
    const card = h.app.getState().lensView
    expect(card.merchantScreen).toBe('CONFIRM_CHARGE')
    expect(card.lines.primary).toEqual([
      { text: '20 GRAM', kind: 'normal' },
      { text: `@${HANDLE_32}`, kind: 'handle' },
    ])
    expect(card.budgetViolations).toEqual([])
    expect(card.sendAvailable).toBe(true)
    expect(focusOf(h)).toBe('discard') // Discard-first even for the maximum amount
  })

  it('server terms that differ from the selection still block Send (5C), even with the capability', () => {
    for (const frame of [
      confirmFrame('d-a', { customer: 'maria_coffee_roasters', amount_nano: '1000000000' }),
      confirmFrame('d-c', { customer: 'alex', amount_nano: '2000000000' }),
    ]) {
      const h = createHarness()
      boot(h, capable())
      open(h, 'new')
      pickCustomer(h, 1002)
      pickPreset(h, '2000000000')
      click(h)
      h.app.handleConfirmDraft(frame)
      const view = h.app.getState().lensView
      expect(view.merchantScreen).toBe('CONFIRM_BLOCKED')
      expect(view.rowIds).toEqual(['reprepare', 'home'])
      expect(view.regions.primary.split('\n')[0]).toBe('SERVER TERMS DIFFER')
      down(h)
      click(h)
      up(h)
      click(h)
      expect(h.sent.some(c => c.type === 'confirm')).toBe(false)
    }
  })

  it('repeat charge pre-fills the server customer id and amount; prepare sends them (never confirms)', () => {
    const h = createHarness()
    const past = paidOrder(PAID_CODE, { customer_id: 1003, customer: 'bob', amount_nano: '5000000000' })
    boot(h, capable({ recent_terminal_orders: [past] }))
    open(h, 'history')
    focusRow(h, `order:${PAID_CODE}`)
    click(h)
    open(h, 'repeat')
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.sent.some(c => c.type === 'confirm' || c.type === 'prepare_charge')).toBe(false)
    click(h)
    expect(prepareFrom(h)).toEqual({ type: 'prepare_charge', customer_id: 1003, amount_nano: '5000000000' })
  })

  it('a server prepare refusal leaves the hub honest and sends nothing else', () => {
    const h = createHarness()
    boot(h, capable())
    open(h, 'new')
    pickCustomer(h, 1003)
    click(h)
    h.app.handleServerError({ type: 'error', message: 'Invalid customer' })
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.app.getState().lensView.regions.footer.split('\n')[1]).toBe('Invalid customer')
    expect(h.sent.filter(c => c.type === 'confirm')).toEqual([])
  })
})

describe('M7C customer roster', () => {
  it('shows at most 20 customers on the lens and points to the phone beyond that', () => {
    const roster = Array.from({ length: 25 }, (_, i) => ({
      customer_id: 2000 + i,
      username: `customer_${String(i).padStart(2, '0')}`,
    }))
    const h = createHarness()
    boot(h, capable({ customers: roster }))
    open(h, 'new')
    open(h, 'customer')
    const rows = h.app.getState().lensView.rowIds
    expect(rows.filter(r => r.startsWith('customer:'))).toHaveLength(MAX_LENS_CUSTOMERS)
    expect(rows.slice(-2)).toEqual(['more', 'back'])
    focusRow(h, 'more')
    const view = h.app.getState().lensView
    expect(view.regions.primary.split('\n')[0]).toBe('> +5 more on phone')
    expect(view.budgetViolations).toEqual([])
    const before = h.sent.length
    click(h)
    expect(screenOf(h)).toBe('CUSTOMER_SELECT')
    expect(h.sent.length).toBe(before)
    // Every visible customer row stays within the 34-char handle budget.
    focusRow(h, 'customer:2000')
    for (let i = 0; i < rows.length; i += 1) {
      expect(h.app.getState().lensView.budgetViolations).toEqual([])
      down(h)
    }
  })

  it('a roster update never moves focus off the chosen customer id', () => {
    const h = createHarness()
    boot(h, capable())
    open(h, 'new')
    open(h, 'customer')
    focusRow(h, 'customer:1002')
    h.app.applySnapshot(capable({ customers: [{ customer_id: 999, username: 'aaa_first' }, ...ROSTER] }), false)
    expect(focusOf(h)).toBe('customer:1002')
  })
})

describe('M7C history paging (list_orders)', () => {
  function onHistory(): Harness {
    const h = createHarness()
    boot(h, capable())
    open(h, 'history')
    return h
  }

  it('[Load Older] pages across business days; replies must match the outstanding request', () => {
    const h = onHistory()
    let rows = h.app.getState().lensView.rowIds
    expect(rows).toEqual(['filter', `order:${OPEN_CODE}`, `order:${PAID_CODE}`, 'older', 'home'])
    focusRow(h, 'older')
    expect(h.app.getState().lensView.regions.primary).toBe('OLDER ORDERS\nTap: load all days')
    click(h)
    expect(h.sent.at(-1)).toEqual({ type: 'list_orders', limit: 20 })
    expect(h.app.getState().lensView.regions.primary).toBe('LOADING OLDER ORDERS\nWaiting for server...')

    // Stale / unsolicited replies are ignored.
    h.app.handleOrdersPage(page('cursor-x', [pastPaid(OLD_3, 5)], null))
    expect(h.app.getState().nav.history.loaded).toBe(false)

    h.app.handleOrdersPage(page(null, [order(OPEN_CODE), pastPaid(OLD_1, 1), pastPaid(OLD_2, 2)], 'cursor-2'))
    rows = h.app.getState().lensView.rowIds
    expect(rows).toEqual([
      'filter',
      `order:${OPEN_CODE}`,
      `order:${PAID_CODE}`,
      `order:${OLD_1}`,
      `order:${OLD_2}`,
      'older',
      'home',
    ])
    // Focus moves from [Load Older] to the first newly loaded order.
    expect(focusOf(h)).toBe(`order:${OLD_1}`)
    const primary = h.app.getState().lensView.regions.primary.split('\n')
    expect(primary[0]).toBe('PAID 0.5 GRAM')
    expect(primary[1]).toMatch(/^\.\.\.222222 11-25 @alex$/) // another day: MM-DD, not HH:MM

    // A duplicate of the processed reply is now unsolicited.
    h.app.handleOrdersPage(page(null, [pastPaid(OLD_3, 9)], null))
    expect(h.app.getState().lensView.rowIds).not.toContain(`order:${OLD_3}`)

    focusRow(h, 'older')
    click(h)
    expect(h.sent.at(-1)).toEqual({ type: 'list_orders', before: 'cursor-2', limit: 20 })
    h.app.handleOrdersPage(page('cursor-2', [pastPaid(OLD_3, 3)], null))
    rows = h.app.getState().lensView.rowIds
    expect(rows).not.toContain('older') // oldest page reached
    expect(rows.at(-2)).toBe(`order:${OLD_3}`)
    expect(focusOf(h)).toBe(`order:${OLD_3}`)
    expect(h.app.getState().lensView.budgetViolations).toEqual([])
  })

  it('a page arriving after the seller left history is ignored; re-entering starts fresh', () => {
    const h = onHistory()
    focusRow(h, 'older')
    click(h)
    open(h, 'home')
    h.app.handleOrdersPage(page(null, [pastPaid(OLD_1, 1)], 'c'))
    open(h, 'history')
    expect(h.app.getState().nav.history.loaded).toBe(false)
    expect(h.app.getState().lensView.rowIds).not.toContain(`order:${OLD_1}`)
  })

  it('snapshot updates never move history focus; paged orders stay listed', () => {
    const h = onHistory()
    focusRow(h, 'older')
    click(h)
    h.app.handleOrdersPage(page(null, [pastPaid(OLD_1, 1), pastPaid(OLD_2, 2)], null))
    focusRow(h, `order:${OLD_2}`)
    h.app.applySnapshot(
      capable({ open_orders: [order('TILL-NEWNEWNEWNEW', { created_at: iso(T0 + 1000) }), order(OPEN_CODE)] }),
      false,
    )
    expect(focusOf(h)).toBe(`order:${OLD_2}`)
    expect(h.app.getState().lensView.rowIds).toContain('order:TILL-NEWNEWNEWNEW')
  })

  it('works while the watcher is unhealthy (read-only), while prepare stays refused', () => {
    const h = createHarness()
    boot(h, capable({ watcher: { status: 'error', last_checked_at: iso(T0) } }))
    open(h, 'history')
    focusRow(h, 'older')
    click(h)
    expect(h.sent.at(-1)).toEqual({ type: 'list_orders', limit: 20 })
    open(h, 'home')
    open(h, 'new')
    focusRow(h, 'prepare')
    click(h)
    expect(h.sent.some(c => c.type === 'prepare_charge')).toBe(false)
  })

  it('a cursor refusal ends the request; an unanswered request can be re-sent; disconnect clears it', () => {
    const h = onHistory()
    focusRow(h, 'older')
    click(h)
    click(h) // still pending: re-send the same request
    expect(h.sent.filter(c => c.type === 'list_orders')).toEqual([
      { type: 'list_orders', limit: 20 },
      { type: 'list_orders', limit: 20 },
    ])
    h.app.handleServerError({ type: 'error', message: 'Invalid cursor' })
    expect(h.app.getState().nav.history.pending).toBeNull()
    expect(h.app.getState().lensView.regions.footer).toContain('Older orders unavailable')
    click(h)
    h.connected = false
    h.app.handleDisconnected('closed', { attempt: 1, retryInMs: 500 })
    expect(h.app.getState().nav.history.pending).toBeNull()
  })

  it('empty today with capability still offers [Load Older]', () => {
    const h = createHarness()
    boot(h, capable({ open_orders: [], recent_terminal_orders: [] }))
    open(h, 'history')
    expect(h.app.getState().lensView.rowIds).toEqual(['new', 'older', 'home'])
    open(h, 'older')
    h.app.handleOrdersPage(page(null, [pastPaid(OLD_1, 1)], null))
    expect(h.app.getState().lensView.rowIds).toEqual(['filter', `order:${OLD_1}`, 'home'])
    expect(focusOf(h)).toBe(`order:${OLD_1}`)
  })
})

describe('M7C order detail and reconciliation provenance (get_order)', () => {
  function detailOf(o: OrderSnapshot, snap = capable({ recent_terminal_orders: [o] })): Harness {
    const h = createHarness()
    boot(h, snap)
    open(h, 'history')
    focusRow(h, `order:${o.code}`)
    click(h)
    return h
  }

  const page2 = (h: Harness): string[] => {
    if (h.app.getState().nav.detail?.page !== 2) open(h, 'page')
    return h.app.getState().lensView.regions.primary.split('\n')
  }

  it('requests get_order on open and shows 8C delayed-confirmation wording read-only', () => {
    const o = paidOrder('TILL-7F3K9Q2M6R8Y', { amount_nano: '2500000000', received_nano: '2500000000' })
    const h = detailOf(o)
    expect(h.sent.at(-1)).toEqual({ type: 'get_order', code: o.code })
    expect(page2(h)[1]).toBe('Audit: loading...')
    // A reply for another order is ignored.
    h.app.handleOrderDetail(detail(paidOrder(PAID_CODE), { kind: 'standard' }))
    expect(page2(h)[1]).toBe('Audit: loading...')
    h.app.handleOrderDetail(
      detail(o, { kind: 'delayed_confirmation', chain_time: '2026-11-25T20:04:16Z', processed_at: '2026-11-25T21:05:00Z' }),
    )
    const view = h.app.getState().lensView
    expect(view.regions.status).toBe('TILL-7F3K9Q2M6R8Y P2/2')
    expect(view.regions.primary).toBe('2.5 GRAM\ndelayed_confirmation (24h)')
    expect(view.rowIds).toEqual(['page', 'repeat', 'list', 'home']) // nothing can act on it
    expect(view.budgetViolations).toEqual([])
  })

  it('shows 8B allocation-correction wording', () => {
    const o = paidOrder('TILL-T6VY9DN42UHQ')
    const h = detailOf(o)
    h.app.handleOrderDetail(
      detail(o, {
        kind: 'allocation_correction',
        chain_time: '2026-11-25T20:04:16Z',
        observed_at: '2026-11-25T22:15:38Z',
        corrected_at: '2026-11-26T10:00:00Z',
      }),
    )
    page2(h)
    const view = h.app.getState().lensView
    expect(view.regions.status).toBe('ORDER ...N42UHQ | CORR P2/2')
    expect(view.regions.primary).toBe('0.5 GRAM\nallocation_correction (v5)')
    expect(view.budgetViolations).toEqual([])
  })

  it('standard settlement keeps the timing line; unknown order shows "not available"', () => {
    const o = paidOrder(PAID_CODE)
    const h = detailOf(o)
    h.app.handleOrderDetail(detail(o, { kind: 'standard' }))
    expect(page2(h)[1]).toMatch(/^PAID at \d\d:\d\d$/)

    const h2 = detailOf(o)
    h2.app.handleServerError({ type: 'error', message: 'Unknown order' })
    expect(page2(h2)[1]).toBe('Audit: not available')
  })

  it('a late detail after the seller left is ignored; queue inspect also requests get_order', () => {
    const o = paidOrder(PAID_CODE)
    const h = detailOf(o)
    open(h, 'list')
    h.app.handleOrderDetail(detail(o, { kind: 'standard' }))
    expect(h.app.getState().nav.detail?.reconciliation ?? null).toBeNull()

    const q = createHarness()
    boot(q, capable())
    open(q, 'queue')
    open(q, 'inspect')
    expect(q.sent.at(-1)).toEqual({ type: 'get_order', code: OPEN_CODE })
  })

  it('a paged (older) order opens detail from the page copy and refreshes from order_detail', () => {
    const h = createHarness()
    boot(h, capable())
    open(h, 'history')
    focusRow(h, 'older')
    click(h)
    const old = pastPaid(OLD_1, 3, { amount_nano: '1000000000', received_nano: '1000000000' })
    h.app.handleOrdersPage(page(null, [old], null))
    click(h) // focus moved to OLD_1
    expect(screenOf(h)).toBe('HISTORY_DETAIL')
    expect(h.sent.at(-1)).toEqual({ type: 'get_order', code: OLD_1 })
    expect(h.app.getState().lensView.regions.primary.split('\n')[0]).toBe('PAID 1 GRAM')
    h.app.handleOrderDetail(detail({ ...old, received_nano: '1200000000', extra_nano: '200000000' }, { kind: 'standard' }))
    expect(h.app.getState().lensView.regions.primary.split('\n')[0]).toBe('PAID 1 GRAM +0.2 EXTRA')
    expect(page2(h)[1]).toMatch(/^PAID at 11-23$/)
    open(h, 'list')
    expect(screenOf(h)).toBe('HISTORY_LIST')
    expect(h.app.getState().nav.history.orders.map(o => o.code)).toEqual([OLD_1]) // pages kept
  })
})

describe('M7C ws-client frames', () => {
  const order0 = order(OPEN_CODE)

  it('parses valid orders_page and order_detail frames', () => {
    expect(parseServerMessage(JSON.stringify({ type: 'orders_page', before: null, orders: [order0], next_before: 'abc_-1' }))).toEqual(
      { type: 'orders_page', before: null, orders: [order0], next_before: 'abc_-1' },
    )
    expect(
      parseServerMessage(
        JSON.stringify({
          type: 'order_detail',
          order: order0,
          reconciliation: { kind: 'delayed_confirmation', chain_time: '2026-11-25T20:04:16Z', processed_at: '2026-11-25T21:05:00Z', extra: 1 },
        }),
      ),
    ).toEqual({
      type: 'order_detail',
      order: order0,
      reconciliation: { kind: 'delayed_confirmation', chain_time: '2026-11-25T20:04:16Z', processed_at: '2026-11-25T21:05:00Z' },
    })
  })

  it.each([
    { type: 'orders_page', before: null, orders: [{ ...order0, code: 'TILL-bad' }], next_before: null },
    { type: 'orders_page', before: null, orders: [{ ...order0, amount_nano: 5 }], next_before: null },
    { type: 'orders_page', before: 5, orders: [], next_before: null },
    { type: 'orders_page', before: null, orders: [], next_before: 'has space' },
    { type: 'orders_page', before: null, orders: {}, next_before: null },
    { type: 'order_detail', order: order0, reconciliation: { kind: 'approve_correction' } },
    { type: 'order_detail', order: order0, reconciliation: { kind: 'delayed_confirmation', chain_time: 'x', processed_at: 'y' } },
    { type: 'order_detail', order: { ...order0, status: 'refunded' }, reconciliation: { kind: 'standard' } },
  ])('rejects malformed frame %#', frame => {
    expect(parseServerMessage(JSON.stringify(frame))).toBeNull()
  })

  it('dispatches M7C frames only after authentication', () => {
    class FakeSocket implements WebSocketLike {
      readyState = 1
      onopen: ((ev: unknown) => void) | null = null
      onmessage: ((ev: { data: unknown }) => void) | null = null
      onerror: ((ev: unknown) => void) | null = null
      onclose: ((ev: { code?: number; reason?: string }) => void) | null = null
      readonly sent: unknown[] = []
      send(data: string | Uint8Array): void {
        this.sent.push(data)
      }
      close(): void {}
      emit(data: unknown): void {
        this.onmessage?.({ data: JSON.stringify(data) })
      }
    }
    const sockets: FakeSocket[] = []
    const pages: OrdersPageMessage[] = []
    const details: OrderDetailMessage[] = []
    const noop = (): void => undefined
    const client = new TillWsClient({
      wsUrl: 'ws://localhost/ws',
      webSocketFactory: () => {
        const ws = new FakeSocket()
        sockets.push(ws)
        return ws
      },
      callbacks: {
        onConnecting: noop,
        onAuthenticating: noop,
        onAuthenticatedSnapshot: noop,
        onConfirmDraft: noop,
        onServerError: noop,
        onDisconnected: noop,
        onAuthRejected: noop,
        onOrdersPage: m => pages.push(m),
        onOrderDetail: m => details.push(m),
      },
    })
    client.connect({ token: 't', expires_at: new Date(Date.now() + 3_600_000).toISOString() })
    const ws = sockets[0]
    ws.onopen?.({})
    ws.emit({ type: 'orders_page', before: null, orders: [], next_before: null })
    ws.emit({ type: 'order_detail', order: order0, reconciliation: { kind: 'standard' } })
    expect(pages).toEqual([])
    expect(details).toEqual([])
    ws.emit(capable())
    ws.emit({ type: 'orders_page', before: null, orders: [], next_before: null })
    ws.emit({ type: 'order_detail', order: order0, reconciliation: { kind: 'standard' } })
    expect(pages).toHaveLength(1)
    expect(details).toHaveLength(1)
    expect(client.sendCommand({ type: 'list_orders', before: 'c1', limit: 20 })).toBe(true)
    expect(ws.sent.at(-1)).toBe('{"type":"list_orders","before":"c1","limit":20}')
    client.disconnect()
  })
})

describe('M7C budgets on every capable screen', () => {
  it('drives every route with the capable backend: no budget violation, no M7C command from navigation alone', () => {
    const routes = [
      'HOME_DASHBOARD', 'NEW_CHARGE_HUB', 'CUSTOMER_SELECT', 'AMOUNT_PRESET', 'AMOUNT_CUSTOM', 'CONFIRM_CHARGE',
      'ACTIVE_ORDER_QUEUE', 'CANCEL_CONFIRM', 'HISTORY_LIST', 'DAILY_SUMMARY', 'SETTINGS_STATUS', 'VOICE_CHARGE',
    ] as const
    for (const route of routes) {
      const h = createHarness()
      // driveTo() boots with standardSnapshot(); re-apply a capable one first.
      driveTo(h, route)
      h.app.applySnapshot(capable(), false)
      const rows = h.app.getState().lensView.rowIds
      for (let i = 0; i < rows.length; i += 1) {
        expect(h.app.getState().lensView.budgetViolations, `${route}`).toEqual([])
        if (route !== 'CONFIRM_CHARGE') down(h)
      }
      expect(h.sent.some(c => c.type === 'list_orders' || c.type === 'get_order')).toBe(false)
    }
  })
})
