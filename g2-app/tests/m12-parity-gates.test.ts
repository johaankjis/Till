/**
 * M12 parity and gating tests (docs/88 §1, §4.D; docs/79 §1 behaviour freeze).
 *
 * - Drives the REAL `MerchantApp` to every merchant screen with an expired order already
 *   in the terminal list (never seen open: no notice) and records rows/focus/commands:
 *   identical screen inventory, no notice text, zero budget violations.
 * - Pins the frozen financial flow with the M12 notice machinery armed but idle:
 *   Prepare -> confirm card opens on [Discard] (focused) -> Down -> Tap sends exactly one
 *   `confirm`; a Tap on [Discard] discards; double-tap discards only.
 * - Pins that M12 adds NO mock action or registration path: the notice and exceptions
 *   surfaces are display-only (no command beyond the frozen set), and the M11 gates
 *   (verified simulation only, ?preview=1, fail closed) are re-asserted unchanged.
 */
import { describe, expect, it } from 'vitest'
import { canOfferMockActions, canOfferRegistration, verifyBackendMode, verifyUnpairedBackendMode } from '../src/backend-mode'
import { canSimulateCustomerPayment, mockPaymentGateReason } from '../src/ui/dashboard-model'
import { MERCHANT_ROUTES, MERCHANT_GUARD_SCREENS } from '../src/merchant-model'
import {
  click,
  createHarness,
  down,
  driveTo,
  iso,
  open,
  order,
  snapshot,
  standardSnapshot,
  T0,
  up,
} from './m7b-helpers'
import type { OrderSnapshot } from '../src/types'

const OPEN_CODE = 'TILL-7F3K9Q2M6R8X'
const EXPIRED_CODE = 'TILL-EXPIRED00001'

/** Command types the frozen M11 client may send (M12 adds nothing to this set). */
const FROZEN_COMMAND_TYPES = new Set([
  'prepare_charge',
  'list_orders',
  'get_order',
  'listen_start',
  'listen_stop',
  'confirm',
  'cancel',
  'discard_draft',
  'request_snapshot',
  'request_total',
  'assistant_reset',
  'assistant',
])

const expired = (code: string): OrderSnapshot =>
  order(code, {
    status: 'expired',
    expires_at: iso(T0 - 900_000),
    terminal_at: iso(T0 - 900_000),
  })

/** Standard shift PLUS one already-expired terminal order (never seen open: no notice). */
const snapshotWithExpired = () =>
  snapshot({
    open_orders: [order(OPEN_CODE)],
    recent_terminal_orders: [expired(EXPIRED_CODE)],
  })

describe('M12 parity: every screen rendered with the notice machinery armed', () => {
  it('renders every route screen without notice text, violations or changed screen identity', () => {
    for (const screen of MERCHANT_ROUTES) {
      const h = createHarness()
      driveTo(h, screen)
      const state = h.app.getState()
      const view = state.lensView
      expect(view.budgetViolations, `${screen}: zero budget violations`).toEqual([])
      expect(view.regions.status, `${screen}: no expiry notice`).not.toContain('ORDER EXPIRED')
      expect(view.regions.primary, `${screen}: no notice primary`).not.toContain('Payment not received')
      expect(state.merchantScreen, `${screen}: the screen is the route`).toBe(screen)
    }
  })

  it('a first snapshot that already contains an expired order never queues a notice', () => {
    // The expired order was never seen OPEN this session: no notice on any later screen.
    const h = createHarness()
    h.app.setConnecting()
    h.app.setAuthenticating()
    h.app.applySnapshot(snapshotWithExpired(), true)
    expect(h.app.getState().lensView.regions.status).not.toContain('ORDER EXPIRED')
    // Later snapshots repeating the expired copy still never notify.
    h.app.applySnapshot(snapshotWithExpired(), false)
    expect(h.app.getState().lensView.regions.status).not.toContain('ORDER EXPIRED')
    expect(h.sent.filter(c => c.type === 'prepare_charge' || c.type === 'confirm' || c.type === 'cancel')).toEqual([])
  })

  it('renders every guard screen identically (no notice on guards)', () => {
    for (const screen of MERCHANT_GUARD_SCREENS) {
      const h = createHarness()
      driveTo(h, screen)
      const view = h.app.getState().lensView
      expect(view.budgetViolations, `${screen}`).toEqual([])
      expect(view.regions.status, `${screen}`).not.toContain('ORDER EXPIRED')
    }
  })
})

describe('M12 parity: the frozen financial flow, with the tracker armed but idle', () => {
  it('Prepare -> card on [Discard] -> Down -> Tap sends exactly one confirm', () => {
    const h = createHarness()
    h.app.setConnecting()
    h.app.setAuthenticating()
    h.app.applySnapshot(snapshotWithExpired(), true)
    open(h, 'new')
    click(h) // [Prepare Draft ->]
    const prepareCount = h.sent.filter(c => c.type === 'prepare_charge').length
    expect(prepareCount).toBe(1)
    h.app.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'd1',
      amount_nano: '500000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
    })
    const state = h.app.getState()
    expect(state.merchantScreen).toBe('CONFIRM_CHARGE')
    expect(state.lensView.focusedRowId).toBe('discard') // Discard focused (frozen)
    expect(state.lensView.rowIds).toEqual(['discard', 'send'])
    down(h) // the ONLY way to reach [Send Request]
    expect(h.app.getState().lensView.focusedRowId).toBe('send')
    click(h)
    expect(h.sent.filter(c => c.type === 'confirm')).toHaveLength(1)
    expect(h.sent.filter(c => c.type === 'confirm')[0]).toMatchObject({ type: 'confirm', draft_id: 'd1' })
  })

  it('a Tap on the focused [Discard] discards and returns to the hub; double-tap discards only', () => {
    const h = createHarness()
    h.app.setConnecting()
    h.app.setAuthenticating()
    h.app.applySnapshot(snapshotWithExpired(), true)
    open(h, 'new')
    click(h)
    h.app.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'd2',
      amount_nano: '500000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
    })
    click(h) // focused [Discard]
    expect(h.app.getState().merchantScreen).toBe('NEW_CHARGE_HUB')
    expect(h.sent.filter(c => c.type === 'confirm')).toEqual([])
    // Double-tap exit: only ever discards a draft, never confirms or cancels.
    h.app.handleDoubleTapExit()
    expect(h.sent.filter(c => c.type === 'confirm' || c.type === 'cancel')).toEqual([])
  })
})

describe('M12 adds no mock action or registration path (M11 gating preserved)', () => {
  it('keeps registration and mock actions gated on positively verified simulation', () => {
    expect(canOfferRegistration(verifyUnpairedBackendMode({ mode: 'mock', network: 'testnet', simulation: true }))).toBe(true)
    expect(canOfferRegistration(verifyUnpairedBackendMode({ mode: 'testnet-demo', network: 'testnet', simulation: false }))).toBe(false)
    expect(canOfferRegistration(verifyUnpairedBackendMode(null))).toBe(false)
    const verified = verifyBackendMode({
      connection: 'authenticated',
      snapshot: { mode: 'mock', simulation: true, network: 'testnet' },
      health: { mode: 'mock', network: 'testnet', simulation: true },
      readiness: { mode: 'mock', network: 'testnet', simulation: true, ready: true, watcherStatus: 'healthy' },
    })
    expect(canOfferMockActions({ previewMode: true, hasSession: true, verified })).toBe(true)
    // Without ?preview=1, without a session, or unverified: fail closed.
    expect(canOfferMockActions({ previewMode: false, hasSession: true, verified })).toBe(false)
    expect(canOfferMockActions({ previewMode: true, hasSession: false, verified })).toBe(false)
    expect(
      canOfferMockActions({
        previewMode: true,
        hasSession: true,
        verified: { kind: 'unverified', reason: 'health_unverified' },
      }),
    ).toBe(false)
    expect(
      canOfferMockActions({
        previewMode: true,
        hasSession: true,
        verified: { kind: 'testnet-demo' },
      }),
    ).toBe(false)
    expect(mockPaymentGateReason({ previewMode: false, simulation: true, mode: 'mock', hasSession: true })).toBe(
      'Requires developer mode (?preview=1)',
    )
    expect(canSimulateCustomerPayment({ previewMode: false, simulation: true, mode: 'mock', hasSession: true })).toBe(false)
  })

  it('sends only the frozen command set across a full expiry-notice session', () => {
    const h = createHarness()
    h.app.setConnecting()
    h.app.setAuthenticating()
    h.app.applySnapshot(standardSnapshot(), true)
    h.app.applySnapshot(
      snapshot({
        open_orders: [],
        recent_terminal_orders: [expired(OPEN_CODE)],
      }),
      false,
    )
    // The notice is display-only: dismiss it, page around, and check the commands sent.
    click(h)
    down(h)
    up(h)
    open(h, 'new')
    click(h) // Prepare Draft
    h.app.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'd3',
      amount_nano: '500000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
    })
    down(h)
    click(h) // Send Request
    const types = new Set(h.sent.map(c => c.type))
    expect([...types].every(t => FROZEN_COMMAND_TYPES.has(t as never))).toBe(true)
    expect([...types].sort()).toEqual(['confirm', 'prepare_charge'])
  })
})
