/**
 * M9 merchant console tests (docs/72 §4, §5, §10):
 * - registration validation and the client-side key-material refusal (never sent);
 * - the ONE-TIME merchant key and the in-memory-only key handling (storage untouched);
 * - error-code mapping for every `MERCHANT_ERROR_CODES` entry;
 * - strict response parsing and key redaction for `/merchant/*` + `/pair` + `/session/logout`.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { pairWithBackend, type FetchLike } from '../src/api'
import { saveSession } from '../src/storage'
import {
  fetchMerchantMe,
  isPlausibleMerchantKey,
  issueMerchantPairingCode,
  looksLikeBarePrivateKey,
  looksLikeSeedPhrase,
  logoutSession,
  merchantErrorCopy,
  normalizeDisplayName,
  parseMerchantProfile,
  parseMerchantSummary,
  registerMerchant,
  updateMerchantProfile,
  validateRegisterRequest,
} from '../src/merchant-api'
import { MerchantConsole } from '../src/merchant-console'
import { KEY_MATERIAL_MESSAGE, MERCHANT_ERROR_CODES, MERCHANT_KEY_LENGTH, SEED_PHRASE_MIN_WORDS } from '../src/merchant-contract'
import {
  MERCHANT_KEY,
  MERCHANT_KEY_2,
  merchantProfile,
  merchantSummary,
  pairBody,
  recordedFetch,
  registerBody,
  jsonResponse,
  noneContain,
} from './m9-helpers'

const BASE = 'http://localhost:8000'
const SEED_PHRASE_12 = 'abandon ability able about above absent absorb abstract absurd abuse access accident'
const HEX_64 = '1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef'
const HEX_128 = HEX_64 + HEX_64
const RAW_WALLET = `0:${HEX_64}`

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('M9 key-material pre-checks (docs/72 §4)', () => {
  it('detects seed phrases by word count and bare hex private keys', () => {
    const words: string[] = []
    for (let i = 0; i < SEED_PHRASE_MIN_WORDS; i += 1) words.push(`word${i}`)
    expect(words.length).toBe(12)
    expect(looksLikeSeedPhrase(words.join(' '))).toBe(true)
    expect(looksLikeSeedPhrase(words.slice(0, SEED_PHRASE_MIN_WORDS - 1).join(' '))).toBe(false)
    expect(looksLikeBarePrivateKey(HEX_64)).toBe(true)
    expect(looksLikeBarePrivateKey(`0x${HEX_64}`)).toBe(true)
    expect(looksLikeBarePrivateKey(HEX_128)).toBe(true)
    expect(looksLikeBarePrivateKey(`0x${HEX_128}`)).toBe(true)
    // Raw TON workchain addresses are NOT bare hex (they carry the workchain prefix).
    expect(looksLikeBarePrivateKey(RAW_WALLET)).toBe(false)
    expect(looksLikeBarePrivateKey(`-1:${HEX_64}`)).toBe(false)
  })

  it('refuses seed-phrase-like and bare-hex wallets BEFORE any network call', async () => {
    for (const wallet of [SEED_PHRASE_12, `  ${SEED_PHRASE_12}  `, HEX_64, HEX_128, `0x${HEX_128}`]) {
      const fetch = recordedFetch([])
      const err = await registerMerchant(BASE, { display_name: 'Noor Bakery', wallet_address: wallet, timezone: 'Asia/Dubai' }, fetch)
        .then(() => null)
        .catch(e => e)
      expect(err).not.toBeNull()
      expect(fetch.calls.length).toBe(0)
      expect(err.message).toBe(KEY_MATERIAL_MESSAGE)
    }
  })

  it('never echoes the refused value in the error and accepts real wallet forms locally', async () => {
    const err = await registerMerchant(BASE, { display_name: 'N', wallet_address: SEED_PHRASE_12, timezone: 'Asia/Dubai' }, recordedFetch([]))
      .then(() => null)
      .catch(e => e)
    expect(err.message).toBe(KEY_MATERIAL_MESSAGE)
    expect(err.message.includes('abandon')).toBe(false)

    for (const wallet of [RAW_WALLET, `-1:${HEX_64}`, 'UQApdokVDq4axI8jcx5LdJ4dXvW6pfBcbLDGpmxAyoFcvwSy']) {
      const fetch = recordedFetch([jsonResponse(201, registerBody())])
      await registerMerchant(BASE, { display_name: 'Noor Bakery', wallet_address: wallet, timezone: 'Asia/Dubai' }, fetch)
      expect(fetch.calls.length).toBe(1)
    }
  })

  it('validates display name, timezone, and empty wallet before any network call', () => {
    const cases: Array<[RegisterInput, string]> = [
      [{ display_name: '', wallet_address: RAW_WALLET, timezone: 'Asia/Dubai' }, 'invalid_display_name'],
      [{ display_name: '   ', wallet_address: RAW_WALLET, timezone: 'Asia/Dubai' }, 'invalid_display_name'],
      [{ display_name: 'x'.repeat(65), wallet_address: RAW_WALLET, timezone: 'Asia/Dubai' }, 'invalid_display_name'],
      [{ display_name: 'N', wallet_address: ' ', timezone: 'Asia/Dubai' }, 'invalid_wallet'],
      [{ display_name: 'N', wallet_address: RAW_WALLET, timezone: '' }, 'invalid_timezone'],
      [{ display_name: 'N', wallet_address: RAW_WALLET, timezone: 'x'.repeat(65) }, 'invalid_timezone'],
    ]
    for (const [req, code] of cases) {
      const result = validateRegisterRequest(req)
      expect(result.ok).toBe(false)
      if (!result.ok) expect(result.code).toBe(code)
    }
  })

  it('collapses display name whitespace but preserves the content', () => {
    expect(normalizeDisplayName('  Noor   Bakery (SIM) ')).toBe('Noor Bakery (SIM)')
    expect(normalizeDisplayName('Noor\u0007Bakery')).toBeNull()
  })
})

interface RegisterInput {
  display_name: string
  wallet_address: string
  timezone: string
}

describe('M9 merchant HTTP surface (docs/72 §5)', () => {
  it('registers a merchant and returns the ONE-TIME key (201)', async () => {
    const fetch = recordedFetch([jsonResponse(201, registerBody())])
    const res = await registerMerchant(BASE, { display_name: ' Noor  Bakery ', wallet_address: RAW_WALLET, timezone: 'Asia/Dubai' }, fetch)
    expect(fetch.calls.length).toBe(1)
    expect(fetch.calls[0].url).toBe(`${BASE}/merchants/register`)
    expect(JSON.parse(String(fetch.calls[0].init.body))).toEqual({
      display_name: 'Noor Bakery',
      wallet_address: RAW_WALLET,
      timezone: 'Asia/Dubai',
    })
    expect(res.merchant.display_name).toBe('Merchant One (SIMULATION)')
    expect(res.merchant_key).toBe(MERCHANT_KEY)
    expect(isPlausibleMerchantKey(res.merchant_key)).toBe(true)
    expect(MERCHANT_KEY.length).toBe(MERCHANT_KEY_LENGTH)
  })

  it('refuses implausible keys from a malformed 201 instead of showing garbage', async () => {
    for (const body of [
      registerBody({ merchant_key: 'short' }),
      registerBody({ merchant_key: MERCHANT_KEY_2.slice(0, MERCHANT_KEY_LENGTH - 1) }),
      { merchant: merchantProfile(), merchant_key: 42 },
      { merchant_key: MERCHANT_KEY },
      {},
    ]) {
      const err = await registerMerchant(BASE, { display_name: 'N', wallet_address: RAW_WALLET, timezone: 'Asia/Dubai' }, recordedFetch([jsonResponse(201, body)]))
        .then(() => null)
        .catch(e => e)
      expect(err).not.toBeNull()
      expect(err.message.includes('registration response')).toBe(true)
    }
  })

  it('maps backend error codes to clear messages and never echoes the wallet or key', async () => {
    const cases: Array<[number, unknown, string]> = [
      [409, { detail: { code: 'wallet_in_use', message: 'wallet in use' } }, 'already registered to another merchant'],
      [400, { detail: { code: 'seed_phrase_refused', message: 'nope' } }, KEY_MATERIAL_MESSAGE],
      [400, { detail: { code: 'private_key_refused', message: 'nope' } }, KEY_MATERIAL_MESSAGE],
      [429, { detail: { code: 'rate_limited', message: 'slow down' } }, 'Too many attempts'],
      [404, { detail: 'not found' }, 'unavailable on this backend'],
      [500, { detail: 'boom' }, 'boom'],
    ]
    for (const [status, body, expected] of cases) {
      const err = await registerMerchant(BASE, { display_name: 'N', wallet_address: RAW_WALLET, timezone: 'Asia/Dubai' }, recordedFetch([jsonResponse(status, body)]))
        .then(() => null)
        .catch(e => e)
      expect(err.status).toBe(status)
      expect(err.message).toContain(expected)
      expect(err.message.includes(RAW_WALLET)).toBe(false)
    }
  })

  it('reports unreachable backends without leaking anything', async () => {
    const err = await registerMerchant(BASE, { display_name: 'N', wallet_address: RAW_WALLET, timezone: 'Asia/Dubai' }, recordedFetch([new Error('socket hang up')]))
      .then(() => null)
      .catch(e => e)
    expect(err.message).toContain('Unable to reach backend')
    expect(err.message).not.toContain(RAW_WALLET)
  })

  it('has clear copy for every stable error code', () => {
    for (const code of MERCHANT_ERROR_CODES) {
      const copy = merchantErrorCopy(code, 'fallback')
      expect(copy.length).toBeGreaterThan(0)
      expect(copy).not.toBe('fallback')
    }
    expect(merchantErrorCopy('seed_phrase_refused', 'x')).toBe(KEY_MATERIAL_MESSAGE)
    expect(merchantErrorCopy('private_key_refused', 'x')).toBe(KEY_MATERIAL_MESSAGE)
    expect(merchantErrorCopy('wallet_immutable', 'x')).toContain('cannot be changed')
    expect(merchantErrorCopy('merchant_inactive', 'x')).toContain('suspended')
    expect(merchantErrorCopy('unauthorized', 'x')).toContain('merchant key')
    expect(merchantErrorCopy('unsupported_field', 'x')).toContain('does not accept')
  })

  it('GET /merchant/me sends the key as a bearer header only', async () => {
    const fetch = recordedFetch([jsonResponse(200, { merchant: merchantProfile() })])
    const profile = await fetchMerchantMe(BASE, MERCHANT_KEY, fetch)
    expect(profile.id).toBe(1)
    expect(fetch.calls.length).toBe(1)
    expect(fetch.calls[0].url).toBe(`${BASE}/merchant/me`)
    expect((fetch.calls[0].init.headers as Record<string, string>).Authorization).toBe(`Bearer ${MERCHANT_KEY}`)
    expect(fetch.calls[0].url.includes(MERCHANT_KEY)).toBe(false)
  })

  it('refuses malformed keys before any call and clears them on 401', async () => {
    const fetch = recordedFetch([jsonResponse(401, { detail: 'unauthorized' })])
    for (const badKey of ['', 'till_mk_short', 'not-a-key', `${MERCHANT_KEY}x`]) {
      const err = await fetchMerchantMe(BASE, badKey, fetch).then(() => null).catch(e => e)
      expect(err.message).toContain('does not look like a merchant key')
      expect(fetch.calls.length).toBe(0)
    }
    const err = await fetchMerchantMe(BASE, MERCHANT_KEY_2, fetch).then(() => null).catch(e => e)
    expect(err.status).toBe(401)
    expect(err.unauthorized).toBe(true)
    expect(err.message).not.toContain(MERCHANT_KEY_2)
  })

  it('POST /merchant/profile validates and sends only the editable fields', async () => {
    const fetch = recordedFetch([jsonResponse(200, { merchant: merchantProfile({ display_name: 'Noor Bakery II', timezone: 'Europe/London' }) })])
    const profile = await updateMerchantProfile(BASE, MERCHANT_KEY, { display_name: ' Noor Bakery II ', timezone: ' Europe/London ' }, fetch)
    expect(profile.display_name).toBe('Noor Bakery II')
    expect(JSON.parse(String(fetch.calls[0].init.body))).toEqual({ display_name: 'Noor Bakery II', timezone: 'Europe/London' })

    const noFields = await updateMerchantProfile(BASE, MERCHANT_KEY, {}, recordedFetch([])).then(() => null).catch(e => e)
    expect(noFields.message).toContain('Nothing to update')
    const badName = await updateMerchantProfile(BASE, MERCHANT_KEY, { display_name: '' }, recordedFetch([])).then(() => null).catch(e => e)
    expect(badName.code).toBe('invalid_display_name')
  })

  it('maps wallet_immutable when a profile edit is refused', async () => {
    const fetch = recordedFetch([jsonResponse(400, { detail: { code: 'wallet_immutable', message: 'no' } })])
    const err = await updateMerchantProfile(BASE, MERCHANT_KEY, { timezone: 'Europe/London' }, fetch).then(() => null).catch(e => e)
    expect(err.message).toContain('cannot be changed')
  })

  it('POST /merchant/pairing-code returns a strictly parsed code', async () => {
    const fetch = recordedFetch([jsonResponse(200, { pairing_code: '123456', expires_at: '2026-11-26T09:00:00Z' })])
    const res = await issueMerchantPairingCode(BASE, MERCHANT_KEY, fetch)
    expect(res.pairing_code).toBe('123456')
    expect(fetch.calls[0].url).toBe(`${BASE}/merchant/pairing-code`)
    for (const body of [{}, { pairing_code: 123456 }, { pairing_code: '123456', expires_at: 'not-a-date' }]) {
      const err = await issueMerchantPairingCode(BASE, MERCHANT_KEY, recordedFetch([jsonResponse(200, body)])).then(() => null).catch(e => e)
      expect(err.message).toContain('pairing-code response')
    }
  })

  it('POST /session/logout sends the session bearer and redacts it on errors', async () => {
    const fetch = recordedFetch([jsonResponse(200, { ok: true })])
    await logoutSession(BASE, 'session-token-1', fetch)
    expect(fetch.calls[0].url).toBe(`${BASE}/session/logout`)
    expect((fetch.calls[0].init.headers as Record<string, string>).Authorization).toBe('Bearer session-token-1')

    const failing = recordedFetch([jsonResponse(500, { detail: `token session-token-1 leaked` })])
    const err = await logoutSession(BASE, 'session-token-1', failing).then(() => null).catch(e => e)
    expect(err.message).not.toContain('session-token-1')
  })
})

describe('M9 strict merchant parsing', () => {
  it('accepts a well-formed MerchantSummary and MerchantProfile', () => {
    const summary = merchantSummary()
    expect(parseMerchantSummary(summary)).toEqual(summary)
    const profile = merchantProfile()
    expect(parseMerchantProfile(profile)).toEqual(profile)
    expect(parseMerchantProfile({ ...profile, onboarding_link: null })).toEqual({ ...profile, onboarding_link: null })
  })

  it('drops any malformed summary/profile instead of guessing', () => {
    const summary = merchantSummary()
    for (const bad of [
      undefined,
      null,
      'x',
      [],
      {},
      { ...summary, id: 0 },
      { ...summary, id: '1' },
      { ...summary, id: 1.5 },
      { ...summary, display_name: '' },
      { ...summary, wallet_short: 7 },
      { ...summary, timezone: null },
    ]) {
      expect(parseMerchantSummary(bad)).toBeNull()
    }
    const profile = merchantProfile()
    for (const bad of [
      { ...profile, wallet_address: '' },
      { ...profile, status: 'mystery' },
      { ...profile, onboarding_payload: 42 },
      { ...profile, onboarding_link: 42 },
      { ...profile, created_at: 'whenever' },
    ]) {
      expect(parseMerchantProfile(bad)).toBeNull()
    }
  })

  it('parses the optional /pair merchant summary (older servers omit it)', async () => {
    const withMerchant = recordedFetch([jsonResponse(200, pairBody({ merchant: merchantSummary() }))])
    const session = await pairWithBackend(BASE, '123456', withMerchant)
    expect(session.merchant).toEqual(merchantSummary())
    expect(session.token).toBe('session-token-1')

    const withoutMerchant = recordedFetch([jsonResponse(200, pairBody())])
    const plain = await pairWithBackend(BASE, '123456', withoutMerchant)
    expect(plain.merchant).toBeUndefined()

    const malformed = recordedFetch([jsonResponse(200, pairBody({ merchant: { id: 'one' } }))])
    const dropped = await pairWithBackend(BASE, '123456', malformed)
    expect(dropped.merchant).toBeUndefined()
    expect(dropped.token).toBe('session-token-1')

    // The stored session NEVER carries the merchant summary or the token anywhere else.
    const backing = new Map<string, string>()
    const storage = {
      getItem: (key: string) => backing.get(key) ?? null,
      setItem: (key: string, value: string) => {
        backing.set(key, value)
      },
      removeItem: (key: string) => {
        backing.delete(key)
      },
    }
    saveSession(BASE, session, storage)
    expect(backing.size).toBe(1)
    const stored = JSON.parse(Array.from(backing.values())[0] ?? '{}')
    expect(Object.keys(stored).sort()).toEqual(['expires_at', 'token'])
    expect(JSON.stringify(stored).includes('Merchant One')).toBe(false)
  })
})

describe('M9 MerchantConsole (in-memory key only)', () => {
  interface SpyStorage {
    writes: Array<{ key: string; value: string }>
  }

  function poisonStorage(): SpyStorage {
    const writes: Array<{ key: string; value: string }> = []
    const make = (): Storage => ({
      getItem: () => null,
      setItem: (key: string, value: string) => {
        writes.push({ key, value })
      },
      removeItem: () => undefined,
      clear: () => undefined,
      key: () => null,
      length: 0,
    }) as Storage
    vi.stubGlobal('localStorage', make())
    vi.stubGlobal('sessionStorage', make())
    return { writes }
  }

  function makeConsole(fetch: FetchLike, onChange?: (state: unknown) => void): MerchantConsole {
    return new MerchantConsole({ apiBaseUrl: BASE, fetchImpl: fetch, onChange })
  }

  it('registers, returns the key ONCE, and keeps no copy anywhere', async () => {
    const storage = poisonStorage()
    const fetch = recordedFetch([jsonResponse(201, registerBody())])
    let states = 0
    const console_ = makeConsole(fetch, () => {
      states += 1
    })
    const result = await console_.register({ display_name: 'Noor', wallet_address: RAW_WALLET, timezone: 'Asia/Dubai' })
    expect(result.ok).toBe(true)
    if (result.ok) expect(result.value.merchantKey).toBe(MERCHANT_KEY)
    expect(console_.hasKey()).toBe(false)
    expect(JSON.stringify(console_.getState()).includes(MERCHANT_KEY)).toBe(false)
    expect(storage.writes.length).toBe(0)
    expect(states).toBeGreaterThan(0)
  })

  it('refuses key material through the console with the contract copy', async () => {
    const storage = poisonStorage()
    const fetch = recordedFetch([])
    const console_ = makeConsole(fetch)
    const result = await console_.register({ display_name: 'N', wallet_address: SEED_PHRASE_12, timezone: 'Asia/Dubai' })
    expect(result.ok).toBe(false)
    if (!result.ok) {
      expect(result.message).toBe(KEY_MATERIAL_MESSAGE)
      expect(result.code).toBe('seed_phrase_refused')
    }
    expect(fetch.calls.length).toBe(0)
    expect(storage.writes.length).toBe(0)
  })

  it('holds the used key in memory only: no storage writes, no key in state or errors', async () => {
    const storage = poisonStorage()
    const fetch = recordedFetch([
      jsonResponse(200, { merchant: merchantProfile() }),
      jsonResponse(200, { pairing_code: '654321', expires_at: '2026-11-26T09:05:00Z' }),
      jsonResponse(500, { detail: `bearer ${MERCHANT_KEY} exploded` }),
    ])
    const console_ = makeConsole(fetch)
    const unlocked = await console_.useMerchantKey(MERCHANT_KEY)
    expect(unlocked.ok).toBe(true)
    expect(console_.hasKey()).toBe(true)
    expect(JSON.stringify(console_.getState()).includes(MERCHANT_KEY)).toBe(false)

    const issued = await console_.issuePairingCode()
    expect(issued.ok).toBe(true)
    if (issued.ok) expect(issued.value.pairingCode).toBe('654321')

    // A failing call must not leak the key into the message.
    const failing = await console_.refreshProfile()
    expect(failing.ok).toBe(false)
    if (!failing.ok) expect(failing.message.includes(MERCHANT_KEY)).toBe(false)

    expect(noneContain(MERCHANT_KEY, fetch.calls.map(call => call.url))).toBe(true)
    expect(storage.writes.length).toBe(0)
  })

  it('drops the key from memory on 401 and refuses implausible keys', async () => {
    const storage = poisonStorage()
    const fetch = recordedFetch([jsonResponse(401, { detail: 'unauthorized' })])
    const console_ = makeConsole(fetch)

    const badShape = await console_.useMerchantKey('till_mk_nope')
    expect(badShape.ok).toBe(false)
    expect(fetch.calls.length).toBe(0)

    const rejected = await console_.useMerchantKey(MERCHANT_KEY_2)
    expect(rejected.ok).toBe(false)
    expect(console_.hasKey()).toBe(false)
    expect(console_.getState().profile).toBeNull()
    expect(storage.writes.length).toBe(0)
  })

  it('requires a key for keyed operations and clears everything on clearKey()', async () => {
    const fetch = recordedFetch([])
    const console_ = makeConsole(fetch)
    expect((await console_.issuePairingCode()).ok).toBe(false)
    expect((await console_.refreshProfile()).ok).toBe(false)
    expect((await console_.saveProfile({ display_name: 'X' })).ok).toBe(false)
    expect(fetch.calls.length).toBe(0)

    const unlock = recordedFetch([jsonResponse(200, { merchant: merchantProfile() })])
    const console2 = makeConsole(unlock)
    await console2.useMerchantKey(MERCHANT_KEY)
    console2.clearKey()
    expect(console2.hasKey()).toBe(false)
    expect(console2.getState().profile).toBeNull()
    expect(console2.getState().lastIssuedCode).toBeNull()
  })

  it('pairs this companion with the issued code through the injected pair path', async () => {
    const fetch = recordedFetch([
      jsonResponse(200, { merchant: merchantProfile() }),
      jsonResponse(200, { pairing_code: '975321', expires_at: '2026-11-26T09:05:00Z' }),
    ])
    const console_ = makeConsole(fetch)
    const pairedCodes: string[] = []
    expect((await console_.pairThisCompanion(async code => { pairedCodes.push(code) })).ok).toBe(false)

    await console_.useMerchantKey(MERCHANT_KEY)
    await console_.issuePairingCode()
    const ok = await console_.pairThisCompanion(async code => {
      pairedCodes.push(code)
    })
    expect(ok.ok).toBe(true)
    expect(pairedCodes).toEqual(['975321'])

    const failed = await console_.pairThisCompanion(async () => {
      throw new Error('pairing exploded')
    })
    expect(failed.ok).toBe(false)
    if (!failed.ok) expect(failed.message).toContain('pairing exploded')
  })
})
