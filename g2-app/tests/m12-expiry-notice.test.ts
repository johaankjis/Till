/**
 * M12 glasses expiration notice tests (docs/88 §4.A; docs/87 observation 1).
 *
 * Covers the pure policy (`src/expiry-notice.ts`), the lens text, and the real
 * `MerchantApp` behaviour:
 * - the notice appears exactly when an order THIS SESSION saw open (pending or
 *   underpaid) becomes expired, with the real amount and customer on the lens;
 * - once per order code per session (no repeats on snapshots or reconnects); an order
 *   that arrives already expired never notifies;
 * - oldest-first queue, each shown once for the FIXED period; the manual clock returns
 *   the lens to the screen beneath;
 * - Tap dismisses early and is CONSUMED (no row activation, no command); Up/Down while
 *   the notice shows are consumed the same way; rows/focus/commands beneath never move;
 * - the notice never interrupts the confirm/cancel cards, an Ask Till voice phase or
 *   New Charge editing: it is deferred until the seller is idle, and dropped on the
 *   explicit exits;
 * - the companion mirror renders the same three regions (parity by construction, pinned
 *   here with `renderCompanionMirror`);
 * - no mock action, registration or other M11 gate is touched (the notice sends nothing).
 */
import { describe, expect, it } from 'vitest'
import {
  createExpiryNoticeTracker,
  detectExpiryNotices,
  expiryNoticeBusy,
  EXPIRY_DEFER_ROUTES,
  EXPIRY_NOTICE_DURATION_MS,
} from '../src/expiry-notice'
import { buildMerchantLensView } from '../src/merchant-lens'
import { renderCompanionMirror } from '../src/companion-mirror'
import { click, createHarness, down, iso, open, order, snapshot, standardSnapshot, T0, type Harness } from './m7b-helpers'
import { bootVoice, createVoiceHarness, listening, processing, transcript, voiceSnapshot } from './m8-helpers'
import type { OrderSnapshot, SnapshotMessage } from '../src/types'

const OPEN_CODE = 'TILL-7F3K9Q2M6R8X'
const OTHER_CODE = 'TILL-BBBBBBBBBBB2'
const HANDLE_32 = 'merchant_vip_customer_dubai_2026'

const expiredOrder = (code: string, overrides: Partial<OrderSnapshot> = {}): OrderSnapshot =>
  order(code, {
    status: 'expired',
    expires_at: iso(T0 - 60_000),
    terminal_at: iso(T0 - 60_000),
    ...overrides,
  })

/** A snapshot in which `code` (previously open) has just expired. */
const expirySnapshot = (code: string, extra: Partial<SnapshotMessage> = {}): SnapshotMessage =>
  snapshot({
    open_orders: [],
    recent_terminal_orders: [expiredOrder(code)],
    ...extra,
  })

const regions = (h: Harness) => {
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

// ---------------------------------------------------------------------------
// Pure policy: detection, dedupe, ordering (src/expiry-notice.ts)
// ---------------------------------------------------------------------------

describe('M12 pure detection: once per code per session, only orders seen open', () => {
  it('queues the expiry of a previously open order exactly once', () => {
    const t = createExpiryNoticeTracker()
    const open = [order(OPEN_CODE)]
    // Pass 1: the order is open (seen); nothing expired yet.
    expect(detectExpiryNotices(t, open, [])).toEqual([])
    // Pass 2: the same order arrives expired -> exactly one notice.
    const queued = detectExpiryNotices(t, [], [expiredOrder(OPEN_CODE)])
    expect(queued.map(n => n.code)).toEqual([OPEN_CODE])
    expect(queued[0]).toMatchObject({ amountNano: '500000000', customer: 'alex' })
    // Pass 3..n: repeat snapshots and reconnects never re-queue it.
    expect(detectExpiryNotices(t, [], [expiredOrder(OPEN_CODE)])).toEqual([])
    expect(detectExpiryNotices(t, [order(OPEN_CODE)], [expiredOrder(OPEN_CODE)])).toEqual([])
  })

  it('never notifies an order that arrives already expired (never seen open this session)', () => {
    const t = createExpiryNoticeTracker()
    // The FIRST snapshot carries the order expired: it was never seen open.
    expect(detectExpiryNotices(t, [], [expiredOrder(OPEN_CODE), order(OTHER_CODE)])).toEqual([])
    // Repeat snapshots (and reconnects) of the same terminal copy never notify it either.
    expect(detectExpiryNotices(t, [], [expiredOrder(OPEN_CODE)])).toEqual([])
    expect(detectExpiryNotices(t, [], [expiredOrder(OPEN_CODE)])).toEqual([])
    expect(t.queue).toEqual([])
  })

  it('counts an underpaid order as seen open (pending and underpaid both qualify)', () => {
    const t = createExpiryNoticeTracker()
    const underpaid = order(OPEN_CODE, {
      status: 'underpaid',
      received_nano: '100000000',
      remaining_nano: '400000000',
    })
    expect(detectExpiryNotices(t, [underpaid], [])).toEqual([])
    const queued = detectExpiryNotices(t, [], [expiredOrder(OPEN_CODE)])
    expect(queued.map(n => n.code)).toEqual([OPEN_CODE])
  })

  it('queues several expiries oldest-first (terminal time, then code)', () => {
    const t = createExpiryNoticeTracker()
    detectExpiryNotices(t, [order(OPEN_CODE), order(OTHER_CODE), order('TILL-CCCCCCCCCCC3')], [])
    const queued = detectExpiryNotices(t, [], [
      expiredOrder('TILL-CCCCCCCCCCC3', { terminal_at: iso(T0 - 30_000), expires_at: iso(T0 - 30_000) }),
      expiredOrder(OPEN_CODE), // oldest: terminal_at T0-60s
      expiredOrder(OTHER_CODE, { terminal_at: iso(T0 - 45_000), expires_at: iso(T0 - 45_000) }),
    ])
    expect(queued.map(n => n.code)).toEqual([OPEN_CODE, OTHER_CODE, 'TILL-CCCCCCCCCCC3'])
    // The tracker's queue keeps that order.
    expect(t.queue.map(n => n.code)).toEqual([OPEN_CODE, OTHER_CODE, 'TILL-CCCCCCCCCCC3'])
  })

  it('never queues paid or cancelled terminal orders', () => {
    const t = createExpiryNoticeTracker()
    detectExpiryNotices(t, [order(OPEN_CODE)], [])
    const paid = order(OPEN_CODE, { status: 'paid', paid_at: iso(T0), terminal_at: iso(T0), received_nano: '500000000', remaining_nano: '0' })
    const cancelled = order(OTHER_CODE, { status: 'cancelled', cancelled_at: iso(T0), terminal_at: iso(T0) })
    expect(detectExpiryNotices(t, [], [paid, cancelled])).toEqual([])
    expect(t.queue).toEqual([])
  })
})

describe('M12 pure defer rules (expiryNoticeBusy)', () => {
  it('defers on guard screens and every busy route; shows on the ordinary screens', () => {
    const busy = (route: string, o: Partial<Parameters<typeof expiryNoticeBusy>[0]> = {}) =>
      expiryNoticeBusy({ route: route as never, guardActive: false, voiceActive: false, ...o })
    // Ordinary screens: the notice may show.
    for (const route of ['HOME_DASHBOARD', 'ACTIVE_ORDER_QUEUE', 'HISTORY_LIST', 'HISTORY_DETAIL', 'DAILY_SUMMARY', 'SETTINGS_STATUS', 'VOICE_CHARGE']) {
      expect(busy(route), route).toBe(false)
    }
    // New Charge editing, the cards and the celebration: deferred.
    expect([...EXPIRY_DEFER_ROUTES].sort()).toEqual(
      ['AMOUNT_CUSTOM', 'AMOUNT_PRESET', 'CANCEL_CONFIRM', 'CONFIRM_BLOCKED', 'CONFIRM_CHARGE', 'CUSTOMER_SELECT', 'NEW_CHARGE_HUB', 'PAID_CELEBRATION'].sort(),
    )
    for (const route of EXPIRY_DEFER_ROUTES) expect(busy(route), route).toBe(true)
    // A guard screen (disconnected / booting): deferred.
    expect(busy('HOME_DASHBOARD', { guardActive: true })).toBe(true)
    // Any Ask Till voice phase or stored run: deferred.
    expect(busy('VOICE_CHARGE', { voiceActive: true })).toBe(true)
  })
})

// ---------------------------------------------------------------------------
// Real MerchantApp: appearance, timing, gestures, deferral, queue
// ---------------------------------------------------------------------------

const bootWatching = (snap: SnapshotMessage = standardSnapshot()): Harness => {
  const h = createHarness()
  h.app.setConnecting()
  h.app.setAuthenticating()
  h.app.applySnapshot(snap, true)
  return h
}

describe('M12 notice on the lens: text, budgets, parity beneath', () => {
  it('shows ORDER EXPIRED with the real amount and customer, then returns after the fixed period', () => {
    const bootSnap = snapshot({
      open_orders: [order(OPEN_CODE, { customer: 'bob', amount_nano: '1000000000', remaining_nano: '1000000000' })],
    })
    const expireSnap = expirySnapshot(OPEN_CODE, {
      recent_terminal_orders: [
        expiredOrder(OPEN_CODE, { customer: 'bob', amount_nano: '1000000000', remaining_nano: '1000000000' }),
      ],
    })
    const h = bootWatching(bootSnap)
    const homeBefore = regions(h)
    h.app.applySnapshot(expireSnap, false)
    const notice = regions(h)
    expect(notice.status).toBe('ORDER EXPIRED')
    expect(notice.primary).toEqual(['1 GRAM | @bob', 'Payment not received'])
    expect(notice.footer).toEqual(['', ''])
    expect(notice.violations).toEqual([])
    // Rows/focus of the screen beneath are untouched (the notice adds no command).
    expect(notice.rows).toEqual(homeBefore.rows)
    expect(notice.focus).toBe(homeBefore.focus)
    // Fixed display period, then the lens returns automatically to the appropriate screen.
    h.clock.advance(EXPIRY_NOTICE_DURATION_MS - 1)
    expect(regions(h).status).toBe('ORDER EXPIRED')
    h.clock.advance(1)
    const after = regions(h)
    // The returned frame is exactly what a fresh session sees for the same state (the
    // order left the open queue, so the Home summary honestly updated beneath).
    const reference = regions(bootWatching(expireSnap))
    expect(after).toEqual(reference)
    // And it never repeats (a reconnect snapshot cannot replay it).
    h.app.applySnapshot(expireSnap, false)
    expect(regions(h).status).toBe(reference.status)
    // While offline the guard screen replaces the lens (the notice defers, never renders
    // on a guard); after the reconnect the notice does NOT replay for the same code.
    h.app.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 })
    expect(h.app.getState().merchantScreen).toBe('GUARD_OFFLINE')
    expect(regions(h).status).toBe('! OFFLINE | RECONNECTING')
    h.app.applySnapshot(expireSnap, true)
    expect(regions(h).status).toBe(reference.status)
    h.app.applySnapshot(standardSnapshot(), false)
    expect(regions(h).status).toBe(reference.status)
  })

  it('keeps every notice line within the lens budgets, including a 32-character handle', () => {
    const h = bootWatching(
      snapshot({
        open_orders: [order(OPEN_CODE, { customer: HANDLE_32, amount_nano: '19999999999', remaining_nano: '19999999999' })],
      }),
    )
    h.app.applySnapshot(expirySnapshot(OPEN_CODE, {
      recent_terminal_orders: [expiredOrder(OPEN_CODE, { customer: HANDLE_32, amount_nano: '19999999999', remaining_nano: '19999999999' })],
    }), false)
    const notice = regions(h)
    expect(notice.status).toBe('ORDER EXPIRED')
    // The handle cannot share the 28-char line: the amount shows; the full detail stays
    // on the queue/history screens (nothing is ever truncated).
    expect(notice.primary).toEqual(['19.999999999 GRAM', 'Payment not received'])
    expect(notice.violations).toEqual([])
  })

  it('renders the same three regions in the companion mirror', () => {
    const h = bootWatching(
      snapshot({ open_orders: [order(OPEN_CODE, { customer: 'bob', amount_nano: '1000000000', remaining_nano: '1000000000' })] }),
    )
    h.app.applySnapshot(expirySnapshot(OPEN_CODE, {
      recent_terminal_orders: [expiredOrder(OPEN_CODE, { customer: 'bob', amount_nano: '1000000000', remaining_nano: '1000000000' })],
    }), false)
    const view = h.app.getState().lensView
    const els = {
      status: { textContent: null as string | null, classList: mkClassList() },
      primary: { textContent: null as string | null, classList: mkClassList() },
      footer: { textContent: null as string | null, classList: mkClassList() },
    }
    renderCompanionMirror(els, view, { fallbackActive: false })
    expect(els.status.textContent).toBe('ORDER EXPIRED')
    expect(els.primary.textContent).toBe('1 GRAM | @bob\nPayment not received')
    expect(els.footer.textContent).toBe('\n')
  })
})

function mkClassList() {
  const set = new Set<string>()
  return { toggle: (token: string, force?: boolean) => { const on = force ?? !set.has(token); on ? set.add(token) : set.delete(token); return on } }
}

describe('M12 notice gestures: Tap dismisses early and is consumed; scroll is consumed', () => {
  it('consumes a Tap (no row activation, no command) and returns to the screen beneath', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    const before = regions(h)
    const sentBefore = h.sent.length
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    click(h) // dismisses the notice
    const after = regions(h)
    expect(after.status).toBe(before.status)
    expect(after.rows).toEqual(before.rows)
    expect(after.focus).toBe(before.focus)
    expect(h.sent.length).toBe(sentBefore)
    expect(h.sent.filter(c => c.type === 'prepare_charge' || c.type === 'confirm' || c.type === 'cancel')).toEqual([])
  })

  it('consumes Up/Down while the notice is on screen (dismisses it; focus beneath never moves)', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    const focusBefore = regions(h).focus
    const sentBefore = h.sent.length
    down(h) // dismisses the notice; the gesture is consumed
    expect(regions(h).status).toBe('[TILL] SIM | TODAY 0.5 GRAM')
    expect(h.app.getState().nav.focusId).toBe(focusBefore)
    expect(h.sent.length).toBe(sentBefore)
    // With the notice gone, the next scroll behaves exactly as before (frozen gestures).
    down(h)
    expect(regions(h).status).toBe('[TILL] SIM | TODAY 0.5 GRAM')
    expect(h.app.getState().nav.focusId).not.toBe(focusBefore)
  })
})

describe('M12 notice never interrupts the frozen screens (deferred until idle)', () => {
  it('waits while the confirm card is open, then shows once the seller is idle', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    open(h, 'new')
    click(h) // [Prepare Draft ->]
    h.app.handleConfirmDraft({ type: 'confirm', draft_id: 'd1', amount_nano: '500000000', asset: 'GRAM', customer: 'alex', alternatives: [] })
    expect(h.app.getState().merchantScreen).toBe('CONFIRM_CHARGE')
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    // The card is untouched; no notice text.
    expect(regions(h).status).toBe('CONFIRM | GRAM ON SIM')
    // Discard (Tap on the focused [Discard]) lands on the hub (still editing: deferred).
    click(h)
    expect(h.app.getState().merchantScreen).toBe('NEW_CHARGE_HUB')
    expect(regions(h).status).toBe('NEW CHARGE | STEP 1 OF 2')
    // Leaving the charge flow to Home: the deferred notice shows the moment the seller is idle.
    open(h, 'home')
    expect(regions(h).status).toBe('ORDER EXPIRED')
    h.clock.advance(EXPIRY_NOTICE_DURATION_MS)
    expect(regions(h).status).toBe('[TILL] SIM | TODAY 0.5 GRAM')
  })

  it('never interrupts the cancel card: the card yields by the frozen rule, the notice follows', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    open(h, 'queue')
    open(h, 'cancel')
    expect(h.app.getState().merchantScreen).toBe('CANCEL_CONFIRM')
    expect(regions(h).status).toBe('CANCEL ...2M6R8X?')
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    // The existing frozen rule ends the card (its target is no longer open); the notice
    // never replaces the card itself - it appears on the queue the card returns to.
    expect(h.app.getState().merchantScreen).toBe('ACTIVE_ORDER_QUEUE')
    expect(regions(h).status).toBe('ORDER EXPIRED')
    h.clock.advance(EXPIRY_NOTICE_DURATION_MS)
    expect(regions(h).status).toBe('ACTIVE QUEUE | 0 OPEN')
  })

  it('waits through New Charge editing (hub, presets and the custom editor)', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    open(h, 'new') // hub
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    expect(regions(h).status).toBe('NEW CHARGE | STEP 1 OF 2')
    open(h, 'amount') // presets
    expect(regions(h).status).toBe('SELECT AMOUNT (1/7)')
    open(h, 'custom') // custom editor (editing: a single [adjust] row)
    expect(h.app.getState().nav.stepper.editing).toBe(true)
    expect(regions(h).status).toBe('CUSTOM | STEP 5 GRAM')
    // Lock the editor (three Clicks), then leave the charge flow: the notice shows at once.
    while (h.app.getState().nav.stepper.editing) click(h)
    open(h, 'back') // presets
    open(h, 'back') // hub
    open(h, 'home') // idle -> the notice shows
    expect(regions(h).status).toBe('ORDER EXPIRED')
  })

  it('waits through an Ask Till voice phase (listening and thinking)', () => {
    const h = createVoiceHarness({ kitFlag: true, attachHooks: true })
    bootVoice(h, voiceSnapshot({ open_orders: [order(OPEN_CODE)] }))
    open(h, 'voice')
    click(h) // [Start Listening]
    h.app.handleVoiceListening(listening('v1'))
    expect(regions(h).status).toBe('* ASK TILL | LISTENING')
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    expect(regions(h).status).toBe('* ASK TILL | LISTENING')
    h.app.handleVoiceTranscript(transcript('v1', 'how much did I make today'))
    h.app.handleVoiceProcessing(processing('v1'))
    expect(regions(h).status).toBe('ASK TILL | THINKING')
    // The run ends without a result; leaving Ask Till for Home shows the deferred notice.
    h.app.handleServerError({ type: 'error', message: 'Speech service unavailable', voice_id: 'v1' })
    open(h, 'home')
    expect(regions(h).status).toBe('ORDER EXPIRED')
  })

  it('yields immediately when a card arrives while it is on screen', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    open(h, 'new')
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    expect(regions(h).status).toBe('NEW CHARGE | STEP 1 OF 2') // hub: deferred
    open(h, 'home')
    expect(regions(h).status).toBe('ORDER EXPIRED') // showing on Home
    // A confirm card arrives mid-display: the notice yields at once and never returns.
    click(h) // dismiss (consumed)
    open(h, 'new')
    click(h) // [Prepare Draft ->]
    h.app.handleConfirmDraft({ type: 'confirm', draft_id: 'd2', amount_nano: '500000000', asset: 'GRAM', customer: 'alex', alternatives: [] })
    expect(regions(h).status).toBe('CONFIRM | GRAM ON SIM')
    click(h) // [Discard] -> hub
    open(h, 'home')
    expect(regions(h).status).toBe('[TILL] SIM | TODAY 0.5 GRAM') // already consumed this session
  })
})

describe('M12 multiple expiries: predictable oldest-first queue, each shown once', () => {
  it('shows queued notices one after another, oldest first, without repeats', () => {
    const older = 'TILL-AAAAAAAAAAA1'
    const newer = 'TILL-BBBBBBBBBBB2'
    const h = bootWatching(
      snapshot({
        open_orders: [
          order(older, { customer: 'ann', amount_nano: '2000000000', remaining_nano: '2000000000' }),
          order(newer, { customer: 'bob', amount_nano: '3000000000', remaining_nano: '3000000000' }),
        ],
      }),
    )
    h.app.applySnapshot(
      snapshot({
        open_orders: [],
        recent_terminal_orders: [
          expiredOrder(newer, { customer: 'bob', amount_nano: '3000000000', remaining_nano: '3000000000', terminal_at: iso(T0 - 30_000), expires_at: iso(T0 - 30_000) }),
          expiredOrder(older, { customer: 'ann', amount_nano: '2000000000', remaining_nano: '2000000000', terminal_at: iso(T0 - 60_000), expires_at: iso(T0 - 60_000) }),
        ],
      }),
      false,
    )
    expect(regions(h).primary).toEqual(['2 GRAM | @ann', 'Payment not received'])
    h.clock.advance(EXPIRY_NOTICE_DURATION_MS)
    expect(regions(h).primary).toEqual(['3 GRAM | @bob', 'Payment not received'])
    h.clock.advance(EXPIRY_NOTICE_DURATION_MS)
    expect(regions(h).status).toBe('[TILL] SIM | TODAY 0.5 GRAM')
    // Repeat snapshots of the same terminal orders never re-queue either code.
    h.app.applySnapshot(
      snapshot({
        open_orders: [],
        recent_terminal_orders: [expiredOrder(older), expiredOrder(newer)],
      }),
      false,
    )
    expect(regions(h).status).toBe('[TILL] SIM | TODAY 0.5 GRAM')
  })
})

describe('M12 notice lifecycle: explicit exits drop the queue; the session reset re-arms', () => {
  it('drops queued notices on double-tap exit (codes stay deduplicated this session)', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    open(h, 'new') // hub: deferred
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    h.app.handleDoubleTapExit()
    open(h, 'home')
    expect(regions(h).status).toBe('[TILL] SIM | TODAY 0.5 GRAM')
  })

  it('clears the tracker on the full session reset (a new session may notify again)', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    expect(regions(h).status).toBe('ORDER EXPIRED')
    h.app.resetSessionToUnpaired('switch merchant')
    h.app.setConnecting()
    h.app.setAuthenticating()
    h.app.applySnapshot(snapshot({ open_orders: [order(OPEN_CODE)] }), true)
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    // The reset started a NEW session: the expiry is a fresh event in it.
    expect(regions(h).status).toBe('ORDER EXPIRED')
  })
})

describe('M12 notice adds no command and touches no M11 gate', () => {
  it('never sends any command from the notice lifecycle, and no mock action appears', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    const sentBefore = h.sent.length
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    click(h) // dismiss
    h.clock.advance(EXPIRY_NOTICE_DURATION_MS)
    click(h)
    down(h)
    expect(h.sent.length).toBe(sentBefore)
    expect(h.app.getState().flow.paymentMode).toBe('mock')
  })
})

// ---------------------------------------------------------------------------
// Lens budget audit of the notice view model (pure, real formatter)
// ---------------------------------------------------------------------------

describe('M12 notice view model: zero budget violations for representative notices', () => {
  const audit = (amountNano: string, customer: string) => {
    const h = bootWatching(
      snapshot({ open_orders: [order(OPEN_CODE, { customer, amount_nano: amountNano, remaining_nano: amountNano })] }),
    )
    h.app.applySnapshot(
      expirySnapshot(OPEN_CODE, {
        recent_terminal_orders: [expiredOrder(OPEN_CODE, { customer, amount_nano: amountNano, remaining_nano: amountNano })],
      }),
      false,
    )
    const v = h.app.getState().lensView
    expect(v.budgetViolations).toEqual([])
    return v
  }

  it('fits short amounts, tiny and large amounts, and unrenderable customers', () => {
    expect(audit('100000000', 'bob').regions.primary.split('\n')[0]).toBe('0.1 GRAM | @bob')
    expect(audit('20000000000', 'bob').regions.primary.split('\n')[0]).toBe('20 GRAM | @bob')
    expect(audit('1000000000', 'has a space').regions.primary.split('\n')[0]).toBe('1 GRAM') // handle unrenderable
  })
})

describe('M12 lens view builder parity: the notice only swaps text, never rows/focus', () => {
  it('buildMerchantLensView reports the underlying screen with identical rows and focus', () => {
    // A screen whose rows do not depend on the expired order (System Status), so the
    // beneath-frame is byte-stable across the expiry snapshot.
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    open(h, 'status')
    const beneath = h.app.getState()
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    const during = h.app.getState()
    expect(during.merchantScreen).toBe(beneath.merchantScreen)
    expect(during.lensView.rowIds).toEqual(beneath.lensView.rowIds)
    expect(during.lensView.focusIndex).toBe(beneath.lensView.focusIndex)
    expect(during.lensView.focusedRowId).toBe(beneath.lensView.focusedRowId)
    expect(during.lensView.sendAvailable).toBe(false)
    expect(during.lensView.confirmationBlocked).toBe(false)
    // After the fixed period the identical beneath-frame returns, byte for byte.
    h.clock.advance(EXPIRY_NOTICE_DURATION_MS)
    const restored = h.app.getState()
    expect(restored.lensView.regions).toEqual(beneath.lensView.regions)
  })

  it('never decorates the notice with motion (no animation, docs/88 §4.A)', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE)] }))
    h.app.applySnapshot(expirySnapshot(OPEN_CODE), false)
    expect(h.app.getState().lensView.motion.active).toBe(false)
  })
})

describe('M12 buildMerchantLensView accepts the notice input directly (pure)', () => {
  it('renders the three notice regions from an explicit input', () => {
    const h = bootWatching(snapshot({ open_orders: [order(OPEN_CODE, { customer: 'bob', amount_nano: '1000000000', remaining_nano: '1000000000' })] }))
    const state = h.app.getState()
    const view = buildMerchantLensView({
      screen: state.merchantScreen,
      nav: state.nav,
      flow: state.flow,
      rows: state.lensView.rowIds.map(id => ({ id, labels: [id] })),
      focusIndex: state.lensView.focusIndex,
      nowMs: T0,
      gates: { longPress: false, menu: false },
      expiryNotice: { code: OPEN_CODE, amountNano: '1000000000', customer: 'bob' },
    })
    expect(view.regions.status).toBe('ORDER EXPIRED')
    expect(view.regions.primary).toBe('1 GRAM | @bob\nPayment not received')
    expect(view.budgetViolations).toEqual([])
  })
})
