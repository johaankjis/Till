/**
 * M7B native merchant navigation (docs/48 §2 state machine, §4 gesture table).
 *
 * Covers every screen x {Up, Down, Click, DoubleClick}, explicit Back rows, focus anchoring
 * across snapshot updates, the explicit confirm/cancel cards, owner decisions 1-3, and the
 * "single customer / 0.5 GRAM only" honesty boundary of today's backend.
 */
import { describe, expect, it } from 'vitest'
import type { MerchantScreenId } from '../src/merchant-model'
import {
  GUARD_SCREENS,
  MERCHANT_ROUTE_SCREENS,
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
  isFinancial,
  open,
  order,
  paidOrder,
  screenOf,
  snapshot,
  standardSnapshot,
  up,
  type Harness,
} from './m7b-helpers'

const ALL_SCREENS: readonly MerchantScreenId[] = [...GUARD_SCREENS, ...MERCHANT_ROUTE_SCREENS]

function prepared(screen: MerchantScreenId): Harness {
  const h = createHarness()
  driveTo(h, screen)
  expect(screenOf(h)).toBe(screen)
  h.sent.length = 0
  return h
}

/** docs/48 §4: default focus on entry and the screen a Click on it leads to. */
const CLICK_ON_DEFAULT: Record<MerchantScreenId, { focus: string; after: MerchantScreenId; sends?: string[] }> = {
  BOOT_CONNECTING: { focus: 'retry', after: 'BOOT_CONNECTING' },
  GUARD_UNPAIRED: { focus: 'retry', after: 'GUARD_UNPAIRED' },
  GUARD_ORIGIN: { focus: 'retry', after: 'GUARD_ORIGIN' },
  GUARD_OFFLINE: { focus: 'retry', after: 'GUARD_OFFLINE' },
  HOME_DASHBOARD: { focus: 'new', after: 'NEW_CHARGE_HUB' },
  NEW_CHARGE_HUB: { focus: 'prepare', after: 'NEW_CHARGE_HUB', sends: ['prepare_charge'] },
  CUSTOMER_SELECT: { focus: 'server', after: 'NEW_CHARGE_HUB' },
  AMOUNT_PRESET: { focus: 'preset:500000000', after: 'NEW_CHARGE_HUB' },
  AMOUNT_CUSTOM: { focus: 'adjust', after: 'AMOUNT_CUSTOM' },
  CONFIRM_CHARGE: { focus: 'discard', after: 'NEW_CHARGE_HUB', sends: ['discard_draft'] },
  CONFIRM_BLOCKED: { focus: 'reprepare', after: 'NEW_CHARGE_HUB', sends: ['discard_draft'] },
  ACTIVE_ORDER_QUEUE: { focus: 'new', after: 'NEW_CHARGE_HUB' },
  CANCEL_CONFIRM: { focus: 'keep', after: 'ACTIVE_ORDER_QUEUE' },
  PAID_CELEBRATION: { focus: 'done', after: 'HOME_DASHBOARD' },
  HISTORY_LIST: { focus: `order:${OPEN_CODE}`, after: 'HISTORY_DETAIL' },
  HISTORY_DETAIL: { focus: 'page', after: 'HISTORY_DETAIL' },
  DAILY_SUMMARY: { focus: 'orders', after: 'HISTORY_LIST' },
  SETTINGS_STATUS: { focus: 'page', after: 'SETTINGS_STATUS' },
  VOICE_SHORTCUT: { focus: 'new', after: 'NEW_CHARGE_HUB' },
}

describe('M7B screen x gesture matrix (docs/48 §4)', () => {
  for (const screen of ALL_SCREENS) {
    it(`${screen}: default focus, Up, Down, Click, DoubleClick`, () => {
      const expectation = CLICK_ON_DEFAULT[screen]

      // Default focus on entry.
      const base = prepared(screen)
      expect(focusOf(base)).toBe(expectation.focus)
      expect(base.app.getState().lensView.budgetViolations).toEqual([])

      // Up / Down never change the screen and never send a command.
      for (const gesture of [up, down]) {
        const h = prepared(screen)
        const before = h.app.getState()
        gesture(h)
        const after = h.app.getState()
        expect(after.merchantScreen).toBe(screen)
        expect(h.sent).toEqual([])
        const rows = before.lensView.rowIds
        if (screen === 'AMOUNT_CUSTOM') {
          // Entry is value-adjust mode: Up/Down change the value, never the focus.
          expect(after.lensView.focusedRowId).toBe('adjust')
          expect(after.nav.stepper.valueNano).not.toBe(before.nav.stepper.valueNano)
        } else if (rows.length > 1) {
          const i = before.lensView.focusIndex
          const n = rows.length
          const clamped = screen === 'CONFIRM_CHARGE' || screen === 'CONFIRM_BLOCKED' || screen === 'CANCEL_CONFIRM'
          const expected = gesture === up
            ? clamped ? Math.max(0, i - 1) : (i - 1 + n) % n
            : clamped ? Math.min(n - 1, i + 1) : (i + 1) % n
          expect(after.lensView.focusIndex).toBe(expected)
        } else {
          expect(after.lensView.focusIndex).toBe(0)
        }
      }

      // Click activates the default row.
      const c = prepared(screen)
      click(c)
      expect(screenOf(c)).toBe(expectation.after)
      expect(c.sent.map(cmd => cmd.type)).toEqual(expectation.sends ?? [])
      if (screen.startsWith('GUARD') || screen === 'BOOT_CONNECTING') {
        expect(c.retries).toBe(1)
      }

      // DoubleClick: never confirms/cancels; discards an unconfirmed draft only.
      const d = prepared(screen)
      d.app.handleDoubleTapExit()
      expect(d.sent.some(isFinancial)).toBe(false)
      const draftScreens = screen === 'CONFIRM_CHARGE' || screen === 'CONFIRM_BLOCKED'
      expect(d.sent.map(cmd => cmd.type)).toEqual(draftScreens ? ['discard_draft'] : [])
    })
  }
})

describe('M7B explicit Back rows', () => {
  const cases: Array<[MerchantScreenId, string, MerchantScreenId]> = [
    ['NEW_CHARGE_HUB', 'home', 'HOME_DASHBOARD'],
    ['CUSTOMER_SELECT', 'back', 'NEW_CHARGE_HUB'],
    ['AMOUNT_PRESET', 'back', 'NEW_CHARGE_HUB'],
    ['CONFIRM_BLOCKED', 'home', 'HOME_DASHBOARD'],
    ['ACTIVE_ORDER_QUEUE', 'home', 'HOME_DASHBOARD'],
    ['HISTORY_LIST', 'home', 'HOME_DASHBOARD'],
    ['HISTORY_DETAIL', 'list', 'HISTORY_LIST'],
    ['HISTORY_DETAIL', 'home', 'HOME_DASHBOARD'],
    ['DAILY_SUMMARY', 'home', 'HOME_DASHBOARD'],
    ['SETTINGS_STATUS', 'home', 'HOME_DASHBOARD'],
    ['VOICE_SHORTCUT', 'home', 'HOME_DASHBOARD'],
    ['PAID_CELEBRATION', 'new', 'NEW_CHARGE_HUB'],
  ]
  for (const [screen, row, target] of cases) {
    it(`${screen} [${row}] -> ${target}`, () => {
      const h = prepared(screen)
      open(h, row)
      expect(screenOf(h)).toBe(target)
      expect(h.sent.some(isFinancial)).toBe(false)
    })
  }

  it('AMOUNT_CUSTOM: Click x3 (whole, tenths, done) locks the value, then [< Back to Presets] returns to presets', () => {
    const h = prepared('AMOUNT_CUSTOM')
    expect(lockEditor(h)).toBe(3) // M7D: coarse -> whole -> tenths -> done
    expect(focusOf(h)).toBe('use')
    open(h, 'back')
    expect(screenOf(h)).toBe('AMOUNT_PRESET')
  })

  it('every non-Home merchant screen exposes a Back/Home/safe row reachable with Up/Down', () => {
    const safeRows = new Set(['home', 'back', 'list', 'keep', 'discard', 'done', 'reprepare'])
    for (const screen of MERCHANT_ROUTE_SCREENS) {
      if (screen === 'HOME_DASHBOARD') continue
      const h = prepared(screen)
      if (screen === 'AMOUNT_CUSTOM') lockEditor(h) // leave edit mode (M7D: three clicks)
      const ids = h.app.getState().lensView.rowIds
      expect(ids.some(id => safeRows.has(id))).toBe(true)
    }
  })
})

describe('M7B focus anchoring across snapshot updates (docs/50 U-04)', () => {
  const later = (s = standardSnapshot()) => ({
    ...s,
    server_time: iso(T0 + 5_000),
    open_orders: [order('TILL-NEWEST000001', { created_at: iso(T0) }), ...s.open_orders],
    today: { count: 2, total_nano: '1000000000' },
  })

  const anchored: Array<[MerchantScreenId, string]> = [
    ['HOME_DASHBOARD', 'summary'],
    ['NEW_CHARGE_HUB', 'amount'],
    ['AMOUNT_PRESET', 'preset:5000000000'],
    ['ACTIVE_ORDER_QUEUE', 'cancel'],
    ['HISTORY_LIST', `order:${PAID_CODE}`],
    ['HISTORY_DETAIL', 'repeat'],
    ['DAILY_SUMMARY', 'new'],
    ['SETTINGS_STATUS', 'sync'],
    ['VOICE_SHORTCUT', 'home'],
    ['CANCEL_CONFIRM', 'keep'],
  ]
  for (const [screen, row] of anchored) {
    it(`${screen} keeps screen and focused id ${row}`, () => {
      const h = prepared(screen)
      focusRow(h, row)
      const queueBefore = h.app.getState().nav.queueCode
      const cancelBefore = h.app.getState().nav.cancel?.code
      h.app.applySnapshot(later(), false)
      h.app.applySnapshot(later(), false)
      expect(screenOf(h)).toBe(screen)
      expect(focusOf(h)).toBe(row)
      if (screen === 'ACTIVE_ORDER_QUEUE') {
        // Queue stays on the order the seller was looking at, not the newly arrived one.
        expect(h.app.getState().lensView.regions.status).toContain('...2M6R8X')
        expect(queueBefore === null || h.app.getState().nav.queueCode === queueBefore).toBe(true)
      }
      if (screen === 'CANCEL_CONFIRM') expect(h.app.getState().nav.cancel?.code).toBe(cancelBefore)
      expect(h.sent).toEqual([])
    })
  }

  it('AMOUNT_CUSTOM keeps its locally adjusted value and focus', () => {
    const h = prepared('AMOUNT_CUSTOM')
    up(h)
    up(h)
    const value = h.app.getState().nav.stepper.valueNano
    h.app.applySnapshot(later(), false)
    expect(screenOf(h)).toBe('AMOUNT_CUSTOM')
    expect(h.app.getState().nav.stepper.valueNano).toBe(value)
    expect(focusOf(h)).toBe('adjust')
  })

  it('CUSTOMER_SELECT (PROPOSED M7C roster present) keeps the focused customer_id when a new customer joins', () => {
    const h = createHarness()
    boot(h, standardSnapshot({ customers: [{ customer_id: 1, username: 'alex' }, { customer_id: 2, username: 'maria' }] }))
    open(h, 'new')
    open(h, 'customer')
    focusRow(h, 'customer:2')
    h.app.applySnapshot(
      standardSnapshot({
        customers: [
          { customer_id: 3, username: 'aaron' },
          { customer_id: 1, username: 'alex' },
          { customer_id: 2, username: 'maria' },
        ],
      }),
      false,
    )
    expect(screenOf(h)).toBe('CUSTOMER_SELECT')
    expect(focusOf(h)).toBe('customer:2')
    expect(h.app.getState().lensView.lines.primary[0]).toEqual({ text: '> @maria', kind: 'handle' })
    click(h)
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.app.getState().nav.selection.customer).toEqual({ customerId: 2, username: 'maria' })
  })

  it('CONFIRM_CHARGE: a background snapshot neither moves focus off Discard nor changes the card', () => {
    const h = prepared('CONFIRM_CHARGE')
    const before = h.app.getState().lensView.regions
    h.app.applySnapshot(later(), false)
    expect(screenOf(h)).toBe('CONFIRM_CHARGE')
    expect(focusOf(h)).toBe('discard')
    expect(h.app.getState().lensView.regions).toEqual(before)
  })
})

describe('M7B explicit charge confirmation (owner decision 1)', () => {
  it('defaults to [Discard Draft (Safe)]; only Down then Click sends confirm {draft_id}', () => {
    const h = createHarness()
    boot(h)
    open(h, 'new')
    click(h)
    expect(h.sent).toEqual([{ type: 'prepare_charge' }])
    h.app.handleConfirmDraft(confirmFrame('d-1'))
    const card = h.app.getState().lensView
    expect(card.merchantScreen).toBe('CONFIRM_CHARGE')
    expect(card.styles.variant).toBe('confirm-card')
    expect(card.regions.footer).toBe('1/2 > [Discard Draft (Safe)]\nDown: [Send Request]')
    expect(card.regions.primary).toBe('0.5 GRAM\n@alex')

    up(h) // clamped: Up never reaches Send
    expect(focusOf(h)).toBe('discard')
    down(h)
    expect(focusOf(h)).toBe('send')
    expect(h.app.getState().lensView.regions.footer).toBe('2/2 > [Send Request]\nUp: [Discard Draft (Safe)]')
    down(h) // clamped at Send
    expect(focusOf(h)).toBe('send')
    click(h)
    click(h)
    click(h) // single-flight
    expect(h.sent.filter(c => c.type === 'confirm')).toEqual([{ type: 'confirm', draft_id: 'd-1' }])

    // Server creates the order -> queue on the new order.
    h.app.applySnapshot(
      standardSnapshot({ open_orders: [order('TILL-CREATED00001', { created_at: iso(T0 + 1) }), order(OPEN_CODE)] }),
      false,
    )
    expect(screenOf(h)).toBe('ACTIVE_ORDER_QUEUE')
    expect(h.app.getState().nav.queueCode).toBe('TILL-CREATED00001')
  })

  it('a single Click on a freshly shown card only discards (never sends), including a re-prepared card', () => {
    const h = prepared('CONFIRM_CHARGE')
    click(h)
    expect(h.sent).toEqual([{ type: 'discard_draft' }])
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    click(h) // prepare again
    h.app.handleConfirmDraft(confirmFrame('d-2'))
    down(h)
    // An unsolicited frame means the server replaced its draft: the open card is voided.
    h.app.handleConfirmDraft(confirmFrame('d-3'))
    expect(screenOf(h)).toBe('CONFIRM_BLOCKED')
    expect(h.sent.at(-1)).toEqual({ type: 'discard_draft' })
    click(h)
    down(h)
    click(h)
    expect(h.sent.some(c => c.type === 'confirm')).toBe(false)
  })

  it('unsolicited confirm frames (no prepare on this connection) are discarded and never shown', () => {
    const h = createHarness()
    boot(h)
    h.app.handleConfirmDraft(confirmFrame('ghost'))
    expect(screenOf(h)).toBe('HOME_DASHBOARD')
    expect(h.sent).toEqual([{ type: 'discard_draft' }])
    // Leaving the hub while preparing makes the late frame unsolicited too.
    open(h, 'new')
    click(h)
    open(h, 'home')
    h.app.handleConfirmDraft(confirmFrame('late'))
    expect(screenOf(h)).toBe('HOME_DASHBOARD')
    expect(h.sent.map(c => c.type)).toEqual(['discard_draft', 'prepare_charge', 'discard_draft'])
  })

  it('server terms that differ from the local selection block Send and explain, without truncation', () => {
    const h = createHarness()
    boot(h)
    open(h, 'new')
    open(h, 'amount')
    open(h, 'preset:1000000000')
    expect(h.app.getState().lensView.regions.primary).toBe('Customer: server default\n1 GRAM')
    expect(h.app.getState().lensView.regions.footer).toContain('Server offers 0.5 GRAM only')
    click(h)
    expect(h.sent).toEqual([{ type: 'prepare_charge' }]) // never parameterised
    h.app.handleConfirmDraft(confirmFrame('d-mismatch'))
    const view = h.app.getState().lensView
    expect(view.merchantScreen).toBe('CONFIRM_BLOCKED')
    expect(view.rowIds).toEqual(['reprepare', 'home'])
    expect(view.regions.primary).toBe('SERVER TERMS DIFFER\n0.5 GRAM') // the server's terms, not 1 GRAM
    expect(view.regions.footer).toBe('1/2 > [Re-Prepare Draft]\nPicked 1 GRAM: not offered')
    for (let i = 0; i < 5; i += 1) {
      down(h)
      click(h)
      if (screenOf(h) !== 'CONFIRM_BLOCKED') break
    }
    expect(h.sent.some(c => c.type === 'confirm')).toBe(false)
  })

  it('a customer chosen locally that differs from the server customer blocks Send', () => {
    const h = createHarness()
    boot(h, standardSnapshot({ recent_terminal_orders: [paidOrder(PAID_CODE, { customer: 'bob', customer_id: 7 })], open_orders: [] }))
    open(h, 'history')
    click(h) // detail of bob's order
    open(h, 'repeat')
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.app.getState().lensView.lines.primary[0]).toEqual({ text: '@bob', kind: 'handle' })
    click(h)
    h.app.handleConfirmDraft(confirmFrame('d-cust', { customer: 'alex' }))
    const view = h.app.getState().lensView
    expect(view.merchantScreen).toBe('CONFIRM_BLOCKED')
    expect(view.lines.primary[1]).toEqual({ text: '@alex', kind: 'handle' })
    expect(view.regions.footer).toContain('Picked other customer')
  })

  it('custom editor: Up/Down adjust within 0.1..20 GRAM (no wrap), Click advances stages then locks, [Use] returns to the hub', () => {
    const h = prepared('AMOUNT_CUSTOM')
    expect(h.app.getState().lensView.regions.primary).toBe('0.5 GRAM\nRange: 0.1 to 20 GRAM')
    for (let i = 0; i < 100; i += 1) up(h)
    expect(h.app.getState().nav.stepper.valueNano).toBe('20000000000')
    for (let i = 0; i < 400; i += 1) down(h)
    expect(h.app.getState().nav.stepper.valueNano).toBe('100000000')
    click(h) // -> WHOLE
    click(h) // -> TENTHS
    up(h) // +0.1
    expect(h.app.getState().lensView.regions.primary.split('\n')[0]).toBe('0.2 GRAM')
    expect(h.app.getState().lensView.regions.footer).toBe('Up: 0.3 | Down: 0.1 GRAM\nClick: done')
    click(h) // done
    expect(focusOf(h)).toBe('use')
    click(h)
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.app.getState().nav.selection.amountNano).toBe('200000000')
    expect(h.sent).toEqual([])
  })

  it('today’s backend: customer selection shows the honest single-customer state', () => {
    const h = prepared('CUSTOMER_SELECT')
    expect(h.app.getState().lensView.regions.primary).toBe('SINGLE CUSTOMER MODE\nServer picks the customer')
    expect(h.app.getState().lensView.rowIds).toEqual(['server', 'back'])
  })

  it('history shows today only and detail uses snapshot data (no get_order/list_orders)', () => {
    const h = prepared('HISTORY_DETAIL')
    const view = h.app.getState().lensView
    expect(view.regions.status).toBe('...2M6R8X PENDING P1/2') // 'ORDER ' form would exceed 28
    expect(view.regions.primary).toBe('0 / 0.5 GRAM\n@alex')
    click(h) // page 2
    expect(h.app.getState().lensView.regions.status).toBe(`${OPEN_CODE} P2/2`)
    expect(h.sent).toEqual([])
    expect(h.app.getState().lensView.rowIds).not.toContain('older')
  })
})

describe('M7B explicit cancel confirmation', () => {
  it('defaults to [Keep Order (Safe)]; only Down then Click on the card sends cancel {code}', () => {
    const h = prepared('CANCEL_CONFIRM')
    const card = h.app.getState().lensView
    expect(card.styles.variant).toBe('confirm-card')
    expect(card.regions.status).toBe('CANCEL ...2M6R8X?')
    expect(card.regions.primary).toBe('0.5 GRAM\n@alex')
    expect(card.regions.footer).toBe('1/2 > [Keep Order (Safe)]\nDown: [Cancel ...2M6R8X]')
    up(h)
    click(h)
    expect(screenOf(h)).toBe('ACTIVE_ORDER_QUEUE')
    expect(h.sent).toEqual([])
    open(h, 'cancel')
    down(h)
    click(h)
    expect(h.sent).toEqual([{ type: 'cancel', code: OPEN_CODE }])
    expect(screenOf(h)).toBe('ACTIVE_ORDER_QUEUE')
  })

  it('an order paid while its cancel card is open dismisses into the paid celebration (no cancel)', () => {
    const h = prepared('CANCEL_CONFIRM')
    down(h)
    h.app.applySnapshot(
      snapshot({ open_orders: [], recent_terminal_orders: [paidOrder(OPEN_CODE, { paid_at: iso(T0), terminal_at: iso(T0) })] }),
      false,
    )
    expect(screenOf(h)).toBe('PAID_CELEBRATION')
    click(h)
    expect(h.sent.some(isFinancial)).toBe(false)
  })

  it('celebration auto-advances Home after 4 s only when the queue is empty', () => {
    const h = prepared('PAID_CELEBRATION')
    expect(h.app.getState().lensView.regions.status).toBe('[OK] PAID | ...2M6R8X')
    h.clock.advance(4000)
    expect(screenOf(h)).toBe('HOME_DASHBOARD')
  })
})
