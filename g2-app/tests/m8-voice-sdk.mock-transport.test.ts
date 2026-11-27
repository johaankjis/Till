/**
 * M8 mic gate over the REAL `@evenrealities/even_hub_sdk@0.0.16` bridge (offline mock transport,
 * NOT the simulator and NOT G2 hardware), driven through the merchant navigator:
 * - `audioControl(true)` is never called unless every gate holds (kit flag, `voice_proposal`,
 *   `live_configured`, native bridge) and only after the server `listening` ACK;
 * - a wrong first frame size stops capture (`audioControl(false)`) with "Mic format error";
 * - double-tap closes the mic first, then `shutDownPageContainer(1)`; never navigation, never
 *   `prepare_charge` / `confirm`; the Phone source is ignored.
 */
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { MerchantApp } from '../src/merchant-nav'
import type { MockNativeTransport } from '../src/mock-transport'
import type { ClientCommandMessage, SnapshotMessage } from '../src/types'
import { frame3200, preM8Snapshot, voiceSnapshot } from './m8-helpers'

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
      listeners.set(type, (listeners.get(type) ?? []).filter(f => f !== fn))
    },
    dispatchEvent(ev: { type: string }) {
      for (const fn of [...(listeners.get(ev.type) ?? [])]) fn(ev)
      return true
    },
  }
  ;(globalThis as Record<string, unknown>).window = win
  ;(globalThis as Record<string, unknown>).document = { readyState: 'complete', addEventListener() {} }
  ;(globalThis as Record<string, unknown>).CustomEvent = class {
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

const audioCalls = () =>
  transport.calls
    .filter(c => c.envelope.method === 'audioControl')
    .map(c => ({ isOpen: Boolean(c.envelope.data?.isOpen), source: c.envelope.data?.source }))

async function settle(controller: { flush(): Promise<void> }): Promise<void> {
  for (let i = 0; i < 4; i += 1) {
    await Promise.resolve()
    await controller.flush()
  }
}

async function setup(snap: SnapshotMessage, kitFlag: boolean) {
  const sent: ClientCommandMessage[] = []
  const pcm: Uint8Array[] = []
  let controller: ReturnType<typeof bridgeModule.createTillG2Controller> | null = null
  const app = new MerchantApp({
    sendCommand: cmd => {
      sent.push(cmd)
      return true
    },
    sendBinaryAudio: frame => {
      pcm.push(frame)
      return true
    },
    nativeVoiceGate: { verifiedFormatGate: kitFlag, liveBackendConfigured: kitFlag },
    onChange: state => {
      void controller?.render(state.lensView)
    },
  })
  controller = bridgeModule.createTillG2Controller(bridge, app, { renderDebounceMs: 0 })
  expect(await controller.start()).toBe(sdk.StartUpPageCreateResult.success)
  app.setConnecting()
  app.setAuthenticating()
  app.applySnapshot(snap, true)
  await settle(controller)
  // Home -> Down x5 -> [Voice Charge] -> Click (real SDK events).
  for (let i = 0; i < 5; i += 1) transport.emitScrollDown()
  transport.emitTap()
  await settle(controller)
  expect(app.getState().merchantScreen).toBe('VOICE_CHARGE')
  return { app, controller, sent, pcm }
}

const financial = (sent: ClientCommandMessage[]) => sent.filter(c => c.type === 'prepare_charge' || c.type === 'confirm')

describe('M8 voice mic gate over the real SDK (offline mock transport)', () => {
  beforeAll(async () => {
    const mod = await import('../src/mock-transport')
    transport = mod.installMockNativeTransport(mockWindow)
    sdk = await import('@evenrealities/even_hub_sdk')
    bridgeModule = await import('../src/sdk-bridge')
    bridge = await sdk.waitForEvenAppBridge()
  })

  beforeEach(() => transport.reset())

  for (const [label, snap, kit] of [
    ['no ?voice=sim kit flag', voiceSnapshot(), false],
    ['pre-M8 backend (no voice_proposal)', preM8Snapshot(), true],
    ['live voice not configured', voiceSnapshot({ voice: { live_configured: false } }), true],
  ] as const) {
    it(`${label}: Voice not configured and audioControl is never called`, async () => {
      const { app, controller, sent } = await setup(snap, kit)
      expect(app.getState().lensView.regions.primary.split('\n')[0]).toBe('Voice not configured')
      expect(transport.containers.get(2)?.content ?? app.getState().lensView.regions.primary).toContain('Voice not configured')
      // Gestures, a forged ACK and audio frames cannot open the mic.
      transport.emitScrollDown()
      transport.emitScrollUp()
      app.handleVoiceListening({ type: 'listening', voice_id: 'forged', simulation: false })
      transport.emitAudioFrame(frame3200(true), 'glasses')
      await settle(controller)
      expect(audioCalls()).toEqual([])
      expect(sent.some(c => c.type === 'listen_start')).toBe(false)
      controller.dispose()
    })
  }

  it('all gates: mic opens only after the ACK; a wrong first frame stops capture with "Mic format error"', async () => {
    const { app, controller, sent, pcm } = await setup(voiceSnapshot(), true)
    transport.emitTap() // [Start Listening]
    await settle(controller)
    expect(sent.at(-1)).toMatchObject({ type: 'listen_start', simulation: false })
    expect(audioCalls()).toEqual([])
    app.handleVoiceListening({ type: 'listening', voice_id: 'v1', simulation: false })
    await settle(controller)
    expect(audioCalls()).toEqual([{ isOpen: true, source: 'glasses' }])
    expect(controller.micOpen).toBe(true)
    transport.emitAudioFrame(frame3200(true), 'phone') // Phone source is ignored
    expect(pcm).toHaveLength(0)
    transport.emitAudioFrame(frame3200(true), 'glasses')
    expect(pcm).toHaveLength(1)
    transport.emitAudioFrame(new Uint8Array(4096), 'glasses') // not 3200 B within the first frames
    await settle(controller)
    expect(audioCalls().at(-1)?.isOpen).toBe(false)
    expect(pcm).toHaveLength(1)
    expect(sent.at(-1)).toEqual({ type: 'discard_draft' })
    expect(app.getState().lensView.regions.primary.split('\n')[0]).toBe('Mic format error')
    expect(financial(sent)).toEqual([])
    controller.dispose()
  })

  it('double-tap while listening closes the mic first, then shutDownPageContainer(1); nothing financial', async () => {
    const { app, controller, sent } = await setup(voiceSnapshot(), true)
    transport.emitTap()
    app.handleVoiceListening({ type: 'listening', voice_id: 'v1', simulation: false })
    await settle(controller)
    expect(controller.micOpen).toBe(true)
    transport.emitDoubleTap()
    await settle(controller)
    const closeIdx = transport.calls.findIndex(c => c.envelope.method === 'audioControl' && c.envelope.data?.isOpen === false)
    const exitIdx = transport.calls.findIndex(
      c => c.envelope.method === 'shutDownPageContainer' && c.envelope.data?.exitMode === 1,
    )
    expect(closeIdx).toBeGreaterThanOrEqual(0)
    expect(exitIdx).toBeGreaterThan(closeIdx)
    expect(sent.at(-1)).toEqual({ type: 'discard_draft' })
    expect(app.getState().nav.route).toBe('VOICE_CHARGE') // never navigation
    expect(app.getState().flow.voice).toBeNull()
    expect(financial(sent)).toEqual([])
    controller.dispose()
  })

  it('M8B: voice_navigate over the real SDK updates native text containers, preserves hub selection, and emits zero order-mutating messages', async () => {
    const m8bSnap = voiceSnapshot({
      capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order', 'voice_proposal', 'voice_navigate'],
      voice: { live_configured: true, stack: 'hybrid', endpoint_ms: 500 },
    })
    const { app, controller, sent } = await setup(m8bSnap, true)
    transport.emitTap() // [Start Listening]
    app.handleVoiceListening({ type: 'listening', voice_id: 'v-nav-sdk', simulation: false })
    await settle(controller)
    expect(controller.micOpen).toBe(true)

    transport.emitTap() // [Stop Listening]
    app.handleVoiceProcessing({ type: 'processing', voice_id: 'v-nav-sdk' })
    await settle(controller)
    expect(controller.micOpen).toBe(false)

    const sentCountBefore = sent.length
    app.handleVoiceNavigate({
      type: 'voice_navigate',
      voice_id: 'v-nav-sdk',
      transcript: "show today's sales",
      target: 'TODAY',
      simulation: false,
    })
    await settle(controller)

    expect(app.getState().merchantScreen).toBe('DAILY_SUMMARY')
    expect(transport.lastRenderedRegions.footer).toContain('VOICE -> TODAY')
    expect(sent.length).toBe(sentCountBefore)
    expect(sent.some(c => c.type === 'prepare_charge' || c.type === 'confirm' || c.type === 'cancel')).toBe(false)
    controller.dispose()
  })

  it('M8B: ?preview=1 simulated navigation over the browser mock transport emits voice_navigate for all 6 table phrases without a backend', async () => {
    const m8bSnap = voiceSnapshot({
      capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order', 'voice_proposal', 'voice_navigate'],
      voice: { live_configured: false, stack: 'offline', endpoint_ms: 500 },
    })
    const { app, controller, sent } = await setup(m8bSnap, false)
    const table: Array<[string, string, string]> = [
      ['go home', 'HOME_DASHBOARD', 'SIM VOICE -> HOME'],
      ["show today's sales", 'DAILY_SUMMARY', 'SIM VOICE -> TODAY'],
      ['show pending payments', 'ACTIVE_ORDER_QUEUE', 'SIM VOICE -> PENDING'],
      ['show payment history', 'HISTORY_LIST', 'SIM VOICE -> HISTORY'],
      ['show my customers', 'CUSTOMER_SELECT', 'SIM VOICE -> CUSTOMERS'],
      ['show system status', 'SETTINGS_STATUS', 'SIM VOICE -> STATUS'],
    ]
    for (const [phrase, expectedScreen, expectedAck] of table) {
      const r = app.startSimulatedVoice(phrase, { allowOfflineMockNavigation: true })
      await settle(controller)
      expect(r).toEqual({ started: true, reason: 'ok' })
      expect(app.getState().merchantScreen).toBe(expectedScreen)
      expect(transport.lastRenderedRegions.footer).toContain(expectedAck)
    }
    expect(audioCalls()).toEqual([])
    expect(sent).toEqual([])
    controller.dispose()
  })
})

