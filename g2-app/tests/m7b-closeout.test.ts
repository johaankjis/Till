/** M7B closeout: Argon LOW-1..3 and the paired-status wording (docs/51 §5). */
import { describe, expect, it } from 'vitest'
import {
  HANDLE_32, OPEN_CODE, boot, createHarness, down, driveTo, focusOf, lockEditor, open, order, snapshot, standardSnapshot, up,
} from './m7b-helpers'

describe('M7B closeout fixes', () => {
  it('LOW-1: first snapshot with an underpaid order focuses [Active Queue] on Home', () => {
    const h = createHarness()
    const snap = standardSnapshot({
      open_orders: [order(OPEN_CODE, { status: 'underpaid', received_nano: '200000000', remaining_nano: '300000000' })],
    })
    boot(h, snap) // setConnecting -> setAuthenticating -> first snapshot
    expect(focusOf(h)).toBe('queue')
    // M8C (docs/67 §5): Ask Till is Home row 1, so Active Queue is row 3/6.
    expect(h.app.getState().lensView.regions.footer.split('\n')[0]).toMatch(/^3\/6 > \[Active Queue/)
  })

  it('LOW-1: without alerts Home still focuses [+ New Charge]', () => {
    const h = createHarness()
    boot(h)
    expect(focusOf(h)).toBe('new')
  })

  it('LOW-2: a 32-char username keeps a focus marker on customer select', () => {
    const h = createHarness()
    boot(h, standardSnapshot({ customers: [{ customer_id: 1, username: 'alex' }, { customer_id: 2, username: HANDLE_32 }] }))
    open(h, 'new')
    open(h, 'customer')
    let primary = h.app.getState().lensView.lines.primary
    expect(primary[0]).toEqual({ text: '> @alex', kind: 'handle' })
    expect(primary[1]).toEqual({ text: ` @${HANDLE_32}`, kind: 'handle' })
    down(h)
    primary = h.app.getState().lensView.lines.primary
    expect(primary[0]).toEqual({ text: `>@${HANDLE_32}`, kind: 'handle' })
    expect(primary[0].text.length).toBe(34)
    expect(h.app.getState().lensView.budgetViolations).toEqual([])
  })

  it('LOW-3: locked custom amount keeps the footer Down hint; capability note moves to primary', () => {
    const h = createHarness()
    driveTo(h, 'AMOUNT_CUSTOM')
    up(h) // coarse: 0.5 -> 5 GRAM
    lockEditor(h) // M7D: three clicks (whole, tenths, done) lock -> focus [Use ...]
    const view = h.app.getState().lensView
    expect(view.regions.primary).toBe('5 GRAM\nServer: 0.5 GRAM only')
    expect(view.regions.footer).toBe('1/3 > [Use 5 GRAM]\nDown: [Edit Again]')
    expect(view.budgetViolations).toEqual([])
  })

  it('paired status does not tell an already-paired seller to re-pair', () => {
    const h = createHarness()
    driveTo(h, 'SETTINGS_STATUS')
    const primary = h.app.getState().lensView.regions.primary
    expect(primary).toBe('CONNECTED | WATCHER: HEALTHY\nSession active')
    expect(primary).not.toMatch(/re-?pair/i)
  })

  it('expired session still asks to re-pair', () => {
    const h = createHarness()
    boot(h, snapshot())
    h.app.handleAuthRejected('expired')
    expect(h.app.getState().merchantScreen).toBe('GUARD_UNPAIRED')
    expect(h.app.getState().lensView.regions.primary).toBe('NOT PAIRED OR AUTH EXPIRED\nRe-pair in companion app')
  })
})
