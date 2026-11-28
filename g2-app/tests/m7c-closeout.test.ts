/** M7C closeout: Argon findings 2 (cross-page display refs) and 3 (uncorrelated detail errors). */
import { describe, expect, it } from 'vitest'
import type { OrderSnapshot, SnapshotMessage } from '../src/types'
import { T0, boot, click, createHarness, focusRow, iso, open, paidOrder, standardSnapshot, type Harness } from './m7b-helpers'

const CAPS = ['prepare_params', 'customers', 'list_orders', 'get_order']
const capable = (o: Partial<SnapshotMessage> = {}) =>
  standardSnapshot({ capabilities: [...CAPS], customers: [{ customer_id: 1001, username: 'alex' }], ...o })
const DAY = 86_400_000
const past = (code: string, d: number): OrderSnapshot =>
  paidOrder(code, { created_at: iso(T0 - d * DAY), paid_at: iso(T0 - d * DAY + 60_000), terminal_at: iso(T0 - d * DAY + 60_000) })
const lastListBefore = (h: Harness): string | null =>
  ((h.sent.filter(c => c.type === 'list_orders').at(-1) as { before?: string | null } | undefined)?.before ?? null)

describe('M7C closeout fixes', () => {
  it('codes on different history pages sharing a 6-char suffix get distinct refs', () => {
    const h = createHarness()
    boot(h, capable())
    open(h, 'history')
    open(h, 'older')
    h.app.handleOrdersPage({ type: 'orders_page', before: lastListBefore(h), orders: [past('TILL-AAAAAA123456', 1)], next_before: 'c1' })
    open(h, 'older')
    h.app.handleOrdersPage({ type: 'orders_page', before: 'c1', orders: [past('TILL-BBBBBB123456', 2)], next_before: null })
    // M10 phase 2: the ref leads the second history line (state + amount lead the first).
    focusRow(h, 'order:TILL-AAAAAA123456')
    const first = h.app.getState().lensView.regions.primary.split('\n')[1]
    focusRow(h, 'order:TILL-BBBBBB123456')
    const second = h.app.getState().lensView.regions.primary.split('\n')[1]
    expect(first).not.toContain('...123456 ')
    expect(second).not.toContain('...123456 ')
    expect(first.split(' ')[0]).not.toBe(second.split(' ')[0])
    expect(h.app.getState().lensView.budgetViolations).toEqual([])
  })

  it('any server error while detail provenance is loading ends the wait', () => {
    const h = createHarness()
    boot(h, capable())
    open(h, 'history')
    focusRow(h, 'order:TILL-AB2CD3EF4V8M')
    click(h) // detail p1 (get_order sent)
    click(h) // page 2
    expect(h.app.getState().lensView.regions.primary).toContain('Audit: loading...')
    h.app.handleServerError({ type: 'error', message: 'Some unrelated refusal' })
    expect(h.app.getState().lensView.regions.primary).toContain('Audit: not available')
    expect(h.sent.some(c => c.type === 'confirm' || c.type === 'cancel')).toBe(false)
  })
})
