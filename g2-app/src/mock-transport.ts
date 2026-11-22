/**
 * EXPLICITLY LABELLED MOCK NATIVE TRANSPORT FOR BROWSER SDK SIMULATION (`?preview=1`) & TESTS.
 *
 * Wires the REAL `@evenrealities/even_hub_sdk@0.0.16` `EvenAppBridge` over an in-memory mock of
 * `window.flutter_inappwebview.callHandler('evenAppMessage', ...)` and `window._listenEvenAppMessage(...)`.
 *
 * IMPORTANT: This is a browser/offline SDK transport simulation ONLY.
 * It MUST NEVER be installed in non-preview mode and NEVER claims physical Even G2 hardware
 * or native LVGL simulator rendering.
 */

import { EventSourceType, OsEventTypeList } from '@evenrealities/even_hub_sdk'

export const MOCK_TRANSPORT_LABEL =
  'BROWSER SDK SIMULATION (Mock Native Transport — NOT physical Even G2 hardware or native simulator)'

export interface RecordedSdkWireCall {
  handlerName: string
  envelope: {
    type: string
    method: string
    data?: Record<string, unknown>
  }
}

export interface MockNativeTransportListeners {
  onRenderText?: (content: string, method: 'createStartUpPageContainer' | 'textContainerUpgrade') => void
  onShutDownRequested?: (exitMode: number) => void
  onAudioControl?: (isOpen: boolean, source: string) => void
}

export interface MockNativeTransport {
  readonly isMockTransport: true
  readonly label: string
  readonly calls: RecordedSdkWireCall[]
  startupReturnCode: number
  audioControlReturnValue: boolean
  lastRenderedText: string
  lastShutDownExitMode: number | null
  lastAudioControlOpen: boolean | null
  lastAudioControlSource: string | null
  pushEvenHubEvent(type: string, jsonData: Record<string, unknown>): void
  emitTap(): void
  emitScrollUp(): void
  emitScrollDown(): void
  emitDoubleTap(): void
  emitLongPress(): void
  emitLongPressRelease(): void
  emitAudioFrame(byteLengthOrPcm?: number | Uint8Array, source?: 'glasses' | 'phone'): void
  emitSystemExit(): void
  reset(): void
}

/**
 * Installs a mock `flutter_inappwebview` transport on the provided window object.
 * Intended strictly for `?preview=1` browser simulation and offline unit tests.
 */
export function installMockNativeTransport(
  targetWindow: Record<string, unknown>,
  listeners?: MockNativeTransportListeners,
): MockNativeTransport {
  const calls: RecordedSdkWireCall[] = []

  const transport: MockNativeTransport = {
    isMockTransport: true,
    label: MOCK_TRANSPORT_LABEL,
    calls,
    startupReturnCode: 0,
    audioControlReturnValue: true,
    lastRenderedText: '',
    lastShutDownExitMode: null,
    lastAudioControlOpen: null,
    lastAudioControlSource: null,

    pushEvenHubEvent(type, jsonData) {
      const listenFn = targetWindow._listenEvenAppMessage as ((msg: unknown) => void) | undefined
      if (typeof listenFn !== 'function') {
        throw new Error('EvenAppBridge did not register window._listenEvenAppMessage')
      }
      listenFn({
        type: 'listen_even_app_data',
        method: 'evenHubEvent',
        data: { type, jsonData },
      })
    },

    emitTap() {
      // Deliberately omit `eventType` to faithfully exercise the protobuf zero-value CLICK_EVENT=0 wire shape.
      transport.pushEvenHubEvent('sysEvent', {
        eventSource: EventSourceType.TOUCH_EVENT_FROM_GLASSES_R,
      })
    },

    emitScrollUp() {
      transport.pushEvenHubEvent('textEvent', {
        containerID: 1,
        containerName: 'main',
        eventType: OsEventTypeList.SCROLL_TOP_EVENT,
      })
    },

    emitScrollDown() {
      transport.pushEvenHubEvent('textEvent', {
        containerID: 1,
        containerName: 'main',
        eventType: OsEventTypeList.SCROLL_BOTTOM_EVENT,
      })
    },

    emitDoubleTap() {
      transport.pushEvenHubEvent('sysEvent', {
        eventType: OsEventTypeList.DOUBLE_CLICK_EVENT,
        eventSource: EventSourceType.TOUCH_EVENT_FROM_GLASSES_R,
      })
    },

    emitLongPress() {
      transport.pushEvenHubEvent('sysEvent', {
        eventType: OsEventTypeList.LONG_PRESS_EVENT,
        eventSource: EventSourceType.TOUCH_EVENT_FROM_GLASSES_R,
      })
    },

    emitLongPressRelease() {
      transport.pushEvenHubEvent('sysEvent', {
        eventType: OsEventTypeList.LONG_PRESS_RELEASE_EVENT,
        eventSource: EventSourceType.TOUCH_EVENT_FROM_GLASSES_R,
      })
    },

    emitAudioFrame(byteLengthOrPcm = 3200, source = 'glasses') {
      const audioPcm =
        byteLengthOrPcm instanceof Uint8Array
          ? Array.from(byteLengthOrPcm)
          : new Array<number>(byteLengthOrPcm).fill(0)
      transport.pushEvenHubEvent('audioEvent', {
        audioPcm,
        source,
      })
    },

    emitSystemExit() {
      transport.pushEvenHubEvent('sysEvent', {
        eventType: OsEventTypeList.SYSTEM_EXIT_EVENT,
        eventSource: EventSourceType.TOUCH_EVENT_FROM_GLASSES_R,
      })
    },

    reset() {
      calls.length = 0
      transport.startupReturnCode = 0
      transport.audioControlReturnValue = true
      transport.lastRenderedText = ''
      transport.lastShutDownExitMode = null
      transport.lastAudioControlOpen = null
      transport.lastAudioControlSource = null
    },
  }

  targetWindow.flutter_inappwebview = {
    async callHandler(handlerName: string, rawPayload: string) {
      const envelope = JSON.parse(rawPayload) as RecordedSdkWireCall['envelope']
      calls.push({ handlerName, envelope })

      if (envelope.method === 'createStartUpPageContainer') {
        const textObjects = envelope.data?.textObject as Array<{ content?: string }> | undefined
        const content = textObjects?.[0]?.content ?? ''
        transport.lastRenderedText = content
        listeners?.onRenderText?.(content, 'createStartUpPageContainer')
        return transport.startupReturnCode
      }

      if (envelope.method === 'textContainerUpgrade') {
        const content = String(envelope.data?.content ?? '')
        transport.lastRenderedText = content
        listeners?.onRenderText?.(content, 'textContainerUpgrade')
        return true
      }

      if (envelope.method === 'audioControl') {
        const isOpen = Boolean(envelope.data?.isOpen)
        const source = String(envelope.data?.source ?? 'glasses')
        transport.lastAudioControlOpen = isOpen
        transport.lastAudioControlSource = source
        listeners?.onAudioControl?.(isOpen, source)
        return transport.audioControlReturnValue
      }

      if (envelope.method === 'shutDownPageContainer') {
        const exitMode = Number(envelope.data?.exitMode ?? 0)
        transport.lastShutDownExitMode = exitMode
        listeners?.onShutDownRequested?.(exitMode)
        return true
      }

      return true
    },
  }

  return transport
}
