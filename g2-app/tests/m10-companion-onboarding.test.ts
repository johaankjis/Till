/**
 * M10 companion onboarding model tests (docs/77 §4.1/§4.2).
 *
 * Pure reducer tests: the guided create flow (Welcome -> Business -> Wallet & time
 * zone -> one-time key reveal gated by the "I stored this key somewhere safe"
 * checkbox -> Telegram customers -> Pair glasses -> Done), the returning-merchant
 * (key) flow, and the pairing-code flow, plus the time-zone suggestion helper.
 */
import { describe, expect, it } from 'vitest'
import {
  CREATE_STEP_LABELS,
  initialOnboarding,
  onboardingReduce,
  timeZoneChoices,
  supportedTimeZones,
  type OnboardingState,
} from '../src/ui/onboarding'
import { merchantProfile } from './m9-helpers'

function reducer(state: OnboardingState, events: Parameters<typeof onboardingReduce>[1][]): OnboardingState {
  let next = state
  for (const event of events) next = onboardingReduce(next, event)
  return next
}

describe('M10 onboarding: entry and create flow', () => {
  it('starts on the welcome screen with no step selected and a calm notice when given', () => {
    const fresh = initialOnboarding()
    expect(fresh.screen).toBe('welcome')
    expect(fresh.stepIndex).toBe(-1)
    expect(fresh.notice).toBeNull()
    expect(fresh.keyStoredConfirmed).toBe(false)

    const signedOut = initialOnboarding('Signed out')
    expect(signedOut.notice).toBe('Signed out')
    expect(signedOut.screen).toBe('welcome')
  })

  it('walks the create flow steps with the documented step indicator', () => {
    expect(CREATE_STEP_LABELS).toEqual([
      'Business',
      'Wallet & time zone',
      'Customers',
      'Glasses',
      'Done',
    ])
    let s = reducer(initialOnboarding(), [{ type: 'start-create' }])
    expect(s.screen).toBe('create-business')
    expect(s.stepIndex).toBe(0)

    s = onboardingReduce(s, { type: 'business-next' })
    expect(s.screen).toBe('create-wallet')
    expect(s.stepIndex).toBe(1)

    s = onboardingReduce(s, { type: 'wallet-submitted', profile: merchantProfile() })
    expect(s.screen).toBe('create-key')
    // The one-time key reveal is still part of the Wallet & time zone step.
    expect(s.stepIndex).toBe(1)
    expect(s.registeredProfile?.display_name).toBe(merchantProfile().display_name)

    // The reveal gates Continue behind the "I stored this key somewhere safe" checkbox.
    s = onboardingReduce(s, { type: 'key-stored-change', confirmed: true })
    s = onboardingReduce(s, { type: 'key-continue' })
    expect(s.screen).toBe('create-telegram')
    expect(s.stepIndex).toBe(2)

    s = onboardingReduce(s, { type: 'telegram-skip' })
    expect(s.screen).toBe('create-pair')
    expect(s.stepIndex).toBe(3)

    s = onboardingReduce(s, { type: 'pair-done' })
    expect(s.screen).toBe('create-done')
    expect(s.stepIndex).toBe(4)
  })

  it('accepts Continue from the Telegram step as well as Skip (both skippable paths)', () => {
    const base = reducer(initialOnboarding(), [
      { type: 'start-create' },
      { type: 'business-next' },
      { type: 'wallet-submitted', profile: merchantProfile() },
      { type: 'key-stored-change', confirmed: true },
      { type: 'key-continue' },
    ])
    expect(onboardingReduce(base, { type: 'telegram-continue' }).screen).toBe('create-pair')
    expect(onboardingReduce(base, { type: 'telegram-skip' }).screen).toBe('create-pair')
  })

  it('refuses Continue on the one-time key reveal until "I stored this key somewhere safe" is checked', () => {
    const atReveal = reducer(initialOnboarding(), [
      { type: 'start-create' },
      { type: 'business-next' },
      { type: 'wallet-submitted', profile: merchantProfile() },
    ])
    expect(atReveal.keyStoredConfirmed).toBe(false)

    // Unchecked checkbox: destroy-to-continue REFUSED; the reveal stays on screen.
    const refused = onboardingReduce(atReveal, { type: 'key-continue' })
    expect(refused).toBe(atReveal)
    expect(refused.screen).toBe('create-key')
    expect(refused.keyRevealDismissed).toBe(false)

    // Checked checkbox: Continue destroys the reveal and moves on.
    const confirmed = onboardingReduce(atReveal, { type: 'key-stored-change', confirmed: true })
    expect(confirmed.keyStoredConfirmed).toBe(true)
    const advanced = onboardingReduce(confirmed, { type: 'key-continue' })
    expect(advanced.screen).toBe('create-telegram')
    expect(advanced.keyRevealDismissed).toBe(true)
  })

  it('ignores create-flow events from the wrong screen (no skipping the reveal)', () => {
    const fresh = initialOnboarding()
    expect(onboardingReduce(fresh, { type: 'business-next' })).toBe(fresh)
    expect(onboardingReduce(fresh, { type: 'key-continue' })).toBe(fresh)
    expect(onboardingReduce(fresh, { type: 'telegram-skip' })).toBe(fresh)
    expect(onboardingReduce(fresh, { type: 'pair-done' })).toBe(fresh)

    const atWallet = reducer(fresh, [{ type: 'start-create' }, { type: 'business-next' }])
    expect(onboardingReduce(atWallet, { type: 'key-continue' })).toBe(atWallet)
    // No profile yet: the wallet step cannot jump ahead.
    expect(onboardingReduce(atWallet, { type: 'telegram-continue' })).toBe(atWallet)
  })

  it('restarts to the welcome screen keeping the notice (logout / switch-merchant entry)', () => {
    const deep = reducer(initialOnboarding('Signed out'), [
      { type: 'start-create' },
      { type: 'business-next' },
      { type: 'wallet-submitted', profile: merchantProfile() },
      { type: 'key-stored-change', confirmed: true },
      { type: 'key-continue' },
    ])
    const restarted = onboardingReduce(deep, { type: 'restart' })
    expect(restarted.screen).toBe('welcome')
    expect(restarted.stepIndex).toBe(-1)
    expect(restarted.notice).toBe('Signed out')
    expect(restarted.keyStoredConfirmed).toBe(false)
    expect(restarted.registeredProfile).toBeNull()
    expect(restarted.keyRevealDismissed).toBe(false)
  })
})

describe('M10 onboarding: returning-merchant (key) and pairing-code flows', () => {
  it('returning-merchant flow: masked key step -> identity ready after the profile loads', () => {
    let s = onboardingReduce(initialOnboarding(), { type: 'start-return-key' })
    expect(s.screen).toBe('return-key')
    expect(s.stepIndex).toBe(-1)

    s = onboardingReduce(s, { type: 'return-key-loaded', profile: merchantProfile() })
    expect(s.screen).toBe('return-ready')
    expect(s.registeredProfile?.id).toBe(1)

    // From the identity screen the merchant can pair this device (pair-done accepted).
    s = onboardingReduce(s, { type: 'pair-done' })
    expect(s.screen).toBe('create-done')
  })

  it('refuses return-key-loaded from other screens (only after submitting a key there)', () => {
    const fresh = initialOnboarding()
    expect(onboardingReduce(fresh, { type: 'return-key-loaded', profile: merchantProfile() })).toBe(fresh)
  })

  it('pairing-code flow is its own screen and restarts cleanly', () => {
    const s = onboardingReduce(initialOnboarding(), { type: 'start-pair-code' })
    expect(s.screen).toBe('pair-code')
    expect(s.stepIndex).toBe(-1)
    const back = onboardingReduce(s, { type: 'restart' })
    expect(back.screen).toBe('welcome')
  })

  it('carries error and notice messages without changing the screen', () => {
    const s = onboardingReduce(initialOnboarding(), { type: 'start-pair-code' })
    const errored = onboardingReduce(s, { type: 'error', message: 'Pairing code invalid' })
    expect(errored.screen).toBe('pair-code')
    expect(errored.error).toBe('Pairing code invalid')
    const cleared = onboardingReduce(errored, { type: 'error', message: null })
    expect(cleared.error).toBeNull()
    const noticed = onboardingReduce(cleared, { type: 'notice', message: 'Session ended, pair again' })
    expect(noticed.notice).toBe('Session ended, pair again')
    expect(noticed.screen).toBe('pair-code')
  })
})

describe('M10 onboarding: time zone suggestions (docs/77 §4.2 step 2)', () => {
  it('offers the platform zone list, prepending the resolved browser zone as the default', () => {
    const { options, value } = timeZoneChoices(['Asia/Dubai', 'Europe/Berlin', 'UTC'], 'Europe/Berlin')
    expect(value).toBe('Europe/Berlin')
    expect(options[0]).toBe('Europe/Berlin')
    expect(options).toContain('Asia/Dubai')
    expect(new Set(options).size).toBe(options.length) // no duplicates
  })

  it('prepends a resolved zone that the platform list lacks', () => {
    const { options, value } = timeZoneChoices(['UTC', 'Europe/Berlin'], 'Pacific/Auckland')
    expect(value).toBe('Pacific/Auckland')
    expect(options).toEqual(['Pacific/Auckland', 'UTC', 'Europe/Berlin'])
  })

  it('falls back to the resolved zone only (free text) when Intl.supportedValuesOf is unavailable', () => {
    expect(timeZoneChoices(null, 'Asia/Dubai')).toEqual({ options: ['Asia/Dubai'], value: 'Asia/Dubai' })
    expect(timeZoneChoices(null, null)).toEqual({ options: [], value: '' })
  })

  it('reads Intl.supportedValuesOf defensively (an array of strings, or null)', () => {
    const zones = supportedTimeZones()
    if (zones !== null) {
      expect(zones.length).toBeGreaterThan(0)
      expect(zones).toContain('Asia/Dubai')
    } else {
      expect(zones).toBeNull()
    }
  })
})
