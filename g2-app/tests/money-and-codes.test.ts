/**
 * OFFLINE UNIT TESTS ONLY (no live backend, no real TON network, no physical G2 hardware).
 *
 * Verifies exact BigInt/string nano arithmetic, collision-safe ASCII full-code display refs,
 * public origin/WS URL derivation, strict `?preview=1` detection, origin-scoped session storage,
 * and HTTP client contracts for `/pair`, `/demo/transactions`, and `/demo/messages`.
 */
import { describe, expect, it, vi } from 'vitest'
import { ApiError, fetchDemoMessages, pairWithBackend, submitDemoTransaction } from '../src/api'
import { computeDisplayRefs, toAsciiSafe } from '../src/codes'
import {
  DEFAULT_API_BASE_URL,
  deriveWebSocketUrl,
  isPreviewMode,
  normalizeApiBaseUrl,
  resolveRuntimeConfig,
} from '../src/config'
import {
  addNano,
  compareNano,
  formatGram,
  isValidNanoString,
  parseDecimalGramToNano,
  parseNano,
  subNanoClampZero,
} from '../src/money'
import { clearSession, loadSession, saveSession, sessionStorageKey, type StorageLike } from '../src/storage'

function createMemoryStorage(): StorageLike & { dump(): Record<string, string> } {
  const map = new Map<string, string>()
  return {
    getItem: key => map.get(key) ?? null,
    setItem: (key, value) => {
      map.set(key, value)
    },
    removeItem: key => {
      map.delete(key)
    },
    dump: () => Object.fromEntries(map.entries()),
  }
}

describe('exact string/BigInt nano money arithmetic', () => {
  it('formats decimal-string nano amounts accurately including values beyond JS MAX_SAFE_INTEGER', () => {
    expect(formatGram('0')).toBe('0')
    expect(formatGram('0', { includeAsset: true })).toBe('0 GRAM')
    expect(formatGram('1')).toBe('0.000000001')
    expect(formatGram('500000000')).toBe('0.5')
    expect(formatGram('500000000', { includeAsset: true })).toBe('0.5 GRAM')
    expect(formatGram('500000001')).toBe('0.500000001')
    expect(formatGram('1000000000', { includeAsset: true })).toBe('1 GRAM')
    expect(formatGram('1050000000')).toBe('1.05')
    // Exceeds 2^53 - 1 (9007199254740991) — floating point would corrupt trailing digits.
    expect(formatGram('9007199254740993123456789')).toBe('9007199254740993.123456789')
  })

  it('rejects non-decimal, float, negative, and malformed nano strings', () => {
    expect(isValidNanoString('500000000')).toBe(true)
    expect(isValidNanoString('0')).toBe(true)
    expect(isValidNanoString('-1')).toBe(false)
    expect(isValidNanoString('0.5')).toBe(false)
    expect(isValidNanoString('1e9')).toBe(false)
    expect(isValidNanoString(' 500 ')).toBe(false)
    expect(isValidNanoString('')).toBe(false)
    expect(isValidNanoString(500000000)).toBe(false)
    expect(() => parseNano('0.5')).toThrow()
    expect(() => parseNano('-10')).toThrow()
  })

  it('performs exact BigInt add, clamped subtraction, comparison, and decimal parsing', () => {
    expect(addNano('300000000', '200000000')).toBe('500000000')
    expect(subNanoClampZero('500000000', '300000000')).toBe('200000000')
    expect(subNanoClampZero('500000000', '600000000')).toBe('0')
    expect(compareNano('500000000', '500000000')).toBe(0)
    expect(compareNano('300000000', '500000000')).toBe(-1)
    expect(compareNano('600000000', '500000000')).toBe(1)
    expect(parseDecimalGramToNano('0.5')).toBe('500000000')
    expect(parseDecimalGramToNano('12.000000001')).toBe('12000000001')
    expect(() => parseDecimalGramToNano('0.1234567891')).toThrow()
    expect(() => parseDecimalGramToNano('-0.5')).toThrow()
  })
})

describe('full-code collision-safe display references and ASCII safety', () => {
  it('uses 6-char ASCII suffix by default and shares references for repeated identical codes', () => {
    const refs = computeDisplayRefs(['TILL-7F3K9Q2M6R8X', 'TILL-7F3K9Q2M6R8X'])
    expect(refs.get('TILL-7F3K9Q2M6R8X')).toBe('...2M6R8X')
  })

  it('extends suffixes automatically when distinct full codes collide, up to full code if needed', () => {
    const refs = computeDisplayRefs([
      'TILL-AAAAA12M6R8X',
      'TILL-BBBBB22M6R8X',
      'TILL-999999XYZ999',
    ])
    expect(refs.get('TILL-AAAAA12M6R8X')).toBe('...12M6R8X')
    expect(refs.get('TILL-BBBBB22M6R8X')).toBe('...22M6R8X')
    expect(refs.get('TILL-999999XYZ999')).toBe('...XYZ999')

    const extreme = computeDisplayRefs(['TILL-A23456789ABC', 'TILL-B23456789ABC'])
    expect(extreme.get('TILL-A23456789ABC')).toBe('TILL-A23456789ABC')
    expect(extreme.get('TILL-B23456789ABC')).toBe('TILL-B23456789ABC')
  })

  it('normalizes typographic glyphs to clean printable ASCII fallbacks', () => {
    expect(toAsciiSafe('0.5 GRAM → @alex · …2M6R8X')).toBe('0.5 GRAM -> @alex | ...2M6R8X')
  })
})

describe('runtime config, ws/wss derivation, and origin-scoped session storage', () => {
  it('M8: ?voice=sim enables the voice kit flag only against a loopback backend', () => {
    expect(resolveRuntimeConfig({}, '?voice=sim').voiceSimMode).toBe(true)
    expect(resolveRuntimeConfig({ VITE_API_BASE_URL: 'http://localhost:8713' }, '?voice=sim').voiceSimMode).toBe(true)
    expect(resolveRuntimeConfig({ VITE_API_BASE_URL: 'https://abc-def.trycloudflare.com' }, '?voice=sim').voiceSimMode).toBe(false)
    expect(resolveRuntimeConfig({ VITE_API_BASE_URL: 'http://192.168.1.50:8000' }, '?voice=sim').voiceSimMode).toBe(false)
    expect(resolveRuntimeConfig({}, '?voice=sim&voice=sim').voiceSimMode).toBe(false)
    expect(resolveRuntimeConfig({}, '?voice=on').voiceSimMode).toBe(false)
    expect(resolveRuntimeConfig({}, '').voiceSimMode).toBe(false)
  })

  it('defaults to http://127.0.0.1:8000 and derives ws/wss correctly without query tokens', () => {
    expect(normalizeApiBaseUrl(undefined)).toBe(DEFAULT_API_BASE_URL)
    expect(deriveWebSocketUrl('http://127.0.0.1:8000')).toBe('ws://127.0.0.1:8000/ws')
    expect(deriveWebSocketUrl('https://till.example.com/')).toBe('wss://till.example.com/ws')

    const localCfg = resolveRuntimeConfig({}, '?preview=1')
    expect(localCfg).toEqual({
      apiBaseUrl: 'http://127.0.0.1:8000',
      wsUrl: 'ws://127.0.0.1:8000/ws',
      previewMode: true,
      voiceSimMode: false,
      isLoopback: true,
      isInsecureRemote: false,
    })

    const remoteHttps = resolveRuntimeConfig({ VITE_API_BASE_URL: 'https://pay.till.test' }, '')
    expect(remoteHttps.wsUrl).toBe('wss://pay.till.test/ws')
    expect(remoteHttps.previewMode).toBe(false)
    expect(remoteHttps.isInsecureRemote).toBe(false)

    const remoteHttp = resolveRuntimeConfig({ VITE_API_BASE_URL: 'http://192.168.1.50:8000' }, '')
    expect(remoteHttp.wsUrl).toBe('ws://192.168.1.50:8000/ws')
    expect(remoteHttp.isInsecureRemote).toBe(true)

    expect(isPreviewMode('?preview=1')).toBe(true)
    expect(isPreviewMode('?preview=0')).toBe(false)
    expect(isPreviewMode('')).toBe(false)

    expect(() => normalizeApiBaseUrl('ftp://example.com')).toThrow()
    expect(() => normalizeApiBaseUrl('https://user:pass@example.com')).toThrow()
    expect(() => normalizeApiBaseUrl('https://example.com?token=secret')).toThrow()
  })

  it('scopes persisted session tokens strictly by API origin and expires stale sessions', () => {
    const storage = createMemoryStorage()
    const now = Date.parse('2026-11-23T08:00:00Z')

    saveSession(
      'http://127.0.0.1:8000',
      { token: 'tok-local', expires_at: '2026-11-24T08:00:00Z' },
      storage,
    )
    saveSession(
      'https://staging.till.test',
      { token: 'tok-staging', expires_at: '2026-11-24T08:00:00Z' },
      storage,
    )

    expect(sessionStorageKey('http://127.0.0.1:8000')).not.toBe(
      sessionStorageKey('https://staging.till.test'),
    )
    expect(loadSession('http://127.0.0.1:8000', storage, now)?.token).toBe('tok-local')
    expect(loadSession('https://staging.till.test', storage, now)?.token).toBe('tok-staging')

    // Expired session is automatically cleared and returns null.
    const afterExpiry = Date.parse('2026-11-25T00:00:00Z')
    expect(loadSession('http://127.0.0.1:8000', storage, afterExpiry)).toBeNull()
    expect(storage.getItem(sessionStorageKey('http://127.0.0.1:8000'))).toBeNull()

    clearSession('https://staging.till.test', storage)
    expect(loadSession('https://staging.till.test', storage, now)).toBeNull()
  })
})

describe('pairing and mock demo HTTP client contracts', () => {
  it('posts pairing_code to POST /pair and never echoes the code or token in logs/errors', async () => {
    const logSpy = vi.spyOn(console, 'log').mockImplementation(() => {})
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      const mockFetch = vi.fn<typeof fetch>().mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            session_token: 'opaque-secret-token-xyz',
            expires_at: '2026-11-24T08:00:00Z',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )

      const session = await pairWithBackend('http://127.0.0.1:8000', '123456', mockFetch)
      expect(session).toEqual({
        token: 'opaque-secret-token-xyz',
        expires_at: '2026-11-24T08:00:00Z',
      })
      expect(mockFetch).toHaveBeenCalledWith(
        'http://127.0.0.1:8000/pair',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ pairing_code: '123456' }),
        }),
      )
      expect(logSpy).not.toHaveBeenCalled()
      expect(errSpy).not.toHaveBeenCalled()

      // Rejects invalid code format before making network call.
      await expect(pairWithBackend('http://127.0.0.1:8000', 'abc', mockFetch)).rejects.toBeInstanceOf(
        ApiError,
      )
      expect(mockFetch).toHaveBeenCalledTimes(1)
    } finally {
      logSpy.mockRestore()
      errSpy.mockRestore()
    }
  })

  it('calls authenticated /demo/transactions and /demo/messages with Bearer token and decimal-string nano', async () => {
    const mockFetch = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ simulation: true, tx_hash: 'mock-tx-1', amount_nano: '500000000' }),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            simulation: true,
            messages: [
              { message_id: 101, chat_id: 1001, text: 'Pay 0.5 GRAM · TILL-7F3K9Q2M6R8X' },
            ],
          }),
          { status: 200 },
        ),
      )

    const txRes = await submitDemoTransaction(
      'http://127.0.0.1:8000',
      'bearer-tok',
      { code: 'TILL-7F3K9Q2M6R8X', amount_nano: '500000000' },
      mockFetch,
    )
    expect(txRes.simulation).toBe(true)
    expect(mockFetch).toHaveBeenNthCalledWith(
      1,
      'http://127.0.0.1:8000/demo/transactions',
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({ Authorization: 'Bearer bearer-tok' }),
        body: JSON.stringify({ code: 'TILL-7F3K9Q2M6R8X', amount_nano: '500000000' }),
      }),
    )

    const msgRes = await fetchDemoMessages('http://127.0.0.1:8000', 'bearer-tok', mockFetch)
    expect(msgRes.simulation).toBe(true)
    expect(msgRes.messages).toHaveLength(1)
    expect(msgRes.messages[0].text).toContain('TILL-7F3K9Q2M6R8X')

    // Rejects non-decimal or zero nano amounts client-side.
    await expect(
      submitDemoTransaction(
        'http://127.0.0.1:8000',
        'bearer-tok',
        { code: 'TILL-7F3K9Q2M6R8X', amount_nano: '0.5' },
        mockFetch,
      ),
    ).rejects.toBeInstanceOf(ApiError)
  })
})
