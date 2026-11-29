/**
 * OFFLINE / MOCK-TRANSPORT TESTS ONLY (real `@evenrealities/even_hub_sdk@0.0.16` over the
 * labelled in-memory `flutter_inappwebview` mock). Does not claim simulator or G2 hardware.
 *
 * Proves for the M7B merchant navigator:
 * - native container text == companion mirror text == shared view model, on every screen;
 * - region line budgets (status 1 / primary 2 / footer 2; 28 / 34 chars) under stress data;
 * - the longest handle (32 chars) and 20 GRAM / 19.999999999 GRAM fit the confirm card exactly;
 * - long press, long-press release and menu events are no-ops while their gates are off;
 * - a confirm-card click is ignored until the card (with Send focus) has been delivered;
 * - an undeliverable confirm card is blocked (5C); double tap exits without confirm/cancel.
 */
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { renderCompanionMirror, type MirrorElement } from '../src/companion-mirror'
import { auditLensRegion } from '../src/lens-view-model'
import type { MerchantScreenId } from '../src/merchant-model'
import type { MockNativeTransport } from '../src/mock-transport'
import type { SnapshotMessage } from '../src/types'
import {
  GUARD_SCREENS,
  HANDLE_32,
  MERCHANT_ROUTE_SCREENS,
  T0,
  boot,
  click,
  confirmFrame,
  createHarness,
  down,
  driveTo,
  focusOf,
  iso,
  lockEditor,
  isFinancial,
  open,
  order,
  paidOrder,
  screenOf,
  snapshot,
  up,
  type Harness,
} from './m7b-helpers'

function installHeadlessWindow(): Record<string, unknown> {
  const listeners = new Map<string, Array<(ev: unknown) => void>>()
  const win: Record<string, unknown> = {
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
    setInterval: globalThis.setInterval.bind(globalThis),
    clearInterval: globalThis.clearInterval.bind(globalThis),
    addEventListener(type: string, fn: (ev: unknown) => void) {
      listeners.set(type, [...(listeners.get(type) ?? []), fn])
    },
    removeEventListener(type: string, fn: (ev: unknown) => void) {
      listeners.set(type, (listeners.get(type) ?? []).filter(existing => existing !== fn))
    },
    dispatchEvent(ev: { type: string }) {
      for (const fn of [...(listeners.get(ev.type) ?? [])]) fn(ev)
      return true
    },
  }
  ;(globalThis as Record<string, unknown>).window = win
  ;(globalThis as Record<string, unknown>).document = { readyState: 'complete', addEventListener() {} }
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

const settle = async (controller: { flush(): Promise<void> }): Promise<void> => {
  for (let i = 0; i < 4; i += 1) {
    await Promise.resolve()
    await controller.flush()
  }
}

async function nativeHarness(gates: { longPress?: boolean; menu?: boolean } = {}) {
  let controller: ReturnType<typeof bridgeModule.createTillG2Controller> | null = null
  const h = createHarness({
    gates: { longPress: gates.longPress === true, menu: gates.menu === true },
    onChange: state => {
      void controller?.render(state.lensView)
    },
  })
  controller = bridgeModule.createTillG2Controller(bridge, h.app, {
    renderDebounceMs: 0,
    enableLongPress: gates.longPress === true,
    enableMenuEvents: gates.menu === true,
  })
  const result = await controller.start()
  expect(result).toBe(sdk.StartUpPageCreateResult.success)
  return { h, controller }
}

function fakeElement(): MirrorElement & { classes: Set<string> } {
  const classes = new Set<string>()
  return {
    textContent: null,
    classes,
    classList: {
      toggle(token: string, force?: boolean) {
        const on = force ?? !classes.has(token)
        if (on) classes.add(token)
        else classes.delete(token)
        return on
      },
    },
  }
}

describe('M7B native / companion parity over the real SDK', () => {
  const screens: readonly MerchantScreenId[] = [...GUARD_SCREENS, ...MERCHANT_ROUTE_SCREENS]
  for (const screen of screens) {
    it(`${screen}: native containers == companion mirror == shared view model`, async () => {
      const { h, controller } = await nativeHarness()
      driveTo(h, screen)
      await settle(controller)
      const view = h.app.getState().lensView
      expect(view.merchantScreen).toBe(screen)

      const mirror = { status: fakeElement(), primary: fakeElement(), footer: fakeElement() }
      renderCompanionMirror(mirror, view, { fallbackActive: controller.styleFallbackActive })

      expect(transport.lastRenderedRegions).toEqual(view.regions)
      expect(controller.lastRenderedRegions).toEqual(view.regions)
      expect({
        status: mirror.status.textContent,
        primary: mirror.primary.textContent,
        footer: mirror.footer.textContent,
      }).toEqual(transport.lastRenderedRegions)

      const card = screen === 'CONFIRM_CHARGE' || screen === 'CONFIRM_BLOCKED' || screen === 'CANCEL_CONFIRM'
      expect(transport.containers.get(2)?.borderWidth ?? 0).toBe(card ? 1 : 0)
      expect(mirror.primary.classes.has('confirm-card')).toBe(card)
      expect(view.budgetViolations).toEqual([])
      controller.dispose()
    })
  }
})

describe('M7B lens budgets under stress data (28 / 34 chars, 1 / 2 / 2 lines)', () => {
  const stress: SnapshotMessage = snapshot({
    today: { count: 1234, total_nano: '987654321987654321' },
    open_orders: [
      order('TILL-AAAAAA123456', {
        customer: HANDLE_32,
        status: 'underpaid',
        amount_nano: '19999999999',
        received_nano: '9999999999',
        remaining_nano: '10000000000',
        created_at: iso(T0),
      }),
      order('TILL-BBBBBB123456', { customer: HANDLE_32, amount_nano: '20000000000', remaining_nano: '20000000000' }),
      ...Array.from({ length: 11 }, (_, i) => order(`TILL-C${String(i).padStart(11, '0')}`)),
    ],
    recent_terminal_orders: Array.from({ length: 110 }, (_, i) =>
      paidOrder(`TILL-P${String(i).padStart(11, '0')}`, { customer: HANDLE_32, amount_nano: '19999999999' }),
    ),
    problems: [{ kind: 'late', amount_nano: '19999999999', code: 'TILL-AAAAAA123456' }],
    customers: [{ customer_id: 9, username: HANDLE_32 }],
  })

  function exploreAll(h: Harness): void {
    // Visit every row of every reachable screen and check every rendered frame.
    const check = (): void => {
      const view = h.app.getState().lensView
      expect(view.budgetViolations, `${view.merchantScreen}: ${view.combinedText}`).toEqual([])
      expect(auditLensRegion('status', view.lines.status)).toEqual([])
      expect(auditLensRegion('primary', view.lines.primary)).toEqual([])
      expect(auditLensRegion('footer', view.lines.footer)).toEqual([])
      expect(view.lines.status.length).toBeLessThanOrEqual(1)
      expect(view.lines.primary.length).toBeLessThanOrEqual(2)
      expect(view.lines.footer.length).toBeLessThanOrEqual(2)
    }
    const visitRows = (): void => {
      const n = h.app.getState().lensView.rowIds.length
      for (let i = 0; i < n; i += 1) {
        check()
        down(h)
      }
    }
    for (const row of ['new', 'queue', 'history', 'summary', 'status', 'voice']) {
      open(h, row)
      visitRows()
      if (row === 'new') {
        open(h, 'customer')
        visitRows()
        open(h, 'back')
        open(h, 'amount')
        visitRows()
        open(h, 'custom')
        // M7D: every editor stage, across the whole range in both directions, then locked.
        for (let stage = 0; stage < 3; stage += 1) {
          for (let i = 0; i < 25; i += 1) {
            check()
            h.app.handleScroll(stage === 1 ? 1 : -1)
          }
          check()
          click(h)
        }
        visitRows()
        open(h, 'back')
        open(h, 'back')
      }
      if (row === 'queue') {
        for (let i = 0; i < 14; i += 1) {
          open(h, 'next')
          check()
        }
        open(h, 'cancel')
        visitRows()
        open(h, 'keep')
        open(h, 'inspect')
        visitRows()
        open(h, 'page')
        visitRows()
        open(h, 'list')
      }
      if (row === 'history') {
        for (let f = 0; f < 3; f += 1) {
          visitRows()
          open(h, 'filter')
        }
        open(h, 'home')
        continue
      }
      if (screenOf(h) !== 'HOME_DASHBOARD') open(h, 'home')
    }
  }

  it('every frame of every screen and row stays within region budgets with zero violations', () => {
    const h = createHarness()
    boot(h, stress)
    exploreAll(h)
  })

  it('confirm card: 32-char handle and 20 GRAM fit exactly, untruncated, with Send available', () => {
    const h = createHarness()
    boot(h, snapshot())
    open(h, 'new')
    open(h, 'amount')
    open(h, 'custom')
    for (let i = 0; i < 40; i += 1) h.app.handleScroll(-1)
    lockEditor(h)
    click(h) // [Use 20 GRAM]
    expect(h.app.getState().nav.selection.amountNano).toBe('20000000000')
    click(h) // prepare
    h.app.handleConfirmDraft(confirmFrame('d-max', { amount_nano: '20000000000', customer: HANDLE_32 }))
    const view = h.app.getState().lensView
    expect(view.merchantScreen).toBe('CONFIRM_CHARGE')
    expect(view.lines.primary).toEqual([
      { text: '20 GRAM', kind: 'normal' },
      { text: `@${HANDLE_32}`, kind: 'handle' },
    ])
    expect(`@${HANDLE_32}`).toHaveLength(33)
    expect(view.budgetViolations).toEqual([])
    down(h)
    expect(h.app.getState().lensView.sendAvailable).toBe(true)
  })

  it('confirm card: 19.999999999 GRAM (repeat charge) fits exactly; over-limit or 33-char handles block Send', () => {
    const h = createHarness()
    boot(h, snapshot({ recent_terminal_orders: [paidOrder('TILL-MAXAMOUNT0001', { customer: HANDLE_32, amount_nano: '19999999999' })] }))
    open(h, 'history')
    click(h)
    open(h, 'repeat')
    click(h)
    h.app.handleConfirmDraft(confirmFrame('d-999', { amount_nano: '19999999999', customer: HANDLE_32 }))
    let view = h.app.getState().lensView
    expect(view.regions.primary).toBe(`19.999999999 GRAM\n@${HANDLE_32}`)
    down(h)
    expect(h.app.getState().lensView.sendAvailable).toBe(true)

    // A 33-char username cannot render unambiguously: blocked, never truncated.
    const h2 = createHarness()
    boot(h2, snapshot())
    open(h2, 'new')
    click(h2)
    h2.app.handleConfirmDraft(confirmFrame('d-long', { customer: `${HANDLE_32}x` }))
    view = h2.app.getState().lensView
    expect(view.merchantScreen).toBe('CONFIRM_BLOCKED')
    expect(view.combinedText).not.toContain(HANDLE_32.slice(0, 20))
    expect(view.rowIds).not.toContain('send')

    const h3 = createHarness()
    boot(h3, snapshot())
    open(h3, 'new')
    click(h3)
    h3.app.handleConfirmDraft(confirmFrame('d-over', { amount_nano: '20000000001' }))
    expect(h3.app.getState().lensView.regions.primary.split('\n')[0]).toBe('AMOUNT OVER 20 GRAM')
  })
})

describe('M7B gated native events', () => {
  it('long press, long-press release and menu clicks are ignored entirely while gates are off', async () => {
    const { h, controller } = await nativeHarness()
    for (const screen of ['NEW_CHARGE_HUB', 'CONFIRM_CHARGE', 'CANCEL_CONFIRM'] as const) {
      transport.reset()
      const fresh = await nativeHarness()
      driveTo(fresh.h, screen)
      await settle(fresh.controller)
      fresh.h.sent.length = 0
      const before = fresh.h.app.getState()
      transport.emitLongPress()
      transport.emitLongPressRelease()
      transport.pushEvenHubEvent('menuItemClickEvent', { itemID: 1 })
      transport.pushEvenHubEvent('menuItemClickEvent', { itemID: 4 })
      await settle(fresh.controller)
      const after = fresh.h.app.getState()
      expect(after.merchantScreen).toBe(before.merchantScreen)
      expect(after.lensView.focusedRowId).toBe(before.lensView.focusedRowId)
      expect(after.lensView.regions).toEqual(before.lensView.regions)
      expect(fresh.h.sent).toEqual([])
      expect(transport.lastShutDownExitMode).toBeNull()
      fresh.controller.dispose()
    }
    controller.dispose()
    void h
  })

  it('when a gate is explicitly enabled: long press is a safe Back, release stays a no-op, menu never acts on cards', async () => {
    const { h, controller } = await nativeHarness({ longPress: true, menu: true })
    driveTo(h, 'CONFIRM_CHARGE')
    await settle(controller)
    h.sent.length = 0
    down(h)
    transport.emitLongPressRelease()
    await settle(controller)
    expect(screenOf(h)).toBe('CONFIRM_CHARGE')
    transport.pushEvenHubEvent('menuItemClickEvent', { itemID: 1 })
    await settle(controller)
    expect(screenOf(h)).toBe('CONFIRM_CHARGE')
    transport.emitLongPress()
    await settle(controller)
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.sent).toEqual([{ type: 'discard_draft' }])
    transport.pushEvenHubEvent('menuItemClickEvent', { itemID: 4 })
    await settle(controller)
    expect(screenOf(h)).toBe('HISTORY_LIST')
    expect(h.sent.some(isFinancial)).toBe(false)
    controller.dispose()
  })
})

describe('M7B native confirm delivery guard', () => {
  it('ignores a click on the card until [Send Request] focus has been delivered; CLICK with omitted eventType still works', async () => {
    const { h, controller } = await nativeHarness()
    driveTo(h, 'CONFIRM_CHARGE')
    await settle(controller)
    h.sent.length = 0

    let release!: () => void
    const gate = new Promise<void>(resolve => {
      release = resolve
    })
    transport.upgradeHandler = async () => {
      await gate
      return true
    }
    transport.emitScrollDown()
    await Promise.resolve()
    expect(focusOf(h)).toBe('send')
    transport.emitTap() // footer with Send focus not delivered yet
    await Promise.resolve()
    expect(h.sent).toEqual([])

    release()
    transport.upgradeHandler = null
    await settle(controller)
    transport.emitTap() // protobuf zero-value CLICK (eventType omitted)
    await settle(controller)
    expect(h.sent).toEqual([{ type: 'confirm', draft_id: expect.any(String) }])
    controller.dispose()
  })

  it('a confirm card that cannot be delivered after bounded retries is blocked (5C)', async () => {
    let controller: ReturnType<typeof bridgeModule.createTillG2Controller> | null = null
    const h = createHarness({
      onChange: state => {
        void controller?.render(state.lensView)
      },
    })
    controller = bridgeModule.createTillG2Controller(bridge, h.app, {
      renderDebounceMs: 0,
      retryDelayMs: 0,
      maxRetryAttempts: 1,
    })
    await controller.start()
    boot(h)
    open(h, 'new')
    click(h)
    await settle(controller)
    transport.rebuildReturnValue = false
    transport.upgradeHandler = () => false
    h.app.handleConfirmDraft(confirmFrame('d-undeliverable'))
    for (let i = 0; i < 10 && screenOf(h) !== 'CONFIRM_BLOCKED'; i += 1) {
      await new Promise(resolve => setTimeout(resolve, 2))
      await settle(controller)
    }
    expect(screenOf(h)).toBe('CONFIRM_BLOCKED')
    expect(h.app.getState().lensView.regions.primary.split('\n')[0]).toBe('DISPLAY NOT CONFIRMED')
    expect(h.sent.some(c => c.type === 'confirm')).toBe(false)
    controller.dispose()
  })

  it('double tap on the confirm card: discard_draft, shutDownPageContainer(1), never confirm/cancel', async () => {
    const { h, controller } = await nativeHarness()
    driveTo(h, 'CONFIRM_CHARGE')
    await settle(controller)
    down(h)
    await settle(controller)
    h.sent.length = 0
    transport.emitDoubleTap()
    await Promise.resolve()
    expect(h.sent).toEqual([{ type: 'discard_draft' }])
    expect(transport.lastShutDownExitMode).toBe(1)
    transport.emitTap()
    await settle(controller)
    expect(h.sent.some(isFinancial)).toBe(false)
    controller.dispose()
  })
})

describe('M7D custom-amount editor: native containers == companion mirror in every editor state', () => {
  const editorStates: ReadonlyArray<[string, (h: Harness) => void]> = [
    ['coarse', () => {}],
    ['whole', h => click(h)],
    ['tenths', h => { click(h); click(h); up(h) }],
    ['at max', h => { for (let i = 0; i < 5; i += 1) up(h) }],
    ['at min', h => { click(h); for (let i = 0; i < 3; i += 1) h.app.handleScroll(1) }],
    ['locked', h => { up(h); lockEditor(h) }],
    ['locked, Edit Again focused', h => { lockEditor(h); down(h) }],
  ]
  for (const backend of ['pre-M7C', 'capable'] as const) {
    for (const [name, setup] of editorStates) {
      it(`${backend} / ${name}`, async () => {
        const { h, controller } = await nativeHarness()
        boot(
          h,
          backend === 'capable'
            ? snapshot({ capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order'], customers: [{ customer_id: 1001, username: 'alex' }] })
            : snapshot(),
        )
        open(h, 'new')
        open(h, 'amount')
        open(h, 'custom')
        setup(h)
        await settle(controller)
        const view = h.app.getState().lensView
        expect(view.merchantScreen).toBe('AMOUNT_CUSTOM')
        const mirror = { status: fakeElement(), primary: fakeElement(), footer: fakeElement() }
        renderCompanionMirror(mirror, view, { fallbackActive: controller.styleFallbackActive })
        expect(transport.lastRenderedRegions).toEqual(view.regions)
        expect({
          status: mirror.status.textContent,
          primary: mirror.primary.textContent,
          footer: mirror.footer.textContent,
        }).toEqual(transport.lastRenderedRegions)
        expect(view.budgetViolations).toEqual([])
        expect(h.sent.filter(isFinancial)).toEqual([])
        controller.dispose()
      })
    }
  }
})
