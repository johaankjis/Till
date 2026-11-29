/**
 * M10 dashboard cache tests (docs/77 §2.6 session isolation, §4.3 Transactions).
 *
 * The dashboard owns four new caches (loaded history pages, the open detail panel, the
 * transactions filter, the customer search). These tests pin:
 * - `orders_page` / `order_detail` replies are accepted ONLY while a request the
 *   dashboard itself made is outstanding, matched by the echoed `before` cursor / code;
 * - every cache is cleared when the session merchant id changes (switch merchant,
 *   logout, auth rejection, defensive merchant-id reset, fresh pair);
 * - a page loaded for merchant A can NEVER appear after switching to merchant B —
 *   including a stale reply that arrives after the reset.
 */
import { describe, expect, it } from 'vitest'
import {
  acceptDashboardOrderDetail,
  acceptDashboardOrdersPage,
  canLoadEarlierHistory,
  emptyDashboardCache,
  openDashboardDetail,
  rebindDashboardCache,
  requestDashboardHistory,
  withDashboardDetail,
  withDashboardFilter,
  withDashboardHistory,
} from '../src/ui/dashboard-model'
import { order, paidOrder, OPEN_CODE, iso, T0 } from './m7b-helpers'
import type { OrderDetailMessage, OrdersPageMessage } from '../src/types'

function page(overrides: Partial<OrdersPageMessage> = {}): OrdersPageMessage {
  return {
    type: 'orders_page',
    before: null,
    orders: [paidOrder('TILL-OLD1', { paid_at: iso(T0 - 86_400_000), terminal_at: iso(T0 - 86_400_000) })],
    next_before: 'cursor-1',
    ...overrides,
  }
}

function detailMessage(code: string): OrderDetailMessage {
  return {
    type: 'order_detail',
    order: order(code),
    reconciliation: { kind: 'standard' },
  }
}

describe('M10 history cache: request/accept matching (§4.3 Load earlier)', () => {
  it('accepts an orders_page only as the reply to the dashboard\'s own outstanding request', () => {
    let cache = emptyDashboardCache(1)
    // No request outstanding: an unsolicited page is ignored.
    let applied = acceptDashboardOrdersPage(cache.history, page())
    expect(applied.accepted).toBe(false)
    expect(applied.history).toBe(cache.history)

    // A request was sent with before=null; the matching reply (echoes null) is accepted.
    cache = withDashboardHistory(cache, requestDashboardHistory(cache.history, null, true))
    applied = acceptDashboardOrdersPage(cache.history, page())
    expect(applied.accepted).toBe(true)
    expect(applied.history.loaded).toBe(true)
    expect(applied.history.orders.map(o => o.code)).toEqual(['TILL-OLD1'])
    expect(applied.history.nextBefore).toBe('cursor-1')
    expect(applied.history.pending).toBeNull()
  })

  it('matches the echoed before cursor for older pages and refuses a mismatched cursor', () => {
    let cache = emptyDashboardCache(1)
    cache = withDashboardHistory(cache, requestDashboardHistory(cache.history, null, true))
    cache = withDashboardHistory(cache, acceptDashboardOrdersPage(cache.history, page()).history)

    // Next page request uses the server cursor; only the reply echoing it is accepted.
    cache = withDashboardHistory(cache, requestDashboardHistory(cache.history, 'cursor-1', true))
    const older = page({
      before: 'cursor-1',
      orders: [paidOrder('TILL-OLD2', { paid_at: iso(T0 - 2 * 86_400_000), terminal_at: iso(T0 - 2 * 86_400_000) })],
      next_before: null,
    })
    const applied = acceptDashboardOrdersPage(cache.history, older)
    expect(applied.accepted).toBe(true)
    expect(applied.history.orders.map(o => o.code)).toEqual(['TILL-OLD1', 'TILL-OLD2'])
    expect(applied.history.nextBefore).toBeNull()
    expect(canLoadEarlierHistory(applied.history)).toBe(false)

    // A page echoing a DIFFERENT cursor is refused.
    const wrong = acceptDashboardOrdersPage(cache.history, page({ before: 'other' }))
    expect(wrong.accepted).toBe(false)
  })

  it('ignores a second reply after the pending request was already satisfied', () => {
    let cache = emptyDashboardCache(1)
    cache = withDashboardHistory(cache, requestDashboardHistory(cache.history, null, true))
    const first = acceptDashboardOrdersPage(cache.history, page())
    cache = withDashboardHistory(cache, first.history)
    const duplicate = acceptDashboardOrdersPage(cache.history, page())
    expect(duplicate.accepted).toBe(false)
    expect(duplicate.history.orders.map(o => o.code)).toEqual(['TILL-OLD1']) // no double append
  })

  it('records nothing when the send was refused (offline), so no reply can match', () => {
    const cache = emptyDashboardCache(1)
    const untouched = requestDashboardHistory(cache.history, null, false)
    expect(untouched.pending).toBeNull()
    expect(acceptDashboardOrdersPage(untouched, page()).accepted).toBe(false)
  })

  it('keeps Load earlier available until the server reports the oldest page', () => {
    expect(canLoadEarlierHistory(emptyDashboardCache(1).history)).toBe(true)
    const loadedWithCursor = { orders: [], nextBefore: 'c2', loaded: true, pending: null }
    expect(canLoadEarlierHistory(loadedWithCursor)).toBe(true)
    const loadedAtEnd = { orders: [], nextBefore: null, loaded: true, pending: null }
    expect(canLoadEarlierHistory(loadedAtEnd)).toBe(false)
  })
})

describe('M10 detail cache: get_order matching (§4.3 detail panel)', () => {
  it('opens detail as loading when get_order was sent, snapshot-only without the capability', () => {
    const pending = openDashboardDetail(order(OPEN_CODE), true)
    expect(pending.audit).toBe('loading')
    expect(pending.reconciliation).toBeNull()
    const snapshotOnly = openDashboardDetail(order(OPEN_CODE), null)
    expect(snapshotOnly.audit).toBe('snapshot')
    const refused = openDashboardDetail(order(OPEN_CODE), false)
    expect(refused.audit).toBe('unavailable')
  })

  it('accepts an order_detail only for the open code while the request is outstanding', () => {
    const detail = openDashboardDetail(order(OPEN_CODE), true)
    // A detail for another code is ignored.
    expect(acceptDashboardOrderDetail(detail, detailMessage('TILL-OTHER'), null).accepted).toBe(false)
    // The matching reply is accepted and prefers the freshest snapshot copy.
    const fresh = order(OPEN_CODE, { status: 'paid', received_nano: '500000000', remaining_nano: '0' })
    const applied = acceptDashboardOrderDetail(detail, detailMessage(OPEN_CODE), fresh)
    expect(applied.accepted).toBe(true)
    expect(applied.detail.order.status).toBe('paid')
    expect(applied.detail.audit).toBe('loaded')
    expect(applied.detail.reconciliation).toEqual({ kind: 'standard' })
    // A second reply (already loaded) is ignored.
    expect(acceptDashboardOrderDetail(applied.detail, detailMessage(OPEN_CODE), null).accepted).toBe(false)
  })
})

describe('M10 session isolation: every dashboard cache is cleared by the reset paths (§2.6)', () => {
  it('discards loaded pages, open detail, filter and search when the merchant id changes', () => {
    // Merchant A builds up state: a loaded page, an open detail, a filter, a search.
    let cacheA = emptyDashboardCache(1)
    cacheA = withDashboardHistory(cacheA, requestDashboardHistory(cacheA.history, null, true))
    cacheA = withDashboardHistory(cacheA, acceptDashboardOrdersPage(cacheA.history, page()).history)
    cacheA = withDashboardDetail(cacheA, openDashboardDetail(order(OPEN_CODE), true))
    cacheA = withDashboardFilter(cacheA, 'paid')
    cacheA = { ...cacheA, customerQuery: 'alex' }
    expect(cacheA.history.loaded).toBe(true)
    expect(cacheA.detail).not.toBeNull()

    // Switch merchant / logout / auth rejection: the full reset clears the id baseline.
    const reset = rebindDashboardCache(cacheA, null)
    expect(reset.merchantId).toBeNull()
    expect(reset.history).toBe(emptyDashboardCache(null).history)
    expect(reset.detail).toBeNull()
    expect(reset.filter).toBe('all')
    expect(reset.customerQuery).toBe('')

    // Merchant B's session: still empty.
    const cacheB = rebindDashboardCache(reset, 2)
    expect(cacheB.merchantId).toBe(2)
    expect(cacheB.history.orders.length).toBe(0)
    expect(cacheB.detail).toBeNull()
  })

  it('a page from merchant A never appears after switching to merchant B (stale reply refused)', () => {
    let cacheA = emptyDashboardCache(1)
    cacheA = withDashboardHistory(cacheA, requestDashboardHistory(cacheA.history, null, true))

    // The full reset (switch merchant) runs BEFORE the backend's reply arrives.
    const afterSwitch = rebindDashboardCache(cacheA, 2)
    expect(afterSwitch.history.pending).toBeNull()

    // The late reply for merchant A's request is refused: no pending request matches.
    const late = acceptDashboardOrdersPage(afterSwitch.history, page())
    expect(late.accepted).toBe(false)
    expect(late.history.orders.length).toBe(0)

    // And merchant B's own request only accepts ITS reply.
    let cacheB = rebindDashboardCache(afterSwitch, 2)
    cacheB = withDashboardHistory(cacheB, requestDashboardHistory(cacheB.history, null, true))
    const bPage = page({
      orders: [paidOrder('TILL-B1', { paid_at: iso(T0 - 3_000), terminal_at: iso(T0 - 3_000) })],
    })
    expect(acceptDashboardOrdersPage(cacheB.history, bPage).accepted).toBe(true)
    expect(cacheB.history.orders.map(o => o.code)).not.toContain('TILL-OLD1')
  })

  it('keeps the cache untouched while the merchant id is unchanged (same-merchant snapshots)', () => {
    let cache = emptyDashboardCache(1)
    cache = withDashboardFilter(cache, 'paid')
    const same = rebindDashboardCache(cache, 1)
    expect(same).toBe(cache) // referentially unchanged: no needless re-render churn
    // Re-pairing to the SAME merchant still clears (id went null through the reset).
    const rePaired = rebindDashboardCache(rebindDashboardCache(cache, null), 1)
    expect(rePaired.filter).toBe('all')
  })

  it('treats a null->null baseline as stable (pre-M9 single-merchant backends)', () => {
    const cache = emptyDashboardCache(null)
    expect(rebindDashboardCache(cache, null)).toBe(cache)
  })
})
