/**
 * Actual `@evenrealities/even_hub_sdk@0.0.16` bridge integration for Till
 * (Milestone 5B: Visual Polish and Bounded Optional Motion).
 *
 * Contract invariants (`docs/23-glasses-design-system.md` v1.1, `docs/26-milestone-5b-handoff.md`):
 * - Compact three-region 576x288 layout with stable container IDs, 12px gaps, and effective text x=32:
 *   - status  (`containerID: 1`, x32 y20  w512 h36, paddingLength: 0, isEventCapture: 0, textColor: 2)
 *   - primary (`containerID: 2`, x24 y68  w528 h88, paddingLength: 8, isEventCapture: 1, textColor: 4)
 *   - footer  (`containerID: 3`, x32 y168 w512 h76, paddingLength: 0, isEventCapture: 0, textColor: 2)
 * - Exactly ONE event-capture container (`primary`), zero `menuObject`, zero `zOrderIndex`/font/image properties.
 * - Validated SDK 0.0.16 hierarchy & CONFIRM card styles:
 *   - `textColor` (`0..4` text brightness: header/footer `2`, primary `4`) passed on startup, rebuild, and text upgrades.
 *   - CONFIRM screen outlines `primary` (`borderWidth: 1, borderColor: 5, borderRadius: 8, paddingLength: 8`)
 *     via `bridge.rebuildPageContainer(new RebuildPageContainer(...))`, returning to `borderWidth: 0` on exit.
 *   - Graceful plain fallback: if styled startup or `rebuildPageContainer` returns false/throws or is unavailable,
 *     disables further style requests (omitting `textColor` on content updates) and delivers content via
 *     `textContainerUpgrade` without entering a rebuild loop.
 * - Serialized, latest-state-wins renderer with last-success bookkeeping across rebuilds and content upgrades:
 *   - Updates committed region text and style variant ONLY after `rebuildPageContainer` or `textContainerUpgrade` resolves `true`.
 *   - Only upgrades regions whose content actually changed.
 *   - Bounded cadence for partial transcripts (<= 2 Hz / 500ms) and countdown ticks (<= 1 Hz / 1000ms),
 *     while immediately flushing screen changes and important state transitions (shortage/PAID/CONFIRM/OFFLINE).
 *   - Bounded retries on `false` or rejected content upgrades; cancelled immediately on newer state or disposal.
 * - Root double-tap ALWAYS stops recording/discards transient voice/draft FIRST, halts render queue, then calls
 *   `bridge.shutDownPageContainer(1)` (never cancels persisted orders).
 * - Native CONFIRM tap guard: never confirms until the complete current proposal (all 3 regions + CONFIRM style
 *   or active plain fallback) has been delivered.
 */

import {
  AudioInputSource,
  CreateStartUpPageContainer,
  OsEventTypeList,
  RebuildPageContainer,
  StartUpPageCreateResult,
  TextContainerProperty,
  TextContainerUpgrade,
  waitForEvenAppBridge,
  type EvenAppBridge,
  type EvenHubEvent,
} from '@evenrealities/even_hub_sdk'
import type { NativeAudioHooks } from './flow-state'
import {
  LENS_CAPTURE_REGION,
  LENS_REGIONS,
  STATIC_MOTION_STATE,
  buildPlainFallbackStyleModel,
  buildScreenStyleModel,
  sanitizeLensRegionText,
  type LensRegionContent,
  type LensRegionRole,
  type LensRegionSpec,
  type LensRegionStyle,
  type LensStyleModel,
  type LensStyleVariant,
  type LensViewModel,
} from './lens-view-model'
import { eventTypeOf } from './probe'
import type { FrontendScreen } from './types'
import type { TimerScheduler } from './ws-client'

const REGION_SPEC_BY_ROLE: Readonly<Record<LensRegionRole, LensRegionSpec>> = {
  status: LENS_REGIONS[0],
  primary: LENS_REGIONS[1],
  footer: LENS_REGIONS[2],
}

export const TILL_STATUS_CONTAINER_ID = REGION_SPEC_BY_ROLE.status.containerID
export const TILL_PRIMARY_CONTAINER_ID = REGION_SPEC_BY_ROLE.primary.containerID
export const TILL_FOOTER_CONTAINER_ID = REGION_SPEC_BY_ROLE.footer.containerID
export const TILL_CAPTURE_CONTAINER_ID = LENS_CAPTURE_REGION.containerID
export const TILL_CAPTURE_CONTAINER_NAME = LENS_CAPTURE_REGION.containerName

/** Backward-compatible aliases pointing at the active capture container. */
export const TILL_CONTAINER_ID = TILL_CAPTURE_CONTAINER_ID
export const TILL_CONTAINER_NAME = TILL_CAPTURE_CONTAINER_NAME

export const DEFAULT_BLE_RENDER_DEBOUNCE_MS = 120
export const DEFAULT_TRANSCRIPT_MIN_INTERVAL_MS = 500
export const DEFAULT_COUNTDOWN_MIN_INTERVAL_MS = 1000
export const DEFAULT_RETRY_DELAY_MS = 150
export const DEFAULT_MAX_RETRY_ATTEMPTS = 3
export const DEFAULT_BRIDGE_WAIT_TIMEOUT_MS = 3000

export type TillEvenBridge = Pick<
  EvenAppBridge,
  | 'createStartUpPageContainer'
  | 'textContainerUpgrade'
  | 'shutDownPageContainer'
  | 'onEvenHubEvent'
  | 'audioControl'
> & {
  rebuildPageContainer?: EvenAppBridge['rebuildPageContainer']
}

/**
 * What the native controller drives. Implemented by the legacy `TillFlowStore` (M2-M6
 * single-tap flow) and by the M7B `MerchantApp` navigator (`src/merchant-nav.ts`).
 */
export interface TillG2FlowTarget {
  getState(): { readonly screen: FrontendScreen; readonly lensView: LensViewModel }
  handleTap(): void
  handleScroll(direction: -1 | 1): void
  handleDoubleTapExit(): void
  markSystemExit(label: string): void
  sendVoiceAudioFrame(pcm: Uint8Array, options?: { source?: 'simulated' | 'native' }): unknown
  attachNativeAudioHooks(hooks: NativeAudioHooks | null): void
  handleNativeAudioFailure(message: string): void
  /** Optional gated accelerator; only invoked when `enableLongPress` is true. */
  handleLongPress?(): void
  /** Optional gated accelerator; only invoked when `enableMenuEvents` is true. */
  handleMenuItem?(itemId: number): void
  /** Called when a CONFIRM-card view could not be delivered after bounded retries. */
  handleConfirmDeliveryFailure?(): void
}

export interface TillRenderStats {
  startupCalls: number
  rebuildCalls: number
  successfulRebuilds: number
  failedRebuilds: number
  styleFallbacks: number
  upgradeCalls: number
  successfulUpgrades: number
  failedUpgrades: number
  skippedNoOpRenders: number
  throttledRenders: number
  retriesScheduled: number
  lastUpgradePayloadBytes: number
  maxUpgradePayloadBytes: number
  totalPayloadBytes: number
  styleFallbackActive: boolean
  committedStyleVariant: LensStyleVariant | null
  committedConfirmDeliveryIdentity: string | null
  inFlight: boolean
}

export interface TillG2Controller {
  readonly started: boolean
  readonly startupResult: StartUpPageCreateResult | null
  readonly lastRenderedText: string | null
  readonly lastRenderedRegions: LensRegionContent | null
  readonly lastRenderedStyleVariant: LensStyleVariant | null
  readonly styleFallbackActive: boolean
  readonly micOpen: boolean
  start(): Promise<StartUpPageCreateResult>
  render(content: LensViewModel | string): Promise<void>
  flush(): Promise<void>
  getRenderStats(): TillRenderStats
  dispose(): void
}

export interface TillG2ControllerOptions {
  /** Optional generic debounce in ms (defaults to 0; replaced by region-diff + explicit cadence bounds). */
  renderDebounceMs?: number
  /** Minimum interval in ms between partial-transcript primary upgrades (defaults to 500ms = <= 2 Hz). */
  transcriptMinIntervalMs?: number
  /** Minimum interval in ms between WAITING countdown footer-only upgrades (defaults to 1000ms = <= 1 Hz). */
  countdownMinIntervalMs?: number
  /** Delay in ms before retrying a failed (`false` or rejected) `textContainerUpgrade` (defaults to 150ms). */
  retryDelayMs?: number
  /** Maximum consecutive retry attempts for the same desired state (defaults to 3). */
  maxRetryAttempts?: number
  /**
   * When false, starts directly in plain unstyled fallback mode (`borderWidth: 0`, omitting `textColor`)
   * without issuing style rebuilds. Defaults to true.
   */
  enableNativeStyles?: boolean
  onExit?: (reason: string) => void
  /**
   * When false (e.g. browser `?preview=1` mock transport), does not attach native mic capture hooks
   * so simulated preview cannot claim physical G2 microphone capture. Defaults to true.
   */
  allowNativeAudioHooks?: boolean
  now?: () => number
  scheduler?: TimerScheduler
  /**
   * Off by default. `LONG_PRESS_EVENT` (9) is ignored entirely unless true (pending docs50
   * PROBE-LP). `LONG_PRESS_RELEASE_EVENT` (10) is ignored unconditionally.
   */
  enableLongPress?: boolean
  /** Off by default. `menuItemClickEvent` is ignored entirely unless true (pending PROBE-MENU). */
  enableMenuEvents?: boolean
}

const utf8Encoder = new TextEncoder()

function measureWirePayloadBytes(payload: { toJson?: () => unknown }): number {
  const jsonObj = typeof payload.toJson === 'function' ? payload.toJson() : payload
  return utf8Encoder.encode(JSON.stringify(jsonObj)).byteLength
}

function joinRegions(regions: LensRegionContent): string {
  return [regions.status, regions.primary, regions.footer]
    .filter(text => text.length > 0)
    .join('\n')
}

function regionsEqual(a: LensRegionContent | null, b: LensRegionContent | null): boolean {
  if (!a || !b) return false
  return a.status === b.status && a.primary === b.primary && a.footer === b.footer
}

function deriveConfirmIdentityFromRegions(
  screen: FrontendScreen,
  regions: LensRegionContent,
): string | null {
  if (screen !== 'CONFIRM') return null
  const canonicalFooter = regions.footer.replace(/^>\s+/, '')
  return `${regions.status}\n${regions.primary}\n${canonicalFooter}`
}

function normalizeToRegions(initial: LensViewModel | LensRegionContent | string): LensRegionContent {
  if (typeof initial === 'string') {
    return {
      status: '',
      primary: sanitizeLensRegionText(initial),
      footer: '',
    }
  }
  if ('regions' in initial) {
    return {
      status: sanitizeLensRegionText(initial.regions.status),
      primary: sanitizeLensRegionText(initial.regions.primary),
      footer: sanitizeLensRegionText(initial.regions.footer),
    }
  }
  return {
    status: sanitizeLensRegionText(initial.status),
    primary: sanitizeLensRegionText(initial.primary),
    footer: sanitizeLensRegionText(initial.footer),
  }
}

function resolveStyleModel(
  input: LensViewModel | LensRegionContent | string,
  plainFallback = false,
): LensStyleModel {
  if (plainFallback) {
    return buildPlainFallbackStyleModel()
  }
  if (typeof input === 'object' && input !== null && 'styles' in input && input.styles) {
    return input.styles
  }
  if (typeof input === 'object' && input !== null && 'screen' in input) {
    return buildScreenStyleModel(input.screen)
  }
  return buildScreenStyleModel('IDLE')
}

function normalizeToViewModel(input: LensViewModel | string): LensViewModel {
  if (typeof input !== 'string') {
    const regions = normalizeToRegions(input)
    const confirmDeliveryIdentity =
      input.confirmDeliveryIdentity !== undefined
        ? input.confirmDeliveryIdentity
        : deriveConfirmIdentityFromRegions(input.screen, regions)
    return {
      ...input,
      styles: input.styles ?? buildScreenStyleModel(input.screen),
      progress: input.progress ?? {
        kind: null,
        bucket: null,
        bar: null,
        includedInLayout: false,
      },
      accentPhase: input.accentPhase ?? 'static',
      motion: input.motion ?? STATIC_MOTION_STATE,
      confirmDeliveryIdentity,
      regions,
      combinedText: joinRegions(regions),
    }
  }
  const regions = normalizeToRegions(input)
  return {
    screen: 'IDLE',
    layoutVariant: 'idle-standard',
    glyphMode: 'ascii',
    regions,
    styles: buildScreenStyleModel('IDLE'),
    progress: {
      kind: null,
      bucket: null,
      bar: null,
      includedInLayout: false,
    },
    accentPhase: 'static',
    motion: STATIC_MOTION_STATE,
    confirmDeliveryIdentity: null,
    combinedText: joinRegions(regions),
    confirmationBlocked: false,
    confirmationBlockedReason: null,
    cadenceHint: 'immediate',
  }
}

function buildTextObjectList(
  regions: LensRegionContent,
  styles: LensStyleModel,
  plainFallback: boolean,
): TextContainerProperty[] {
  return LENS_REGIONS.map(spec => {
    const regionStyle: LensRegionStyle = styles[spec.role]
    const payload: ConstructorParameters<typeof TextContainerProperty>[0] = {
      xPosition: spec.xPosition,
      yPosition: spec.yPosition,
      width: spec.width,
      height: spec.height,
      borderWidth: plainFallback ? 0 : regionStyle.borderWidth,
      borderColor: plainFallback ? 0 : regionStyle.borderColor,
      paddingLength: regionStyle.paddingLength,
      containerID: spec.containerID,
      containerName: spec.containerName,
      content: regions[spec.role],
      isEventCapture: spec.isEventCapture,
    }
    if (!plainFallback && regionStyle.borderRadius > 0) {
      payload.borderRadius = regionStyle.borderRadius
    }
    if (!plainFallback && regionStyle.textColor !== null && regionStyle.textColor !== undefined) {
      payload.textColor = regionStyle.textColor
    }
    return new TextContainerProperty(payload)
  })
}

export function buildTillStartupContainer(
  initial: LensViewModel | LensRegionContent | string,
  options?: { plainFallback?: boolean },
): CreateStartUpPageContainer {
  const plainFallback = options?.plainFallback === true
  const initialRegions = normalizeToRegions(initial)
  const styles = resolveStyleModel(initial, plainFallback)
  const textObject = buildTextObjectList(initialRegions, styles, plainFallback)

  return new CreateStartUpPageContainer({
    containerTotalNum: textObject.length,
    textObject,
  })
}

export function buildTillRebuildContainer(
  view: LensViewModel | LensRegionContent | string,
  options?: { plainFallback?: boolean },
): RebuildPageContainer {
  const plainFallback = options?.plainFallback === true
  const regions = normalizeToRegions(view)
  const styles = resolveStyleModel(view, plainFallback)
  const textObject = buildTextObjectList(regions, styles, plainFallback)

  return new RebuildPageContainer({
    containerTotalNum: textObject.length,
    textObject,
  })
}

export function createTillG2Controller(
  bridge: TillEvenBridge,
  flow: TillG2FlowTarget,
  options?: TillG2ControllerOptions,
): TillG2Controller {
  const enableLongPress = options?.enableLongPress === true
  const enableMenuEvents = options?.enableMenuEvents === true
  const debounceMs = Math.max(0, options?.renderDebounceMs ?? 0)
  const transcriptMinIntervalMs = Math.max(
    0,
    options?.transcriptMinIntervalMs ?? DEFAULT_TRANSCRIPT_MIN_INTERVAL_MS,
  )
  const countdownMinIntervalMs = Math.max(
    0,
    options?.countdownMinIntervalMs ?? DEFAULT_COUNTDOWN_MIN_INTERVAL_MS,
  )
  const retryDelayMs = Math.max(0, options?.retryDelayMs ?? DEFAULT_RETRY_DELAY_MS)
  const maxRetryAttempts = Math.max(0, options?.maxRetryAttempts ?? DEFAULT_MAX_RETRY_ATTEMPTS)
  const enableNativeStyles = options?.enableNativeStyles ?? true
  const allowNativeAudioHooks = options?.allowNativeAudioHooks ?? true
  const now = options?.now ?? (() => Date.now())
  const scheduler: TimerScheduler = options?.scheduler ?? {
    setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
    clearTimeout: handle => globalThis.clearTimeout(handle),
  }

  let started = false
  let disposed = false
  let renderStopped = false
  let startupResult: StartUpPageCreateResult | null = null
  let unsubscribe: (() => void) | null = null

  let committedRegions: LensRegionContent | null = null
  let committedScreen: FrontendScreen | null = null
  let committedStyleVariant: LensStyleVariant | null = null
  let committedConfirmDeliveryIdentity: string | null = null
  let styleFallbackActive = !enableNativeStyles
  let desiredView: LensViewModel | null = null
  let inFlight = false
  let drainPromise: Promise<void> | null = null

  let cadenceTimer: ReturnType<typeof setTimeout> | null = null
  let retryTimer: ReturnType<typeof setTimeout> | null = null
  let retryAttempts = 0
  let lastTranscriptUpgradeAtMs = -Infinity
  let lastCountdownUpgradeAtMs = -Infinity

  let micOpen = false
  let micSessionVoiceId: string | null = null
  let micOpenGeneration = 0

  const stats = {
    startupCalls: 0,
    rebuildCalls: 0,
    successfulRebuilds: 0,
    failedRebuilds: 0,
    styleFallbacks: !enableNativeStyles ? 1 : 0,
    upgradeCalls: 0,
    successfulUpgrades: 0,
    failedUpgrades: 0,
    skippedNoOpRenders: 0,
    throttledRenders: 0,
    retriesScheduled: 0,
    lastUpgradePayloadBytes: 0,
    maxUpgradePayloadBytes: 0,
    totalPayloadBytes: 0,
  }

  const clearCadenceTimer = (): void => {
    if (cadenceTimer !== null) {
      scheduler.clearTimeout(cadenceTimer)
      cadenceTimer = null
    }
  }

  const clearRetryTimer = (): void => {
    if (retryTimer !== null) {
      scheduler.clearTimeout(retryTimer)
      retryTimer = null
    }
  }

  const clearRenderTimers = (): void => {
    clearCadenceTimer()
    clearRetryTimer()
  }

  const activateStyleFallback = (): void => {
    if (!styleFallbackActive) {
      styleFallbackActive = true
      stats.styleFallbacks += 1
    }
    // Fallback suppresses future style requests; it cannot prove that a failed
    // rebuild removed a previously delivered border or brightness setting.
    // Keep the last successful style until a successful page create/rebuild.
  }

  const stopNativeMic = (): void => {
    micOpenGeneration += 1
    const shouldClose = micOpen || micSessionVoiceId !== null
    micOpen = false
    micSessionVoiceId = null
    if (shouldClose) {
      void bridge.audioControl(false).catch(() => {
        // Ignore host close errors during teardown.
      })
    }
  }

  const startNativeMic = (voiceId: string): void => {
    if (disposed || renderStopped || !started) {
      flow.handleNativeAudioFailure('G2 bridge not started')
      return
    }
    const gen = ++micOpenGeneration
    micSessionVoiceId = voiceId
    micOpen = false

    void bridge
      .audioControl(true, AudioInputSource.Glasses)
      .then(opened => {
        if (disposed || gen !== micOpenGeneration || micSessionVoiceId !== voiceId) {
          // Capture was aborted/stopped while audioControl(true) was still resolving.
          if (opened) {
            void bridge.audioControl(false).catch(() => {})
          }
          return
        }
        if (opened !== true) {
          micOpen = false
          micSessionVoiceId = null
          flow.handleNativeAudioFailure('G2 microphone failed to open')
          return
        }
        micOpen = true
      })
      .catch(() => {
        if (disposed || gen !== micOpenGeneration || micSessionVoiceId !== voiceId) {
          return
        }
        micOpen = false
        micSessionVoiceId = null
        flow.handleNativeAudioFailure('G2 microphone open error')
      })
  }

  const getChangedRegionKeys = (
    target: LensRegionContent,
    committed: LensRegionContent,
  ): LensRegionRole[] =>
    LENS_REGIONS.map(spec => spec.role).filter(role => target[role] !== committed[role])

  const needsStyleRebuild = (target: LensViewModel): boolean => {
    if (styleFallbackActive) return false
    return target.styles.variant !== committedStyleVariant
  }

  const scheduleRetry = (): void => {
    clearRetryTimer()
    if (disposed || renderStopped || !started) return
    retryTimer = scheduler.setTimeout(() => {
      retryTimer = null
      if (disposed || renderStopped || !started || desiredView === null) return
      void ensureDrain()
    }, retryDelayMs)
  }

  const drainLoop = async (): Promise<void> => {
    inFlight = true
    try {
      while (!disposed && !renderStopped && started && desiredView !== null && committedRegions !== null) {
        const targetView = desiredView
        const targetRegions = targetView.regions
        const styleChangeNeeded = needsStyleRebuild(targetView)
        const diffKeys = getChangedRegionKeys(targetRegions, committedRegions)

        if (!styleChangeNeeded && diffKeys.length === 0) {
          committedScreen = targetView.screen
          committedConfirmDeliveryIdentity =
            targetView.screen === 'CONFIRM' ? targetView.confirmDeliveryIdentity : null
          retryAttempts = 0
          if (desiredView === targetView) {
            break
          }
          continue
        }

        // If container border style changed (e.g. entering/leaving CONFIRM outlined card),
        // attempt a serialized `rebuildPageContainer` first. If unavailable, false, or rejected,
        // disable further style requests and immediately deliver changed text via
        // `textContainerUpgrade` in the same drain iteration (never looping rebuilds).
        if (styleChangeNeeded) {
          if (typeof bridge.rebuildPageContainer !== 'function') {
            activateStyleFallback()
          } else {
            stats.rebuildCalls += 1
            const rebuildContainer = buildTillRebuildContainer(targetView)
            stats.totalPayloadBytes += measureWirePayloadBytes(rebuildContainer)
            let rebuildOk = false
            try {
              rebuildOk = await bridge.rebuildPageContainer(rebuildContainer)
            } catch {
              rebuildOk = false
            }

            if (disposed || renderStopped || !started) return

            if (rebuildOk === true) {
              stats.successfulRebuilds += 1
              committedRegions = { ...targetRegions }
              committedScreen = targetView.screen
              committedStyleVariant = targetView.styles.variant
              committedConfirmDeliveryIdentity =
                targetView.screen === 'CONFIRM' ? targetView.confirmDeliveryIdentity : null
              retryAttempts = 0
              if (desiredView !== targetView) {
                continue
              }
              break
            }

            // Rebuild failed or was rejected: activate plain fallback and fall through to
            // textContainerUpgrade so critical confirmation/payment text is still delivered.
            stats.failedRebuilds += 1
            activateStyleFallback()
            if (desiredView !== targetView) {
              retryAttempts = 0
              continue
            }
          }

          if (diffKeys.length === 0) {
            committedScreen = targetView.screen
            committedConfirmDeliveryIdentity =
              targetView.screen === 'CONFIRM' ? targetView.confirmDeliveryIdentity : null
            retryAttempts = 0
            if (desiredView === targetView) {
              break
            }
            continue
          }
        }

        const isPartialTranscriptOnly =
          targetView.screen === 'LISTENING' &&
          targetView.cadenceHint === 'transcript' &&
          committedScreen === 'LISTENING' &&
          diffKeys.length === 1 &&
          diffKeys[0] === 'primary'

        const isCountdownOnly =
          targetView.screen === 'WAITING' &&
          targetView.cadenceHint === 'countdown' &&
          committedScreen === 'WAITING' &&
          diffKeys.length === 1 &&
          diffKeys[0] === 'footer'

        // A newer partial/countdown may have arrived during the preceding awaited
        // write. Enforce cadence here as well as at the render() entry point.
        const remainingCadenceMs = isPartialTranscriptOnly
          ? transcriptMinIntervalMs - (now() - lastTranscriptUpgradeAtMs)
          : isCountdownOnly
            ? countdownMinIntervalMs - (now() - lastCountdownUpgradeAtMs)
            : 0
        if (remainingCadenceMs > 0) {
          if (cadenceTimer === null) stats.throttledRenders += 1
          scheduleCadenceDrain(Math.max(1, remainingCadenceMs))
          break
        }
        if (isPartialTranscriptOnly) {
          lastTranscriptUpgradeAtMs = now()
        } else if (isCountdownOnly) {
          lastCountdownUpgradeAtMs = now()
        }

        let failed = false
        let superseded = false

        for (const role of diffKeys) {
          if (disposed || renderStopped || !started) return
          if (desiredView !== targetView) {
            superseded = true
            break
          }

          const spec = REGION_SPEC_BY_ROLE[role]
          const content = targetRegions[role]
          const regionStyle = targetView.styles[role]
          stats.upgradeCalls += 1

          const upgradePayload: ConstructorParameters<typeof TextContainerUpgrade>[0] = {
            containerID: spec.containerID,
            containerName: spec.containerName,
            content,
          }
          if (
            !styleFallbackActive &&
            regionStyle.textColor !== null &&
            regionStyle.textColor !== undefined
          ) {
            upgradePayload.textColor = regionStyle.textColor
          }

          const upgradeInstance = new TextContainerUpgrade(upgradePayload)
          const upgradeBytes = measureWirePayloadBytes(upgradeInstance)
          stats.lastUpgradePayloadBytes = upgradeBytes
          if (upgradeBytes > stats.maxUpgradePayloadBytes) {
            stats.maxUpgradePayloadBytes = upgradeBytes
          }
          stats.totalPayloadBytes += upgradeBytes

          let ok = false
          try {
            ok = await bridge.textContainerUpgrade(upgradeInstance)
          } catch {
            ok = false
          }

          if (disposed || renderStopped || !started) return

          if (ok === true) {
            // Last-success bookkeeping: update committed region ONLY after confirmed success.
            committedRegions = {
              ...committedRegions,
              [role]: content,
            }
            // If we are partway through overwriting a previous CONFIRM proposal with a new proposal
            // or non-CONFIRM screen, invalidate the old proposal's committed delivery identity
            // until all regions of targetView have been delivered.
            if (
              targetView.screen !== 'CONFIRM' ||
              targetView.confirmDeliveryIdentity !== committedConfirmDeliveryIdentity
            ) {
              committedConfirmDeliveryIdentity = null
            }
            stats.successfulUpgrades += 1
          } else {
            stats.failedUpgrades += 1
            failed = true
            break
          }
        }

        if (disposed || renderStopped || !started) return

        // If a newer state arrived while awaiting the bridge, converge to it immediately without waiting for retry backoff.
        if (superseded || desiredView !== targetView) {
          retryAttempts = 0
          continue
        }

        if (failed) {
          if (retryAttempts < maxRetryAttempts) {
            retryAttempts += 1
            stats.retriesScheduled += 1
            scheduleRetry()
          } else if (targetView.screen === 'CONFIRM') {
            // The confirmation card could not be delivered: never leave it confirmable.
            flow.handleConfirmDeliveryFailure?.()
          }
          break
        }

        // All changed regions succeeded for targetView.
        committedScreen = targetView.screen
        committedConfirmDeliveryIdentity =
          targetView.screen === 'CONFIRM' ? targetView.confirmDeliveryIdentity : null
        retryAttempts = 0
        if (desiredView === targetView) {
          break
        }
      }
    } finally {
      inFlight = false
    }
  }

  const ensureDrain = (): Promise<void> => {
    if (disposed || renderStopped || !started || desiredView === null) {
      return Promise.resolve()
    }
    if (drainPromise !== null) {
      return drainPromise
    }
    const current = drainLoop()
    drainPromise = current
    // A no-op drain can finish before assignment. Clear only after assignment,
    // so its resolved promise cannot permanently occupy the single-flight slot.
    const clearCurrent = (): void => {
      if (drainPromise === current) drainPromise = null
    }
    void current.then(clearCurrent, clearCurrent)
    return current
  }

  const scheduleCadenceDrain = (delayMs: number): void => {
    if (cadenceTimer !== null || disposed || !started) return
    cadenceTimer = scheduler.setTimeout(() => {
      cadenceTimer = null
      if (disposed || renderStopped || !started || desiredView === null) return
      void ensureDrain()
    }, delayMs)
  }

  const render = async (input: LensViewModel | string): Promise<void> => {
    if (disposed || renderStopped || !started || committedRegions === null) return
    const nextView = normalizeToViewModel(input)

    const diffKeys = getChangedRegionKeys(nextView.regions, committedRegions)
    const styleChangeNeeded = needsStyleRebuild(nextView)
    if (
      !styleChangeNeeded &&
      diffKeys.length === 0 &&
      !inFlight &&
      retryTimer === null &&
      cadenceTimer === null
    ) {
      committedScreen = nextView.screen
      committedConfirmDeliveryIdentity =
        nextView.screen === 'CONFIRM' ? nextView.confirmDeliveryIdentity : null
      stats.skippedNoOpRenders += 1
      return
    }

    const isPartialTranscriptOnly =
      !styleChangeNeeded &&
      nextView.screen === 'LISTENING' &&
      nextView.cadenceHint === 'transcript' &&
      committedScreen === 'LISTENING' &&
      diffKeys.length === 1 &&
      diffKeys[0] === 'primary'

    const isCountdownOnly =
      !styleChangeNeeded &&
      nextView.screen === 'WAITING' &&
      nextView.cadenceHint === 'countdown' &&
      committedScreen === 'WAITING' &&
      diffKeys.length === 1 &&
      diffKeys[0] === 'footer'

    desiredView = nextView
    retryAttempts = 0

    if (isPartialTranscriptOnly && transcriptMinIntervalMs > 0) {
      const elapsed = now() - lastTranscriptUpgradeAtMs
      if (elapsed < transcriptMinIntervalMs) {
        stats.throttledRenders += 1
        clearRetryTimer()
        scheduleCadenceDrain(Math.max(1, transcriptMinIntervalMs - elapsed))
        return
      }
    }

    if (isCountdownOnly && countdownMinIntervalMs > 0) {
      const elapsed = now() - lastCountdownUpgradeAtMs
      if (elapsed < countdownMinIntervalMs) {
        stats.throttledRenders += 1
        clearRetryTimer()
        scheduleCadenceDrain(Math.max(1, countdownMinIntervalMs - elapsed))
        return
      }
    }

    if (debounceMs > 0 && (isPartialTranscriptOnly || isCountdownOnly)) {
      stats.throttledRenders += 1
      clearRetryTimer()
      scheduleCadenceDrain(debounceMs)
      return
    }

    // Immediate transition (screen change, style rebuild, status change, shortage/PAID/CONFIRM/OFFLINE, final transcript):
    // cancel any pending cadence/retry timers and drain immediately.
    clearRenderTimers()
    await ensureDrain()
  }

  const flush = async (): Promise<void> => {
    if (drainPromise !== null) {
      await drainPromise
    }
  }

  const handleEvent = (event: EvenHubEvent): void => {
    if (disposed) return

    // Menu clicks are ignored entirely unless the off-by-default gate is enabled.
    if (event.menuItemClickEvent) {
      if (enableMenuEvents && typeof flow.handleMenuItem === 'function') {
        const itemId = event.menuItemClickEvent.itemID
        if (typeof itemId === 'number' && Number.isInteger(itemId) && itemId > 0) {
          flow.handleMenuItem(itemId)
        }
      }
      return
    }

    // Audio PCM events: forward ONLY Glasses frames while gated native mic is actively open;
    // NEVER allow audio-only events to fall through to CLICK_EVENT.
    if (event.audioEvent) {
      if (
        micOpen &&
        micSessionVoiceId !== null &&
        event.audioEvent.source === AudioInputSource.Glasses &&
        event.audioEvent.audioPcm instanceof Uint8Array
      ) {
        flow.sendVoiceAudioFrame(event.audioEvent.audioPcm, { source: 'native' })
      }
      return
    }

    const sysType = eventTypeOf(event.sysEvent)
    const textType = eventTypeOf(event.textEvent)

    // No input envelope (e.g. non-input event) MUST NEVER trigger tap or exit.
    if (sysType === null && textType === null) {
      return
    }

    // Long-press release is always ignored. Long press is ignored unless its gate is enabled.
    if (
      sysType === OsEventTypeList.LONG_PRESS_RELEASE_EVENT ||
      textType === OsEventTypeList.LONG_PRESS_RELEASE_EVENT
    ) {
      return
    }
    if (
      sysType === OsEventTypeList.LONG_PRESS_EVENT ||
      textType === OsEventTypeList.LONG_PRESS_EVENT
    ) {
      if (enableLongPress && typeof flow.handleLongPress === 'function') {
        flow.handleLongPress()
      }
      return
    }

    // Root double-tap ALWAYS stops recording/discards transient voice/draft FIRST,
    // cancels pending throttled/retry render timers, then routes to OS exit confirmation mode 1.
    if (
      sysType === OsEventTypeList.DOUBLE_CLICK_EVENT ||
      textType === OsEventTypeList.DOUBLE_CLICK_EVENT
    ) {
      renderStopped = true
      desiredView = null
      clearRenderTimers()
      flow.handleDoubleTapExit()
      stopNativeMic()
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
      const current = flow.getState()
      // A multi-region proposal is confirmable as soon as its financial proposal,
      // action prompt, and CONFIRM container layout (or active plain fallback) have
      // been delivered. Pending decorative frames (e.g. 150ms `> Tap to send`) must
      // NOT block confirmation, whereas a new/different undelivered proposal MUST block.
      const styleCommittedForConfirm =
        styleFallbackActive || committedStyleVariant === current.lensView.styles.variant
      const confirmProposalDelivered =
        current.lensView.confirmDeliveryIdentity !== null
          ? committedConfirmDeliveryIdentity === current.lensView.confirmDeliveryIdentity
          : regionsEqual(committedRegions, current.lensView.regions)
      if (
        current.screen === 'CONFIRM' &&
        (committedScreen !== 'CONFIRM' ||
          !confirmProposalDelivered ||
          !styleCommittedForConfirm)
      ) {
        return
      }
      flow.handleTap()
    }
  }

  const dispose = (): void => {
    if (disposed) return
    disposed = true
    clearRenderTimers()
    desiredView = null
    stopNativeMic()
    if (allowNativeAudioHooks) {
      flow.attachNativeAudioHooks(null)
    }
    unsubscribe?.()
    unsubscribe = null
  }

  const start = async (): Promise<StartUpPageCreateResult> => {
    const initialView = flow.getState().lensView
    stats.startupCalls += 1
    const startupContainer = buildTillStartupContainer(initialView, {
      plainFallback: styleFallbackActive,
    })
    stats.totalPayloadBytes += measureWirePayloadBytes(startupContainer)
    let result: StartUpPageCreateResult
    try {
      result = await bridge.createStartUpPageContainer(startupContainer)
    } catch {
      result = StartUpPageCreateResult.invalid
    }

    // If styled startup container is rejected by host, retry once with plain fallback styles.
    if (result !== StartUpPageCreateResult.success && !styleFallbackActive && !disposed) {
      activateStyleFallback()
      stats.startupCalls += 1
      const fallbackContainer = buildTillStartupContainer(initialView, { plainFallback: true })
      stats.totalPayloadBytes += measureWirePayloadBytes(fallbackContainer)
      try {
        result = await bridge.createStartUpPageContainer(fallbackContainer)
      } catch {
        result = StartUpPageCreateResult.invalid
      }
    }

    startupResult = result
    if (disposed) {
      return result
    }
    if (result === StartUpPageCreateResult.success) {
      started = true
      committedRegions = { ...initialView.regions }
      committedScreen = initialView.screen
      committedStyleVariant = styleFallbackActive ? 'plain' : initialView.styles.variant
      committedConfirmDeliveryIdentity =
        initialView.screen === 'CONFIRM' ? initialView.confirmDeliveryIdentity : null
      if (allowNativeAudioHooks) {
        flow.attachNativeAudioHooks({
          startCapture: startNativeMic,
          stopCapture: () => stopNativeMic(),
        })
      }
      unsubscribe = bridge.onEvenHubEvent(handleEvent)

      // Reconcile if flow state changed while createStartUpPageContainer was in flight.
      const latestView = flow.getState().lensView
      if (!regionsEqual(latestView.regions, committedRegions) || needsStyleRebuild(latestView)) {
        void render(latestView)
      }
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
      return committedRegions ? joinRegions(committedRegions) : null
    },
    get lastRenderedRegions() {
      return committedRegions ? { ...committedRegions } : null
    },
    get lastRenderedStyleVariant() {
      return committedStyleVariant
    },
    get styleFallbackActive() {
      return styleFallbackActive
    },
    get micOpen() {
      return micOpen
    },
    start,
    render,
    flush,
    getRenderStats(): TillRenderStats {
      return {
        ...stats,
        styleFallbackActive,
        committedStyleVariant,
        committedConfirmDeliveryIdentity,
        inFlight,
      }
    },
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
