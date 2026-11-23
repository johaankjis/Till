/**
 * OFFLINE MILESTONE 4 READINESS TESTS (NO LIVE BACKEND / NO SIMULATOR / NO HARDWARE).
 *
 * Verifies:
 * - Actionable pairing & demo HTTP error messages and secret redaction (never echo pairing codes/tokens)
 * - WebSocket 4403 origin-rejection separation from 4401 auth rejection, disconnect retry metadata,
 *   and immediate manual `reconnectNow()`
 * - Independent provenance derivation: payment mode (`mock` vs `testnet-demo` vs `unknown`) vs
 *   backend voice capability (`live_configured` vs `offline_only` vs `unknown`)
 * - Pre-ACK `voice_id` error recovery (prevents stranding in LISTENING when backend errors before ACK)
 * - Lens screen ASCII safety, 3-line readability, and clear mode labels across states
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import {
  ApiError,
  fetchDemoMessages,
  pairWithBackend,
  submitDemoTransaction,
} from '../src/api'
import {
  deriveBackendVoiceCapability,
  derivePaymentMode,
  TillFlowStore,
} from '../src/flow-state'
import type { ClientCommandMessage, SnapshotMessage } from '../src/types'
import {
  TillWsClient,
  WS_OPEN_READY_STATE,
  type TimerScheduler,
  type WebSocketLike,
  type WsDisconnectMeta,
} from '../src/ws-client'

class FakeClock {
  nowMs: number
  private nextId = 1
  private timers = new Map<number, { fireAt: number; fn: () => void }>()

  constructor(initialIso = '2026-11-23T08:00:00Z') {
    this.nowMs = Date.parse(initialIso)
  }

  readonly now = (): number => this.nowMs

  readonly scheduler: TimerScheduler = {
    setTimeout: (fn, ms) => {
      const id = this.nextId++
      this.timers.set(id, { fireAt: this.nowMs + ms, fn })
      return id as unknown as ReturnType<typeof setTimeout>
    },
    clearTimeout: handle => {
      this.timers.delete(handle as unknown as number)
    },
  }

  advance(ms: number): void {
    const target = this.nowMs + ms
    while (true) {
      let nextEntry: [number, { fireAt: number; fn: () => void }] | null = null
      for (const entry of this.timers.entries()) {
        if (entry[1].fireAt <= target) {
          if (!nextEntry || entry[1].fireAt < nextEntry[1].fireAt) {
            nextEntry = entry
          }
        }
      }
      if (!nextEntry) break
      const [id, item] = nextEntry
      this.timers.delete(id)
      this.nowMs = item.fireAt
      item.fn()
    }
    this.nowMs = target
  }
}

class FakeWebSocket implements WebSocketLike {
  readonly url: string
  readyState = 0
  onopen: ((ev: unknown) => void) | null = null
  onmessage: ((ev: { data: unknown }) => void) | null = null
  onerror: ((ev: unknown) => void) | null = null
  onclose: ((ev: { code?: number; reason?: string }) => void) | null = null
  readonly sent: Array<Record<string, unknown>> = []

  constructor(url: string) {
    this.url = url
  }

  send(data: string | Uint8Array): void {
    if (typeof data === 'string') {
      this.sent.push(JSON.parse(data) as Record<string, unknown>)
    }
  }

  close(code = 1000, reason = ''): void {
    this.readyState = 3
    this.onclose?.({ code, reason })
  }

  open(): void {
    this.readyState = WS_OPEN_READY_STATE
    this.onopen?.({})
  }

  receive(payload: unknown): void {
    this.onmessage?.({ data: JSON.stringify(payload) })
  }

  drop(code = 1006, reason = ''): void {
    this.readyState = 3
    this.onclose?.({ code, reason })
  }
}

function makeSnapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return {
    type: 'snapshot',
    server_time: '2026-11-23T08:00:00Z',
    business_date: '2026-11-23',
    timezone: 'UTC',
    watcher: { status: 'healthy', last_checked_at: '2026-11-23T08:00:00Z' },
    today: { count: 0, total_nano: '0' },
    open_orders: [],
    recent_terminal_orders: [],
    problems: [],
    voice: { live_configured: false },
    simulation: true,
    mode: 'mock',
    ...overrides,
  }
}

function assertLensReadable(lensText: string, maxLines = 3): void {
  expect(lensText).toMatch(/^[\x20-\x7e\n]+$/)
  const lines = lensText.split('\n')
  expect(lines.length).toBeGreaterThanOrEqual(1)
  expect(lines.length).toBeLessThanOrEqual(maxLines)
  for (const line of lines) {
    expect(line.length).toBeLessThanOrEqual(28)
  }
}

describe('M4 API error feedback & secret redaction', () => {
  it('rejects malformed pairing codes locally without network calls or echoing input', async () => {
    const fetchMock = vi.fn()
    await expect(
      pairWithBackend('http://127.0.0.1:8000', '12ab', fetchMock as unknown as typeof fetch),
    ).rejects.toMatchObject({
      name: 'ApiError',
      status: 400,
    })
    try {
      await pairWithBackend('http://127.0.0.1:8000', '12ab', fetchMock as unknown as typeof fetch)
    } catch (err) {
      expect((err as Error).message).not.toContain('12ab')
      expect((err as Error).message).toContain('6-digit')
    }
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('produces actionable unreachable/CORS message on fetch network error', async () => {
    const fetchMock = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'))
    await expect(
      pairWithBackend('http://127.0.0.1:8000', '123456', fetchMock as unknown as typeof fetch),
    ).rejects.toSatisfy((err: unknown) => {
      return (
        err instanceof ApiError &&
        err.status === 0 &&
        err.message.includes('Unable to reach backend') &&
        err.message.includes('browser origin') &&
        !err.message.includes('123456')
      )
    })
  })

  it('redacts echoed pairing code or bearer token from backend error responses', async () => {
    const fakeCode = '987654'
    const pairFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: `Invalid code ${fakeCode}` }), { status: 401 }),
    )
    try {
      await pairWithBackend('http://127.0.0.1:8000', fakeCode, pairFetch as unknown as typeof fetch)
      expect.unreachable('should reject on 401')
    } catch (err) {
      expect(err).toBeInstanceOf(ApiError)
      const apiErr = err as ApiError
      expect(apiErr.unauthorized).toBe(true)
      expect(apiErr.message).not.toContain(fakeCode)
      expect(apiErr.message).toContain('invalid, expired')
    }

    const fakeToken = 'secret-session-token-value-12345'
    const demoFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: `Rejected token ${fakeToken}` }), { status: 401 }),
    )
    try {
      await fetchDemoMessages('http://127.0.0.1:8000', fakeToken, demoFetch as unknown as typeof fetch)
      expect.unreachable('should reject on 401')
    } catch (err) {
      expect(err).toBeInstanceOf(ApiError)
      const apiErr = err as ApiError
      expect(apiErr.unauthorized).toBe(true)
      expect(apiErr.message).not.toContain(fakeToken)
    }
  })

  it('explains disabled mock demo routes when backend is outside mock payment mode', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Demo routes are disabled outside mock mode' }), {
        status: 403,
      }),
    )
    await expect(
      submitDemoTransaction(
        'http://127.0.0.1:8000',
        'tok-valid',
        { code: 'TILL-1123-ABCD', amount_nano: '500000000' },
        fetchMock as unknown as typeof fetch,
      ),
    ).rejects.toSatisfy((err: unknown) => {
      return (
        err instanceof ApiError &&
        err.status === 403 &&
        err.unauthorized === false &&
        err.message.includes('disabled')
      )
    })
  })
})

describe('M4 WebSocket origin rejection, disconnect metadata, and manual reconnect', () => {
  it('routes close code 4403 to onOriginRejected without clearing auth session', () => {
    const clock = new FakeClock()
    const sockets: FakeWebSocket[] = []
    const onAuthRejected = vi.fn()
    const onOriginRejected = vi.fn()
    const onDisconnected = vi.fn()

    const client = new TillWsClient({
      wsUrl: 'ws://127.0.0.1:8000/ws',
      scheduler: clock.scheduler,
      now: clock.now,
      webSocketFactory: url => {
        const ws = new FakeWebSocket(url)
        sockets.push(ws)
        return ws
      },
      callbacks: {
        onConnecting: vi.fn(),
        onAuthenticating: vi.fn(),
        onAuthenticatedSnapshot: vi.fn(),
        onConfirmDraft: vi.fn(),
        onServerError: vi.fn(),
        onDisconnected,
        onAuthRejected,
        onOriginRejected,
      },
    })

    client.connect({
      token: 'tok-origin-test',
      expires_at: '2026-11-24T08:00:00Z',
    })
    expect(sockets).toHaveLength(1)
    sockets[0].drop(4403, 'origin_not_allowed')

    expect(onOriginRejected).toHaveBeenCalledTimes(1)
    expect(onOriginRejected.mock.calls[0][0]).toContain('4403')
    expect(onOriginRejected.mock.calls[0][0]).toContain('ALLOWED_ORIGINS')
    expect(onAuthRejected).not.toHaveBeenCalled()
    expect(onDisconnected).not.toHaveBeenCalled()

    // Does not spin in auto-reconnect on permanent origin rejection
    clock.advance(60_000)
    expect(sockets).toHaveLength(1)

    // Explicit reconnectNow() retries immediately using preserved session
    expect(client.reconnectNow()).toBe(true)
    expect(sockets).toHaveLength(2)
  })

  it('reports retry metadata on unexpected close and supports immediate reconnectNow()', () => {
    const clock = new FakeClock()
    const sockets: FakeWebSocket[] = []
    const disconnectEvents: Array<{ reason: string; meta: WsDisconnectMeta | undefined }> = []

    const client = new TillWsClient({
      wsUrl: 'ws://127.0.0.1:8000/ws',
      scheduler: clock.scheduler,
      now: clock.now,
      reconnectBaseDelayMs: 1000,
      webSocketFactory: url => {
        const ws = new FakeWebSocket(url)
        sockets.push(ws)
        return ws
      },
      callbacks: {
        onConnecting: vi.fn(),
        onAuthenticating: vi.fn(),
        onAuthenticatedSnapshot: vi.fn(),
        onConfirmDraft: vi.fn(),
        onServerError: vi.fn(),
        onDisconnected: (reason, meta) => {
          disconnectEvents.push({ reason, meta })
        },
        onAuthRejected: vi.fn(),
      },
    })

    client.connect({
      token: 'tok-retry-test',
      expires_at: '2026-11-24T08:00:00Z',
    })
    sockets[0].open()
    sockets[0].receive(makeSnapshot())
    sockets[0].drop(1006, '')

    expect(disconnectEvents).toHaveLength(1)
    expect(disconnectEvents[0].reason).toContain('1006')
    expect(disconnectEvents[0].meta).toMatchObject({
      closeCode: 1006,
      attempt: 1,
      retryInMs: 1000,
    })

    // Manual reconnect fires before the 1000ms timer expires
    expect(client.reconnectNow()).toBe(true)
    expect(sockets).toHaveLength(2)
    // Advancing past the old 1000ms deadline should not open a duplicate socket
    clock.advance(1500)
    expect(sockets).toHaveLength(2)
  })
})

describe('M4 provenance separation, pre-ACK voice recovery, and lens readability', () => {
  it('separates paymentMode (mock vs testnet-demo) independently from backendVoiceCapability', () => {
    expect(derivePaymentMode(null)).toBe('unknown')
    expect(deriveBackendVoiceCapability(null)).toBe('unknown')

    const mockOffline = makeSnapshot({ simulation: true, mode: 'mock', voice: { live_configured: false } })
    expect(derivePaymentMode(mockOffline)).toBe('mock')
    expect(deriveBackendVoiceCapability(mockOffline)).toBe('offline_only')

    const mockLive = makeSnapshot({ simulation: true, mode: 'mock', voice: { live_configured: true } })
    expect(derivePaymentMode(mockLive)).toBe('mock')
    expect(deriveBackendVoiceCapability(mockLive)).toBe('live_configured')

    const testnetOffline = makeSnapshot({
      simulation: false,
      mode: 'testnet-demo',
      network: 'ton-testnet',
      voice: { live_configured: false },
    })
    expect(derivePaymentMode(testnetOffline)).toBe('testnet-demo')
    expect(deriveBackendVoiceCapability(testnetOffline)).toBe('offline_only')

    const testnetLive = makeSnapshot({
      simulation: false,
      mode: 'testnet-demo',
      network: 'ton-testnet',
      voice: { live_configured: true },
    })
    expect(derivePaymentMode(testnetLive)).toBe('testnet-demo')
    expect(deriveBackendVoiceCapability(testnetLive)).toBe('live_configured')
  })

  it('recovers cleanly from pre-ACK backend voice error carrying a voice_id', () => {
    const clock = new FakeClock()
    const sent: ClientCommandMessage[] = []
    const store = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      now: clock.now,
      scheduler: clock.scheduler,
      initialInputMode: 'voice_simulation',
    })

    store.applySnapshot(makeSnapshot(), true)
    store.handleTap()
    expect(store.getState().screen).toBe('LISTENING')
    expect(store.getState().voice?.phase).toBe('starting')
    expect(store.getState().voice?.voiceId).toBeNull()

    // Backend assigns voice_id before adapter.start() and may emit an error before sending listening ACK
    store.handleServerError({
      type: 'error',
      code: 'voice_start_failed',
      message: 'STT adapter failed to start',
      stage: 'voice',
      voice_id: 'v-pre-ack-1',
    })

    expect(store.getState().voice).toBeNull()
    expect(store.getState().screen).toBe('PROBLEM')
    assertLensReadable(store.getState().lensText)
  })

  it('keeps lens screens pure ASCII, bounded per region, with distinct payment/voice tags', () => {
    const clock = new FakeClock()
    const store = new TillFlowStore({
      sendCommand: () => true,
      now: clock.now,
      scheduler: clock.scheduler,
      initialInputMode: 'hardcoded_m2',
    })

    // Unpaired, connecting, authenticating, origin_error
    store.setUnpaired()
    assertLensReadable(store.getState().lensText)

    store.setConnecting()
    assertLensReadable(store.getState().lensText)
    expect(store.getState().lensText).toContain('Connecting')

    store.setAuthenticating()
    assertLensReadable(store.getState().lensText)
    expect(store.getState().lensText).toContain('Authenticating')

    store.handleOriginRejected('Origin blocked (4403)')
    expect(store.getState().connection).toBe('origin_error')
    assertLensReadable(store.getState().lensText)
    expect(store.getState().lensText).toContain('4403')

    // Mock mode IDLE + M2 default CONFIRM
    store.applySnapshot(makeSnapshot({ simulation: true, mode: 'mock' }), true)
    assertLensReadable(store.getState().lensText)
    expect(store.getState().lensView.regions.status).toBe('[TILL] | MOCK')

    store.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'd-mock-m2',
      customer: 'alex',
      amount_nano: '500000000',
      asset: 'GRAM',
    })
    assertLensReadable(store.getState().lensText)
    expect(store.getState().lensView.regions.status).toBe('Confirm | MOCK')
    expect(store.getState().lensView.regions.footer).toBe('Tap to send')

    // Testnet-demo mode IDLE + Sim voice CONFIRM
    store.discardDraft()
    store.applySnapshot(
      makeSnapshot({ simulation: false, mode: 'testnet-demo', network: 'ton-testnet' }),
      false,
    )
    assertLensReadable(store.getState().lensText)
    expect(store.getState().lensView.regions.status).toBe('[TILL] | TESTNET')

    store.setInputMode('voice_simulation')
    store.handleTap()
    store.handleVoiceListening({ type: 'listening', voice_id: 'v-1', simulation: true })
    store.handleTap()
    store.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'd-testnet-voice',
      voice_id: 'v-1',
      simulation: true,
      customer: 'alex',
      amount_nano: '12000000000',
      asset: 'GRAM',
    })
    assertLensReadable(store.getState().lensText)
    expect(store.getState().lensView.regions.status).toBe('Confirm | TESTNET')
    expect(store.getState().lensView.regions.footer).toContain('Sim voice')

    // Stale offline screen preserves GRAM unit (footer holds Reconnecting + Stale line)
    store.discardDraft()
    store.handleDisconnected('Connection lost (1006)', {
      closeCode: 1006,
      attempt: 2,
      retryInMs: 2000,
    })
    assertLensReadable(store.getState().lensText, 4)
    expect(store.getState().lensText).toContain('GRAM')
    expect(store.getState().reconnectAttempt).toBe(2)
    expect(store.getState().reconnectDelayMs).toBe(2000)
  })

  it('preserves masked pairing input and voice preset attributes in index.html without long-press bindings', () => {
    const html = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8')
    expect(html).toMatch(/id="pair-code-input"[\s\S]*?type="password"/)
    expect(html).toContain('data-text="Twelve gram to at Alex"')
    expect(html).toContain('Long-Press &amp; Contextual Menu = intentionally unbound')
  })
})
