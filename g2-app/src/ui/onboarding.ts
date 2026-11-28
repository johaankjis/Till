/**
 * M10 companion onboarding model (docs/77 §4.1/§4.2) — a PURE state machine.
 *
 * Covers the three entries:
 * - the guided create flow: Welcome -> Business -> Wallet & time zone -> one-time key
 *   reveal -> Telegram customers -> Pair glasses -> Done -> Dashboard;
 * - the returning-merchant (key) flow: masked key -> identity + "Pair this device";
 * - the pairing-code flow: masked 6-digit code -> pair -> Dashboard.
 *
 * The machine owns NO secrets: the one-time merchant key lives in the DOM (shown once)
 * and in the MerchantConsole's memory (docs/77 §4.2); this state only tracks whether
 * the reveal is still on screen, whether the "I stored this key somewhere safe"
 * checkbox gates Continue, and which step is visible. `key-continue` is REFUSED
 * (state unchanged) while the checkbox is unchecked — the reveal is destroy-to-
 * continue (§2.7).
 */

import type { MerchantProfile } from '../merchant-contract'

/** Step indicator labels for the create flow (docs/77 §4.2). */
export const CREATE_STEP_LABELS: readonly string[] = Object.freeze([
  'Business',
  'Wallet & time zone',
  'Customers',
  'Glasses',
  'Done',
])

export type OnboardingScreen =
  | 'welcome'
  | 'create-business'
  | 'create-wallet'
  | 'create-key'
  | 'create-telegram'
  | 'create-pair'
  | 'create-done'
  | 'return-key'
  | 'return-ready'
  | 'pair-code'

export interface OnboardingState {
  readonly screen: OnboardingScreen
  /** Index into CREATE_STEP_LABELS while in the create flow; -1 otherwise. */
  readonly stepIndex: number
  /** "I stored this key somewhere safe" checkbox (gates Continue on the reveal). */
  readonly keyStoredConfirmed: boolean
  /** The registered profile once the create flow reaches/ passes the key reveal. */
  readonly registeredProfile: MerchantProfile | null
  /** True once Continue destroyed the one-time key reveal from the DOM. */
  readonly keyRevealDismissed: boolean
  readonly notice: string | null
  readonly error: string | null
}

export function initialOnboarding(notice: string | null = null): OnboardingState {
  return {
    screen: 'welcome',
    stepIndex: -1,
    keyStoredConfirmed: false,
    registeredProfile: null,
    keyRevealDismissed: false,
    notice,
    error: null,
  }
}

const STEP_INDEX_BY_SCREEN: Readonly<Record<OnboardingScreen, number>> = Object.freeze({
  welcome: -1,
  'create-business': 0,
  'create-wallet': 1,
  'create-key': 1,
  'create-telegram': 2,
  'create-pair': 3,
  'create-done': 4,
  'return-key': -1,
  'return-ready': -1,
  'pair-code': -1,
})

function withScreen(state: OnboardingState, screen: OnboardingScreen): OnboardingState {
  return { ...state, screen, stepIndex: STEP_INDEX_BY_SCREEN[screen], error: null }
}

export type OnboardingEvent =
  | { type: 'start-create' }
  | { type: 'start-return-key' }
  | { type: 'start-pair-code' }
  | { type: 'business-next' }
  | { type: 'wallet-back' }
  | { type: 'wallet-submitted'; profile: MerchantProfile }
  | { type: 'key-stored-change'; confirmed: boolean }
  | { type: 'key-continue' }
  | { type: 'telegram-skip' }
  | { type: 'telegram-continue' }
  | { type: 'pair-done' }
  | { type: 'return-key-loaded'; profile: MerchantProfile }
  | { type: 'restart' }
  | { type: 'notice'; message: string | null }
  | { type: 'error'; message: string | null }

/**
 * Pure reducer. Invalid or gated transitions return the state unchanged:
 * - `key-continue` is refused while `keyStoredConfirmed` is false (destroy-to-continue);
 * - create-flow steps refuse to advance without a registered profile;
 * - unknown events anywhere are ignored.
 */
export function onboardingReduce(state: OnboardingState, event: OnboardingEvent): OnboardingState {
  switch (event.type) {
    case 'start-create':
      return withScreen(state, 'create-business')
    case 'start-return-key':
      return withScreen(state, 'return-key')
    case 'start-pair-code':
      return withScreen(state, 'pair-code')
    case 'business-next':
      if (state.screen !== 'create-business') return state
      return withScreen(state, 'create-wallet')
    case 'wallet-back':
      if (state.screen !== 'create-wallet') return state
      return withScreen(state, 'create-business')
    case 'wallet-submitted':
      if (state.screen !== 'create-wallet') return state
      return {
        ...withScreen(state, 'create-key'),
        registeredProfile: event.profile,
      }
    case 'key-stored-change':
      if (state.screen !== 'create-key') return state
      return { ...state, keyStoredConfirmed: event.confirmed === true }
    case 'key-continue':
      // Destroy-to-continue: the checkbox MUST be checked (docs/77 §4.2 step 2).
      if (state.screen !== 'create-key' || !state.keyStoredConfirmed) return state
      return { ...withScreen(state, 'create-telegram'), keyRevealDismissed: true }
    case 'telegram-skip':
    case 'telegram-continue':
      if (state.screen !== 'create-telegram') return state
      return withScreen(state, 'create-pair')
    case 'pair-done':
      if (state.screen !== 'create-pair' && state.screen !== 'return-ready') return state
      return withScreen(state, 'create-done')
    case 'return-key-loaded':
      if (state.screen !== 'return-key') return state
      return {
        ...withScreen(state, 'return-ready'),
        registeredProfile: event.profile,
      }
    case 'restart':
      return initialOnboarding(state.notice)
    case 'notice':
      return { ...state, notice: event.message }
    case 'error':
      return { ...state, error: event.message }
  }
}

// ---------------------------------------------------------------------------
// Time zone suggestions (docs/77 §4.2 step 2)
// ---------------------------------------------------------------------------

/**
 * `Intl.supportedValuesOf('timeZone')` read defensively: an array of zone names, or
 * null when the API is unavailable (older runtimes). Never throws.
 */
export function supportedTimeZones(): readonly string[] | null {
  try {
    const intl = Intl as unknown as { supportedValuesOf?: (key: string) => unknown }
    if (typeof intl.supportedValuesOf !== 'function') return null
    const zones = intl.supportedValuesOf('timeZone')
    if (!Array.isArray(zones)) return null
    return zones.filter((zone): zone is string => typeof zone === 'string' && zone.length > 0)
  } catch {
    return null
  }
}

/**
 * Pure choice of the datalist options and the default value: the browser's resolved
 * zone (prepended when the platform list does not include it), defaulting to it.
 * With no platform list the resolved zone (or nothing) is the only suggestion and the
 * field stays free-text — the server validates the IANA name either way.
 */
export function timeZoneChoices(
  supported: readonly string[] | null,
  resolved: string | null,
): { options: readonly string[]; value: string } {
  const options: string[] = []
  if (resolved !== null && resolved.length > 0) {
    options.push(resolved)
  }
  if (supported !== null) {
    for (const zone of supported) {
      if (!options.includes(zone)) options.push(zone)
    }
  }
  return { options, value: resolved ?? '' }
}
