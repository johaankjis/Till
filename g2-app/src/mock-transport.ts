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
import type { LensRegionContent } from './lens-view-model'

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

export interface MockTextContainerState {
  containerID: number
  containerName: string
  content: string
  isEventCapture: number
  xPosition?: number
  yPosition?: number
  width?: number
  height?: number
  borderWidth?: number
  borderColor?: number
  borderRadius?: number
  paddingLength?: number
  textColor?: number
}

export type MockRenderMethod =
  | 'createStartUpPageContainer'
  | 'rebuildPageContainer'
  | 'textContainerUpgrade'

export interface MockNativeTransportListeners {
  onRenderText?: (content: string, method: MockRenderMethod) => void
  onRenderRegions?: (regions: LensRegionContent, method: MockRenderMethod) => void
  onShutDownRequested?: (exitMode: number) => void
  onAudioControl?: (isOpen: boolean, source: string) => void
}

export type MockUpgradeHandler = (
  data: Record<string, unknown>,
) => boolean | Promise<boolean>

export type MockRebuildHandler = (
  data: Record<string, unknown>,
) => boolean | Promise<boolean>

export interface MockNativeTransport {
  readonly isMockTransport: true
  readonly label: string
  readonly calls: RecordedSdkWireCall[]
  startupReturnCode: number
  rebuildReturnValue: boolean
  audioControlReturnValue: boolean
  /** Optional hook to simulate delayed, rejected, or `false`-returning `textContainerUpgrade` responses. */
  upgradeHandler: MockUpgradeHandler | null
  /** Optional hook to simulate delayed, rejected, or `false`-returning `rebuildPageContainer` responses. */
  rebuildHandler: MockRebuildHandler | null
  lastRenderedText: string
  lastRenderedRegions: LensRegionContent
  readonly containers: ReadonlyMap<number, MockTextContainerState>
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

function emptyRegions(): LensRegionContent {
  return { status: '', primary: '', footer: '' }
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
  const containers = new Map<number, MockTextContainerState>()
  let containerOrder: number[] = []
  let captureContainer: { containerID: number; containerName: string } = {
    containerID: 1,
    containerName: 'main',
  }

  const syncDerivedRenderState = (): void => {
    const orderedContents = containerOrder
      .map(id => containers.get(id)?.content ?? '')
      .filter(text => text.length > 0)
    transport.lastRenderedText = orderedContents.join('\n')

    const regions = { status: '', primary: '', footer: '' }
    for (const container of containers.values()) {
      if (container.containerName === 'status' || container.containerID === 1) {
        if (containers.size > 1 || container.containerName === 'status') {
          regions.status = container.content
        } else {
          regions.primary = container.content
        }
      } else if (container.containerName === 'primary' || container.containerID === 2) {
        regions.primary = container.content
      } else if (container.containerName === 'footer' || container.containerID === 3) {
        regions.footer = container.content
      }
    }
    transport.lastRenderedRegions = regions
  }

  const applyPageTextObjects = (
    textObjects: Array<{
      containerID?: number
      containerName?: string
      content?: string
      isEventCapture?: number
      xPosition?: number
      yPosition?: number
      width?: number
      height?: number
      borderWidth?: number
      borderColor?: number
      borderRadius?: number
      paddingLength?: number
      textColor?: number
    }>,
    method: 'createStartUpPageContainer' | 'rebuildPageContainer',
  ): void => {
    containers.clear()
    containerOrder = []
    let foundCapture: { containerID: number; containerName: string } | null = null
    for (let idx = 0; idx < textObjects.length; idx += 1) {
      const item = textObjects[idx]
      const containerID = Number(item.containerID ?? idx + 1)
      const containerName = String(item.containerName ?? `text_${containerID}`)
      const content = String(item.content ?? '')
      const isEventCapture = Number(item.isEventCapture ?? 0)
      containers.set(containerID, {
        containerID,
        containerName,
        content,
        isEventCapture,
        xPosition: item.xPosition !== undefined ? Number(item.xPosition) : undefined,
        yPosition: item.yPosition !== undefined ? Number(item.yPosition) : undefined,
        width: item.width !== undefined ? Number(item.width) : undefined,
        height: item.height !== undefined ? Number(item.height) : undefined,
        borderWidth: item.borderWidth !== undefined ? Number(item.borderWidth) : undefined,
        borderColor: item.borderColor !== undefined ? Number(item.borderColor) : undefined,
        borderRadius: item.borderRadius !== undefined ? Number(item.borderRadius) : undefined,
        paddingLength: item.paddingLength !== undefined ? Number(item.paddingLength) : undefined,
        textColor: item.textColor !== undefined ? Number(item.textColor) : undefined,
      })
      containerOrder.push(containerID)
      if (isEventCapture === 1 && !foundCapture) {
        foundCapture = { containerID, containerName }
      }
    }
    if (foundCapture) {
      captureContainer = foundCapture
    } else if (containerOrder.length > 0) {
      const first = containers.get(containerOrder[0])!
      captureContainer = {
        containerID: first.containerID,
        containerName: first.containerName,
      }
    }
    syncDerivedRenderState()
    listeners?.onRenderText?.(transport.lastRenderedText, method)
    listeners?.onRenderRegions?.({ ...transport.lastRenderedRegions }, method)
  }

  const transport: MockNativeTransport = {
    isMockTransport: true,
    label: MOCK_TRANSPORT_LABEL,
    calls,
    startupReturnCode: 0,
    rebuildReturnValue: true,
    audioControlReturnValue: true,
    upgradeHandler: null,
    rebuildHandler: null,
    lastRenderedText: '',
    lastRenderedRegions: emptyRegions(),
    containers,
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
        containerID: captureContainer.containerID,
        containerName: captureContainer.containerName,
        eventType: OsEventTypeList.SCROLL_TOP_EVENT,
      })
    },

    emitScrollDown() {
      transport.pushEvenHubEvent('textEvent', {
        containerID: captureContainer.containerID,
        containerName: captureContainer.containerName,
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
      containers.clear()
      containerOrder = []
      captureContainer = { containerID: 1, containerName: 'main' }
      transport.startupReturnCode = 0
      transport.rebuildReturnValue = true
      transport.audioControlReturnValue = true
      transport.upgradeHandler = null
      transport.rebuildHandler = null
      transport.lastRenderedText = ''
      transport.lastRenderedRegions = emptyRegions()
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
        if (transport.startupReturnCode === 0) {
          const textObjects =
            (envelope.data?.textObject as Parameters<typeof applyPageTextObjects>[0]) ?? []
          applyPageTextObjects(textObjects, 'createStartUpPageContainer')
        }
        return transport.startupReturnCode
      }

      if (envelope.method === 'rebuildPageContainer') {
        const data = envelope.data ?? {}
        if (transport.rebuildHandler) {
          const ok = await transport.rebuildHandler(data)
          if (ok !== true) {
            return false
          }
        } else if (!transport.rebuildReturnValue) {
          return false
        } else if (transport.upgradeHandler) {
          const ok = await transport.upgradeHandler(data)
          if (ok !== true) {
            return false
          }
        }
        const textObjects =
          (data.textObject as Parameters<typeof applyPageTextObjects>[0]) ?? []
        applyPageTextObjects(textObjects, 'rebuildPageContainer')
        return true
      }

      if (envelope.method === 'textContainerUpgrade') {
        const data = envelope.data ?? {}
        if (transport.upgradeHandler) {
          const ok = await transport.upgradeHandler(data)
          if (ok !== true) {
            return false
          }
        }
        const containerID = Number(data.containerID ?? containerOrder[0] ?? 1)
        const containerName = String(
          data.containerName ?? containers.get(containerID)?.containerName ?? 'main',
        )
        const content = String(data.content ?? '')
        const existing = containers.get(containerID)
        if (existing) {
          existing.content = content
          if (data.textColor !== undefined) {
            existing.textColor = Number(data.textColor)
          }
        } else {
          containers.set(containerID, {
            containerID,
            containerName,
            content,
            isEventCapture: containerID === captureContainer.containerID ? 1 : 0,
            textColor: data.textColor !== undefined ? Number(data.textColor) : undefined,
          })
          containerOrder.push(containerID)
        }
        syncDerivedRenderState()
        listeners?.onRenderText?.(transport.lastRenderedText, 'textContainerUpgrade')
        listeners?.onRenderRegions?.({ ...transport.lastRenderedRegions }, 'textContainerUpgrade')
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
