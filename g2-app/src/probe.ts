import {
  CreateStartUpPageContainer,
  OsEventTypeList,
  StartUpPageCreateResult,
  TextContainerProperty,
  TextContainerUpgrade,
  type AudioEvent,
  type EvenAppBridge,
  type EvenHubEvent,
} from '@evenrealities/even_hub_sdk'

export const G2_DISPLAY_WIDTH = 576
export const G2_DISPLAY_HEIGHT = 288
export const PROBE_CONTAINER_ID = 1
export const PROBE_CONTAINER_NAME = 'main'

export const PROBE_PAGES = [
  'Till G2 SDK Probe\nTap: count | Scroll: page\nDouble-tap: exit dialog',
  'Glyph probe (576x288)\nDot: ·  Ellipsis: …  Arr: ->\nRef: …2M6R8X (display only)',
  'Audio API probe (idle)\nSDK: PCM s16le 16kHz mono\nMic not active in minimal',
] as const

export interface AudioFrameObservation {
  framesReceived: number
  lastByteLength: number | null
  minByteLength: number | null
  maxByteLength: number | null
  lastSource: string | null
  lastDirection: number | null
  lastSpeakerRole: string | null
}

export interface ProbeState {
  startupResult: StartUpPageCreateResult | null
  tapCount: number
  scrollCount: number
  pageIndex: number
  lastEventLabel: string
  exited: boolean
  audio: AudioFrameObservation
}

export interface ProbeController {
  readonly state: ProbeState
  start(): Promise<StartUpPageCreateResult>
  dispose(): void
}

/**
 * Resolves the OsEventTypeList out of a single envelope (`sysEvent` or `textEvent`).
 *
 * Mirrors the official even-realities/evenhub-templates pattern:
 * `OsEventTypeList.CLICK_EVENT` is 0, and protobuf omits zero-value fields on the wire,
 * so a single tap arrives as an envelope object whose `eventType` is `undefined`.
 * The default MUST be resolved only when the envelope itself is present; otherwise
 * `audioEvent` frames (which carry no `sysEvent` or `textEvent`) would fire the tap handler.
 */
export function eventTypeOf(envelope?: { eventType?: OsEventTypeList }): OsEventTypeList | null {
  if (!envelope) return null
  return envelope.eventType ?? OsEventTypeList.CLICK_EVENT
}

export function buildProbeStartupContainer(initialContent: string): CreateStartUpPageContainer {
  const mainText = new TextContainerProperty({
    xPosition: 0,
    yPosition: 0,
    width: G2_DISPLAY_WIDTH,
    height: G2_DISPLAY_HEIGHT,
    borderWidth: 0,
    borderColor: 5,
    paddingLength: 4,
    containerID: PROBE_CONTAINER_ID,
    containerName: PROBE_CONTAINER_NAME,
    content: initialContent,
    isEventCapture: 1,
  })

  return new CreateStartUpPageContainer({
    containerTotalNum: 1,
    textObject: [mainText],
  })
}

export function formatProbeScreen(state: ProbeState): string {
  const pageHeader = PROBE_PAGES[state.pageIndex % PROBE_PAGES.length]
  return `${pageHeader}\nTaps: ${state.tapCount} | Scrolls: ${state.scrollCount} | Page ${state.pageIndex + 1}/${PROBE_PAGES.length}`
}

export function observeAudioFrame(target: AudioFrameObservation, audio: AudioEvent): void {
  const byteLength = audio.audioPcm.byteLength
  target.framesReceived += 1
  target.lastByteLength = byteLength
  target.minByteLength =
    target.minByteLength === null ? byteLength : Math.min(target.minByteLength, byteLength)
  target.maxByteLength =
    target.maxByteLength === null ? byteLength : Math.max(target.maxByteLength, byteLength)
  target.lastSource = audio.source
  target.lastDirection = audio.direction
  target.lastSpeakerRole = audio.speakerRole
}

export type ProbeBridge = Pick<
  EvenAppBridge,
  'createStartUpPageContainer' | 'textContainerUpgrade' | 'shutDownPageContainer' | 'onEvenHubEvent'
>

export function createG2Probe(
  bridge: ProbeBridge,
  onStateChange?: (state: ProbeState) => void,
): ProbeController {
  const state: ProbeState = {
    startupResult: null,
    tapCount: 0,
    scrollCount: 0,
    pageIndex: 0,
    lastEventLabel: 'init',
    exited: false,
    audio: {
      framesReceived: 0,
      lastByteLength: null,
      minByteLength: null,
      maxByteLength: null,
      lastSource: null,
      lastDirection: null,
      lastSpeakerRole: null,
    },
  }

  let unsubscribe: (() => void) | null = null
  let disposed = false

  const emit = (): void => {
    onStateChange?.({
      ...state,
      audio: { ...state.audio },
    })
  }

  const renderCurrentText = async (): Promise<void> => {
    await bridge.textContainerUpgrade(
      new TextContainerUpgrade({
        containerID: PROBE_CONTAINER_ID,
        containerName: PROBE_CONTAINER_NAME,
        content: formatProbeScreen(state),
      }),
    )
  }

  const handleEvent = (event: EvenHubEvent): void => {
    if (disposed) return

    if (event.audioEvent) {
      observeAudioFrame(state.audio, event.audioEvent)
      state.lastEventLabel = `audioEvent(${event.audioEvent.audioPcm.byteLength}B,${event.audioEvent.source})`
      emit()
    }

    const sysType = eventTypeOf(event.sysEvent)
    const textType = eventTypeOf(event.textEvent)

    // Root-level exit check: check DOUBLE_CLICK_EVENT before CLICK_EVENT across both envelopes.
    if (
      sysType === OsEventTypeList.DOUBLE_CLICK_EVENT ||
      textType === OsEventTypeList.DOUBLE_CLICK_EVENT
    ) {
      state.lastEventLabel = 'DOUBLE_CLICK_EVENT -> shutDownPageContainer(1)'
      emit()
      void bridge.shutDownPageContainer(1)
      return
    }

    if (
      sysType === OsEventTypeList.SCROLL_TOP_EVENT ||
      textType === OsEventTypeList.SCROLL_TOP_EVENT
    ) {
      state.scrollCount += 1
      state.pageIndex = (state.pageIndex - 1 + PROBE_PAGES.length) % PROBE_PAGES.length
      state.lastEventLabel = 'SCROLL_TOP_EVENT'
      emit()
      void renderCurrentText()
      return
    }

    if (
      sysType === OsEventTypeList.SCROLL_BOTTOM_EVENT ||
      textType === OsEventTypeList.SCROLL_BOTTOM_EVENT
    ) {
      state.scrollCount += 1
      state.pageIndex = (state.pageIndex + 1) % PROBE_PAGES.length
      state.lastEventLabel = 'SCROLL_BOTTOM_EVENT'
      emit()
      void renderCurrentText()
      return
    }

    if (sysType === OsEventTypeList.CLICK_EVENT || textType === OsEventTypeList.CLICK_EVENT) {
      state.tapCount += 1
      state.lastEventLabel = 'CLICK_EVENT'
      emit()
      void renderCurrentText()
      return
    }

    if (
      sysType === OsEventTypeList.SYSTEM_EXIT_EVENT ||
      sysType === OsEventTypeList.ABNORMAL_EXIT_EVENT
    ) {
      state.exited = true
      state.lastEventLabel =
        sysType === OsEventTypeList.SYSTEM_EXIT_EVENT
          ? 'SYSTEM_EXIT_EVENT'
          : 'ABNORMAL_EXIT_EVENT'
      dispose()
      emit()
    }
  }

  const dispose = (): void => {
    if (disposed) return
    disposed = true
    unsubscribe?.()
    unsubscribe = null
  }

  const start = async (): Promise<StartUpPageCreateResult> => {
    const result = await bridge.createStartUpPageContainer(
      buildProbeStartupContainer(formatProbeScreen(state)),
    )
    state.startupResult = result
    state.lastEventLabel =
      result === StartUpPageCreateResult.success
        ? 'createStartUpPageContainer:success'
        : `createStartUpPageContainer:error(${result})`
    if (result === StartUpPageCreateResult.success) {
      unsubscribe = bridge.onEvenHubEvent(handleEvent)
    }
    emit()
    return result
  }

  return {
    state,
    start,
    dispose,
  }
}
