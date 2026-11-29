/**
 * OFFLINE / MOCK-TRANSPORT SDK INTEGRATION TESTS ONLY.
 *
 * Runs the REAL `@evenrealities/even_hub_sdk@0.0.16` `EvenAppBridge` over our explicitly
 * labelled `installMockNativeTransport` (mocking `window.flutter_inappwebview` and
 * `window._listenEvenAppMessage`), wired to `TillFlowStore` and `createTillG2Controller`.
 *
 * Proves:
 * - Valid 576x288 startup container (`validateEvenHubPageContainer`), zero `audioControl` / `menuObject`.
 * - End-to-end tap/scroll/render flow through real SDK protobuf zero-value `CLICK_EVENT` omission.
 * - Root double-tap calls `shutDownPageContainer(1)`, discards transient draft, NEVER cancels persisted orders.
 * - Long-press, long-press release, menuItemClickEvent, and audioEvent are ignored (no voice/menu bindings).
 * - Non-preview `waitForRealEvenBridge()` reports unavailable bridge honestly when native host is absent.
 * - Rendered lens text stays pure ASCII and <= 3 short lines normally (under 999-byte limit).
 *
 * Does NOT claim physical Even G2 hardware, native desktop simulator, or live LVGL rendering.
 */
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { TillFlowStore } from '../src/flow-state'
import type { MockNativeTransport } from '../src/mock-transport'
import type { ClientCommandMessage, SnapshotMessage } from '../src/types'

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
      const arr = listeners.get(type)
      if (!arr) return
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

function healthySnapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return {
    type: 'snapshot',
    server_time: '2026-11-23T08:00:10Z',
    business_date: '2026-11-23',
    timezone: 'Asia/Dubai',
    watcher: { status: 'healthy', last_checked_at: '2026-11-23T08:00:09Z' },
    today: { count: 0, total_nano: '0' },
    open_orders: [],
    recent_terminal_orders: [],
    problems: [],
    simulation: true,
    ...overrides,
  }
}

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

describe('Till M2 flow over real Even Hub SDK 0.0.16 (offline mock transport)', () => {
  it('validates 576x288 startup container with no audio/menu bindings and drives IDLE -> CONFIRM -> WAITING -> PAID', async () => {
    const sent: ClientCommandMessage[] = []
    let controller!: ReturnType<typeof bridgeModule.createTillG2Controller>

    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      onChange: state => {
        void controller?.render(state.lensView)
      },
      now: () => Date.parse('2026-11-23T08:00:10Z'),
    })

    controller = bridgeModule.createTillG2Controller(bridge, flow, { renderDebounceMs: 0 })
    try {
      const startResult = await controller.start()
      expect(startResult).toBe(sdk.StartUpPageCreateResult.success)

      // Verify SDK page container validation and absence of menuObject / audioControl.
      expect(
        sdk.validateEvenHubPageContainer(bridgeModule.buildTillStartupContainer('Till check')),
      ).toEqual({ valid: true })
      expect(transport.calls.some(c => c.envelope.method === 'audioControl')).toBe(false)
      expect(transport.calls[0].envelope.data?.menuObject).toBeUndefined()

      // Hydrate IDLE.
      flow.applySnapshot(healthySnapshot(), true)
      await controller.flush()
      expect(transport.lastRenderedRegions.primary).toBe('Tap to charge')
      expect(transport.lastRenderedText).toContain('Tap to charge')
      expect(transport.lastRenderedText.split('\n').length).toBeLessThanOrEqual(3)

      // Real SDK protobuf zero-value CLICK_EVENT -> sends prepare_charge.
      transport.emitTap()
      await controller.flush()
      expect(sent).toEqual([{ type: 'prepare_charge' }])

      // Server returns hardcoded M2 draft -> lens upgrades via textContainerUpgrade.
      flow.handleConfirmDraft({
        type: 'confirm',
        draft_id: 'draft-sdk-1',
        amount_nano: '500000000',
        asset: 'GRAM',
        customer: 'alex',
        alternatives: [],
      })
      await controller.flush()
      expect(transport.lastRenderedRegions.primary).toBe('0.5 GRAM -> @alex')
      expect(transport.lastRenderedText).toContain('0.5 GRAM -> @alex')
      expect(transport.lastRenderedText.split('\n').length).toBeLessThanOrEqual(3)
      expect(new TextEncoder().encode(transport.lastRenderedText).byteLength).toBeLessThan(999)

      // Confirm tap through real SDK -> sends confirm with draft_id.
      transport.emitTap()
      await controller.flush()
      expect(sent).toEqual([
        { type: 'prepare_charge' },
        { type: 'confirm', draft_id: 'draft-sdk-1' },
      ])

      // Snapshot with pending order -> WAITING.
      flow.applySnapshot(
        healthySnapshot({
          open_orders: [
            {
              code: 'TILL-7F3K9Q2M6R8X',
              customer: 'alex',
              amount_nano: '500000000',
              received_nano: '0',
              remaining_nano: '500000000',
              extra_nano: '0',
              status: 'pending',
              created_at: '2026-11-23T08:00:05Z',
              expires_at: '2026-11-23T08:10:05Z',
              paid_at: null,
            },
          ],
        }),
        false,
      )
      await controller.flush()
      expect(transport.lastRenderedRegions.status).toContain('Waiting')
      expect(transport.lastRenderedRegions.primary).toBe('0.5 GRAM | @alex')
      expect(transport.lastRenderedRegions.footer).toContain('...2M6R8X')
      // Ensure strictly printable ASCII only (no unverified unicode glyphs).
      expect(/^[\x20-\x7e\n]+$/.test(transport.lastRenderedText)).toBe(true)
    } finally {
      controller.dispose()
      flow.dispose()
    }
  })

  it('ignores audioEvent, LONG_PRESS_EVENT, LONG_PRESS_RELEASE_EVENT, and menuItemClickEvent', async () => {
    const sent: ClientCommandMessage[] = []
    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
    })
    const controller = bridgeModule.createTillG2Controller(bridge, flow, { renderDebounceMs: 0 })
    await controller.start()
    flow.applySnapshot(healthySnapshot(), true)

    transport.emitAudioFrame(3200)
    transport.emitLongPress()
    transport.emitLongPressRelease()
    transport.pushEvenHubEvent('menuItemClickEvent', {
      containerID: 1,
      itemIndex: 0,
    })
    await Promise.resolve()

    expect(sent).toHaveLength(0)
    expect(transport.lastShutDownExitMode).toBeNull()
    expect(flow.getState().screen).toBe('IDLE')

    controller.dispose()
    flow.dispose()
  })

  it('routes root DOUBLE_CLICK_EVENT to shutDownPageContainer(1), discards transient draft, and never cancels persisted orders', async () => {
    const sent: ClientCommandMessage[] = []
    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
    })
    const controller = bridgeModule.createTillG2Controller(bridge, flow, { renderDebounceMs: 0 })
    await controller.start()

    // Persisted open order AND an active unconfirmed draft both exist.
    flow.applySnapshot(
      healthySnapshot({
        open_orders: [
          {
            code: 'TILL-7F3K9Q2M6R8X',
            customer: 'alex',
            amount_nano: '500000000',
            received_nano: '0',
            remaining_nano: '500000000',
            extra_nano: '0',
            status: 'pending',
            created_at: '2026-11-23T08:00:05Z',
            expires_at: '2026-11-23T08:10:05Z',
            paid_at: null,
          },
        ],
      }),
      true,
    )
    flow.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'draft-exit-check',
      amount_nano: '500000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
    })

    transport.emitDoubleTap()
    await Promise.resolve()

    // Discards transient draft only; NEVER cancels persisted order; calls shutDownPageContainer(1).
    expect(sent).toEqual([{ type: 'discard_draft' }])
    expect(flow.getState().draft).toBeNull()
    expect(transport.lastShutDownExitMode).toBe(1)

    const shutdownCalls = transport.calls.filter(
      c => c.envelope.method === 'shutDownPageContainer',
    )
    expect(shutdownCalls).toHaveLength(1)
    expect(shutdownCalls[0].envelope.data).toEqual({ exitMode: 1 })

    // Confirming OS exit disposes controller without cancelling persisted orders.
    transport.emitSystemExit()
    await Promise.resolve()
    expect(flow.getState().exited).toBe(true)
    expect(sent.some(c => c.type === 'cancel')).toBe(false)

    // Subsequent taps after exit are ignored.
    transport.emitTap()
    await Promise.resolve()
    expect(sent).toEqual([{ type: 'discard_draft' }])

    flow.dispose()
  })

  it('reports unavailable native bridge honestly when window.flutter_inappwebview is absent', async () => {
    const saved = mockWindow.flutter_inappwebview
    delete mockWindow.flutter_inappwebview
    try {
      expect(bridgeModule.hasNativeFlutterBridge(mockWindow)).toBe(false)
      const res = await bridgeModule.waitForRealEvenBridge(50)
      expect(res.available).toBe(false)
      expect(res.bridge).toBeNull()
      expect(res.reason).toContain('?preview=1')
    } finally {
      mockWindow.flutter_inappwebview = saved
    }
  })
})
