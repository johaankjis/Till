/**
 * M11 settlement invalidates stale selection tests (docs/84 § "Client and wire interface").
 *
 * "Settlement invalidates stale selection." These tests pin:
 * - the flow store: when the selected outstanding order settles (or otherwise leaves the
 *   open set), `selectedOrderCode` no longer points at it - it re-points to the newest
 *   outstanding order, or clears entirely when nothing is outstanding;
 * - `selectOrderByFullCode` refuses a settled code (the selection API never revives it);
 * - the demo transfer form's selection mirror (`invalidateSettledSelection`): a mirror
 *   whose code settled is dropped the moment it is no longer an awaiting open order -
 *   while an underpaid order stays selected (still awaiting), and a hand-typed code is
 *   never the selection and so is never touched.
 */
import { describe, expect, it } from 'vitest'
import { TillFlowStore } from '../src/flow-state'
import { invalidateSettledSelection, type DemoSelectionMirror } from '../src/ui/developer-controls'
import { iso, order, paidOrder, snapshot, T0 } from './m7b-helpers'

const OPEN_A = 'TILL-7F3K9Q2M6R8X'
const OPEN_B = 'TILL-B2CD3EF4V8M2'
const OPEN_C = 'TILL-C2AAA2568KM4'

function makeStore(): TillFlowStore {
  return new TillFlowStore({ sendCommand: () => true, merchantNavigation: true })
}

const mirror = (code: string): DemoSelectionMirror => ({ code, source: 'selection' })

describe('M11 settlement invalidates a stale flow selection', () => {
  it('re-points the selection when the selected order settles and other orders stay open', () => {
    const store = makeStore()
    store.applySnapshot(
      snapshot({ open_orders: [order(OPEN_A, { created_at: iso(T0 - 60_000) }), order(OPEN_B)] }),
      true,
    )
    store.selectOrderByFullCode(OPEN_B)
    expect(store.getState().selectedOrderCode).toBe(OPEN_B)
    // OPEN_B settles while OPEN_A stays open; the next authoritative snapshot applies.
    store.applySnapshot(
      snapshot({
        open_orders: [order(OPEN_A, { created_at: iso(T0 - 60_000) })],
        recent_terminal_orders: [
          paidOrder(OPEN_B, { created_at: iso(T0 - 20_000), paid_at: iso(T0), terminal_at: iso(T0) }),
        ],
        today: { count: 2, total_nano: '1000000000' },
      }),
      false,
    )
    const selected = store.getState().selectedOrderCode
    expect(selected).not.toBe(OPEN_B) // the settled code is stale and invalidated
    expect(selected).toBe(OPEN_A) // re-pointed to the newest outstanding order
  })

  it('clears the selection entirely when the last outstanding order settles', () => {
    const store = makeStore()
    store.applySnapshot(snapshot({ open_orders: [order(OPEN_A)] }), true)
    store.selectOrderByFullCode(OPEN_A)
    expect(store.getState().selectedOrderCode).toBe(OPEN_A)
    store.applySnapshot(
      snapshot({
        open_orders: [],
        recent_terminal_orders: [
          paidOrder(OPEN_A, { created_at: iso(T0 - 20_000), paid_at: iso(T0), terminal_at: iso(T0) }),
        ],
        today: { count: 2, total_nano: '1000000000' },
      }),
      false,
    )
    expect(store.getState().selectedOrderCode).toBeNull()
  })

  it('keeps the selection while it is still an awaiting open order (underpaid stays selected)', () => {
    const store = makeStore()
    store.applySnapshot(snapshot({ open_orders: [order(OPEN_A)] }), true)
    store.selectOrderByFullCode(OPEN_A)
    // A partial payment lands: the order is underpaid, still outstanding - not settled.
    store.applySnapshot(
      snapshot({
        open_orders: [
          order(OPEN_A, { status: 'underpaid', received_nano: '200000000', remaining_nano: '300000000' }),
        ],
        problems: [],
      }),
      false,
    )
    expect(store.getState().selectedOrderCode).toBe(OPEN_A)
  })

  it('refuses to select a settled code through the selection API', () => {
    const store = makeStore()
    store.applySnapshot(
      snapshot({
        open_orders: [order(OPEN_A)],
        recent_terminal_orders: [paidOrder(OPEN_B)],
      }),
      true,
    )
    store.selectOrderByFullCode(OPEN_B) // paid: not an open order
    expect(store.getState().selectedOrderCode).toBe(OPEN_A) // unchanged
    expect(store.getState().lastEventLabel).not.toBe(`select:${OPEN_B}`)
  })

  it('re-points across several open orders deterministically (newest first)', () => {
    const store = makeStore()
    store.applySnapshot(
      snapshot({
        open_orders: [
          order(OPEN_A, { created_at: iso(T0 - 120_000) }),
          order(OPEN_B, { created_at: iso(T0 - 60_000) }),
          order(OPEN_C, { created_at: iso(T0 - 30_000) }),
        ],
      }),
      true,
    )
    store.selectOrderByFullCode(OPEN_A)
    // OPEN_A settles: the selection falls to the newest outstanding order (OPEN_C).
    store.applySnapshot(
      snapshot({
        open_orders: [order(OPEN_B, { created_at: iso(T0 - 60_000) }), order(OPEN_C, { created_at: iso(T0 - 30_000) })],
        recent_terminal_orders: [
          paidOrder(OPEN_A, { created_at: iso(T0 - 120_000), paid_at: iso(T0), terminal_at: iso(T0) }),
        ],
      }),
      false,
    )
    expect(store.getState().selectedOrderCode).toBe(OPEN_C)
  })
})

describe('M11 settlement invalidates the demo transfer form selection mirror', () => {
  it('keeps a mirror whose code is still an awaiting open order', () => {
    const open = [order(OPEN_A), order(OPEN_B)]
    expect(invalidateSettledSelection(mirror(OPEN_A), open)).toEqual({
      mirror: mirror(OPEN_A),
      invalidated: false,
      settledCode: null,
    })
    // An underpaid order is still awaiting: the mirror survives a partial payment.
    const underpaid = [order(OPEN_A, { status: 'underpaid', received_nano: '1', remaining_nano: '499999999' })]
    expect(invalidateSettledSelection(mirror(OPEN_A), underpaid)).toEqual({
      mirror: mirror(OPEN_A),
      invalidated: false,
      settledCode: null,
    })
  })

  it('drops the mirror the moment its code is no longer awaiting', () => {
    const settled = [
      order(OPEN_A),
      paidOrder(OPEN_B, { paid_at: iso(T0), terminal_at: iso(T0), created_at: iso(T0 - 20_000) }),
    ]
    expect(invalidateSettledSelection(mirror(OPEN_B), settled)).toEqual({
      mirror: null,
      invalidated: true,
      settledCode: OPEN_B,
    })
    // Expired and cancelled orders are equally not awaiting.
    const expired = [order(OPEN_A, { status: 'expired', expires_at: iso(T0 - 1000), terminal_at: iso(T0 - 500) })]
    expect(invalidateSettledSelection(mirror(OPEN_A), expired)).toEqual({
      mirror: null,
      invalidated: true,
      settledCode: OPEN_A,
    })
    // An empty open set (everything settled) invalidates too.
    expect(invalidateSettledSelection(mirror(OPEN_A), [])).toEqual({
      mirror: null,
      invalidated: true,
      settledCode: OPEN_A,
    })
  })

  it('never touches a null mirror (manual input is not the selection)', () => {
    expect(invalidateSettledSelection(null, [])).toEqual({
      mirror: null,
      invalidated: false,
      settledCode: null,
    })
    expect(invalidateSettledSelection(null, [order(OPEN_A)])).toEqual({
      mirror: null,
      invalidated: false,
      settledCode: null,
    })
  })

  it('matches codes exactly (a different outstanding order does not keep a stale mirror)', () => {
    const open = [order(OPEN_A)]
    expect(invalidateSettledSelection(mirror(OPEN_B), open)).toEqual({
      mirror: null,
      invalidated: true,
      settledCode: OPEN_B,
    })
  })
})