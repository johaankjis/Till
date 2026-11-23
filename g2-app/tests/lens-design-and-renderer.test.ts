/**
 * Milestone 5A visual layout, view-model edge cases, underpaid determinism,
 * and serialized native SDK 0.0.16 renderer correctness tests.
 */

import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { computeDisplayRefs } from '../src/codes'
import { TillFlowStore } from '../src/flow-state'
import {
  LENS_CANVAS,
  LENS_CAPTURE_REGION,
  LENS_REGIONS,
  LENS_TEXT_MAX_BYTES,
  buildLensViewModel,
  validateConfirmCustomerIdentity,
  type LensViewStateInput,
} from '../src/lens-view-model'
import type { MockNativeTransport } from '../src/mock-transport'
import type { OrderSnapshot, SnapshotMessage } from '../src/types'
import {
  TillWsClient,
  WS_OPEN_READY_STATE,
  type TimerScheduler,
  type WebSocketLike,
} from '../src/ws-client'

function installHeadlessWindow(): Record<string, unknown> {
  const listeners = new Map<string, Array<(ev: unknown) => void>>()
  const win: Record<string, unknown> = {
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
    setInterval: globalThis.setInterval.bind(globalThis),
    clearInterval: globalThis.clearInterval.bind(globalThis),
    addEventListener(type: string, fn: (ev: unknown) => void) {
      const arr = listeners.get(type) ?? []
      arr.push(fn)
      listeners.set(type, arr)
    },
    removeEventListener(type: string, fn: (ev: unknown) => void) {
      const arr = listeners.get(type) ?? []
      listeners.set(
        type,
        arr.filter(existing => existing !== fn),
      )
    },
    dispatchEvent(ev: { type: string }) {
      for (const fn of [...(listeners.get(ev.type) ?? [])]) {
        fn(ev)
      }
      return true
    },
  }
  ;(globalThis as Record<string, unknown>).window = win
  ;(globalThis as Record<string, unknown>).document = {
    readyState: 'complete',
    addEventListener() {},
  }
  ;(globalThis as Record<string, unknown>).CustomEvent = class MockCustomEvent {
    type: string
    detail: unknown
    constructor(type: string, init?: { detail?: unknown }) {
      this.type = type
      this.detail = init?.detail
    }
  }
  return win
}

const mockWindow = installHeadlessWindow()

let sdk: typeof import('@evenrealities/even_hub_sdk')
let bridgeModule: typeof import('../src/sdk-bridge')
let transport: MockNativeTransport
let bridge: Awaited<ReturnType<typeof sdk.waitForEvenAppBridge>>

beforeAll(async () => {
  const mockTransportMod = await import('../src/mock-transport')
  transport = mockTransportMod.installMockNativeTransport(mockWindow)
  sdk = await import('@evenrealities/even_hub_sdk')
  bridgeModule = await import('../src/sdk-bridge')
  bridge = await sdk.waitForEvenAppBridge()
})

beforeEach(() => {
  transport.reset()
})

const PRINTABLE_ASCII_WITH_NEWLINE_RE = /^[\x20-\x7e\n]*$/

class FakeClock {
  nowMs = Date.parse('2026-11-22T12:00:00Z')
  private nextId = 1
  private timers = new Map<number, { dueMs: number; fn: () => void }>()

  readonly now = (): number => this.nowMs

  readonly scheduler: TimerScheduler = {
    setTimeout: (fn, ms) => {
      const id = this.nextId++
      this.timers.set(id, { dueMs: this.nowMs + Math.max(0, ms), fn })
      return id as unknown as ReturnType<typeof setTimeout>
    },
    clearTimeout: handle => {
      this.timers.delete(handle as unknown as number)
    },
  }

  get pendingTimerCount(): number {
    return this.timers.size
  }

  advance(ms: number): void {
    const target = this.nowMs + ms
    while (true) {
      let nextEntry: [number, { dueMs: number; fn: () => void }] | null = null
      for (const entry of this.timers.entries()) {
        if (entry[1].dueMs <= target) {
          if (!nextEntry || entry[1].dueMs < nextEntry[1].dueMs) {
            nextEntry = entry
          }
        }
      }
      if (!nextEntry) break
      const [id, timer] = nextEntry
      this.timers.delete(id)
      this.nowMs = timer.dueMs
      timer.fn()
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

  send(data: string | Uint8Array): void {
    if (typeof data === 'string') {
      this.sent.push(JSON.parse(data) as Record<string, unknown>)
    }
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
}

function makeOrder(overrides: Partial<OrderSnapshot> = {}): OrderSnapshot {
  return {
    code: 'TILL-AB12CD',
    display_ref: '...AB12CD',
    customer: 'alice',
    amount_nano: '1500000000',
    received_nano: '0',
    remaining_nano: '1500000000',
    extra_nano: '0',
    status: 'pending',
    created_at: '2026-11-22T12:00:00Z',
    expires_at: '2026-11-22T12:15:00Z',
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
    server_time: '2026-11-22T12:00:00Z',
    business_date: '2026-11-22',
    timezone: 'Asia/Dubai',
    simulation: true,
    voice: { live_configured: false },
    watcher: { status: 'healthy', last_checked_at: '2026-11-22T12:00:00Z' },
    today: { count: 0, total_nano: '0' },
    open_orders: [],
    recent_terminal_orders: [],
    problems: [],
    ...overrides,
  }
}

function makeBaseInput(overrides: Partial<LensViewStateInput> = {}): LensViewStateInput {
  return {
    screen: 'IDLE',
    connection: 'authenticated',
    paymentMode: 'mock',
    snapshot: makeSnapshot(),
    openOrders: [],
    displayRefs: new Map(),
    selectedOrderCode: null,
    draft: null,
    prepareInFlight: false,
    confirmInFlight: false,
    confirmTimedOut: false,
    confirmAttempts: 0,
    inputMode: 'hardcoded_m2',
    voice: null,
    paidView: null,
    activeProblems: [],
    selectedProblemKey: null,
    ...overrides,
  }
}

function createConnectedHarness(clock: FakeClock) {
  const sockets: FakeWebSocket[] = []
  let flow!: TillFlowStore
  const ws = new TillWsClient({
    wsUrl: 'ws://127.0.0.1:8000/ws',
    webSocketFactory: url => {
      const sock = new FakeWebSocket(url)
      sockets.push(sock)
      return sock
    },
    scheduler: clock.scheduler,
    now: clock.now,
    callbacks: {
      onConnecting: () => flow.setConnecting(),
      onAuthenticating: () => flow.setAuthenticating(),
      onAuthenticatedSnapshot: (snap, isFirst) => flow.applySnapshot(snap, isFirst),
      onConfirmDraft: draft => flow.handleConfirmDraft(draft),
      onVoiceListening: msg => flow.handleVoiceListening(msg),
      onVoiceTranscript: msg => flow.handleVoiceTranscript(msg),
      onVoiceProcessing: msg => flow.handleVoiceProcessing(msg),
      onServerError: err => flow.handleServerError(err),
      onDisconnected: reason => flow.handleDisconnected(reason),
      onAuthRejected: reason => flow.handleAuthRejected(reason),
    },
  })
  flow = new TillFlowStore({
    sendCommand: cmd => ws.sendCommand(cmd),
    scheduler: clock.scheduler,
    now: clock.now,
  })
  ws.connect({
    token: 'opaque-test-token-never-on-lens',
    expires_at: '2026-11-23T12:00:00Z',
  })
  sockets[0].open()
  return { ws, flow, sockets, currentSocket: () => sockets[sockets.length - 1] }
}

function assertRegionContracts(view: ReturnType<typeof buildLensViewModel>): void {
  const encoder = new TextEncoder()
  for (const text of [view.regions.status, view.regions.primary, view.regions.footer]) {
    expect(PRINTABLE_ASCII_WITH_NEWLINE_RE.test(text)).toBe(true)
    expect(encoder.encode(text).byteLength).toBeLessThan(LENS_TEXT_MAX_BYTES)
  }
  const container = bridgeModule.buildTillStartupContainer(view)
  expect(sdk.validateEvenHubPageContainer(container)).toEqual({ valid: true })
}

describe('Milestone 5A static three-region layout & SDK 0.0.16 validation', () => {
  it('enforces exact 576x288 geometry, single capture container, stable IDs, and zero unverified SDK fields', () => {
    expect(LENS_CANVAS.width).toBe(576)
    expect(LENS_CANVAS.height).toBe(288)
    expect(LENS_REGIONS).toHaveLength(3)

    expect(
      LENS_REGIONS.map(r => ({
        role: r.role,
        id: r.containerID,
        x: r.xPosition,
        y: r.yPosition,
        w: r.width,
        h: r.height,
        capture: r.isEventCapture,
      })),
    ).toEqual([
      { role: 'status', id: 1, x: 24, y: 24, w: 528, h: 40, capture: 0 },
      { role: 'primary', id: 2, x: 24, y: 94, w: 528, h: 64, capture: 1 },
      { role: 'footer', id: 3, x: 24, y: 194, w: 528, h: 60, capture: 0 },
    ])

    // Strict bounds, non-overlap, and >= 34px bottom clearance.
    for (let i = 0; i < LENS_REGIONS.length; i += 1) {
      const r = LENS_REGIONS[i]
      expect(r.xPosition).toBeGreaterThanOrEqual(0)
      expect(r.yPosition).toBeGreaterThanOrEqual(0)
      expect(r.xPosition + r.width).toBeLessThanOrEqual(576)
      expect(r.yPosition + r.height).toBeLessThanOrEqual(288)
      if (i > 0) {
        const prev = LENS_REGIONS[i - 1]
        expect(r.yPosition).toBeGreaterThan(prev.yPosition + prev.height)
      }
    }
    const footer = LENS_REGIONS[2]
    expect(288 - (footer.yPosition + footer.height)).toBeGreaterThanOrEqual(34)

    expect(LENS_CAPTURE_REGION.containerID).toBe(2)
    expect(LENS_REGIONS.filter(r => r.isEventCapture === 1)).toHaveLength(1)

    const view = buildLensViewModel(makeBaseInput(), Date.parse('2026-11-22T12:00:00Z'))
    const container = bridgeModule.buildTillStartupContainer(view)
    expect(sdk.validateEvenHubPageContainer(container)).toEqual({ valid: true })

    const json = container.toJson() as Record<string, unknown>
    expect(json.containerTotalNum).toBe(3)
    expect(json.menuObject).toBeUndefined()
    expect(json.imageObject).toBeUndefined()
    expect(json.listObject).toBeUndefined()

    const textObjects = json.textObject as Array<Record<string, unknown>>
    expect(textObjects).toHaveLength(3)
    for (const item of textObjects) {
      expect(item.borderWidth).toBe(0)
      expect(item.borderColor).toBe(0)
      expect(item.paddingLength).toBe(0)
      expect('textColor' in item).toBe(false)
      expect('zOrderIndex' in item).toBe(false)
    }
  })
})

describe('Milestone 5A view-model edge cases & safety invariants', () => {
  const nowMs = Date.parse('2026-11-22T12:00:00Z')

  it('renders min (1 nano) and max (20 / 19.999999999 GRAM) exact amounts without rounding or truncation', () => {
    const minDraft = buildLensViewModel(
      makeBaseInput({
        screen: 'CONFIRM',
        draft: {
          type: 'confirm',
          draft_id: 'd-min',
          customer: 'alice',
          amount_nano: '1',
          asset: 'GRAM',
        },
      }),
      nowMs,
    )
    assertRegionContracts(minDraft)
    expect(minDraft.regions.primary).toContain('0.000000001 GRAM')
    expect(minDraft.regions.primary).toContain('@alice')
    expect(minDraft.confirmationBlocked).toBe(false)

    const maxExactDraft = buildLensViewModel(
      makeBaseInput({
        screen: 'CONFIRM',
        draft: {
          type: 'confirm',
          draft_id: 'd-max-exact',
          customer: 'a_32_char_telegram_username_1234',
          amount_nano: '19999999999',
          asset: 'GRAM',
          simulation: true,
        },
      }),
      nowMs,
    )
    assertRegionContracts(maxExactDraft)
    expect(maxExactDraft.layoutVariant).toBe('confirm-stacked')
    expect(maxExactDraft.regions.primary).toBe(
      '19.999999999 GRAM\n@a_32_char_telegram_username_1234',
    )
    expect(maxExactDraft.regions.footer).toContain('Sim voice')
    expect(maxExactDraft.confirmationBlocked).toBe(false)

    const capDraft = buildLensViewModel(
      makeBaseInput({
        screen: 'CONFIRM',
        draft: {
          type: 'confirm',
          draft_id: 'd-20',
          customer: 'bob',
          amount_nano: '20000000000',
          asset: 'GRAM',
        },
      }),
      nowMs,
    )
    assertRegionContracts(capDraft)
    expect(capDraft.layoutVariant).toBe('confirm-standard')
    expect(capDraft.regions.primary).toBe('20 GRAM -> @bob')
  })

  it('blocks CONFIRM when customer identity cannot render unambiguously on lens', () => {
    expect(validateConfirmCustomerIdentity('a_32_char_telegram_username_1234').valid).toBe(true)
    expect(validateConfirmCustomerIdentity('x'.repeat(34)).valid).toBe(false)
    expect(validateConfirmCustomerIdentity('café_buyer').valid).toBe(false)

    const clock = new FakeClock()
    const { flow, currentSocket } = createConnectedHarness(clock)
    const sock = currentSocket()
    sock.receive(makeSnapshot())
    sock.receive({
      type: 'confirm',
      draft_id: 'd-ambig',
      customer: 'x'.repeat(35),
      amount_nano: '1500000000',
      asset: 'GRAM',
      simulation: true,
    })

    const state = flow.getState()
    expect(state.screen).toBe('CONFIRM')
    expect(state.lensView.layoutVariant).toBe('confirm-ambiguous-identity')
    expect(state.lensView.confirmationBlocked).toBe(true)
    expect(state.lensView.regions.footer).toContain('Confirm blocked')
    assertRegionContracts(state.lensView)

    const sentBefore = sock.sent.length
    flow.handleTap()
    expect(sock.sent.length).toBe(sentBefore)
    expect(sock.sent.some(m => m.type === 'confirm')).toBe(false)
  })

  it('handles huge daily totals beyond Number.MAX_SAFE_INTEGER and exact pluralization', () => {
    const zeroView = buildLensViewModel(
      makeBaseInput({ snapshot: makeSnapshot({ today: { count: 0, total_nano: '0' } }) }),
      nowMs,
    )
    expect(zeroView.regions.footer).toBe('Today: 0 sales | 0 GRAM')

    const oneView = buildLensViewModel(
      makeBaseInput({
        snapshot: makeSnapshot({ today: { count: 1, total_nano: '1000000000' } }),
      }),
      nowMs,
    )
    expect(oneView.regions.footer).toBe('Today: 1 sale | 1 GRAM')

    const hugeTotal = buildLensViewModel(
      makeBaseInput({
        snapshot: makeSnapshot({
          today: { count: 42, total_nano: '9007199254740993123456789' },
        }),
      }),
      nowMs,
    )
    assertRegionContracts(hugeTotal)
    expect(hugeTotal.layoutVariant).toBe('idle-long-total')
    expect(hugeTotal.regions.footer).toBe('Today: 42 sales\n9007199254740993.123456789 GRAM')
  })

  it('renders exact extra_nano overpayment on both 4s PAID celebration and reconnect settled PAID', () => {
    const extraOrder = makeOrder({
      code: 'TILL-OVER99',
      customer: 'a_32_char_telegram_username_1234',
      amount_nano: '1500000000',
      received_nano: '1500000001',
      remaining_nano: '0',
      extra_nano: '1',
      status: 'paid',
      paid_at: '2026-11-22T12:01:00Z',
      terminal_at: '2026-11-22T12:01:00Z',
    })

    const celebration = buildLensViewModel(
      makeBaseInput({
        screen: 'PAID',
        paidView: { order: extraOrder, isCelebration: true },
      }),
      nowMs,
    )
    assertRegionContracts(celebration)
    expect(celebration.layoutVariant).toBe('paid-celebration-extra')
    expect(celebration.regions.status).toBe('PAID | MOCK')
    expect(celebration.regions.primary).toBe('1.5 GRAM\n@a_32_char_telegram_username_1234')
    expect(celebration.regions.footer).toBe('Extra 0.000000001 GRAM')

    const settled = buildLensViewModel(
      makeBaseInput({
        screen: 'PAID',
        paymentMode: 'testnet-demo',
        paidView: { order: extraOrder, isCelebration: false },
      }),
      nowMs,
    )
    assertRegionContracts(settled)
    expect(settled.layoutVariant).toBe('paid-settled-extra')
    expect(settled.regions.status).toBe('PAID settled | TESTNET')
    expect(settled.regions.footer).toContain('Extra 0.000000001 GRAM')
    expect(settled.regions.footer).toContain('Already paid')
  })

  it('preserves collision-extended and full-code refs intact without ambiguous truncation', () => {
    const extendedRefs = computeDisplayRefs(['TILL-11ABCDEF', 'TILL-22ABCDEF'])
    expect(extendedRefs.get('TILL-11ABCDEF')).toBe('...1ABCDEF')
    expect(extendedRefs.get('TILL-22ABCDEF')).toBe('...2ABCDEF')

    const fullCodeA = 'TILL-LONGPREFIX-1-ABCDEF'
    const fullCodeB = 'TILL-LONGPREFIX-2-ABCDEF'
    const fullRefs = computeDisplayRefs([fullCodeA, fullCodeB])
    const refA = fullRefs.get(fullCodeA)!
    expect(refA.length).toBeGreaterThan(9)

    const orderA = makeOrder({ code: fullCodeA, display_ref: '...ABCDEF' })
    const orderB = makeOrder({ code: fullCodeB, display_ref: '...ABCDEF' })
    const waitingView = buildLensViewModel(
      makeBaseInput({
        screen: 'WAITING',
        openOrders: [orderA, orderB],
        displayRefs: fullRefs,
        selectedOrderCode: fullCodeA,
      }),
      nowMs,
    )
    assertRegionContracts(waitingView)
    expect(waitingView.regions.footer).toContain(refA)
    expect(waitingView.regions.footer).toContain('15:00 left')
  })

  it('surfaces honest mode/simulation markers and never exposes pairing codes, tokens, or wallets on lens', () => {
    const simListening = buildLensViewModel(
      makeBaseInput({
        screen: 'LISTENING',
        paymentMode: 'testnet-demo',
        voice: {
          phase: 'listening',
          requestedSimulation: true,
          simulation: true,
          transcriptText: '',
          isFinalTranscript: false,
          nativeMicActive: true, // simulation never renders live `*`
        },
      }),
      nowMs,
    )
    assertRegionContracts(simListening)
    expect(simListening.regions.status).toBe('Sim voice | TESTNET')
    expect(simListening.regions.status).not.toContain('*')

    const liveMicListening = buildLensViewModel(
      makeBaseInput({
        screen: 'LISTENING',
        paymentMode: 'testnet-demo',
        voice: {
          phase: 'listening',
          requestedSimulation: false,
          simulation: false,
          transcriptText: 'charge alice 2 gram',
          isFinalTranscript: false,
          nativeMicActive: true,
        },
      }),
      nowMs,
    )
    assertRegionContracts(liveMicListening)
    expect(liveMicListening.regions.status).toBe('* Listening | TESTNET')
    expect(liveMicListening.cadenceHint).toBe('transcript')

    const liveMicInactive = buildLensViewModel(
      makeBaseInput({
        screen: 'LISTENING',
        paymentMode: 'testnet-demo',
        voice: {
          phase: 'listening',
          requestedSimulation: false,
          simulation: false,
          transcriptText: '',
          isFinalTranscript: false,
          nativeMicActive: false,
        },
      }),
      nowMs,
    )
    expect(liveMicInactive.regions.status).toBe('Listening | TESTNET')
    expect(liveMicInactive.regions.status).not.toContain('*')

    const unpaired = buildLensViewModel(
      makeBaseInput({ screen: 'OFFLINE', connection: 'unpaired', snapshot: null }),
      nowMs,
    )
    assertRegionContracts(unpaired)
    expect(unpaired.combinedText).not.toMatch(/UQ[A-Za-z0-9_-]{20,}/)
    expect(unpaired.combinedText).not.toContain('opaque-test-token')
  })

  it('deterministically shows underpaid selected order, allows local dismissal/scroll, and matches authoritative state after reconnect', () => {
    const clock = new FakeClock()
    const { ws, flow, currentSocket } = createConnectedHarness(clock)
    const sock1 = currentSocket()

    const pendingOrder = makeOrder({
      code: 'TILL-PEND01',
      customer: 'bob',
      amount_nano: '2000000000',
      received_nano: '0',
      remaining_nano: '2000000000',
      status: 'pending',
    })
    const shortOrder = makeOrder({
      code: 'TILL-SHRT02',
      customer: 'alice',
      amount_nano: '1500000000',
      received_nano: '1000000000',
      remaining_nano: '500000000',
      status: 'underpaid',
    })

    // First select TILL-SHRT02 while pending, then receive partial payment shortage.
    sock1.receive(
      makeSnapshot({
        open_orders: [
          pendingOrder,
          { ...shortOrder, status: 'pending', received_nano: '0', remaining_nano: '1500000000' },
        ],
      }),
    )
    expect(flow.getState().screen).toBe('WAITING')
    flow.handleScroll(1)
    expect(flow.getState().selectedOrderCode).toBe('TILL-SHRT02')

    // WAITING tap still prepares another draft with separate confirmation.
    flow.handleTap()
    expect(sock1.sent.some(m => m.type === 'prepare_charge')).toBe(true)
    sock1.receive({
      type: 'confirm',
      draft_id: 'd-second',
      customer: 'carol',
      amount_nano: '3000000000',
      asset: 'GRAM',
      source: 'hardcoded',
    })
    expect(flow.getState().screen).toBe('CONFIRM')
    flow.discardDraft() // discard second draft back to WAITING
    expect(flow.getState().screen).toBe('WAITING')

    // Now authoritative snapshot reports TILL-SHRT02 underpaid.
    sock1.receive(makeSnapshot({ open_orders: [pendingOrder, shortOrder] }))
    const shortageState = flow.getState()
    expect(shortageState.screen).toBe('PROBLEM')
    expect(shortageState.lensView.regions.status).toBe('Payment short | MOCK')
    expect(shortageState.lensView.regions.primary).toBe('0.5 GRAM remaining')
    expect(shortageState.lensView.regions.footer).toContain('@alice')
    expect(shortageState.lensView.regions.footer).toContain('1 / 1.5 paid')
    expect(shortageState.lensView.combinedText).not.toContain('Requesting remainder')

    // Local dismissal returns to WAITING while keeping remaining + paid/total visible and allowing scroll.
    flow.handleTap()
    const dismissedState = flow.getState()
    expect(dismissedState.screen).toBe('WAITING')
    expect(dismissedState.lensView.layoutVariant).toBe('waiting-underpaid')
    expect(dismissedState.lensView.regions.primary).toBe('0.5 GRAM remaining')
    expect(dismissedState.lensView.regions.footer).toContain('1/1.5 paid')
    expect(dismissedState.lensView.combinedText).not.toContain('Requesting remainder')

    flow.handleScroll(1)
    expect(flow.getState().selectedOrderCode).toBe('TILL-PEND01')

    // Disconnect and reconnect -> authoritative shortage deterministically re-surfaces.
    sock1.close(1006, 'network drop')
    expect(flow.getState().screen).toBe('OFFLINE')
    clock.advance(2000)
    const sock2 = currentSocket()
    expect(sock2).not.toBe(sock1)
    sock2.open()
    sock2.receive(makeSnapshot({ open_orders: [pendingOrder, shortOrder] }))

    const reconnected = flow.getState()
    expect(reconnected.screen).toBe('PROBLEM')
    expect(reconnected.lensView.regions.primary).toBe('0.5 GRAM remaining')
    expect(reconnected.lensView.regions.footer).toContain('1 / 1.5 paid')
    expect(reconnected.lensView.combinedText).not.toContain('Requesting remainder')
    ws.disconnect()
  })
})

describe('Milestone 5A serialized SDK 0.0.16 renderer correctness', () => {
  it('prevents stale delayed WAITING upgrade from overwriting newer shortage PROBLEM or PAID state', async () => {
    const clock = new FakeClock()
    const { flow, currentSocket } = createConnectedHarness(clock)
    const sock = currentSocket()

    const waitingOrder = makeOrder({ code: 'TILL-RACE01' })
    sock.receive(makeSnapshot({ open_orders: [waitingOrder] }))

    const controller = bridgeModule.createTillG2Controller(bridge, flow, {
      now: clock.now,
      scheduler: clock.scheduler,
    })

    try {
      expect(await controller.start()).toBe(sdk.StartUpPageCreateResult.success)

      let releaseFirstWaitingUpgrade: ((ok: boolean) => void) | null = null
      let upgradeSeq = 0
      transport.upgradeHandler = data => {
        upgradeSeq += 1
        // Hold the first WAITING countdown footer upgrade in flight while shortage arrives.
        if (upgradeSeq === 1 && data.containerID === bridgeModule.TILL_FOOTER_CONTAINER_ID) {
          return new Promise<boolean>(resolve => {
            releaseFirstWaitingUpgrade = resolve
          })
        }
        return true
      }

      // Advance 1s to trigger a WAITING footer countdown update, held in flight.
      clock.advance(1000)
      const pendingWaitingRender = controller.render(flow.getState().lensView)
      await Promise.resolve()
      expect(releaseFirstWaitingUpgrade).not.toBeNull()

      // While WAITING footer upgrade is still in flight, shortage PROBLEM arrives.
      sock.receive(
        makeSnapshot({
          open_orders: [
            makeOrder({
              code: 'TILL-RACE01',
              received_nano: '1000000000',
              remaining_nano: '500000000',
              status: 'underpaid',
            }),
          ],
        }),
      )
      expect(flow.getState().screen).toBe('PROBLEM')
      const problemRender = controller.render(flow.getState().lensView)

      // Release the older WAITING upgrade; serialized drain must converge immediately to PROBLEM.
      releaseFirstWaitingUpgrade!(true)
      await Promise.all([pendingWaitingRender, problemRender])
      await controller.flush()

      expect(controller.lastRenderedRegions?.status).toBe('Payment short | MOCK')
      expect(controller.lastRenderedRegions?.primary).toBe('0.5 GRAM remaining')
      expect(transport.lastRenderedRegions.status).toBe('Payment short | MOCK')
      expect(transport.lastRenderedRegions.primary).toBe('0.5 GRAM remaining')

      // Now hold a WAITING upgrade in flight while PAID arrives; PAID must win.
      let releaseHold: ((ok: boolean) => void) | null = null
      transport.upgradeHandler = () => {
        if (!releaseHold) {
          return new Promise<boolean>(resolve => {
            releaseHold = resolve
          })
        }
        return true
      }

      const order2 = makeOrder({
        code: 'TILL-RACE02',
        amount_nano: '2000000000',
        remaining_nano: '2000000000',
      })
      sock.receive(makeSnapshot({ open_orders: [order2] }))
      const holdPromise = controller.render(flow.getState().lensView)
      await Promise.resolve()

      sock.receive(
        makeSnapshot({
          open_orders: [],
          recent_terminal_orders: [
            {
              ...order2,
              received_nano: '2000000000',
              remaining_nano: '0',
              status: 'paid',
              paid_at: '2026-11-22T12:00:05Z',
              terminal_at: '2026-11-22T12:00:05Z',
            },
          ],
          today: { count: 1, total_nano: '2000000000' },
        }),
      )
      expect(flow.getState().screen).toBe('PAID')
      const paidPromise = controller.render(flow.getState().lensView)

      releaseHold!(true)
      await Promise.all([holdPromise, paidPromise])
      await controller.flush()

      expect(controller.lastRenderedRegions?.status).toBe('PAID | MOCK')
      expect(controller.lastRenderedRegions?.primary).toBe('2 GRAM | @alice')
      expect(transport.lastRenderedRegions.status).toBe('PAID | MOCK')
      expect(transport.lastRenderedRegions.primary).toBe('2 GRAM | @alice')
    } finally {
      controller.dispose()
    }
  })

  it('uses last-success bookkeeping on false and rejected upgrades and recovers cleanly on retry', async () => {
    const clock = new FakeClock()
    const { flow, currentSocket } = createConnectedHarness(clock)
    const sock = currentSocket()

    sock.receive(makeSnapshot({ open_orders: [makeOrder({ code: 'TILL-FAIL01' })] }))
    const controller = bridgeModule.createTillG2Controller(bridge, flow, {
      retryDelayMs: 150,
      maxRetryAttempts: 3,
      now: clock.now,
      scheduler: clock.scheduler,
    })

    try {
      expect(await controller.start()).toBe(sdk.StartUpPageCreateResult.success)

      let attempts = 0
      transport.upgradeHandler = () => {
        attempts += 1
        if (attempts === 1) return false // first shortage attempt fails with false
        if (attempts === 2) return Promise.reject(new Error('simulated BLE transport error'))
        return true
      }

      sock.receive(
        makeSnapshot({
          open_orders: [
            makeOrder({
              code: 'TILL-FAIL01',
              received_nano: '500000000',
              remaining_nano: '1000000000',
              status: 'underpaid',
            }),
          ],
        }),
      )

      await controller.render(flow.getState().lensView)
      // First attempt returned false: committedRegions MUST NOT falsely claim shortage.
      expect(controller.lastRenderedRegions?.status).toBe('Waiting | MOCK')
      expect(transport.lastRenderedRegions.status).toBe('Waiting | MOCK')
      expect(controller.getRenderStats().failedUpgrades).toBe(1)
      expect(controller.getRenderStats().retriesScheduled).toBe(1)

      // Advance retry delay -> second attempt rejects; still must not poison committed state.
      clock.advance(150)
      await controller.flush()
      expect(controller.lastRenderedRegions?.status).toBe('Waiting | MOCK')
      expect(controller.getRenderStats().failedUpgrades).toBe(2)

      // Even if identical shortage view is rendered again before retry succeeds, it is NOT skipped as a no-op.
      const beforeCalls = controller.getRenderStats().upgradeCalls
      await controller.render(flow.getState().lensView)
      await controller.flush()

      expect(controller.getRenderStats().upgradeCalls).toBeGreaterThan(beforeCalls)
      expect(controller.lastRenderedRegions?.status).toBe('Payment short | MOCK')
      expect(controller.lastRenderedRegions?.primary).toBe('1 GRAM remaining')
      expect(transport.lastRenderedRegions.status).toBe('Payment short | MOCK')
      expect(transport.lastRenderedRegions.primary).toBe('1 GRAM remaining')
    } finally {
      controller.dispose()
    }
  })

  it('upgrades only changed regions and enforces bounded transcript (<=2Hz) and countdown (<=1Hz) cadence with immediate override', async () => {
    const clock = new FakeClock()
    const { flow, currentSocket } = createConnectedHarness(clock)
    const sock = currentSocket()

    sock.receive(makeSnapshot({ open_orders: [makeOrder({ code: 'TILL-CAD01' })] }))
    const controller = bridgeModule.createTillG2Controller(bridge, flow, {
      transcriptMinIntervalMs: 500,
      countdownMinIntervalMs: 1000,
      now: clock.now,
      scheduler: clock.scheduler,
    })

    try {
      expect(await controller.start()).toBe(sdk.StartUpPageCreateResult.success)

      // Identical state is a no-op.
      await controller.render(flow.getState().lensView)
      expect(controller.getRenderStats().upgradeCalls).toBe(0)
      expect(controller.getRenderStats().skippedNoOpRenders).toBe(1)

      // Countdown tick on WAITING upgrades ONLY footer (containerID=3).
      clock.advance(1000)
      await controller.render(flow.getState().lensView)
      const countdownUpgrades = transport.calls.filter(
        c => c.envelope.method === 'textContainerUpgrade',
      )
      expect(countdownUpgrades).toHaveLength(1)
      expect(countdownUpgrades[0].envelope.data?.containerID).toBe(
        bridgeModule.TILL_FOOTER_CONTAINER_ID,
      )

      // Rapid countdown render 200ms later is throttled until 1000ms elapses.
      const callsBeforeThrottle = transport.calls.length
      const fakeFasterTick = buildLensViewModel(
        makeBaseInput({
          screen: 'WAITING',
          openOrders: [makeOrder({ code: 'TILL-CAD01' })],
          selectedOrderCode: 'TILL-CAD01',
        }),
        clock.nowMs + 2000,
      )
      clock.advance(200)
      await controller.render(fakeFasterTick)
      expect(transport.calls.length).toBe(callsBeforeThrottle)
      expect(controller.getRenderStats().throttledRenders).toBe(1)

      // Advancing remaining 800ms flushes the throttled footer upgrade.
      clock.advance(800)
      await controller.flush()
      expect(transport.calls.length).toBe(callsBeforeThrottle + 1)

      // Enter LISTENING via simulated voice and verify partial transcript upgrades ONLY primary (ID=2) <= 2Hz.
      flow.setInputMode('voice_simulation')
      flow.setSimulationText('charge alice 2 gram')
      flow.handleTap()
      sock.receive({ type: 'listening', voice_id: 'v-cad', simulation: true })
      await controller.render(flow.getState().lensView)

      const callsAfterListeningStart = transport.calls.length
      sock.receive({
        type: 'transcript',
        voice_id: 'v-cad',
        text: 'charge',
        is_final: false,
        simulation: true,
      })
      await controller.render(flow.getState().lensView)
      const partial1Upgrades = transport.calls
        .slice(callsAfterListeningStart)
        .filter(c => c.envelope.method === 'textContainerUpgrade')
      expect(partial1Upgrades).toHaveLength(1)
      expect(partial1Upgrades[0].envelope.data?.containerID).toBe(
        bridgeModule.TILL_PRIMARY_CONTAINER_ID,
      )
      expect(partial1Upgrades[0].envelope.data?.containerID).not.toBe(
        bridgeModule.TILL_STATUS_CONTAINER_ID,
      )
      expect(partial1Upgrades[0].envelope.data?.containerID).not.toBe(
        bridgeModule.TILL_FOOTER_CONTAINER_ID,
      )

      // Rapid partial transcript 100ms later is throttled (<= 2Hz / 500ms).
      const beforeRapidPartial = transport.calls.length
      clock.advance(100)
      sock.receive({
        type: 'transcript',
        voice_id: 'v-cad',
        text: 'charge alice',
        is_final: false,
        simulation: true,
      })
      await controller.render(flow.getState().lensView)
      expect(transport.calls.length).toBe(beforeRapidPartial)

      // Final transcript overrides pending cadence timer immediately.
      sock.receive({
        type: 'transcript',
        voice_id: 'v-cad',
        text: 'charge alice 2 gram',
        is_final: true,
        simulation: true,
      })
      await controller.render(flow.getState().lensView)
      expect(transport.lastRenderedRegions.primary).toContain('charge alice 2 gram')
      const callsAfterFinal = transport.calls.length
      // Advancing past the 500ms cadence window emits zero stale throttled upgrades.
      clock.advance(600)
      await controller.flush()
      expect(transport.calls.length).toBe(callsAfterFinal)
    } finally {
      controller.dispose()
    }
  })

  it('cancels pending retry/cadence timers on disconnect transition, double-tap exit, SYSTEM_EXIT_EVENT, and disposal', async () => {
    const clock = new FakeClock()
    const { flow, currentSocket } = createConnectedHarness(clock)
    const sock = currentSocket()

    sock.receive(makeSnapshot({ open_orders: [makeOrder({ code: 'TILL-EXIT01' })] }))
    const controller = bridgeModule.createTillG2Controller(bridge, flow, {
      retryDelayMs: 150,
      maxRetryAttempts: 3,
      now: clock.now,
      scheduler: clock.scheduler,
    })

    try {
      expect(await controller.start()).toBe(sdk.StartUpPageCreateResult.success)

      // Force a failed upgrade so a retry timer is scheduled.
      transport.upgradeHandler = () => false
      sock.receive(
        makeSnapshot({
          open_orders: [
            makeOrder({
              code: 'TILL-EXIT01',
              received_nano: '100000000',
              remaining_nano: '1400000000',
              status: 'underpaid',
            }),
          ],
        }),
      )
      await controller.render(flow.getState().lensView)
      expect(controller.getRenderStats().retriesScheduled).toBe(1)

      // Disconnect immediately renders OFFLINE and cancels stale shortage retry timer.
      transport.upgradeHandler = null
      sock.close(1006, 'offline')
      await controller.render(flow.getState().lensView)
      expect(transport.lastRenderedRegions.status).toBe('Till | OFFLINE')
      const callsAfterOffline = transport.calls.length
      clock.advance(500)
      await controller.flush()
      expect(
        transport.calls
          .slice(callsAfterOffline)
          .filter(c => c.envelope.method === 'textContainerUpgrade'),
      ).toHaveLength(0)

      // Schedule another failed upgrade, then fire root double-tap -> cancels retry + calls shutDownPageContainer(1).
      transport.upgradeHandler = () => false
      await controller.render(buildLensViewModel(makeBaseInput({ screen: 'IDLE' }), clock.nowMs))
      const callsBeforeDoubleTap = transport.calls.length
      transport.emitDoubleTap()
      expect(transport.lastShutDownExitMode).toBe(1)

      clock.advance(5000)
      await controller.flush()
      expect(
        transport.calls
          .slice(callsBeforeDoubleTap)
          .filter(c => c.envelope.method === 'textContainerUpgrade'),
      ).toHaveLength(0)

      // Schedule another failed upgrade, then fire SYSTEM_EXIT_EVENT -> disposed, zero timers fire.
      await controller.render(buildLensViewModel(makeBaseInput({ screen: 'IDLE' }), clock.nowMs))
      const callsBeforeSysExit = transport.calls.length
      transport.emitSystemExit()
      clock.advance(5000)
      await controller.flush()
      expect(
        transport.calls
          .slice(callsBeforeSysExit)
          .filter(c => c.envelope.method === 'textContainerUpgrade'),
      ).toHaveLength(0)
    } finally {
      controller.dispose()
    }
  })
})

describe('Manager M5A renderer race boundaries', () => {
  it('keeps draining after a failed update is superseded by the already committed view', async () => {
    const clock = new FakeClock()
    const { flow } = createConnectedHarness(clock)
    const controller = bridgeModule.createTillG2Controller(bridge, flow, { now: clock.now, scheduler: clock.scheduler })
    try {
      await controller.start()
      const original = flow.getState().lensView
      transport.upgradeHandler = () => false
      await controller.render({ ...original, regions: { ...original.regions, primary: 'Temporary state' } })
      expect(controller.getRenderStats().failedUpgrades).toBe(1)
      transport.upgradeHandler = null
      await controller.render(original) // cancels the retry, with no region delta
      await controller.render({ ...original, regions: { ...original.regions, primary: 'Next important state' } })
      expect(controller.lastRenderedRegions?.primary).toBe('Next important state')
    } finally { controller.dispose() }
  })

  it('coalesces a newer partial that arrives during an in-flight transcript upgrade', async () => {
    const clock = new FakeClock()
    const { flow } = createConnectedHarness(clock)
    const controller = bridgeModule.createTillG2Controller(bridge, flow, { now: clock.now, scheduler: clock.scheduler })
    try {
      await controller.start()
      const voice = { phase: 'listening' as const, requestedSimulation: true, simulation: true,
        transcriptText: '', isFinalTranscript: false, nativeMicActive: false }
      const listening = (text: string) => buildLensViewModel(makeBaseInput({ screen: 'LISTENING', voice: { ...voice, transcriptText: text } }), clock.nowMs)
      await controller.render(listening(''))
      const before = controller.getRenderStats().upgradeCalls
      let release!: (ok: boolean) => void
      let held = false
      transport.upgradeHandler = () => {
        if (!held) { held = true; return new Promise<boolean>(resolve => { release = resolve }) }
        return true
      }
      const first = controller.render(listening('first partial'))
      await Promise.resolve()
      const second = controller.render(listening('newer partial'))
      release(true)
      await Promise.all([first, second])
      expect(controller.getRenderStats().upgradeCalls - before).toBe(1)
      clock.advance(500)
      await controller.flush()
      expect(controller.lastRenderedRegions?.primary).toContain('newer partial')
    } finally { controller.dispose() }
  })

  it('does not accept a native confirmation tap before all draft regions are delivered', async () => {
    const clock = new FakeClock()
    const { flow, currentSocket } = createConnectedHarness(clock)
    const sock = currentSocket()
    sock.receive(makeSnapshot())
    const controller = bridgeModule.createTillG2Controller(bridge, flow, { now: clock.now, scheduler: clock.scheduler })
    try {
      await controller.start()
      transport.emitTap()
      sock.receive({ type: 'confirm', draft_id: 'd-visible-proposal', customer: 'alice', amount_nano: '500000000', asset: 'GRAM', alternatives: [] })
      let release!: (ok: boolean) => void
      let held = false
      transport.upgradeHandler = () => {
        if (!held) { held = true; return new Promise<boolean>(resolve => { release = resolve }) }
        return true
      }
      const render = controller.render(flow.getState().lensView)
      await Promise.resolve()
      transport.emitTap()
      expect(sock.sent.filter(message => message.type === 'confirm')).toHaveLength(0)
      release(true)
      await render
      transport.emitTap()
      expect(sock.sent.filter(message => message.type === 'confirm')).toHaveLength(1)
    } finally { controller.dispose() }
  })

  it('issues no queued or later upgrade after double-tap during an in-flight write', async () => {
    const clock = new FakeClock()
    const { flow } = createConnectedHarness(clock)
    const controller = bridgeModule.createTillG2Controller(bridge, flow, { now: clock.now, scheduler: clock.scheduler })
    try {
      await controller.start()
      const original = flow.getState().lensView
      let release!: (ok: boolean) => void
      let held = false
      transport.upgradeHandler = () => {
        if (!held) { held = true; return new Promise<boolean>(resolve => { release = resolve }) }
        return true
      }
      const first = controller.render({ ...original, regions: { ...original.regions, primary: 'In flight' } })
      await Promise.resolve()
      const queued = controller.render({ ...original, regions: { ...original.regions, primary: 'Must not send after exit' } })
      transport.emitDoubleTap()
      const callsAtExit = controller.getRenderStats().upgradeCalls
      release(true)
      await Promise.all([first, queued])
      await controller.render(original)
      clock.advance(5000)
      await controller.flush()
      expect(controller.getRenderStats().upgradeCalls).toBe(callsAtExit)
      expect(clock.pendingTimerCount).toBe(0)
    } finally { controller.dispose() }
  })
})

describe('Manager M5A expiry presentation boundary', () => {
  it('keeps the last partial second active and replaces shortage instructions exactly at expiry', () => {
    const clock = new FakeClock()
    const views: string[] = []
    const flow = new TillFlowStore({ sendCommand: () => true, now: clock.now, scheduler: clock.scheduler,
      onChange: state => { views.push(state.lensText) } })
    const order = makeOrder({ status: 'underpaid', received_nano: '500000000', remaining_nano: '1000000000',
      expires_at: new Date(clock.nowMs + 1000).toISOString() })
    flow.applySnapshot(makeSnapshot({ open_orders: [order] }), true)
    expect(flow.getState().lensView.regions.status).toBe('Payment short | MOCK')
    flow.handleTap() // dismiss overlay; WAITING still shows the authoritative shortage
    clock.advance(500)
    flow.refreshCountdown()
    expect(flow.getState().lensView.layoutVariant).toBe('waiting-underpaid')
    expect(flow.getState().lensView.regions.footer).toContain('00:01 left')
    flow.restoreDismissedProblems()
    const before = views.length
    clock.advance(500)
    flow.refreshCountdown()
    expect(views.length).toBe(before + 1)
    expect(flow.getState().lensView.regions.primary).toBe('Order expired')
    expect(flow.getState().lensText).not.toContain('remaining')
    flow.handleTap()
    expect(flow.getState().lensView.regions.status).toBe('Order expired | MOCK')
    flow.dispose()
  })
})
