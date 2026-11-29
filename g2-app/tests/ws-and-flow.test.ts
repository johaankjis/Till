/**
 * OFFLINE STATE-MACHINE & MOCK WEBSOCKET TESTS ONLY.
 *
 * Exercises `/ws` first-frame authentication before commands, reconnect/hydration without
 * false repeat PAID celebration, recognizable already-paid settled state after reconnect,
 * confirmation one-shot and same-draft_id retry identity, partial/underpaid and problem states,
 * and offline/catching-up stale state handling.
 *
 * Uses mocked WebSocket sockets and deterministic fake timers — NOT a live backend or real TON chain.
 */
import { describe, expect, it, vi } from 'vitest'
import { TillFlowStore } from '../src/flow-state'
import type { ClientCommandMessage, OrderSnapshot, ProblemSnapshot, SnapshotMessage } from '../src/types'
import { TillWsClient, WS_OPEN_READY_STATE, type TimerScheduler, type WebSocketLike } from '../src/ws-client'

class FakeClock {
  nowMs: number
  private nextId = 1
  private timers = new Map<number, { fireAt: number; fn: () => void }>()

  constructor(initialIso = '2026-11-23T08:00:00Z') {
    this.nowMs = Date.parse(initialIso)
  }

  readonly now = (): number => this.nowMs

  readonly scheduler: TimerScheduler = {
    setTimeout: (fn, ms) => {
      const id = this.nextId++
      this.timers.set(id, { fireAt: this.nowMs + ms, fn })
      return id as unknown as ReturnType<typeof setTimeout>
    },
    clearTimeout: handle => {
      this.timers.delete(handle as unknown as number)
    },
  }

  advance(ms: number): void {
    const target = this.nowMs + ms
    while (true) {
      let nextEntry: [number, { fireAt: number; fn: () => void }] | null = null
      for (const entry of this.timers.entries()) {
        if (entry[1].fireAt <= target) {
          if (!nextEntry || entry[1].fireAt < nextEntry[1].fireAt) {
            nextEntry = entry
          }
        }
      }
      if (!nextEntry) break
      const [id, item] = nextEntry
      this.timers.delete(id)
      this.nowMs = item.fireAt
      item.fn()
    }
    this.nowMs = target
  }
}

class FakeWebSocket implements WebSocketLike {
  readonly url: string
  readyState = 0
  onopen: ((ev: unknown) => void) | null = null
  onmessage: ((ev: { data: unknown }) => void) | null = null
  onerror: ((ev: unknown) => void) | null = null
  onclose: ((ev: { code?: number; reason?: string }) => void) | null = null
  readonly sent: Array<Record<string, unknown>> = []

  constructor(url: string) {
    this.url = url
  }

  send(data: string): void {
    this.sent.push(JSON.parse(data) as Record<string, unknown>)
  }

  close(code = 1000, reason = ''): void {
    this.readyState = 3
    this.onclose?.({ code, reason })
  }

  open(): void {
    this.readyState = WS_OPEN_READY_STATE
    this.onopen?.({})
  }

  receive(payload: unknown): void {
    this.onmessage?.({ data: JSON.stringify(payload) })
  }

  drop(code = 1006, reason = 'network_drop'): void {
    this.readyState = 3
    this.onclose?.({ code, reason })
  }
}

function makeOrder(overrides: Partial<OrderSnapshot> = {}): OrderSnapshot {
  return {
    code: 'TILL-7F3K9Q2M6R8X',
    display_ref: '…2M6R8X',
    customer: 'alex',
    amount_nano: '500000000',
    received_nano: '0',
    remaining_nano: '500000000',
    extra_nano: '0',
    status: 'pending',
    created_at: '2026-11-23T08:00:00Z',
    expires_at: '2026-11-23T08:10:00Z',
    paid_at: null,
    cancelled_at: null,
    terminal_at: null,
    telegram_sync_pending: 0,
    telegram_error: null,
    ...overrides,
  }
}

function makeSnapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return {
    type: 'snapshot',
    server_time: '2026-11-23T08:00:10Z',
    business_date: '2026-11-23',
    timezone: 'Asia/Dubai',
    watcher: {
      status: 'healthy',
      last_checked_at: '2026-11-23T08:00:09Z',
    },
    today: {
      count: 0,
      total_nano: '0',
    },
    open_orders: [],
    recent_terminal_orders: [],
    problems: [],
    simulation: true,
    ...overrides,
  }
}

describe('WebSocket auth-first-frame, reconnect backoff, and auth rejection', () => {
  it('sends authenticate as first frame with no URL token and blocks commands until first snapshot', () => {
    const clock = new FakeClock('2026-11-23T08:00:00Z')
    const sockets: FakeWebSocket[] = []
    let store!: TillFlowStore

    const wsClient = new TillWsClient({
      wsUrl: 'ws://127.0.0.1:8000/ws',
      webSocketFactory: url => {
        const ws = new FakeWebSocket(url)
        sockets.push(ws)
        return ws
      },
      scheduler: clock.scheduler,
      now: clock.now,
      callbacks: {
        onConnecting: () => store.setConnecting(),
        onAuthenticating: () => store.setAuthenticating(),
        onAuthenticatedSnapshot: (snap, isFirst) => store.applySnapshot(snap, isFirst),
        onConfirmDraft: draft => store.handleConfirmDraft(draft),
        onServerError: err => store.handleServerError(err),
        onDisconnected: reason => store.handleDisconnected(reason),
        onAuthRejected: reason => store.handleAuthRejected(reason),
      },
    })

    store = new TillFlowStore({
      sendCommand: cmd => wsClient.sendCommand(cmd),
      now: clock.now,
      scheduler: clock.scheduler,
    })

    wsClient.connect({ token: 'secret-token-123', expires_at: '2026-11-24T08:00:00Z' })
    expect(sockets).toHaveLength(1)
    expect(sockets[0].url).toBe('ws://127.0.0.1:8000/ws')
    expect(sockets[0].url).not.toContain('secret-token-123')

    sockets[0].open()
    expect(sockets[0].sent).toEqual([{ type: 'authenticate', token: 'secret-token-123' }])

    // Commands attempted before first authoritative snapshot MUST be blocked.
    expect(wsClient.sendCommand({ type: 'prepare_charge' })).toBe(false)
    expect(sockets[0].sent).toHaveLength(1)

    // First authoritative snapshot completes auth.
    sockets[0].receive(makeSnapshot())
    expect(wsClient.isAuthenticated).toBe(true)
    expect(store.getState().screen).toBe('IDLE')

    store.handleTap()
    expect(sockets[0].sent).toEqual([
      { type: 'authenticate', token: 'secret-token-123' },
      { type: 'prepare_charge' },
    ])
  })

  it('stops reconnecting on auth rejection close code and surfaces session expired state', () => {
    const clock = new FakeClock('2026-11-23T08:00:00Z')
    const sockets: FakeWebSocket[] = []
    const onAuthRejected = vi.fn()

    const wsClient = new TillWsClient({
      wsUrl: 'ws://127.0.0.1:8000/ws',
      webSocketFactory: url => {
        const ws = new FakeWebSocket(url)
        sockets.push(ws)
        return ws
      },
      scheduler: clock.scheduler,
      now: clock.now,
      callbacks: {
        onConnecting: () => {},
        onAuthenticating: () => {},
        onAuthenticatedSnapshot: () => {},
        onConfirmDraft: () => {},
        onServerError: () => {},
        onDisconnected: () => {},
        onAuthRejected,
      },
    })

    wsClient.connect({ token: 'revoked-token', expires_at: '2026-11-24T08:00:00Z' })
    sockets[0].open()
    sockets[0].drop(4001, 'invalid token')

    expect(onAuthRejected).toHaveBeenCalledTimes(1)
    clock.advance(20_000)
    expect(sockets).toHaveLength(1) // no infinite retry loop
  })
})

describe('confirmation one-shot and same-draft_id retry identity', () => {
  it('enforces one-shot confirm while in-flight, preserves draft_id on retry, and settles on new order snapshot', () => {
    const clock = new FakeClock('2026-11-23T08:00:00Z')
    const sent: ClientCommandMessage[] = []
    const store = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      now: clock.now,
      scheduler: clock.scheduler,
      confirmRetryTimeoutMs: 5000,
    })

    store.applySnapshot(makeSnapshot(), true)
    expect(store.getState().screen).toBe('IDLE')

    // IDLE tap sends prepare_charge once; duplicate rapid tap while pending is ignored.
    store.handleTap()
    store.handleTap()
    expect(sent).toEqual([{ type: 'prepare_charge' }])

    // Server replies with hardcoded M2 draft.
    store.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'draft-abc-1',
      amount_nano: '500000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
    })
    const confirmState = store.getState()
    expect(confirmState.screen).toBe('CONFIRM')
    expect(confirmState.lensText).toContain('0.5 GRAM -> @alex')
    expect(confirmState.lensText).toContain('Tap to send')

    // First tap sends confirm with draft_id; rapid second tap is blocked (one-shot!).
    store.handleTap()
    store.handleTap()
    expect(sent).toEqual([
      { type: 'prepare_charge' },
      { type: 'confirm', draft_id: 'draft-abc-1' },
    ])
    expect(store.getState().confirmInFlight).toBe(true)
    expect(store.getState().lensText).toContain('Sending...')

    // Periodic watcher snapshot with no new order must NOT prematurely discard draft.
    store.applySnapshot(
      makeSnapshot({ server_time: '2026-11-23T08:00:12Z' }),
      false,
    )
    expect(store.getState().screen).toBe('CONFIRM')
    expect(store.getState().draft?.draft_id).toBe('draft-abc-1')

    // After retry timeout, tap retries with the EXACT SAME draft_id (idempotent retry!).
    clock.advance(5000)
    expect(store.getState().confirmTimedOut).toBe(true)
    expect(store.getState().lensText).toContain('Tap to retry send')

    store.handleTap()
    expect(sent).toEqual([
      { type: 'prepare_charge' },
      { type: 'confirm', draft_id: 'draft-abc-1' },
      { type: 'confirm', draft_id: 'draft-abc-1' },
    ])

    // Authoritative snapshot containing the new order resolves draft -> WAITING.
    const created = makeOrder({ code: 'TILL-7F3K9Q2M6R8X' })
    store.applySnapshot(makeSnapshot({ open_orders: [created] }), false)
    const waitingState = store.getState()
    expect(waitingState.screen).toBe('WAITING')
    expect(waitingState.draft).toBeNull()
    expect(waitingState.selectedOrderCode).toBe('TILL-7F3K9Q2M6R8X')
    expect(waitingState.lensView.regions.status).toContain('Waiting')
    expect(waitingState.lensView.regions.primary).toBe('0.5 GRAM | @alex')
    expect(waitingState.lensView.regions.footer).toContain('...2M6R8X')
  })

  it('retains draft_id on transient error and discards draft on stale/invalid draft error', () => {
    const sent: ClientCommandMessage[] = []
    const store = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
    })

    store.applySnapshot(makeSnapshot(), true)
    store.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'draft-err-1',
      amount_nano: '500000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
    })

    store.handleTap()
    expect(sent).toEqual([{ type: 'confirm', draft_id: 'draft-err-1' }])

    // Non-fatal transient backend error allows dismissing error and retrying exact same draft_id.
    store.handleServerError({ type: 'error', message: 'Temporary database busy' })
    expect(store.getState().screen).toBe('CONFIRM') // draft still active; error visible in allProblems
    expect(store.getState().draft?.draft_id).toBe('draft-err-1')
    expect(store.getState().lensText).toContain('Tap to retry send')

    store.handleTap()
    expect(sent).toEqual([
      { type: 'confirm', draft_id: 'draft-err-1' },
      { type: 'confirm', draft_id: 'draft-err-1' },
    ])

    // Explicit invalid/stale draft error discards draft and surfaces PROBLEM error.
    store.handleServerError({ type: 'error', message: 'Draft expired or invalid' })
    expect(store.getState().draft).toBeNull()
    expect(store.getState().screen).toBe('PROBLEM')
    expect(store.getState().lensText).toContain('Draft expired or invalid')
  })

  it('wraps exceptional full-code collision display without ambiguous truncation', () => {
    const store = new TillFlowStore({
      sendCommand: () => true,
      now: () => Date.parse('2026-11-23T08:00:10Z'),
    })

    const collidingA = makeOrder({
      code: 'TILL-A23456789ABC',
      customer: 'alex_very_long_username',
      created_at: '2026-11-23T08:00:05Z',
    })
    const collidingB = makeOrder({
      code: 'TILL-B23456789ABC',
      customer: 'alex_very_long_username',
      created_at: '2026-11-23T08:00:01Z',
    })
    store.applySnapshot(makeSnapshot({ open_orders: [collidingA, collidingB] }), true)

    const state = store.getState()
    expect(state.screen).toBe('WAITING')
    expect(state.selectedOrderCode).toBe('TILL-A23456789ABC')
    // Full code MUST appear intact (wrapped onto its own line), never truncated ambiguously.
    expect(state.lensText).toContain('TILL-A23456789ABC')
    expect(state.lensText).toContain('+1 more')

    // Wrap-around scroll switches selection by full code.
    store.handleScroll(1)
    expect(store.getState().selectedOrderCode).toBe('TILL-B23456789ABC')
    expect(store.getState().lensText).toContain('TILL-B23456789ABC')
    store.handleScroll(1)
    expect(store.getState().selectedOrderCode).toBe('TILL-A23456789ABC')
  })
})

describe('payment transitions, partial state, problems, and collision-safe scrolling', () => {
  it('handles partial underpaid -> local dismiss -> WAITING -> PAID 4s celebration -> IDLE', () => {
    const clock = new FakeClock('2026-11-23T08:00:10Z')
    const sent: ClientCommandMessage[] = []
    const store = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      now: clock.now,
      scheduler: clock.scheduler,
      celebrationDurationMs: 4000,
    })

    const pendingOrder = makeOrder({ code: 'TILL-7F3K9Q2M6R8X', status: 'pending' })
    store.applySnapshot(makeSnapshot({ open_orders: [pendingOrder] }), true)
    expect(store.getState().screen).toBe('WAITING')

    // Partial payment arrives (0.3 received, 0.2 short).
    const partial1 = makeOrder({
      code: 'TILL-7F3K9Q2M6R8X',
      status: 'underpaid',
      received_nano: '300000000',
      remaining_nano: '200000000',
    })
    store.applySnapshot(makeSnapshot({ open_orders: [partial1] }), false)
    expect(store.getState().screen).toBe('PROBLEM')
    expect(store.getState().lensView.regions.status).toContain('Payment short')
    expect(store.getState().lensView.regions.primary).toBe('0.2 GRAM remaining')
    expect(store.getState().lensView.regions.footer).toBe('@alex | 0.3 / 0.5 paid\n[####----] | ...2M6R8X')
    expect(store.getState().lensText).not.toContain('Requesting remainder')

    // Tap dismisses partial problem locally without deleting evidence, returning to WAITING.
    store.handleTap()
    expect(store.getState().screen).toBe('WAITING')
    expect(store.getState().lensView.regions.primary).toContain('0.2 GRAM remaining')
    expect(store.getState().lensView.regions.footer).toContain('0.3/0.5 paid')
    expect(store.getState().lensView.regions.footer).toContain('...2M6R8X')
    expect(store.getState().allProblems).toHaveLength(1)

    // Another partial payment arrives (0.4 received, 0.1 short) -> resurfaces PROBLEM with new key.
    const partial2 = makeOrder({
      code: 'TILL-7F3K9Q2M6R8X',
      status: 'underpaid',
      received_nano: '400000000',
      remaining_nano: '100000000',
    })
    store.applySnapshot(makeSnapshot({ open_orders: [partial2] }), false)
    expect(store.getState().screen).toBe('PROBLEM')
    expect(store.getState().lensView.regions.primary).toBe('0.1 GRAM remaining')
    expect(store.getState().lensView.regions.footer).toBe('@alex | 0.4 / 0.5 paid\n[######--] | ...2M6R8X')

    // Remainder + overpayment settles order -> newly observed PAID triggers 4-second celebration!
    const paidOrder = makeOrder({
      code: 'TILL-7F3K9Q2M6R8X',
      status: 'paid',
      received_nano: '600000000',
      remaining_nano: '0',
      extra_nano: '100000000',
      paid_at: '2026-11-23T08:02:00Z',
      terminal_at: '2026-11-23T08:02:00Z',
    })
    store.applySnapshot(
      makeSnapshot({
        today: { count: 1, total_nano: '500000000' },
        open_orders: [],
        recent_terminal_orders: [paidOrder],
      }),
      false,
    )
    const paidState = store.getState()
    expect(paidState.screen).toBe('PAID')
    expect(paidState.paidView?.isCelebration).toBe(true)
    expect(paidState.lensView.regions.status).toBe('[OK] PAID | MOCK')
    expect(paidState.lensView.regions.primary).toBe('0.5 GRAM | @alex')
    expect(paidState.lensView.regions.footer).toBe('Extra 0.1 GRAM')

    // After 3999ms still celebrating; at 4000ms returns to IDLE with completed sales total.
    clock.advance(3999)
    expect(store.getState().screen).toBe('PAID')
    clock.advance(1)
    const idleState = store.getState()
    expect(idleState.screen).toBe('IDLE')
    expect(idleState.lensText).toContain('Today: 1 sale | 0.5 GRAM')
  })

  it('surfaces unmatched, closed partial, Telegram delivery error, and non-dismissible watcher error', () => {
    const sent: ClientCommandMessage[] = []
    const store = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
    })

    const problems: ProblemSnapshot[] = [
      {
        payment_id: 99,
        kind: 'late',
        referenced_code: 'TILL-AAAAA12M6R8X',
        amount_nano: '500000000',
        observed_at: '2026-11-23T08:15:00Z',
      },
      {
        kind: 'partial_closed',
        code: 'TILL-BBBBB22M6R8X',
        customer: 'alex',
        amount_nano: '300000000',
      },
      {
        kind: 'delivery_error',
        code: 'TILL-CCCCC32M6R8X',
        message: 'Telegram API timeout',
      },
    ]

    store.applySnapshot(
      makeSnapshot({
        watcher: { status: 'error', last_checked_at: '2026-11-23T08:15:00Z' },
        problems,
      }),
      true,
    )

    // Watcher error is first and non-dismissible; new charges blocked.
    expect(store.getState().screen).toBe('PROBLEM')
    expect(store.getState().lensText).toContain('Watcher error')
    expect(store.isHealthyForNewCharge()).toBe(false)
    store.handleTap()
    expect(store.getState().screen).toBe('PROBLEM')
    expect(store.getState().activeProblems[0].kind).toBe('watcher_error')

    // Scroll cycles through problems with collision-extended suffixes!
    store.handleScroll(1)
    expect(store.getState().lensText).toContain('Late payment | 0.5 GRAM')
    expect(store.getState().lensText).toContain('...12M6R8X')
    store.handleScroll(1)
    expect(store.getState().lensText).toContain('Closed partial')
    expect(store.getState().lensText).toContain('0.3 GRAM received')
    expect(store.getState().lensText).toContain('...22M6R8X')
    store.handleScroll(1)
    expect(store.getState().lensText).toContain('Telegram delivery error')
    expect(store.getState().lensText).toContain('...32M6R8X')

    // Recover watcher to healthy and dismiss all three remaining problems locally.
    store.applySnapshot(
      makeSnapshot({
        watcher: { status: 'healthy', last_checked_at: '2026-11-23T08:16:00Z' },
        problems,
      }),
      false,
    )
    expect(store.getState().activeProblems).toHaveLength(3)
    store.handleTap()
    store.handleTap()
    store.handleTap()
    expect(store.getState().screen).toBe('IDLE')
    expect(store.getState().allProblems).toHaveLength(3) // ledger evidence retained locally
  })
})

describe('reconnect hydration, draft discard, stale offline state, and already-paid recognition', () => {
  it('discards unconfirmed draft on disconnect, preserves selected full code, and shows static settled PAID without celebration replay', () => {
    const clock = new FakeClock('2026-11-23T08:00:10Z')
    const sockets: FakeWebSocket[] = []
    let store!: TillFlowStore

    const wsClient = new TillWsClient({
      wsUrl: 'ws://127.0.0.1:8000/ws',
      webSocketFactory: url => {
        const ws = new FakeWebSocket(url)
        sockets.push(ws)
        return ws
      },
      scheduler: clock.scheduler,
      now: clock.now,
      callbacks: {
        onConnecting: () => store.setConnecting(),
        onAuthenticating: () => store.setAuthenticating(),
        onAuthenticatedSnapshot: (snap, isFirst) => store.applySnapshot(snap, isFirst),
        onConfirmDraft: draft => store.handleConfirmDraft(draft),
        onServerError: err => store.handleServerError(err),
        onDisconnected: reason => store.handleDisconnected(reason),
        onAuthRejected: reason => store.handleAuthRejected(reason),
      },
    })

    store = new TillFlowStore({
      sendCommand: cmd => wsClient.sendCommand(cmd),
      now: clock.now,
      scheduler: clock.scheduler,
    })

    const orderA = makeOrder({ code: 'TILL-111111AAAAAA', created_at: '2026-11-23T08:00:00Z' })
    const orderB = makeOrder({ code: 'TILL-222222BBBBBB', created_at: '2026-11-23T08:00:05Z' })

    wsClient.connect({ token: 'tok-live', expires_at: '2026-11-24T08:00:00Z' })
    sockets[0].open()
    sockets[0].receive(makeSnapshot({ open_orders: [orderA, orderB] }))

    // Newest first (orderB), scroll down selects orderA by full code.
    expect(store.getState().selectedOrderCode).toBe('TILL-222222BBBBBB')
    store.handleScroll(1)
    expect(store.getState().selectedOrderCode).toBe('TILL-111111AAAAAA')

    // Start preparing an unconfirmed draft while orderA is selected.
    store.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'draft-transient',
      amount_nano: '500000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
    })
    expect(store.getState().screen).toBe('CONFIRM')

    // Connection drops! Unconfirmed draft MUST be discarded; stale snapshot & selectedOrderCode retained.
    sockets[0].drop(1006, 'wifi_drop')
    const offlineState = store.getState()
    expect(offlineState.screen).toBe('OFFLINE')
    expect(offlineState.stale).toBe(true)
    expect(offlineState.draft).toBeNull()
    expect(offlineState.selectedOrderCode).toBe('TILL-111111AAAAAA')
    expect(offlineState.lensView.regions.status).toBe('Till | OFFLINE')
    expect(offlineState.lensView.regions.primary).toBe('Connection lost')
    expect(offlineState.lensView.regions.footer).toContain('Reconnecting...')
    expect(offlineState.lensView.regions.footer).toContain('Stale:')

    // Taps while offline must not emit commands.
    store.handleTap()
    expect(sockets[0].sent).toEqual([{ type: 'authenticate', token: 'tok-live' }])

    // Reconnect fires with same unexpired token.
    clock.advance(500)
    expect(sockets).toHaveLength(2)
    sockets[1].open()
    expect(sockets[1].sent).toEqual([{ type: 'authenticate', token: 'tok-live' }])

    // While offline, selected orderA was settled to PAID!
    const paidA = makeOrder({
      code: 'TILL-111111AAAAAA',
      status: 'paid',
      received_nano: '500000000',
      remaining_nano: '0',
      paid_at: '2026-11-23T08:01:00Z',
      terminal_at: '2026-11-23T08:01:00Z',
    })
    sockets[1].receive(
      makeSnapshot({
        today: { count: 1, total_nano: '500000000' },
        open_orders: [orderB],
        recent_terminal_orders: [paidA],
      }),
    )

    // Hydrated state MUST recognize orderA as already paid (static PAID, NOT 4s celebration!).
    const hydrated = store.getState()
    expect(hydrated.screen).toBe('PAID')
    expect(hydrated.paidView?.isCelebration).toBe(false)
    expect(hydrated.paidView?.expiresAtMs).toBeNull()
    expect(hydrated.lensView.regions.status).toContain('PAID settled')
    expect(hydrated.lensView.regions.primary).toBe('0.5 GRAM | @alex')
    expect(hydrated.lensView.regions.footer).toContain('...AAAAAA')
    expect(hydrated.lensView.regions.footer).toContain('Already paid | Tap: ok')

    // Advancing 10 seconds does NOT auto-clear static settled view; tapping clears it cleanly without firing prepare_charge.
    clock.advance(10_000)
    expect(store.getState().screen).toBe('PAID')
    store.handleTap()
    expect(store.getState().screen).toBe('WAITING')
    expect(store.getState().selectedOrderCode).toBe('TILL-222222BBBBBB')
    expect(sockets[1].sent).toEqual([{ type: 'authenticate', token: 'tok-live' }])

    // Another reconnect when orderA is still in recent_terminal_orders and NOT selected -> NO false repeat PAID celebration!
    sockets[1].drop(1006, 'drop_2')
    clock.advance(500)
    sockets[2].open()
    sockets[2].receive(
      makeSnapshot({
        today: { count: 1, total_nano: '500000000' },
        open_orders: [],
        recent_terminal_orders: [paidA],
      }),
    )
    expect(store.getState().screen).toBe('IDLE')
    expect(store.getState().paidView).toBeNull()
    expect(store.getState().lensText).toContain('Today: 1 sale | 0.5 GRAM')
  })

  it('shows Catching up and blocks new charges when watcher status is catching_up', () => {
    const sent: ClientCommandMessage[] = []
    const store = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
    })

    store.applySnapshot(
      makeSnapshot({
        watcher: { status: 'catching_up', last_checked_at: null },
        today: { count: 2, total_nano: '1000000000' },
      }),
      true,
    )
    expect(store.getState().screen).toBe('OFFLINE')
    expect(store.getState().stale).toBe(true)
    expect(store.getState().lensText).toContain('Catching up...')
    store.handleTap()
    expect(sent).toHaveLength(0)
  })
})
