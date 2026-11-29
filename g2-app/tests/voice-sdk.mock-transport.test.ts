/**
 * OFFLINE / MOCK-TRANSPORT SDK VOICE INTEGRATION TESTS ONLY.
 *
 * Runs the REAL `@evenrealities/even_hub_sdk@0.0.16` `EvenAppBridge` over our explicitly
 * labelled `installMockNativeTransport` to verify M3 voice SDK integration:
 * - Gated native mic opens `audioControl(true, AudioInputSource.Glasses)` ONLY after `listening` ACK
 *   when verifiedFormatGate=true, liveBackendConfigured=true, and non-mock backend (`simulation:false`).
 * - `audioEvent.audioPcm` from `AudioInputSource.Glasses` streams raw binary PCM without falsely
 *   triggering `CLICK_EVENT` (protobuf zero-value omission trap); `AudioInputSource.Phone` is ignored.
 * - Mic ALWAYS stops via `audioControl(false)` on next tap, `processing`, `confirm`, voice error,
 *   disconnect, `SYSTEM_EXIT_EVENT`, and failed `audioControl(true)`.
 * - Root double-tap stops mic (`audioControl(false)`) and sends `discard_draft` BEFORE calling
 *   `shutDownPageContainer(1)` and NEVER cancels persisted backend orders.
 * - Default mock backend (`simulation:true`) and preview mode (`allowNativeAudioHooks:false`) refuse
 *   native capture with zero `audioControl` calls.
 * - Zero `menuObject`, `LONG_PRESS_EVENT`, `LONG_PRESS_RELEASE_EVENT`, or `menuItemClickEvent` bindings.
 *
 * Does NOT claim physical Even G2 microphone PCM cadence, native simulator, or vendor STT latency.
 */
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { TAIL_GRACE_MS } from '../src/assistant-contract'
import { TillFlowStore } from '../src/flow-state'
import type { MockNativeTransport } from '../src/mock-transport'
import {
  CANDIDATE_AUDIO_FORMAT,
  type ClientCommandMessage,
  type SnapshotMessage,
} from '../src/types'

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

function makeSnapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return {
    voice: { live_configured: overrides.simulation === false },
    type: 'snapshot',
    server_time: '2026-11-23T08:00:10Z',
    business_date: '2026-11-23',
    timezone: 'Asia/Dubai',
    simulation: false,
    seller_name: 'Cafe Till',
    today: { count: 0, total_nano: '0' },
    watcher: { status: 'healthy', last_checked_at: '2026-11-23T08:00:10Z' },
    open_orders: [],
    recent_terminal_orders: [],
    problems: [],
    ...overrides,
  }
}

function makeSpeechPcm(byteLength = 3200, sampleValue = 3000): Uint8Array {
  const bytes = new Uint8Array(byteLength)
  const view = new DataView(bytes.buffer)
  for (let i = 0; i < byteLength; i += 2) {
    view.setInt16(i, sampleValue, true)
  }
  return bytes
}

function getAudioControlCalls(t: MockNativeTransport): Array<{ isOpen: boolean; source?: string }> {
  return t.calls
    .filter(c => c.envelope.method === 'audioControl')
    .map(c => ({
      isOpen: Boolean(c.envelope.data?.isOpen),
      source: c.envelope.data?.source !== undefined ? String(c.envelope.data.source) : undefined,
    }))
}

async function flushMicrotasks(): Promise<void> {
  await Promise.resolve()
  await Promise.resolve()
  await Promise.resolve()
}

describe('Till M3 voice over real Even Hub SDK 0.0.16 (offline mock transport)', () => {
  beforeAll(async () => {
    const mockTransportModule = await import('../src/mock-transport')
    transport = mockTransportModule.installMockNativeTransport(mockWindow)
    sdk = await import('@evenrealities/even_hub_sdk')
    bridgeModule = await import('../src/sdk-bridge')
    bridge = await sdk.waitForEvenAppBridge()
  })

  beforeEach(() => {
    transport.reset()
  })

  it('opens audioControl(true, AudioInputSource.Glasses) after listening ACK, forwards Glasses audioPcm only, ignores phone/menu/long-press, and stops on next tap', async () => {
    const sent: ClientCommandMessage[] = []
    const sentPcm: Uint8Array[] = []
    let controller: ReturnType<typeof bridgeModule.createTillG2Controller> | null = null

    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      sendBinaryAudio: pcm => {
        sentPcm.push(new Uint8Array(pcm))
        return true
      },
      initialInputMode: 'voice_native',
      nativeVoiceGate: {
        verifiedFormatGate: true,
        liveBackendConfigured: true,
      },
      onChange: state => {
        void controller?.render(state.lensView)
      },
    })

    controller = bridgeModule.createTillG2Controller(bridge, flow, { renderDebounceMs: 0 })
    try {
      const startResult = await controller.start()
      expect(startResult).toBe(sdk.StartUpPageCreateResult.success)

      flow.applySnapshot(makeSnapshot({ simulation: false }), true)
      await controller.flush()

      // Tap 1: sends listen_start (simulation:false, no simulation_text); M8C (E-3): the gated mic
      // opens at Start so the first words are kept.
      transport.emitTap()
      await flushMicrotasks()
      await controller.flush()
      expect(sent).toEqual([
        {
          type: 'listen_start',
          simulation: false,
          audio_format: CANDIDATE_AUDIO_FORMAT,
        },
      ])
      expect(getAudioControlCalls(transport)).toEqual([{ isOpen: true, source: 'glasses' }])

      // Audio before the listening ACK is buffered (not sent) and MUST NOT trigger CLICK_EVENT
      transport.emitAudioFrame(makeSpeechPcm(3200), 'glasses')
      expect(sentPcm).toHaveLength(0)
      expect(sent).toHaveLength(1)

      // Server ACKs live listening -> the buffered frame is flushed; no second audioControl call
      flow.handleVoiceListening({ type: 'listening', voice_id: 'v-native-1', simulation: false })
      await flushMicrotasks()
      await controller.flush()
      expect(controller.micOpen).toBe(true)
      expect(getAudioControlCalls(transport)).toEqual([{ isOpen: true, source: 'glasses' }])
      expect(sentPcm).toHaveLength(1)

      // Glasses audioPcm forwards raw binary PCM and NEVER triggers CLICK_EVENT
      const glassesFrame = makeSpeechPcm(3200, 4200)
      transport.emitAudioFrame(glassesFrame, 'glasses')
      expect(sentPcm).toHaveLength(2)
      expect(sentPcm[1].byteLength).toBe(3200)
      expect(sent).toHaveLength(1) // no spurious listen_stop from audioEvent

      // Phone audioPcm MUST be ignored
      transport.emitAudioFrame(makeSpeechPcm(3200, 5000), 'phone')
      expect(sentPcm).toHaveLength(2)

      // Long-press / release / menuItemClick MUST be ignored during listening
      transport.emitLongPress()
      transport.emitLongPressRelease()
      transport.pushEvenHubEvent('menuItemClickEvent', { containerID: 1, itemIndex: 0 })
      expect(sent).toHaveLength(1)
      expect(controller.micOpen).toBe(true)

      // Tap 2 (M8C E-4): PROCESSING at once; frames still arriving in the 250 ms tail are sent;
      // then the mic closes FIRST via audioControl(false) and listen_stop is sent.
      transport.emitTap()
      await flushMicrotasks()
      expect(flow.getState().voice?.phase).toBe('stopping')
      expect(sent).toHaveLength(1)
      transport.emitAudioFrame(makeSpeechPcm(3200), 'glasses')
      expect(sentPcm).toHaveLength(3)
      await new Promise(resolve => setTimeout(resolve, TAIL_GRACE_MS + 30))
      await flushMicrotasks()
      await controller.flush()
      expect(controller.micOpen).toBe(false)
      expect(getAudioControlCalls(transport)).toEqual([
        { isOpen: true, source: 'glasses' },
        { isOpen: false, source: 'glasses' },
      ])
      expect(sent[1]).toEqual({ type: 'listen_stop' })

      // Late audio frame after stop is ignored
      transport.emitAudioFrame(makeSpeechPcm(3200), 'glasses')
      expect(sentPcm).toHaveLength(3)

      // Complete voice -> CONFIRM -> explicit M2 confirm
      flow.handleVoiceProcessing({ type: 'processing', voice_id: 'v-native-1' })
      flow.handleConfirmDraft({
        type: 'confirm',
        draft_id: 'draft-live-1',
        amount_nano: '12000000000',
        asset: 'GRAM',
        customer: 'alex',
        alternatives: [],
        voice_id: 'v-native-1',
        simulation: false,
      })
      await controller.flush()
      expect(controller.lastRenderedRegions?.primary).toBe('12 GRAM -> @alex')
      expect(controller.lastRenderedText).toContain('12 GRAM -> @alex')

      transport.emitTap()
      expect(sent[2]).toEqual({ type: 'confirm', draft_id: 'draft-live-1' })
    } finally {
      controller.dispose()
    }
  })

  it('stops active recording and sends discard_draft BEFORE shutDownPageContainer(1) on root double-tap', async () => {
    const sent: ClientCommandMessage[] = []
    let controller: ReturnType<typeof bridgeModule.createTillG2Controller> | null = null

    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      sendBinaryAudio: () => true,
      initialInputMode: 'voice_native',
      nativeVoiceGate: {
        verifiedFormatGate: true,
        liveBackendConfigured: true,
      },
      onChange: state => {
        void controller?.render(state.lensView)
      },
    })

    controller = bridgeModule.createTillG2Controller(bridge, flow, { renderDebounceMs: 0 })
    await controller.start()
    flow.applySnapshot(makeSnapshot({ simulation: false }), true)

    transport.emitTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-dtap', simulation: false })
    await flushMicrotasks()
    expect(controller.micOpen).toBe(true)

    transport.calls.length = 0
    transport.emitDoubleTap()
    await flushMicrotasks()

    expect(controller.micOpen).toBe(false)
    expect(flow.getState().voice).toBeNull()
    expect(sent).toEqual([
      {
        type: 'listen_start',
        simulation: false,
        audio_format: CANDIDATE_AUDIO_FORMAT,
      },
      { type: 'discard_draft' },
    ])

    // Exact call ordering: audioControl(false) MUST precede shutDownPageContainer(1)
    const audioCloseIdx = transport.calls.findIndex(
      c => c.envelope.method === 'audioControl' && c.envelope.data?.isOpen === false,
    )
    const shutdownIdx = transport.calls.findIndex(
      c => c.envelope.method === 'shutDownPageContainer' && c.envelope.data?.exitMode === 1,
    )
    expect(audioCloseIdx).toBeGreaterThanOrEqual(0)
    expect(shutdownIdx).toBeGreaterThan(audioCloseIdx)

    // No order-cancel command was ever emitted
    expect(sent.some(c => JSON.stringify(c).includes('cancel'))).toBe(false)

    controller.dispose()
  })

  it('stops native microphone cleanly on disconnect, voice error, SYSTEM_EXIT_EVENT, and failed audioControl(true)', async () => {
    const sent: ClientCommandMessage[] = []
    let exitReason: string | null = null
    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      sendBinaryAudio: () => true,
      initialInputMode: 'voice_native',
      nativeVoiceGate: {
        verifiedFormatGate: true,
        liveBackendConfigured: true,
      },
    })

    const controller = bridgeModule.createTillG2Controller(bridge, flow, {
      renderDebounceMs: 0,
      onExit: reason => {
        exitReason = reason
      },
    })
    await controller.start()
    flow.applySnapshot(makeSnapshot({ simulation: false }), true)

    // 1) Disconnect while recording stops mic immediately
    transport.emitTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-d1', simulation: false })
    await flushMicrotasks()
    expect(controller.micOpen).toBe(true)

    flow.handleDisconnected('ws drop')
    await flushMicrotasks()
    expect(controller.micOpen).toBe(false)
    const callsAfterDisconnect = getAudioControlCalls(transport)
    expect(callsAfterDisconnect[callsAfterDisconnect.length - 1].isOpen).toBe(false)

    // 2) Voice error stops mic immediately
    flow.applySnapshot(makeSnapshot({ simulation: false }), true)
    transport.emitTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-e1', simulation: false })
    await flushMicrotasks()
    expect(controller.micOpen).toBe(true)

    flow.handleServerError({
      type: 'error',
      stage: 'voice',
      voice_id: 'v-e1',
      message: 'STT unavailable',
    })
    await flushMicrotasks()
    expect(controller.micOpen).toBe(false)
    expect(flow.getState().screen).toBe('PROBLEM')
    transport.emitTap() // dismiss voice error

    // 3) audioControl(true) returning false aborts session safely and sends discard_draft
    transport.audioControlReturnValue = false
    transport.emitTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-fail-open', simulation: false })
    await flushMicrotasks()
    expect(controller.micOpen).toBe(false)
    expect(flow.getState().voice).toBeNull()
    expect(flow.getState().screen).toBe('PROBLEM')
    expect(sent[sent.length - 1]).toEqual({ type: 'discard_draft' })
    transport.emitTap() // dismiss voice error

    // 4) SYSTEM_EXIT_EVENT stops mic and invokes onExit
    transport.audioControlReturnValue = true
    transport.emitTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-exit', simulation: false })
    await flushMicrotasks()
    expect(controller.micOpen).toBe(true)

    transport.emitSystemExit()
    await flushMicrotasks()
    expect(controller.micOpen).toBe(false)
    expect(exitReason).toBe('SYSTEM_EXIT_EVENT')
    expect(flow.getState().exited).toBe(true)
  })

  it('refuses native capture on default mock backend or preview mode with zero audioControl calls', async () => {
    const sent: ClientCommandMessage[] = []
    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      initialInputMode: 'voice_native',
      nativeVoiceGate: {
        verifiedFormatGate: true,
        liveBackendConfigured: true,
      },
    })

    // Preview mode (`allowNativeAudioHooks: false`) -> cannot open native mic even if backend is live
    const previewController = bridgeModule.createTillG2Controller(bridge, flow, {
      renderDebounceMs: 0,
      allowNativeAudioHooks: false,
    })
    await previewController.start()
    flow.applySnapshot(makeSnapshot({ simulation: false }), true)
    transport.emitTap()
    await flushMicrotasks()
    expect(sent).toHaveLength(0)
    expect(getAudioControlCalls(transport)).toHaveLength(0)
    previewController.dispose()

    // Dismiss error, attach real controller, but connect to default mock backend (`simulation: true`)
    flow.handleTap()
    const nativeController = bridgeModule.createTillG2Controller(bridge, flow, {
      renderDebounceMs: 0,
      allowNativeAudioHooks: true,
    })
    await nativeController.start()
    flow.applySnapshot(makeSnapshot({ simulation: true }), true)
    transport.emitTap()
    await flushMicrotasks()
    expect(sent).toHaveLength(0)
    expect(getAudioControlCalls(transport)).toHaveLength(0)
    expect(flow.getState().screen).toBe('PROBLEM')
    expect(flow.getState().lensText).toContain('Mock backend refuses mic')
    nativeController.dispose()
  })
})
