/**
 * M7B accidental-confirmation prevention (seeded property test) and reconnect recovery.
 *
 * A deterministic fake backend answers the real command set (prepare_charge -> confirm frame,
 * confirm -> order, cancel, discard_draft, request_snapshot). Thousands of random gesture and
 * server-event sequences are replayed; every outbound command is checked against the screen,
 * focus and gesture that produced it.
 */
import { describe, expect, it } from 'vitest'
import { MerchantApp, type MerchantAppState } from '../src/merchant-nav'
import type { ClientCommandMessage, ConfirmDraftMessage, CustomerRosterEntry, OrderSnapshot } from '../src/types'
import {
  HANDLE_32,
  ManualClock,
  OPEN_CODE,
  T0,
  boot,
  click,
  confirmFrame,
  createHarness,
  down,
  focusOf,
  iso,
  open,
  order,
  paidOrder,
  screenOf,
  up,
  snapshot,
  standardSnapshot,
} from './m7b-helpers'

function mulberry32(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

type Gesture = 'up' | 'down' | 'click' | 'double_click' | 'long_press' | 'menu'
type EventName =
  | Gesture
  | 'deliver' | 'chain' | 'disconnect' | 'reconnect' | 'unsolicited' | 'watcher' | 'tick'
  | 'to_editor'

interface SentRecord {
  cmd: ClientCommandMessage
  event: EventName
  pre: MerchantAppState
  cardFresh: boolean
  epoch: number
}

const CAPABLE_ROSTER: CustomerRosterEntry[] = [
  { customer_id: 1001, username: 'alex' },
  { customer_id: 1003, username: 'bob' },
  { customer_id: 1002, username: 'maria_coffee_roasters' },
  { customer_id: 1004, username: HANDLE_32 },
]

class FakeBackend {
  epoch = 0
  connected = true
  draft: string | null = null
  draftEpoch = new Map<string, number>()
  createdByDraft = new Map<string, string>()
  open: OrderSnapshot[] = [order(OPEN_CODE)]
  terminal: OrderSnapshot[] = []
  watcher: 'healthy' | 'catching_up' | 'error' = 'healthy'
  outbox: Array<(app: MerchantApp) => void> = []
  private seq = 0

  readonly roster: CustomerRosterEntry[]
  /** Older (cross-day) orders served by list_orders on the capable backend. */
  readonly older: OrderSnapshot[]

  constructor(
    private readonly rnd: () => number,
    private readonly clock: ManualClock,
    readonly capable = false,
  ) {
    this.roster =
      capable && rnd() < 0.25
        ? Array.from({ length: 25 }, (_, i) => ({ customer_id: 3000 + i, username: `cust_${String(i).padStart(2, '0')}` }))
        : CAPABLE_ROSTER
    this.older = Array.from({ length: 7 }, (_, i) =>
      paidOrder(`TILL-HST${String(i + 2).repeat(9)}`, {
        created_at: iso(T0 - (i + 1) * 86_400_000),
        paid_at: iso(T0 - (i + 1) * 86_400_000 + 60_000),
        terminal_at: iso(T0 - (i + 1) * 86_400_000 + 60_000),
      }),
    )
  }

  snap() {
    return snapshot({
      ...(this.capable
        ? {
            capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order'],
            customers: this.roster.map(c => ({ ...c })),
          }
        : {}),
      server_time: iso(this.clock.nowMs),
      watcher: { status: this.watcher, last_checked_at: iso(this.clock.nowMs) },
      open_orders: this.open.map(o => ({ ...o })),
      recent_terminal_orders: this.terminal.map(o => ({ ...o })),
      today: { count: this.terminal.filter(o => o.status === 'paid').length, total_nano: '0' },
    })
  }

  private pushSnapshot(): void {
    const s = this.snap()
    this.outbox.push(app => app.applySnapshot(s, false))
  }

  receive(cmd: ClientCommandMessage): boolean {
    if (!this.connected) return false
    switch (cmd.type) {
      case 'prepare_charge': {
        if (this.watcher !== 'healthy') {
          this.outbox.push(app => app.handleServerError({ type: 'error', message: 'Watcher unavailable; charge disabled' }))
          break
        }
        const parameterized = Object.keys(cmd).length > 1
        if (this.draft === null || parameterized) {
          this.draft = `e${this.epoch}-d${++this.seq}`
          this.draftEpoch.set(this.draft, this.epoch)
        }
        const r = this.rnd()
        let frame: ConfirmDraftMessage
        if (this.capable && parameterized) {
          // M7C (a): server-resolved terms; occasionally different (must block) or unrenderable.
          const named = this.roster.find(c => c.customer_id === cmd.customer_id)
          const amount = cmd.amount_nano ?? '500000000'
          frame = confirmFrame(this.draft, {
            amount_nano: r < 0.85 ? amount : r < 0.93 ? (amount === '1000000000' ? '700000000' : '1000000000') : amount,
            customer: r >= 0.93 ? 'x'.repeat(40) : r >= 0.88 && r < 0.93 ? 'bob_other' : (named?.username ?? 'alex'),
          })
        } else {
          frame = confirmFrame(this.draft, {
            amount_nano: r < 0.8 ? '500000000' : r < 0.9 ? '1000000000' : '500000000',
            customer: r >= 0.9 ? 'x'.repeat(40) : 'alex',
          })
        }
        this.outbox.push(app => app.handleConfirmDraft(frame))
        break
      }
      case 'confirm': {
        if (this.createdByDraft.has(cmd.draft_id)) {
          this.pushSnapshot()
        } else if (cmd.draft_id === this.draft && this.watcher === 'healthy') {
          const code = `TILL-Q${String(++this.seq).padStart(11, '0')}`
          this.open.unshift(order(code, { created_at: iso(this.clock.nowMs), expires_at: iso(this.clock.nowMs + 600_000) }))
          this.createdByDraft.set(cmd.draft_id, code)
          this.draft = null
          this.pushSnapshot()
        } else {
          this.outbox.push(app => app.handleServerError({ type: 'error', message: 'Unknown draft' }))
        }
        break
      }
      case 'cancel': {
        const idx = this.open.findIndex(o => o.code === cmd.code)
        if (idx >= 0) {
          const [o] = this.open.splice(idx, 1)
          this.terminal.unshift({ ...o, status: 'cancelled', cancelled_at: iso(this.clock.nowMs), terminal_at: iso(this.clock.nowMs) })
        }
        this.pushSnapshot()
        break
      }
      case 'discard_draft':
        this.draft = null
        this.pushSnapshot()
        break
      case 'request_snapshot':
      case 'request_total':
        this.pushSnapshot()
        break
      case 'list_orders': {
        if (!this.capable) throw new Error('list_orders sent to a pre-M7C backend')
        const start = cmd.before === undefined ? 0 : Number(cmd.before.slice(1))
        const all = [...this.open, ...this.terminal, ...this.older]
        const rows = all.slice(start, start + 3)
        const next = start + 3 < all.length ? `c${start + 3}` : null
        const reply = { type: 'orders_page' as const, before: cmd.before ?? null, orders: rows.map(o => ({ ...o })), next_before: next }
        if (this.rnd() < 0.15) {
          // Stale / mismatched page (e.g. a reply to an older request): must be ignored.
          const stale = { ...reply, before: `c${start + 99}` }
          this.outbox.push(app => app.handleOrdersPage(stale))
        }
        this.outbox.push(app => app.handleOrdersPage(reply))
        break
      }
      case 'get_order': {
        if (!this.capable) throw new Error('get_order sent to a pre-M7C backend')
        const found = [...this.open, ...this.terminal, ...this.older].find(o => o.code === cmd.code)
        if (!found) {
          this.outbox.push(app => app.handleServerError({ type: 'error', message: 'Unknown order' }))
          break
        }
        const r = this.rnd()
        const reconciliation =
          r < 0.4
            ? { kind: 'standard' as const }
            : r < 0.7
              ? { kind: 'delayed_confirmation' as const, chain_time: '2026-11-25T20:04:16Z', processed_at: '2026-11-25T21:05:00Z' }
              : { kind: 'allocation_correction' as const, chain_time: '2026-11-25T20:04:16Z', observed_at: '2026-11-25T22:15:38Z', corrected_at: '2026-11-26T10:00:00Z' }
        const other = this.older[0]
        if (this.rnd() < 0.15) this.outbox.push(app => app.handleOrderDetail({ type: 'order_detail', order: { ...other }, reconciliation }))
        this.outbox.push(app => app.handleOrderDetail({ type: 'order_detail', order: { ...found }, reconciliation }))
        break
      }
      default:
        break
    }
    return true
  }

  chainEvent(): void {
    const target = this.open[Math.floor(this.rnd() * this.open.length)]
    if (target && this.rnd() < 0.5) {
      this.open = this.open.filter(o => o.code !== target.code)
      this.terminal.unshift({ ...target, status: 'paid', received_nano: target.amount_nano, remaining_nano: '0', paid_at: iso(this.clock.nowMs), terminal_at: iso(this.clock.nowMs) })
    } else if (target) {
      target.status = 'underpaid'
      target.received_nano = '100000000'
      target.remaining_nano = '400000000'
    } else {
      this.open.push(order(`TILL-X${String(++this.seq).padStart(11, '0')}`, { created_at: iso(this.clock.nowMs), expires_at: iso(this.clock.nowMs + 600_000) }))
    }
    this.pushSnapshot()
  }
}

/**
 * `editorBias` (M7D): adds a `to_editor` event that walks Home -> [+ New Charge] -> [Amount] ->
 * [Custom Stepper...] with real Down/Click gestures (each recorded as that gesture), so a large
 * share of every walk is spent inside the progressive custom-amount editor.
 */
function runSequence(seed: number, steps: number, capable = false, editorBias = false) {
  const rnd = mulberry32(seed)
  const clock = new ManualClock()
  const backend = new FakeBackend(rnd, clock, capable)
  const records: SentRecord[] = []
  let current: { event: EventName; pre: MerchantAppState; cardFresh: boolean } | null = null
  let cardFresh = false

  const app = new MerchantApp({
    sendCommand: cmd => {
      const ctx = current
      const ok = backend.receive(cmd)
      if (ok) {
        records.push({
          cmd,
          event: ctx?.event ?? 'deliver',
          pre: ctx?.pre ?? (null as unknown as MerchantAppState),
          cardFresh: ctx?.cardFresh ?? false,
          epoch: backend.epoch,
        })
      }
      return ok
    },
    now: clock.now,
    scheduler: clock.scheduler,
    gates: { longPress: true, menu: true },
  })

  let lastScreen = ''
  let lastDraft: string | null = null
  const observe = (): void => {
    const s = app.getState()
    const draft = s.nav.confirm?.draftId ?? null
    if (s.merchantScreen === 'CONFIRM_CHARGE' && (lastScreen !== 'CONFIRM_CHARGE' || draft !== lastDraft)) {
      cardFresh = true
    }
    lastScreen = s.merchantScreen
    lastDraft = draft
  }

  const GESTURES: ReadonlySet<EventName> = new Set(['up', 'down', 'click', 'double_click', 'long_press', 'menu'])
  let editorEvents = 0
  const act = (event: EventName, fn: () => void): void => {
    if (GESTURES.has(event) && app.getState().merchantScreen === 'AMOUNT_CUSTOM') editorEvents += 1
    // Pre-gesture state is captured eagerly for gestures. Server events record `pre: null`
    // semantics via the event name: any confirm/cancel during them is a violation anyway.
    const pre = GESTURES.has(event) ? app.getState() : (null as unknown as MerchantAppState)
    current = { event, pre, cardFresh }
    if (event === 'down' && pre.merchantScreen === 'CONFIRM_CHARGE') cardFresh = false
    fn()
    current = null
    observe()
  }

  act('reconnect', () => {
    app.setConnecting()
    app.setAuthenticating()
    app.applySnapshot(backend.snap(), true)
  })

  /** One real gesture toward the editor (Down to the wanted row, then Click). */
  const towardEditor = (): boolean => {
    const s = app.getState()
    const want = ({ HOME_DASHBOARD: 'new', NEW_CHARGE_HUB: 'amount', AMOUNT_PRESET: 'custom' } as Record<string, string>)[
      s.merchantScreen
    ]
    if (!want || !s.lensView.rowIds.includes(want)) return false
    if (s.lensView.focusedRowId === want) act('click', () => app.handleTap())
    else act('down', () => app.handleScroll(1))
    return true
  }

  const weighted: Array<[number, EventName]> = [
    [18, 'up'], [22, 'down'], [26, 'click'], [2, 'double_click'], [2, 'long_press'], [2, 'menu'],
    [16, 'deliver'], [4, 'chain'], [2, 'disconnect'], [3, 'reconnect'], [1, 'unsolicited'],
    [1, 'watcher'], [2, 'tick'],
    ...(editorBias ? ([[30, 'to_editor']] as Array<[number, EventName]>) : []),
  ]
  const total = weighted.reduce((sum, [w]) => sum + w, 0)
  for (let i = 0; i < steps; i += 1) {
    let r = rnd() * total
    let event: EventName = 'click'
    for (const [w, name] of weighted) {
      if ((r -= w) < 0) {
        event = name
        break
      }
    }
    switch (event) {
      case 'up':
        act(event, () => app.handleScroll(-1))
        break
      case 'down':
        act(event, () => app.handleScroll(1))
        break
      case 'click':
        act(event, () => app.handleTap())
        break
      case 'double_click':
        act(event, () => app.handleDoubleTapExit())
        break
      case 'long_press':
        act(event, () => app.handleLongPress())
        break
      case 'menu':
        act(event, () => app.handleMenuItem(1 + Math.floor(rnd() * 8)))
        break
      case 'deliver': {
        const next = backend.connected ? backend.outbox.shift() : undefined
        if (next) act(event, () => next(app))
        break
      }
      case 'chain':
        if (backend.connected) backend.chainEvent()
        break
      case 'disconnect':
        if (backend.connected) {
          backend.connected = false
          backend.outbox = []
          backend.draft = null
          act(event, () => app.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 }))
        }
        break
      case 'reconnect':
        if (!backend.connected) {
          backend.connected = true
          backend.epoch += 1
          act(event, () => {
            app.setConnecting()
            app.setAuthenticating()
            app.applySnapshot(backend.snap(), true)
          })
        }
        break
      case 'unsolicited':
        if (backend.connected) {
          // The server replaced its per-connection draft (e.g. another code path).
          const ghost = `ghost-${backend.epoch}-${i}`
          backend.draft = ghost
          backend.draftEpoch.set(ghost, backend.epoch)
          act(event, () => app.handleConfirmDraft(confirmFrame(ghost)))
        }
        break
      case 'watcher':
        backend.watcher = backend.watcher === 'healthy' ? (rnd() < 0.5 ? 'catching_up' : 'error') : 'healthy'
        if (backend.connected) {
          const s = backend.snap()
          act(event, () => app.applySnapshot(s, false))
        }
        break
      case 'tick':
        act(event, () => clock.advance(5000))
        break
      case 'to_editor':
        for (let k = 0; k < 12 && app.getState().merchantScreen !== 'AMOUNT_CUSTOM'; k += 1) {
          if (!towardEditor()) break
        }
        break
    }
  }
  app.dispose()
  return { records, backend, editorEvents }
}

describe('M7B accidental confirmation prevention (seeded property test)', () => {
  it('3000 random sequences: confirm only via fresh-connection [Send Request] focus + Click after Down; cancel only via the cancel card', () => {
    let confirms = 0
    let cancels = 0
    let prepares = 0
    for (let seed = 1; seed <= 3000; seed += 1) {
      const { records, backend } = runSequence(seed, 60)
      for (const rec of records) {
        const { cmd, pre } = rec
        if (cmd.type === 'confirm' || cmd.type === 'cancel') {
          expect(rec.event, `seed ${seed}: ${cmd.type} outside a gesture`).toBe('click')
        }
        if (!pre) continue
        const where = `seed ${seed}: ${cmd.type} during ${rec.event} on ${pre.merchantScreen}/${pre.lensView.focusedRowId}`
        if (cmd.type === 'prepare_charge') {
          prepares += 1
          expect(Object.keys(cmd), where).toEqual(['type']) // never parameterised (M7C (a))
        }
        if (cmd.type === 'confirm') {
          confirms += 1
          expect(rec.event, where).toBe('click')
          expect(pre.merchantScreen, where).toBe('CONFIRM_CHARGE')
          expect(pre.lensView.focusedRowId, where).toBe('send')
          expect(pre.lensView.sendAvailable, where).toBe(true)
          expect(cmd.draft_id, where).toBe(pre.nav.confirm?.draftId)
          expect(rec.cardFresh, `${where}: first click on a fresh card`).toBe(false)
          // Never a draft from before a disconnect.
          expect(backend.draftEpoch.get(cmd.draft_id), where).toBe(rec.epoch)
        }
        if (cmd.type === 'cancel') {
          cancels += 1
          expect(rec.event, where).toBe('click')
          expect(pre.merchantScreen, where).toBe('CANCEL_CONFIRM')
          expect(pre.lensView.focusedRowId, where).toBe('cancel')
          expect(cmd.code, where).toBe(pre.nav.cancel?.code)
        }
      }
    }
    // The random walk genuinely exercises the financial paths.
    expect(prepares).toBeGreaterThan(500)
    expect(confirms).toBeGreaterThan(20)
    expect(cancels).toBeGreaterThan(20)
  }, 120_000)

  it('exhaustive short sequences from a fresh confirm card: only Down..+Click on Send confirms', () => {
    const gestures = ['up', 'down', 'click', 'double_click'] as const
    let confirmingSequences = 0
    const total = 4 ** 5
    for (let n = 0; n < total; n += 1) {
      const seq = Array.from({ length: 5 }, (_, k) => gestures[Math.floor(n / 4 ** k) % 4])
      const h = createHarness()
      boot(h)
      open(h, 'new')
      click(h)
      h.app.handleConfirmDraft(confirmFrame('d-x'))
      h.sent.length = 0
      let focusedSend = false
      for (const g of seq) {
        const pre = h.app.getState()
        if (g === 'up') h.app.handleScroll(-1)
        if (g === 'down') h.app.handleScroll(1)
        if (g === 'double_click') h.app.handleDoubleTapExit()
        if (g === 'click') {
          h.app.handleTap()
          const sentConfirm = h.sent.some(c => c.type === 'confirm')
          if (sentConfirm && !focusedSend) {
            throw new Error(`confirm without Send focus: ${seq.join(',')}`)
          }
          if (sentConfirm) expect(pre.lensView.focusedRowId).toBe('send')
        }
        focusedSend = h.app.getState().lensView.focusedRowId === 'send' && screenOf(h) === 'CONFIRM_CHARGE'
        if (h.sent.some(c => c.type === 'confirm')) break
      }
      if (h.sent.some(c => c.type === 'confirm')) {
        confirmingSequences += 1
        const firstDown = seq.indexOf('down')
        const firstClick = seq.indexOf('click')
        expect(firstDown).toBeGreaterThanOrEqual(0)
        expect(firstDown).toBeLessThan(seq.lastIndexOf('click'))
        expect(seq[0]).not.toBe('click')
        expect(firstClick).toBeGreaterThan(firstDown)
      }
      expect(h.sent.some(c => c.type === 'cancel')).toBe(false)
    }
    expect(confirmingSequences).toBeGreaterThan(0)
  })

  it('double click on every reachable state never emits confirm or cancel', () => {
    for (let seed = 5000; seed < 5400; seed += 1) {
      const { records } = runSequence(seed, 40)
      for (const rec of records) {
        if (rec.event === 'double_click' || rec.event === 'long_press' || rec.event === 'menu') {
          expect(['confirm', 'cancel', 'prepare_charge']).not.toContain(rec.cmd.type)
        }
      }
    }
  }, 60_000)
})

describe('M7C capable backend (seeded property test)', () => {
  it('2000 random sequences against a backend advertising prepare_params/customers/list_orders/get_order', () => {
    let confirms = 0
    let cancels = 0
    let paramPrepares = 0
    let pages = 0
    let details = 0
    for (let seed = 10_001; seed <= 12_000; seed += 1) {
      const { records } = runSequence(seed, 60, true)
      for (const rec of records) {
        const { cmd, pre } = rec
        if (cmd.type === 'confirm' || cmd.type === 'cancel') {
          expect(rec.event, `seed ${seed}: ${cmd.type} outside a gesture`).toBe('click')
        }
        if (cmd.type === 'prepare_charge' || cmd.type === 'list_orders' || cmd.type === 'get_order') {
          expect(rec.event, `seed ${seed}: ${cmd.type} outside a click`).toBe('click')
        }
        if (!pre) continue
        const where = `seed ${seed}: ${cmd.type} during ${rec.event} on ${pre.merchantScreen}/${pre.lensView.focusedRowId}`
        if (cmd.type === 'prepare_charge') {
          // Exactly the hub selection: an unset customer is omitted (server default).
          expect(pre.merchantScreen, where).toBe('NEW_CHARGE_HUB')
          expect(pre.lensView.focusedRowId, where).toBe('prepare')
          const sel = pre.nav.selection
          const expected: ClientCommandMessage = {
            type: 'prepare_charge',
            ...(sel.customer?.customerId != null ? { customer_id: sel.customer.customerId } : {}),
            amount_nano: sel.amountNano,
          }
          expect(cmd, where).toEqual(expected)
          paramPrepares += 1
        }
        if (cmd.type === 'list_orders') {
          pages += 1
          expect(pre.merchantScreen, where).toBe('HISTORY_LIST')
          expect(pre.lensView.focusedRowId, where).toBe('older')
        }
        if (cmd.type === 'get_order') {
          details += 1
          const fromHistory = pre.merchantScreen === 'HISTORY_LIST' && pre.lensView.focusedRowId === `order:${cmd.code}`
          const fromQueue = pre.merchantScreen === 'ACTIVE_ORDER_QUEUE' && pre.lensView.focusedRowId === 'inspect'
          expect(fromHistory || fromQueue, where).toBe(true)
        }
        if (cmd.type === 'confirm') {
          confirms += 1
          expect(pre.merchantScreen, where).toBe('CONFIRM_CHARGE')
          expect(pre.lensView.focusedRowId, where).toBe('send')
          expect(pre.lensView.sendAvailable, where).toBe(true)
          expect(cmd.draft_id, where).toBe(pre.nav.confirm?.draftId)
          expect(rec.cardFresh, `${where}: first click on a fresh card`).toBe(false)
          // The confirmed card shows exactly the selected terms (differing server terms block).
          const terms = pre.nav.confirm!.terms
          expect(BigInt(terms.amount_nano), where).toBe(BigInt(pre.nav.selection.amountNano))
          if (pre.nav.selection.customer) expect(terms.customer, where).toBe(pre.nav.selection.customer.username)
        }
        if (cmd.type === 'cancel') {
          cancels += 1
          expect(pre.merchantScreen, where).toBe('CANCEL_CONFIRM')
          expect(pre.lensView.focusedRowId, where).toBe('cancel')
          expect(cmd.code, where).toBe(pre.nav.cancel?.code)
        }
      }
    }
    expect(paramPrepares).toBeGreaterThan(300)
    expect(confirms).toBeGreaterThan(20)
    expect(cancels).toBeGreaterThan(10)
    expect(pages).toBeGreaterThan(20)
    expect(details).toBeGreaterThan(20)
  }, 120_000)

  it('pre-M7C backend: the same random walk never sends list_orders, get_order or prepare parameters', () => {
    for (let seed = 20_001; seed <= 20_400; seed += 1) {
      const { records } = runSequence(seed, 60, false)
      for (const rec of records) {
        expect(['list_orders', 'get_order']).not.toContain(rec.cmd.type)
        if (rec.cmd.type === 'prepare_charge') expect(Object.keys(rec.cmd)).toEqual(['type'])
      }
    }
  }, 60_000)

  it('double click, long press and menu on the capable backend never emit financial or M7C commands', () => {
    for (let seed = 30_001; seed < 30_300; seed += 1) {
      const { records } = runSequence(seed, 40, true)
      for (const rec of records) {
        if (rec.event === 'double_click' || rec.event === 'long_press' || rec.event === 'menu') {
          expect(['confirm', 'cancel', 'prepare_charge', 'list_orders', 'get_order']).not.toContain(rec.cmd.type)
        }
      }
    }
  }, 60_000)
})

describe('M7B reconnect recovery', () => {
  it('disconnect on the confirm card -> 5C blocked; reconnect re-requests a snapshot; the stale draft is never confirmable', () => {
    const h = createHarness()
    boot(h)
    open(h, 'new')
    click(h)
    h.app.handleConfirmDraft(confirmFrame('old-draft'))
    down(h)
    expect(focusOf(h)).toBe('send')

    h.connected = false
    h.app.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 })
    let view = h.app.getState().lensView
    expect(view.merchantScreen).toBe('CONFIRM_BLOCKED')
    expect(view.rowIds).toEqual(['reprepare', 'home'])
    expect(view.sendAvailable).toBe(false)
    expect(view.regions.status).toBe('! CONFIRM BLOCKED | DFT:old-')
    expect(view.regions.primary).toBe('CONNECTION LOST\n0.5 GRAM')
    // Every focus position on the blocked card is non-financial.
    down(h)
    expect(focusOf(h)).toBe('home')
    up(h)
    expect(focusOf(h)).toBe('reprepare')
    expect(h.sent.some(c => c.type === 'confirm')).toBe(false)

    h.sent.length = 0
    h.connected = true
    h.app.setConnecting()
    h.app.setAuthenticating()
    h.app.applySnapshot(standardSnapshot(), true)
    // Reconnect recovery: snapshot re-requested; the blocked card stays blocked.
    expect(h.sent).toEqual([{ type: 'request_snapshot' }])
    expect(h.app.store.getState().draft).toBeNull()
    view = h.app.getState().lensView
    expect(view.merchantScreen).toBe('CONFIRM_BLOCKED')
    expect(view.sendAvailable).toBe(false)

    // A late frame for the old draft is unsolicited: discarded, never shown.
    h.app.handleConfirmDraft(confirmFrame('old-draft'))
    expect(screenOf(h)).toBe('CONFIRM_BLOCKED')
    down(h)
    up(h)
    expect(h.sent.some(c => c.type === 'confirm')).toBe(false)

    // Recovery requires a fresh prepare_charge -> confirm frame.
    click(h) // [Re-Prepare Draft]
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    h.sent.length = 0
    open(h, 'prepare')
    h.app.handleConfirmDraft(confirmFrame('fresh-draft'))
    down(h)
    click(h)
    expect(h.sent.filter(c => c.type !== 'request_snapshot')).toEqual([
      { type: 'prepare_charge' },
      { type: 'confirm', draft_id: 'fresh-draft' },
    ])
  })

  it('waiting on an open order: offline guard shows stale data, reconnect restores the same order in the queue', () => {
    const second = 'TILL-SECOND000002'
    const h = createHarness()
    boot(h, standardSnapshot({ open_orders: [order(second, { created_at: iso(T0) }), order(OPEN_CODE)] }))
    open(h, 'queue')
    open(h, 'next')
    expect(h.app.getState().nav.queueCode).toBe(OPEN_CODE)

    h.connected = false
    h.app.handleDisconnected('socket closed', { attempt: 2, retryInMs: 1000 })
    let view = h.app.getState().lensView
    expect(view.merchantScreen).toBe('GUARD_OFFLINE')
    expect(view.regions.primary).toBe('CONNECTION LOST\nStale: 2 open | try 2')
    click(h)
    expect(h.retries).toBe(1)
    expect(h.sent).toEqual([])

    h.connected = true
    h.app.setConnecting()
    h.app.applySnapshot(standardSnapshot({ open_orders: [order(second, { created_at: iso(T0) }), order(OPEN_CODE)] }), true)
    view = h.app.getState().lensView
    expect(view.merchantScreen).toBe('ACTIVE_ORDER_QUEUE')
    expect(h.app.getState().nav.queueCode).toBe(OPEN_CODE)
    expect(view.regions.status).toContain('...2M6R8X')
    expect(h.sent).toEqual([{ type: 'request_snapshot' }])
  })

  it('confirm sent then disconnect -> blocked with an honest "check queue"; the order reappears from the snapshot', () => {
    const h = createHarness()
    boot(h, snapshot())
    open(h, 'new')
    click(h)
    h.app.handleConfirmDraft(confirmFrame('d-sent'))
    down(h)
    click(h)
    h.connected = false
    h.app.handleDisconnected('socket closed')
    expect(h.app.getState().lensView.regions.primary).toBe('SENT - CHECK ACTIVE QUEUE\n0.5 GRAM')
    h.connected = true
    h.app.setConnecting()
    h.app.applySnapshot(snapshot({ open_orders: [order('TILL-CREATED00001')] }), true)
    open(h, 'home')
    expect(screenOf(h)).toBe('HOME_DASHBOARD')
    open(h, 'queue')
    expect(h.app.getState().nav.queueCode).toBe('TILL-CREATED00001')
    expect(h.sent.filter(c => c.type === 'confirm')).toHaveLength(1)
  })

  it('watcher becoming unhealthy on the confirm card blocks it (Send removed)', () => {
    const h = createHarness()
    boot(h)
    open(h, 'new')
    click(h)
    h.app.handleConfirmDraft(confirmFrame('d-w'))
    down(h)
    h.app.applySnapshot(standardSnapshot({ watcher: { status: 'catching_up', last_checked_at: iso(T0) } }), false)
    const view = h.app.getState().lensView
    expect(view.merchantScreen).toBe('CONFIRM_BLOCKED')
    expect(view.regions.primary.split('\n')[0]).toBe('WATCHER NOT READY')
    click(h)
    expect(h.sent.some(c => c.type === 'confirm')).toBe(false)
  })
})

describe('M7D progressive custom-amount editor (seeded property test)', () => {
  const EDITOR_SCREENS = new Set(['AMOUNT_PRESET', 'AMOUNT_CUSTOM'])

  function checkEditorWalk(capable: boolean, seeds: [number, number]) {
    let editorGestures = 0
    let stageClicks = 0
    let locks = 0
    let confirms = 0
    let prepares = 0
    let editorCommands = 0
    let editorVisits = 0
    for (let seed = seeds[0]; seed <= seeds[1]; seed += 1) {
      const { records, backend, editorEvents } = runSequence(seed, 80, capable, true)
      editorVisits += editorEvents
      for (const rec of records) {
        const { cmd, pre } = rec
        if (cmd.type === 'confirm' || cmd.type === 'cancel' || cmd.type === 'prepare_charge') {
          expect(rec.event, `seed ${seed}: ${cmd.type} outside a click`).toBe('click')
        }
        if (!pre) continue
        const where = `seed ${seed}: ${cmd.type} during ${rec.event} on ${pre.merchantScreen}/${pre.lensView.focusedRowId}`
        if (EDITOR_SCREENS.has(pre.merchantScreen)) {
          // The editor and the preset picker never send anything. The only exception is the
          // pre-existing double-tap OS exit, which may discard an unconfirmed draft.
          editorCommands += 1
          expect(rec.event, where).toBe('double_click')
          expect(cmd.type, where).toBe('discard_draft')
        }
        if (cmd.type === 'prepare_charge') {
          prepares += 1
          expect(pre.merchantScreen, where).toBe('NEW_CHARGE_HUB')
          expect(pre.lensView.focusedRowId, where).toBe('prepare')
          if (capable) {
            const sel = pre.nav.selection
            expect(cmd, where).toEqual({
              type: 'prepare_charge',
              ...(sel.customer?.customerId != null ? { customer_id: sel.customer.customerId } : {}),
              amount_nano: sel.amountNano,
            })
          } else {
            expect(Object.keys(cmd), where).toEqual(['type'])
          }
        }
        if (cmd.type === 'confirm') {
          confirms += 1
          expect(pre.merchantScreen, where).toBe('CONFIRM_CHARGE')
          expect(pre.lensView.focusedRowId, where).toBe('send')
          expect(pre.lensView.sendAvailable, where).toBe(true)
          expect(cmd.draft_id, where).toBe(pre.nav.confirm?.draftId)
          expect(rec.cardFresh, `${where}: first click on a fresh card`).toBe(false)
          expect(backend.draftEpoch.get(cmd.draft_id), where).toBe(rec.epoch)
        }
        if (cmd.type === 'cancel') {
          expect(pre.merchantScreen, where).toBe('CANCEL_CONFIRM')
          expect(pre.lensView.focusedRowId, where).toBe('cancel')
        }
      }
      // Every created charge maps to exactly one legitimate confirm (none from the editor).
      const confirmed = new Set(records.filter(r => r.cmd.type === 'confirm').map(r => (r.cmd as { draft_id: string }).draft_id))
      for (const draft of backend.createdByDraft.keys()) expect(confirmed.has(draft), `seed ${seed}: charge without confirm`).toBe(true)
    }
    // Replay a few walks to measure how much editor time they contain (gestures, not commands).
    for (let seed = seeds[0]; seed < seeds[0] + 200; seed += 1) {
      const h = createHarness({ gates: { longPress: true, menu: true } })
      boot(h, capable
        ? standardSnapshot({ capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order'], customers: [{ customer_id: 1001, username: 'alex' }] })
        : standardSnapshot())
      open(h, 'new')
      if (capable) {
        open(h, 'customer')
        open(h, 'customer:1001')
      }
      open(h, 'amount')
      open(h, 'custom')
      const rnd = mulberry32(seed)
      for (let i = 0; i < 40; i += 1) {
        // Re-enter the editor whenever a gesture left it (Use -> hub, Back -> presets).
        if (screenOf(h) === 'NEW_CHARGE_HUB') open(h, 'amount')
        if (screenOf(h) === 'AMOUNT_PRESET') open(h, 'custom')
        expect(screenOf(h)).toBe('AMOUNT_CUSTOM')
        const pre = h.app.getState()
        const sentBefore = h.sent.length
        const r = rnd()
        if (r < 0.35) up(h)
        else if (r < 0.7) down(h)
        else if (r < 0.95) click(h)
        else h.app.handleLongPress()
        const post = h.app.getState()
        // No gesture inside the editor sends anything (prepare, confirm, cancel or otherwise).
        expect(h.sent.slice(sentBefore), `seed ${seed}: editor gesture sent a command`).toEqual([])
        editorGestures += 1
        if (pre.nav.stepper.editing && post.nav.stepper.editing && pre.nav.stepper.stage !== post.nav.stepper.stage) stageClicks += 1
        if (pre.nav.stepper.editing && !post.nav.stepper.editing) locks += 1
        // Editor invariants: tenths precision within 0.1..20 GRAM (never wraps); the customer
        // chosen before entering is untouched; every frame fits the lens budgets.
        const v = BigInt(post.nav.stepper.valueNano)
        expect(v % 100000000n).toBe(0n)
        expect(v >= 100000000n && v <= 20000000000n).toBe(true)
        if (pre.nav.stepper.editing && post.nav.stepper.editing && pre.nav.stepper.stage === post.nav.stepper.stage) {
          const delta = v - BigInt(pre.nav.stepper.valueNano)
          expect(delta > -5000000000n - 1n && delta < 5000000000n + 1n).toBe(true)
        }
        expect(post.nav.selection.customer).toEqual(pre.nav.selection.customer)
        expect(post.lensView.budgetViolations).toEqual([])
      }
      expect(h.sent, `seed ${seed}: editor gestures sent commands`).toEqual([])
    }
    return { editorGestures, stageClicks, locks, confirms, prepares, editorCommands, editorVisits }
  }

  it('pre-M7C backend: 1500 editor-biased walks never send from the editor; confirm only via Send', () => {
    const stats = checkEditorWalk(false, [40_001, 41_500])
    expect(stats.editorGestures).toBeGreaterThan(3000)
    expect(stats.stageClicks).toBeGreaterThan(500)
    expect(stats.locks).toBeGreaterThan(200)
    expect(stats.prepares).toBeGreaterThan(100)
    expect(stats.confirms).toBeGreaterThan(5)
    expect(stats.editorVisits).toBeGreaterThan(5000) // random-walk gestures inside AMOUNT_CUSTOM
  }, 120_000)

  it('capable backend: 1500 editor-biased walks; prepare carries exactly the selection; confirm only via Send', () => {
    const stats = checkEditorWalk(true, [50_001, 51_500])
    expect(stats.editorGestures).toBeGreaterThan(3000)
    expect(stats.stageClicks).toBeGreaterThan(500)
    expect(stats.locks).toBeGreaterThan(200)
    expect(stats.prepares).toBeGreaterThan(100)
    expect(stats.confirms).toBeGreaterThan(5)
    expect(stats.editorVisits).toBeGreaterThan(5000) // random-walk gestures inside AMOUNT_CUSTOM
  }, 120_000)
})
