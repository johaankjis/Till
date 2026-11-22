/**
 * Actual `@evenrealities/even_hub_sdk@0.0.16` bridge integration for the Till M2 charge flow.
 *
 * Contract invariants:
 * - Single 576x288 text container (`containerID: 1`, `isEventCapture: 1`).
 * - Root double-tap ALWAYS calls `bridge.shutDownPageContainer(1)` (after discarding unconfirmed draft only).
 * - NO `audioControl`, NO voice capture, NO `menuObject`, NO `LONG_PRESS_EVENT` / `menuItemClickEvent` bindings.
 * - `CLICK_EVENT` (0) is resolved ONLY inside an existing `sysEvent` or `textEvent` envelope via `eventTypeOf`.
 * - Non-preview mode waits for the real Even Hub bridge and reports unavailability honestly rather than faking hardware.
 */

import {
  CreateStartUpPageContainer,
  OsEventTypeList,
  StartUpPageCreateResult,
  TextContainerProperty,
  TextContainerUpgrade,
  waitForEvenAppBridge,
  type EvenAppBridge,
  type EvenHubEvent,
} from '@evenrealities/even_hub_sdk'
import type { TillFlowStore } from './flow-state'
import { eventTypeOf, G2_DISPLAY_HEIGHT, G2_DISPLAY_WIDTH } from './probe'

export const TILL_CONTAINER_ID = 1
export const TILL_CONTAINER_NAME = 'main'
export const DEFAULT_BLE_RENDER_DEBOUNCE_MS = 120
export const DEFAULT_BRIDGE_WAIT_TIMEOUT_MS = 3000

export type TillEvenBridge = Pick<
  EvenAppBridge,
  'createStartUpPageContainer' | 'textContainerUpgrade' | 'shutDownPageContainer' | 'onEvenHubEvent'
>

export interface TillG2Controller {
  readonly started: boolean
  readonly startupResult: StartUpPageCreateResult | null
  readonly lastRenderedText: string | null
  start(): Promise<StartUpPageCreateResult>
  render(content: string): Promise<void>
  dispose(): void
}

export interface TillG2ControllerOptions {
  renderDebounceMs?: number
  onExit?: (reason: string) => void
}

export function buildTillStartupContainer(initialContent: string): CreateStartUpPageContainer {
  const mainText = new TextContainerProperty({
    xPosition: 0,
    yPosition: 0,
    width: G2_DISPLAY_WIDTH,
    height: G2_DISPLAY_HEIGHT,
    borderWidth: 0,
    borderColor: 5,
    paddingLength: 4,
    containerID: TILL_CONTAINER_ID,
    containerName: TILL_CONTAINER_NAME,
    content: initialContent,
    isEventCapture: 1,
  })

  return new CreateStartUpPageContainer({
    containerTotalNum: 1,
    textObject: [mainText],
  })
}

export function createTillG2Controller(
  bridge: TillEvenBridge,
  flow: TillFlowStore,
  options?: TillG2ControllerOptions,
): TillG2Controller {
  const debounceMs = options?.renderDebounceMs ?? 0
  let started = false
  let disposed = false
  let startupResult: StartUpPageCreateResult | null = null
  let unsubscribe: (() => void) | null = null
  let lastRenderedText: string | null = null
  let pendingText: string | null = null
  let renderTimer: ReturnType<typeof setTimeout> | null = null

  const flushText = async (content: string): Promise<void> => {
    if (disposed || !started) return
    if (content === lastRenderedText) return
    lastRenderedText = content
    await bridge.textContainerUpgrade(
      new TextContainerUpgrade({
        containerID: TILL_CONTAINER_ID,
        containerName: TILL_CONTAINER_NAME,
        content,
      }),
    )
  }

  const render = async (content: string): Promise<void> => {
    if (disposed || !started) return
    if (debounceMs <= 0) {
      await flushText(content)
      return
    }
    pendingText = content
    if (renderTimer !== null) return
    renderTimer = globalThis.setTimeout(() => {
      renderTimer = null
      if (pendingText !== null) {
        const next = pendingText
        pendingText = null
        void flushText(next)
      }
    }, debounceMs)
  }

  const handleEvent = (event: EvenHubEvent): void => {
    if (disposed) return

    // Milestone 2: ignore audio frames and menu clicks completely (no voice capture, no menu bindings).
    if (event.menuItemClickEvent) {
      return
    }

    const sysType = eventTypeOf(event.sysEvent)
    const textType = eventTypeOf(event.textEvent)

    // No input envelope (e.g. audio-only event) MUST NEVER trigger tap or exit.
    if (sysType === null && textType === null) {
      return
    }

    // Explicitly ignore long-press / release until hardware input validation passes.
    if (
      sysType === OsEventTypeList.LONG_PRESS_EVENT ||
      textType === OsEventTypeList.LONG_PRESS_EVENT ||
      sysType === OsEventTypeList.LONG_PRESS_RELEASE_EVENT ||
      textType === OsEventTypeList.LONG_PRESS_RELEASE_EVENT
    ) {
      return
    }

    // Root double-tap ALWAYS routes to OS exit confirmation mode 1 (checked BEFORE CLICK_EVENT).
    if (
      sysType === OsEventTypeList.DOUBLE_CLICK_EVENT ||
      textType === OsEventTypeList.DOUBLE_CLICK_EVENT
    ) {
      flow.handleDoubleTapExit()
      void bridge.shutDownPageContainer(1)
      return
    }

    if (
      sysType === OsEventTypeList.SYSTEM_EXIT_EVENT ||
      sysType === OsEventTypeList.ABNORMAL_EXIT_EVENT
    ) {
      const label =
        sysType === OsEventTypeList.SYSTEM_EXIT_EVENT
          ? 'SYSTEM_EXIT_EVENT'
          : 'ABNORMAL_EXIT_EVENT'
      flow.markSystemExit(label)
      dispose()
      options?.onExit?.(label)
      return
    }

    if (
      sysType === OsEventTypeList.SCROLL_TOP_EVENT ||
      textType === OsEventTypeList.SCROLL_TOP_EVENT
    ) {
      flow.handleScroll(-1)
      return
    }

    if (
      sysType === OsEventTypeList.SCROLL_BOTTOM_EVENT ||
      textType === OsEventTypeList.SCROLL_BOTTOM_EVENT
    ) {
      flow.handleScroll(1)
      return
    }

    if (sysType === OsEventTypeList.CLICK_EVENT || textType === OsEventTypeList.CLICK_EVENT) {
      flow.handleTap()
    }
  }

  const dispose = (): void => {
    if (disposed) return
    disposed = true
    if (renderTimer !== null) {
      globalThis.clearTimeout(renderTimer)
      renderTimer = null
    }
    pendingText = null
    unsubscribe?.()
    unsubscribe = null
  }

  const start = async (): Promise<StartUpPageCreateResult> => {
    const initialContent = flow.getState().lensText
    const result = await bridge.createStartUpPageContainer(
      buildTillStartupContainer(initialContent),
    )
    startupResult = result
    if (result === StartUpPageCreateResult.success) {
      started = true
      lastRenderedText = initialContent
      unsubscribe = bridge.onEvenHubEvent(handleEvent)
    }
    return result
  }

  return {
    get started() {
      return started
    },
    get startupResult() {
      return startupResult
    },
    get lastRenderedText() {
      return lastRenderedText
    },
    start,
    render,
    dispose,
  }
}

export interface BridgeAcquisitionResult {
  available: boolean
  bridge: EvenAppBridge | null
  reason: string
}

/**
 * Checks whether the native Even Hub WebView bridge handler is present on `window`.
 */
export function hasNativeFlutterBridge(win: unknown = globalThis.window): boolean {
  if (!win || typeof win !== 'object') return false
  const candidate = win as {
    flutter_inappwebview?: { callHandler?: unknown }
  }
  return typeof candidate.flutter_inappwebview?.callHandler === 'function'
}

/**
 * Waits for the real Even Hub bridge ONLY in non-preview mode.
 * Never installs a mock transport; reports unavailable bridge honestly.
 */
export async function waitForRealEvenBridge(
  timeoutMs: number = DEFAULT_BRIDGE_WAIT_TIMEOUT_MS,
  waitFn: () => Promise<EvenAppBridge> = waitForEvenAppBridge,
): Promise<BridgeAcquisitionResult> {
  if (!hasNativeFlutterBridge()) {
    return {
      available: false,
      bridge: null,
      reason:
        'Even Hub native bridge (flutter_inappwebview) is not present in this browser environment. Open with ?preview=1 for explicitly labelled browser SDK simulation.',
    }
  }

  let timer: ReturnType<typeof setTimeout> | null = null
  try {
    const bridge = await Promise.race<EvenAppBridge | null>([
      waitFn(),
      new Promise<null>(resolve => {
        timer = globalThis.setTimeout(() => resolve(null), timeoutMs)
      }),
    ])
    if (!bridge) {
      return {
        available: false,
        bridge: null,
        reason: `Timed out after ${timeoutMs}ms waiting for Even Hub native bridge readiness.`,
      }
    }
    return {
      available: true,
      bridge,
      reason: 'Even Hub native bridge connected.',
    }
  } catch (err) {
    const detail = err instanceof Error ? err.message : 'Bridge initialization error'
    return {
      available: false,
      bridge: null,
      reason: `Even Hub native bridge unavailable: ${detail}`,
    }
  } finally {
    if (timer !== null) {
      globalThis.clearTimeout(timer)
    }
  }
}
