/**
 * OFFLINE / MOCK-TRANSPORT TESTS ONLY
 *
 * These tests exercise the real `@evenrealities/even_hub_sdk@0.0.16` `EvenAppBridge`
 * runtime over a mocked `window.flutter_inappwebview.callHandler('evenAppMessage', ...)`
 * and `window._listenEvenAppMessage(...)` transport.
 *
 * They verify SDK serialization, protobuf zero-value event routing, audio payload
 * decoding, and probe state transitions. They do NOT prove real simulator rendering,
 * LVGL glyph availability, BLE latency, or physical G2 microphone hardware behavior.
 */
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'

interface RecordedBridgeCall {
  handlerName: string
  envelope: {
    type: string
    method: string
    data?: Record<string, unknown>
  }
}

interface MockHostTransport {
  calls: RecordedBridgeCall[]
  startupReturnCode: number
  pushEvenHubEvent(type: string, jsonData: Record<string, unknown>): void
  reset(): void
}

function installMockEvenAppWindow(): MockHostTransport {
  const listeners = new Map<string, Array<(ev: unknown) => void>>()
  const calls: RecordedBridgeCall[] = []
  const transport: MockHostTransport = {
    calls,
    startupReturnCode: 0,
    pushEvenHubEvent(type, jsonData) {
      const listenFn = (globalThis.window as unknown as Record<string, unknown>)
        ._listenEvenAppMessage as ((msg: unknown) => void) | undefined
      if (typeof listenFn !== 'function') {
        throw new Error('EvenAppBridge did not register window._listenEvenAppMessage')
      }
      listenFn({
        type: 'listen_even_app_data',
        method: 'evenHubEvent',
        data: { type, jsonData },
      })
    },
    reset() {
      calls.length = 0
      transport.startupReturnCode = 0
    },
  }

  const mockWindow = {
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
    flutter_inappwebview: {
      async callHandler(handlerName: string, rawPayload: string) {
        const envelope = JSON.parse(rawPayload) as RecordedBridgeCall['envelope']
        calls.push({ handlerName, envelope })
        if (envelope.method === 'createStartUpPageContainer') {
          return transport.startupReturnCode
        }
        return true
      },
    },
  }

  ;(globalThis as Record<string, unknown>).window = mockWindow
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

  return transport
}

const mockTransport = installMockEvenAppWindow()

let sdk: typeof import('@evenrealities/even_hub_sdk')
let probeModule: typeof import('../src/probe')
let bridge: Awaited<ReturnType<typeof sdk.waitForEvenAppBridge>>

beforeAll(async () => {
  sdk = await import('@evenrealities/even_hub_sdk')
  probeModule = await import('../src/probe')
  bridge = await sdk.waitForEvenAppBridge()
})

beforeEach(() => {
  mockTransport.reset()
})

describe('Even Hub SDK 0.0.16 probe (offline mock transport)', () => {
  it('creates a valid 576x288 startup text container through the real EvenAppBridge wire protocol', async () => {
    const probe = probeModule.createG2Probe(bridge)
    const result = await probe.start()
    probe.dispose()

    expect(result).toBe(sdk.StartUpPageCreateResult.success)
    expect(mockTransport.calls).toHaveLength(1)
    expect(mockTransport.calls[0].handlerName).toBe('evenAppMessage')
    expect(mockTransport.calls[0].envelope.type).toBe('call_even_app_method')
    expect(mockTransport.calls[0].envelope.method).toBe('createStartUpPageContainer')

    const payload = mockTransport.calls[0].envelope.data as {
      containerTotalNum: number
      textObject: Array<Record<string, unknown>>
    }
    expect(payload.containerTotalNum).toBe(1)
    expect(payload.textObject).toHaveLength(1)
    expect(payload.textObject[0]).toMatchObject({
      xPosition: 0,
      yPosition: 0,
      width: 576,
      height: 288,
      containerID: 1,
      containerName: 'main',
      isEventCapture: 1,
    })

    const validation = sdk.validateEvenHubPageContainer(
      probeModule.buildProbeStartupContainer('Probe check'),
    )
    expect(validation).toEqual({ valid: true })
  })

  it('handles protobuf zero-value CLICK_EVENT omission (undefined eventType inside sysEvent) and renders via textContainerUpgrade', async () => {
    const probe = probeModule.createG2Probe(bridge)
    await probe.start()

    // Protobuf omits enum value 0 (`CLICK_EVENT`) on the wire.
    mockTransport.pushEvenHubEvent('sysEvent', {
      eventSource: sdk.EventSourceType.TOUCH_EVENT_FROM_GLASSES_R,
    })

    await Promise.resolve()
    probe.dispose()

    expect(probe.state.tapCount).toBe(1)
    expect(probe.state.lastEventLabel).toBe('CLICK_EVENT')

    const upgradeCalls = mockTransport.calls.filter(
      c => c.envelope.method === 'textContainerUpgrade',
    )
    expect(upgradeCalls).toHaveLength(1)
    expect(upgradeCalls[0].envelope.data).toMatchObject({
      containerID: 1,
      containerName: 'main',
    })
    expect(String(upgradeCalls[0].envelope.data?.content)).toContain('Taps: 1')
  })

  it('handles scroll gestures via textEvent without firing the tap handler', async () => {
    const probe = probeModule.createG2Probe(bridge)
    await probe.start()

    mockTransport.pushEvenHubEvent('textEvent', {
      containerID: 1,
      containerName: 'main',
      eventType: sdk.OsEventTypeList.SCROLL_BOTTOM_EVENT,
    })
    mockTransport.pushEvenHubEvent('textEvent', {
      containerID: 1,
      containerName: 'main',
      eventType: sdk.OsEventTypeList.SCROLL_TOP_EVENT,
    })

    await Promise.resolve()
    probe.dispose()

    expect(probe.state.tapCount).toBe(0)
    expect(probe.state.scrollCount).toBe(2)
    expect(probe.state.pageIndex).toBe(0)
    expect(
      mockTransport.calls.filter(c => c.envelope.method === 'textContainerUpgrade'),
    ).toHaveLength(2)
  })

  it('routes DOUBLE_CLICK_EVENT to shutDownPageContainer(1) before CLICK_EVENT', async () => {
    const probe = probeModule.createG2Probe(bridge)
    await probe.start()

    mockTransport.pushEvenHubEvent('sysEvent', {
      eventType: sdk.OsEventTypeList.DOUBLE_CLICK_EVENT,
      eventSource: sdk.EventSourceType.TOUCH_EVENT_FROM_GLASSES_R,
    })

    await Promise.resolve()
    probe.dispose()

    expect(probe.state.tapCount).toBe(0)
    const shutdownCalls = mockTransport.calls.filter(
      c => c.envelope.method === 'shutDownPageContainer',
    )
    expect(shutdownCalls).toHaveLength(1)
    expect(shutdownCalls[0].envelope.data).toEqual({ exitMode: 1 })
  })

  it('decodes audioEvent PCM frames via real SDK AudioEvent without falsely firing CLICK_EVENT', async () => {
    const probe = probeModule.createG2Probe(bridge)
    await probe.start()

    // 3200 bytes = 100 ms of 16 kHz, 16-bit signed LE, mono PCM (simulator documented chunk size)
    const sampleChunk = new Array<number>(3200).fill(0)
    sampleChunk[0] = 0x34
    sampleChunk[1] = 0x12

    mockTransport.pushEvenHubEvent('audioEvent', {
      audioPcm: sampleChunk,
      source: 'glasses',
      direction: 0,
      speakerRole: 'self',
    })

    // Also verify base64 string transport path documented in SDK AudioEventPayload
    const b64Chunk = btoa(String.fromCharCode(0x01, 0x02, 0x03, 0x04))
    mockTransport.pushEvenHubEvent('audioEvent', {
      audioPcm: b64Chunk,
      source: 'glasses',
    })

    await Promise.resolve()
    probe.dispose()

    // Critical protobuf-trap regression check: audio frames must NEVER increment tapCount
    expect(probe.state.tapCount).toBe(0)
    expect(probe.state.audio.framesReceived).toBe(2)
    expect(probe.state.audio.maxByteLength).toBe(3200)
    expect(probe.state.audio.minByteLength).toBe(4)
    expect(probe.state.audio.lastByteLength).toBe(4)
    expect(probe.state.audio.lastSource).toBe(sdk.AudioInputSource.Glasses)
    expect(probe.state.audio.lastSpeakerRole).toBe(sdk.AudioSpeakerRole.Unknown)
  })

  it('verifies real SDK audioControl outbound wire payload and default source=glasses', async () => {
    const openedDefault = await bridge.audioControl(true)
    const openedExplicit = await bridge.audioControl(true, sdk.AudioInputSource.Glasses)
    const closed = await bridge.audioControl(false)

    expect(openedDefault).toBe(true)
    expect(openedExplicit).toBe(true)
    expect(closed).toBe(true)
    expect(mockTransport.calls.map(c => c.envelope)).toEqual([
      {
        type: 'call_even_app_method',
        method: 'audioControl',
        data: { isOpen: true, source: 'glasses' },
      },
      {
        type: 'call_even_app_method',
        method: 'audioControl',
        data: { isOpen: true, source: 'glasses' },
      },
      {
        type: 'call_even_app_method',
        method: 'audioControl',
        data: { isOpen: false, source: 'glasses' },
      },
    ])
  })

  it('unsubscribes cleanly on SYSTEM_EXIT_EVENT and ignores subsequent events', async () => {
    const probe = probeModule.createG2Probe(bridge)
    await probe.start()

    mockTransport.pushEvenHubEvent('sysEvent', {
      eventType: sdk.OsEventTypeList.SYSTEM_EXIT_EVENT,
      eventSource: sdk.EventSourceType.TOUCH_EVENT_FROM_GLASSES_R,
    })
    mockTransport.pushEvenHubEvent('sysEvent', {
      eventSource: sdk.EventSourceType.TOUCH_EVENT_FROM_GLASSES_R,
    })

    await Promise.resolve()

    expect(probe.state.exited).toBe(true)
    expect(probe.state.tapCount).toBe(0)
  })

  it('surfaces non-zero startup container error codes without subscribing listeners', async () => {
    mockTransport.startupReturnCode = sdk.StartUpPageCreateResult.oversize
    const probe = probeModule.createG2Probe(bridge)
    const result = await probe.start()

    mockTransport.pushEvenHubEvent('sysEvent', {
      eventSource: sdk.EventSourceType.TOUCH_EVENT_FROM_GLASSES_R,
    })
    await Promise.resolve()

    expect(result).toBe(sdk.StartUpPageCreateResult.oversize)
    expect(probe.state.tapCount).toBe(0)
  })
})
