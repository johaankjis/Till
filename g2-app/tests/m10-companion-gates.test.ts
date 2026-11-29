/**
 * M10 companion gate tests (docs/77 §2.8, §4.3, §4.4).
 *
 * Covers:
 * - the "Simulate customer payment (mock chain)" gate: unavailable without ?preview=1,
 *   without snapshot.simulation === true, outside mode === 'mock', or without an active
 *   session (the ONLY developer-mode addition to merchant views);
 * - the environment pill (§3.3) and voice readiness mapping;
 * - the MerchantConsole registration key retention for onboarding (docs/77 §4.2):
 *   `register({retainKey:true})` keeps the one-time key IN MEMORY ONLY for the
 *   remaining onboarding steps, while the default keeps no copy (docs/72 §2) and the
 *   key never reaches storage, state, or errors.
 */
import { describe, expect, it, vi } from 'vitest'
import { MerchantConsole } from '../src/merchant-console'
import { KEY_MATERIAL_MESSAGE } from '../src/merchant-contract'
import { normalizeApiBaseUrl } from '../src/config'
import {
  canSimulateCustomerPayment,
  envPill,
  mockPaymentGateReason,
  voiceReadiness,
  type MockPaymentGateInput,
} from '../src/ui/dashboard-model'
import {
  jsonResponse,
  MERCHANT_KEY,
  merchantProfile,
  recordedFetch,
  registerBody,
} from './m9-helpers'

const BASE = 'http://127.0.0.1:8000'

function gate(overrides: Partial<MockPaymentGateInput> = {}): MockPaymentGateInput {
  return { previewMode: true, simulation: true, mode: 'mock', hasSession: true, ...overrides }
}

describe('M10 gate: Simulate customer payment (mock chain)', () => {
  it('is available only with every gate open (preview + simulation + mock mode + session)', () => {
    expect(canSimulateCustomerPayment(gate())).toBe(true)
  })

  it('is unavailable without ?preview=1 (developer mode off)', () => {
    expect(canSimulateCustomerPayment(gate({ previewMode: false }))).toBe(false)
    expect(mockPaymentGateReason(gate({ previewMode: false }))).toContain('developer mode')
  })

  it('is unavailable without snapshot.simulation === true', () => {
    expect(canSimulateCustomerPayment(gate({ simulation: false }))).toBe(false)
    expect(mockPaymentGateReason(gate({ simulation: false }))).toContain('not simulated')
  })

  it('is unavailable in testnet mode (simulation=false / mode=testnet-demo)', () => {
    expect(canSimulateCustomerPayment(gate({ mode: 'testnet-demo', simulation: false }))).toBe(false)
    expect(mockPaymentGateReason(gate({ mode: 'testnet-demo', simulation: false }))).toContain(
      'outside mock payment mode',
    )
  })

  it('is unavailable without an active session', () => {
    expect(canSimulateCustomerPayment(gate({ hasSession: false }))).toBe(false)
    expect(mockPaymentGateReason(gate({ hasSession: false }))).toContain('Pair with the backend first')
  })

  it('reports ok only when every gate passes', () => {
    expect(mockPaymentGateReason(gate())).toBe('ok')
  })
})

describe('M10 environment pill (§3.3, always visible)', () => {
  it('shows Simulation · mock payments for simulation=true mode=mock', () => {
    expect(envPill({ snapshot: { simulation: true, mode: 'mock' }, connected: true })).toEqual({
      label: 'Simulation · mock payments',
      tone: 'warning',
    })
  })

  it('shows Testnet demo for mode=testnet-demo', () => {
    expect(envPill({ snapshot: { simulation: false, mode: 'testnet-demo' }, connected: true })).toEqual({
      label: 'Testnet demo',
      tone: 'accent',
    })
  })

  it('shows the snapshot environment even while disconnected (the connection dot reports Offline separately)', () => {
    expect(envPill({ snapshot: null, connected: false })).toEqual({ label: 'Offline', tone: 'neutral' })
    // A stale-but-authoritative last snapshot still names the environment honestly.
    expect(envPill({ snapshot: { simulation: true, mode: 'mock' }, connected: false })).toEqual({
      label: 'Simulation · mock payments',
      tone: 'warning',
    })
  })

  it('never implies real money or mainnet for an unknown connected mode', () => {
    const pill = envPill({ snapshot: { simulation: true, mode: 'unknown-chain' }, connected: true })
    expect(pill.label).not.toContain('mainnet')
    expect(pill.label).not.toContain('real')
    expect(pill.tone).toBe('neutral')
  })
})

describe('M10 voice readiness mapping (§4.3 Glasses)', () => {
  it('maps a configured gate to ready', () => {
    expect(voiceReadiness({ previewMode: false, gate: { configured: true, reason: 'ok' } })).toEqual({
      state: 'ready',
      label: 'Voice is ready on this device',
      reason: 'ok',
    })
  })

  it('maps an unconfigured gate in developer mode to simulated', () => {
    const view = voiceReadiness({
      previewMode: true,
      gate: { configured: false, reason: 'Backend voice is offline' },
    })
    expect(view.state).toBe('simulated')
    expect(view.label).toContain('developer mode')
    expect(view.reason).toBe('Live speech recognition is not configured on the server (offline simulated voice only).')
  })

  it('maps an unconfigured gate without developer mode to unavailable with the reason', () => {
    const view = voiceReadiness({
      previewMode: false,
      gate: { configured: false, reason: 'Needs ?voice=sim kit flag' },
    })
    expect(view.state).toBe('unavailable')
    expect(view.reason).toBe('The glasses microphone is only enabled in the simulator kit.')
  })

  it('passes an unknown gate reason through unchanged', () => {
    const view = voiceReadiness({ previewMode: false, gate: { configured: false, reason: 'Something new' } })
    expect(view.reason).toBe('Something new')
  })
})

describe('M10 MerchantConsole: onboarding key retention (docs/77 §4.2)', () => {
  /** Records every storage write (either storage object); proves nothing is persisted. */
  function poisonStorage() {
    const writes: string[] = []
    const fake = {
      getItem: () => null,
      setItem: (k: string, v: string) => {
        writes.push(`${k}=${v}`)
      },
      removeItem: () => undefined,
    }
    vi.stubGlobal('localStorage', fake)
    vi.stubGlobal('sessionStorage', fake)
    return { writes, restore: () => vi.unstubAllGlobals() }
  }

  it('retains the one-time registration key IN MEMORY with retainKey (onboarding steps 3-4)', async () => {
    const storage = poisonStorage()
    try {
      const fetch = recordedFetch([jsonResponse(201, registerBody()), new Error('offline')])
      const console_ = new MerchantConsole({ apiBaseUrl: normalizeApiBaseUrl(BASE), fetchImpl: fetch })
      expect(console_.hasKey()).toBe(false)

      const result = await console_.register(
        { display_name: 'Noor Bakery', wallet_address: '0:' + 'a'.repeat(64), timezone: 'Asia/Dubai' },
        { retainKey: true },
      )
      expect(result.ok).toBe(true)
      if (result.ok) expect(result.value.merchantKey).toBe(MERCHANT_KEY)

      // The key lives in memory for the remaining onboarding steps...
      expect(console_.hasKey()).toBe(true)
      // ...but never in the state, in storage, or in a URL.
      expect(JSON.stringify(console_.getState()).includes(MERCHANT_KEY)).toBe(false)
      expect(storage.writes.length).toBe(0)
      expect(fetch.calls.every(call => !call.url.includes(MERCHANT_KEY))).toBe(true)

      // Steps 3-4 (invite link + pairing code) work without re-pasting the key: the
      // request goes out with the held key (the network is offline in this fixture, so
      // the call fails at the transport layer, NOT at the "no key in use" guard).
      const issue = await console_.issuePairingCode()
      expect(issue.ok).toBe(false)
      if (!issue.ok) expect(issue.message).toContain('pairing code')

      // "Forget key" drops it (Settings action).
      console_.clearKey()
      expect(console_.hasKey()).toBe(false)
    } finally {
      storage.restore()
    }
  })

  it('keeps NO copy by default (docs/72 §2): register() without retainKey stays locked', async () => {
    const fetch = recordedFetch([jsonResponse(201, registerBody())])
    const console_ = new MerchantConsole({ apiBaseUrl: normalizeApiBaseUrl(BASE), fetchImpl: fetch })
    const result = await console_.register({
      display_name: 'Noor Bakery',
      wallet_address: '0:' + 'a'.repeat(64),
      timezone: 'Asia/Dubai',
    })
    expect(result.ok).toBe(true)
    expect(console_.hasKey()).toBe(false)
  })

  it('retained key still refuses key material and never echoes it', async () => {
    const storage = poisonStorage()
    try {
      const fetch = recordedFetch([])
      const console_ = new MerchantConsole({ apiBaseUrl: normalizeApiBaseUrl(BASE), fetchImpl: fetch })
      const result = await console_.register(
        { display_name: 'N', wallet_address: 'one two three four five six seven eight nine ten eleven twelve', timezone: 'Asia/Dubai' },
        { retainKey: true },
      )
      expect(result.ok).toBe(false)
      if (!result.ok) expect(result.message).toBe(KEY_MATERIAL_MESSAGE)
      expect(fetch.calls.length).toBe(0)
      expect(console_.hasKey()).toBe(false)
      expect(storage.writes.length).toBe(0)
    } finally {
      storage.restore()
    }
  })

  it('a retained key unlocked from a returning merchant flows through useMerchantKey unchanged', async () => {
    const fetch = recordedFetch([jsonResponse(200, { merchant: merchantProfile() })])
    const console_ = new MerchantConsole({ apiBaseUrl: normalizeApiBaseUrl(BASE), fetchImpl: fetch })
    const unlocked = await console_.useMerchantKey(MERCHANT_KEY)
    expect(unlocked.ok).toBe(true)
    expect(console_.hasKey()).toBe(true)
    expect(console_.getState().profile?.display_name).toBe(merchantProfile().display_name)
  })
})
