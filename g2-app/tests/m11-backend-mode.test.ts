/**
 * M11 backend mode verification tests (docs/84 § "Client and wire interface").
 *
 * The client's payment-mode model is the CONFIGURED backend's verified mode: the public
 * `GET /health` mode + simulation fields, the authenticated `GET /seller/readiness`
 * report, and the authoritative WS snapshot must AGREE. These tests pin:
 * - the strict field parsers (a malformed or unknown source fails closed, never guessed);
 * - the fetch clients' error mapping (including that the session token travels ONLY as a
 *   bearer header and never surfaces in any result or message);
 * - the pure fail-closed verifier: unknown mode, no snapshot, disconnect, source
 *   disagreement, mode/simulation contradiction, network disagreement - and the positive
 *   mock / testnet verifications;
 * - the gates: ONLY positively verified simulation offers registration or mock actions;
 * - the honest companion copy (TESTNET vs SIMULATION vs UNVERIFIED) and the operator
 *   provisioning instructions shown on a testnet backend;
 * - the F-2 retry policy (Argon review of 55be3ed): while UNPAIRED and unverified the
 *   public `/health` verification may retry (rate-limited, never stacked, never while
 *   paired or already verified) - and the retry path itself never offers registration.
 */
import { describe, expect, it } from 'vitest'
import {
  BACKEND_MODES,
  canOfferMockActions,
  canOfferRegistration,
  fetchBackendHealth,
  fetchSellerReadiness,
  HEALTH_VERIFY_RETRY_MIN_INTERVAL_MS,
  mockActionGateReason,
  MODE_FAIL_CLOSED_COPY,
  modeStatusCopy,
  parseBackendHealthFields,
  parseSellerReadinessFields,
  shouldRetryHealthVerification,
  TESTNET_PROVISIONING_NOTICE,
  verifyBackendMode,
  verifyUnpairedBackendMode,
  type BackendHealthFields,
  type SellerReadinessFields,
} from '../src/backend-mode'
import type { SnapshotMessage } from '../src/types'

// ---------------------------------------------------------------------------
// Fixtures (shapes from backend/app/main.py /health, /seller/readiness + readiness.py)
// ---------------------------------------------------------------------------

const HEALTH_MOCK: BackendHealthFields = { mode: 'mock', network: 'testnet', simulation: true }
const HEALTH_TESTNET: BackendHealthFields = { mode: 'testnet-demo', network: 'testnet', simulation: false }

const READINESS_MOCK: SellerReadinessFields = {
  mode: 'mock',
  network: 'testnet',
  simulation: true,
  ready: true,
  watcherStatus: 'healthy',
}
const READINESS_TESTNET: SellerReadinessFields = {
  mode: 'testnet-demo',
  network: 'testnet',
  simulation: false,
  ready: true,
  watcherStatus: 'healthy',
}

/** A full readiness_report body as the backend serialises it (plus provisioning_boundary). */
const readinessBody = (fields: SellerReadinessFields): Record<string, unknown> => ({
  mode: fields.mode,
  network: fields.network,
  simulation: fields.simulation,
  ready: fields.ready,
  live_verified: false,
  evidence_scope: 'Configuration and local state only.',
  config: { public_base_url_https: true, allowed_origins_https: true, poll_interval: 30 },
  providers: {
    payments: { provider: 'mock-chain', configured: true, simulation: true, live_verified: false },
    watcher: { status: fields.watcherStatus, healthy: fields.watcherStatus === 'healthy', simulation: true },
    telegram: { provider: 'mock-telegram', configured: true, simulation: true, live_verified: false },
    voice: { mode: 'offline', live_configured: false, offline_available: true, live_verified: false },
  },
  requirements: [],
  provisioning_boundary: { kind: 'synthetic', head_lt: '1', payments: 0 },
})

const snapshot = (mode: string | undefined, simulation: boolean | undefined): SnapshotMessage =>
  ({
    type: 'snapshot',
    server_time: '2026-11-26T08:00:00Z',
    business_date: '2026-11-26',
    timezone: 'Asia/Dubai',
    watcher: { status: 'healthy', last_checked_at: '2026-11-26T08:00:00Z' },
    today: { count: 0, total_nano: '0' },
    open_orders: [],
    recent_terminal_orders: [],
    problems: [],
    mode,
    simulation,
  }) as SnapshotMessage

const SNAP_MOCK = snapshot('mock', true)
const SNAP_TESTNET = snapshot('testnet-demo', false)

/** A stub `fetch` answering with canned Response-like objects (no network). */
const fetchStub = (
  handler: (url: string, init?: RequestInit) => { status: number; body?: unknown } | { throw: string },
): typeof fetch => {
  return (async (url: string | URL, init?: RequestInit) => {
    const answer = handler(String(url), init)
    if ('throw' in answer) throw new Error(answer.throw)
    return new Response(answer.body === undefined ? null : JSON.stringify(answer.body), {
      status: answer.status,
      headers: { 'Content-Type': 'application/json' },
    })
  }) as typeof fetch
}

// ---------------------------------------------------------------------------
// Strict parsers
// ---------------------------------------------------------------------------

describe('M11 strict field parsers (fail closed, never guessed)', () => {
  it('parses the exact /health mode + simulation + network fields', () => {
    expect(parseBackendHealthFields({ status: 'ok', mode: 'mock', network: 'testnet', simulation: true })).toEqual(
      HEALTH_MOCK,
    )
    expect(
      parseBackendHealthFields({ status: 'ok', mode: 'testnet-demo', network: 'testnet', simulation: false }),
    ).toEqual(HEALTH_TESTNET)
  })

  it('rejects every malformed /health body', () => {
    const bad: unknown[] = [
      null,
      42,
      'mock',
      [],
      {},
      { mode: 'mock', network: 'testnet' }, // no simulation
      { mode: 'mock', network: 'testnet', simulation: 'true' },
      { mode: 'mainnet', network: 'testnet', simulation: false }, // unknown mode
      { mode: undefined, network: 'testnet', simulation: true },
      { mode: 'mock', network: '', simulation: true }, // empty network
      { mode: 'mock', simulation: true }, // no network
    ]
    for (const raw of bad) expect(parseBackendHealthFields(raw), JSON.stringify(raw)).toBeNull()
  })

  it('parses the consumed /seller/readiness fields (mode, network, simulation, ready, watcher)', () => {
    expect(parseSellerReadinessFields(readinessBody(READINESS_MOCK))).toEqual(READINESS_MOCK)
    const unhealthy = readinessBody({ ...READINESS_TESTNET, ready: false, watcherStatus: 'uninitialized' })
    expect(parseSellerReadinessFields(unhealthy)).toEqual({
      mode: 'testnet-demo',
      network: 'testnet',
      simulation: false,
      ready: false,
      watcherStatus: 'uninitialized',
    })
  })

  it('rejects every malformed /seller/readiness body', () => {
    const body = readinessBody(READINESS_MOCK)
    const providers = body.providers as Record<string, unknown>
    const bad: unknown[] = [
      null,
      42,
      'ready',
      [],
      { ...body, mode: 'mainnet' },
      { ...body, simulation: 'yes' },
      { ...body, ready: 'true' },
      { ...body, network: 1 },
      { ...body, providers: null },
      { ...body, providers: { watcher: null } },
      { ...body, providers: { ...providers, watcher: { status: 7 } } },
      { ...body, providers: { ...providers, watcher: { healthy: true } } },
    ]
    for (const raw of bad) expect(parseSellerReadinessFields(raw), JSON.stringify(raw)).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// Fetch clients (offline stubs only; the token never leaks)
// ---------------------------------------------------------------------------

describe('M11 fetch clients (existing /health + authenticated /seller/readiness)', () => {
  it('maps every /health outcome without guessing', async () => {
    const ok = await fetchBackendHealth('http://127.0.0.1:8000', fetchStub(() => ({
      status: 200,
      body: { status: 'ok', mode: 'mock', network: 'testnet', simulation: true },
    })))
    expect(ok).toEqual({ ok: true, fields: HEALTH_MOCK })

    const notFound = await fetchBackendHealth('http://127.0.0.1:8000', fetchStub(() => ({ status: 404 })))
    expect(notFound).toEqual({ ok: false, reason: 'route_unavailable' }) // pre-M11 backend

    const serverError = await fetchBackendHealth('http://127.0.0.1:8000', fetchStub(() => ({ status: 500 })))
    expect(serverError).toEqual({ ok: false, reason: 'http_error' })

    const unreachable = await fetchBackendHealth('http://127.0.0.1:8000', fetchStub(() => ({ throw: 'ECONNREFUSED' })))
    expect(unreachable).toEqual({ ok: false, reason: 'unreachable' })

    const garbage = await fetchBackendHealth(
      'http://127.0.0.1:8000',
      fetchStub(() => ({ status: 200, body: 'not json' })),
    )
    expect(garbage).toEqual({ ok: false, reason: 'malformed' })

    const malformed = await fetchBackendHealth(
      'http://127.0.0.1:8000',
      fetchStub(() => ({ status: 200, body: { mode: 'mainnet' } })),
    )
    expect(malformed).toEqual({ ok: false, reason: 'malformed' })
  })

  it('sends the session token ONLY as a bearer header on /seller/readiness (never in a URL)', async () => {
    let seenUrl = ''
    let seenAuth = ''
    let seenAccept = ''
    const res = await fetchSellerReadiness(
      'http://127.0.0.1:8000',
      'session-token-abcdef',
      fetchStub((url, init) => {
        seenUrl = url
        seenAuth = new Headers(init?.headers).get('authorization') ?? ''
        seenAccept = new Headers(init?.headers).get('accept') ?? ''
        return { status: 200, body: readinessBody(READINESS_MOCK) }
      }),
    )
    expect(res).toEqual({ ok: true, fields: READINESS_MOCK })
    expect(seenUrl).toBe('http://127.0.0.1:8000/seller/readiness')
    expect(seenUrl).not.toContain('session-token-abcdef')
    expect(seenAuth).toBe('Bearer session-token-abcdef')
    expect(seenAccept).toBe('application/json')
  })

  it('maps 401 to unauthorized and 404 to route_unavailable on /seller/readiness', async () => {
    const unauthorized = await fetchSellerReadiness('http://127.0.0.1:8000', 'expired', fetchStub(() => ({ status: 401 })))
    expect(unauthorized).toEqual({ ok: false, reason: 'unauthorized' })
    const notFound = await fetchSellerReadiness('http://127.0.0.1:8000', 'tok', fetchStub(() => ({ status: 404 })))
    expect(notFound).toEqual({ ok: false, reason: 'route_unavailable' })
    const unreachable = await fetchSellerReadiness('http://127.0.0.1:8000', 'tok', fetchStub(() => ({ throw: 'down' })))
    expect(unreachable).toEqual({ ok: false, reason: 'unreachable' })
  })
})

// ---------------------------------------------------------------------------
// The pure fail-closed verifier
// ---------------------------------------------------------------------------

describe('M11 verifyBackendMode: the paired-session verifier', () => {
  const base = {
    connection: 'authenticated',
    snapshot: SNAP_MOCK,
    health: HEALTH_MOCK,
    readiness: READINESS_MOCK,
  }

  it('verifies positively when snapshot, /health and /seller/readiness agree (mock)', () => {
    expect(verifyBackendMode(base)).toEqual({ kind: 'mock' })
    expect(
      verifyBackendMode({ ...base, snapshot: SNAP_TESTNET, health: HEALTH_TESTNET, readiness: READINESS_TESTNET }),
    ).toEqual({ kind: 'testnet-demo' })
  })

  it('verifies without a snapshot network field (the WS snapshot omits it)', () => {
    expect(verifyBackendMode({ ...base, snapshot: snapshot('mock', true) })).toEqual({ kind: 'mock' })
  })

  it('fails closed on disconnect and on a missing snapshot', () => {
    for (const connection of ['unpaired', 'connecting', 'authenticating', 'offline', 'auth_error', 'origin_error']) {
      expect(verifyBackendMode({ ...base, connection })).toEqual({ kind: 'unverified', reason: 'disconnected' })
    }
    expect(verifyBackendMode({ ...base, snapshot: null })).toEqual({ kind: 'unverified', reason: 'no_snapshot' })
  })

  it('fails closed on an unknown snapshot mode or a missing simulation field', () => {
    expect(verifyBackendMode({ ...base, snapshot: snapshot('mainnet', true) })).toEqual({
      kind: 'unverified',
      reason: 'snapshot_mode_unknown',
    })
    expect(verifyBackendMode({ ...base, snapshot: snapshot(undefined, true) })).toEqual({
      kind: 'unverified',
      reason: 'snapshot_mode_unknown',
    })
    expect(verifyBackendMode({ ...base, snapshot: snapshot('mock', undefined) })).toEqual({
      kind: 'unverified',
      reason: 'snapshot_simulation_missing',
    })
  })

  it('fails closed when either verification source is missing', () => {
    expect(verifyBackendMode({ ...base, health: null })).toEqual({
      kind: 'unverified',
      reason: 'health_unverified',
    })
    expect(verifyBackendMode({ ...base, readiness: null })).toEqual({
      kind: 'unverified',
      reason: 'readiness_unverified',
    })
  })

  it('fails closed on mode disagreement between any two sources (including a mid-session switch)', () => {
    // The snapshot flipped to testnet-demo while the cached verification says mock.
    expect(verifyBackendMode({ ...base, snapshot: SNAP_TESTNET })).toEqual({
      kind: 'unverified',
      reason: 'mode_disagreement',
    })
    // /health flipped against the snapshot and readiness.
    expect(verifyBackendMode({ ...base, health: HEALTH_TESTNET })).toEqual({
      kind: 'unverified',
      reason: 'mode_disagreement',
    })
    // /health and /seller/readiness disagree with each other.
    expect(verifyBackendMode({ ...base, readiness: READINESS_TESTNET })).toEqual({
      kind: 'unverified',
      reason: 'mode_disagreement',
    })
  })

  it('fails closed on simulation disagreement and on a mode/simulation contradiction', () => {
    expect(verifyBackendMode({ ...base, readiness: { ...READINESS_MOCK, simulation: false } })).toEqual({
      kind: 'unverified',
      reason: 'simulation_disagreement',
    })
    expect(verifyBackendMode({ ...base, health: { ...HEALTH_MOCK, simulation: false } })).toEqual({
      kind: 'unverified',
      reason: 'simulation_disagreement',
    })
    // Every source agrees on testnet-demo WITH simulation=true: still contradictory.
    expect(
      verifyBackendMode({
        connection: 'authenticated',
        snapshot: snapshot('testnet-demo', true),
        health: { ...HEALTH_TESTNET, simulation: true },
        readiness: { ...READINESS_TESTNET, simulation: true },
      }),
    ).toEqual({ kind: 'unverified', reason: 'mode_simulation_mismatch' })
    // Every source agrees on mock WITH simulation=false: still contradictory.
    expect(
      verifyBackendMode({
        connection: 'authenticated',
        snapshot: snapshot('mock', false),
        health: { ...HEALTH_MOCK, simulation: false },
        readiness: { ...READINESS_MOCK, simulation: false },
      }),
    ).toEqual({ kind: 'unverified', reason: 'mode_simulation_mismatch' })
  })

  it('fails closed when the sources disagree on the network', () => {
    expect(verifyBackendMode({ ...base, readiness: { ...READINESS_MOCK, network: 'mainnet' } })).toEqual({
      kind: 'unverified',
      reason: 'network_disagreement',
    })
    // The snapshot's network counts too when the backend sends one.
    expect(verifyBackendMode({ ...base, snapshot: { ...SNAP_MOCK, network: 'mainnet' } })).toEqual({
      kind: 'unverified',
      reason: 'network_disagreement',
    })
  })
})

describe('M11 verifyUnpairedBackendMode: the first-merchant bootstrap tier', () => {
  it('verifies simulation from the public /health fields alone', () => {
    expect(verifyUnpairedBackendMode(HEALTH_MOCK)).toEqual({ kind: 'mock' })
    expect(verifyUnpairedBackendMode(HEALTH_TESTNET)).toEqual({ kind: 'testnet-demo' })
  })

  it('fails closed without health evidence or on a contradiction', () => {
    expect(verifyUnpairedBackendMode(null)).toEqual({ kind: 'unverified', reason: 'health_unverified' })
    expect(verifyUnpairedBackendMode({ ...HEALTH_MOCK, simulation: false })).toEqual({
      kind: 'unverified',
      reason: 'mode_simulation_mismatch',
    })
    expect(verifyUnpairedBackendMode({ ...HEALTH_TESTNET, simulation: true })).toEqual({
      kind: 'unverified',
      reason: 'mode_simulation_mismatch',
    })
  })
})

// ---------------------------------------------------------------------------
// Gates: only positively verified simulation offers registration or mock actions
// ---------------------------------------------------------------------------

describe('M11 gates (registration + mock actions)', () => {
  it('offers registration ONLY in positively verified simulation', () => {
    expect(canOfferRegistration({ kind: 'mock' })).toBe(true)
    expect(canOfferRegistration({ kind: 'testnet-demo' })).toBe(false)
    expect(canOfferRegistration({ kind: 'unverified', reason: 'disconnected' })).toBe(false)
    expect(canOfferRegistration({ kind: 'unverified', reason: 'mode_disagreement' })).toBe(false)
  })

  it('offers mock actions only with developer mode, a session AND verified simulation', () => {
    const verifiedMock = { previewMode: true, hasSession: true, verified: { kind: 'mock' } as const }
    expect(canOfferMockActions(verifiedMock)).toBe(true)
    expect(canOfferMockActions({ ...verifiedMock, previewMode: false })).toBe(false)
    expect(canOfferMockActions({ ...verifiedMock, hasSession: false })).toBe(false)
    expect(
      canOfferMockActions({ ...verifiedMock, verified: { kind: 'testnet-demo' } as const }),
    ).toBe(false)
    expect(
      canOfferMockActions({
        ...verifiedMock,
        verified: { kind: 'unverified', reason: 'readiness_unverified' } as const,
      }),
    ).toBe(false)
  })

  it('reports the first failing gate reason, in order', () => {
    expect(mockActionGateReason({ previewMode: false, hasSession: false, verified: { kind: 'unverified', reason: 'disconnected' } })).toBe(
      'Requires developer mode (?preview=1)',
    )
    expect(mockActionGateReason({ previewMode: true, hasSession: false, verified: { kind: 'unverified', reason: 'disconnected' } })).toBe(
      'Pair with the backend first',
    )
    expect(mockActionGateReason({ previewMode: true, hasSession: true, verified: { kind: 'testnet-demo' } })).toBe(
      'Mock transfers are disabled outside verified simulation mode',
    )
    expect(
      mockActionGateReason({
        previewMode: true,
        hasSession: true,
        verified: { kind: 'unverified', reason: 'mode_disagreement' },
      }),
    ).toBe(`Backend mode unverified: ${MODE_FAIL_CLOSED_COPY.mode_disagreement}`)
    expect(mockActionGateReason({ previewMode: true, hasSession: true, verified: { kind: 'mock' } })).toBe('ok')
  })
})

// ---------------------------------------------------------------------------
// Honest companion copy
// ---------------------------------------------------------------------------

describe('M11 honest status copy and TESTNET provisioning instructions', () => {
  it('labels SIMULATION and TESTNET unambiguously; unverified says fail closed', () => {
    expect(modeStatusCopy({ kind: 'mock' })).toContain('SIMULATION')
    expect(modeStatusCopy({ kind: 'mock' })).toContain('mock payments')
    expect(modeStatusCopy({ kind: 'testnet-demo' })).toContain('TESTNET')
    expect(modeStatusCopy({ kind: 'testnet-demo' })).toContain('operator-only')
    const unverified = modeStatusCopy({ kind: 'unverified', reason: 'mode_disagreement' })
    expect(unverified).toContain('UNVERIFIED')
    expect(unverified).toContain('fail closed')
    expect(unverified).toContain(MODE_FAIL_CLOSED_COPY.mode_disagreement)
  })

  it('carries the operator provisioning instructions for a testnet backend', () => {
    expect(TESTNET_PROVISIONING_NOTICE).toContain('TESTNET')
    expect(TESTNET_PROVISIONING_NOTICE).toContain('operator')
    expect(TESTNET_PROVISIONING_NOTICE).toContain('verified testnet database')
    expect(TESTNET_PROVISIONING_NOTICE).toContain('merchant key')
    expect(TESTNET_PROVISIONING_NOTICE).toContain('pairing code')
  })

  it('keeps the closed mode set', () => {
    expect(BACKEND_MODES).toEqual(['mock', 'testnet-demo'])
  })
})

// ---------------------------------------------------------------------------
// F-2 (Argon review of 55be3ed): the UNPAIRED /health re-verification policy
// ---------------------------------------------------------------------------

describe('M11 F-2 retry policy: re-verify the public /health source while UNPAIRED', () => {
  /** The state the companion starts in when the backend was unreachable at first load. */
  const unpairedUnverified = {
    paired: false,
    healthVerified: false,
    inFlight: false,
    sinceLastAttemptMs: null,
  } as const

  it('retries while unpaired, unverified and idle - including when no attempt was ever made', () => {
    expect(shouldRetryHealthVerification(unpairedUnverified)).toBe(true)
    // The first boot attempt failed long ago: the next gated entry may retry.
    expect(shouldRetryHealthVerification({ ...unpairedUnverified, sinceLastAttemptMs: 60_000 })).toBe(true)
    // Exactly at the interval boundary counts (>=), so a slow click still retries.
    expect(
      shouldRetryHealthVerification({ ...unpairedUnverified, sinceLastAttemptMs: HEALTH_VERIFY_RETRY_MIN_INTERVAL_MS }),
    ).toBe(true)
  })

  it('rate-limits: never twice within the interval (the tight-loop guard)', () => {
    expect(HEALTH_VERIFY_RETRY_MIN_INTERVAL_MS).toBe(5000)
    // The failed boot attempt just happened: a Welcome render or an immediate blocked
    // Create click must not stack another fetch (this is the F-2 tight loop).
    expect(shouldRetryHealthVerification({ ...unpairedUnverified, sinceLastAttemptMs: 0 })).toBe(false)
    expect(
      shouldRetryHealthVerification({
        ...unpairedUnverified,
        sinceLastAttemptMs: HEALTH_VERIFY_RETRY_MIN_INTERVAL_MS - 1,
      }),
    ).toBe(false)
  })

  it('never retries while an attempt is already in flight', () => {
    expect(shouldRetryHealthVerification({ ...unpairedUnverified, inFlight: true })).toBe(false)
    // Even past the interval: the in-flight request owns the next result.
    expect(
      shouldRetryHealthVerification({ ...unpairedUnverified, inFlight: true, sinceLastAttemptMs: 60_000 }),
    ).toBe(false)
  })

  it('never retries once the /health source is verified', () => {
    expect(shouldRetryHealthVerification({ ...unpairedUnverified, healthVerified: true })).toBe(false)
    // A failed readiness poll does not un-verify /health: pre-pair only /health matters.
    expect(
      shouldRetryHealthVerification({ ...unpairedUnverified, healthVerified: true, sinceLastAttemptMs: 60_000 }),
    ).toBe(false)
  })

  it('never retries while PAIRED (a paired session verifies on its first authenticated snapshot)', () => {
    expect(shouldRetryHealthVerification({ ...unpairedUnverified, paired: true })).toBe(false)
    expect(
      shouldRetryHealthVerification({
        paired: true,
        healthVerified: false,
        inFlight: false,
        sinceLastAttemptMs: 60_000,
      }),
    ).toBe(false)
  })

  it('stays fail closed: the retry path itself never offers registration', () => {
    // A retry only refetches the public mode evidence; the registration gate still
    // requires a POSITIVE verification of it. Unverified (the retry-eligible state)
    // never flips the gate, whatever the retry policy says:
    expect(canOfferRegistration(verifyUnpairedBackendMode(null))).toBe(false)
    expect(
      canOfferRegistration(verifyUnpairedBackendMode({ mode: 'mock', network: 'testnet', simulation: false })),
    ).toBe(false) // contradicted evidence stays unverified -> refused
    // Only positively verified simulation opens it (testnet stays refused):
    expect(canOfferRegistration(verifyUnpairedBackendMode(HEALTH_MOCK))).toBe(true)
    expect(canOfferRegistration(verifyUnpairedBackendMode(HEALTH_TESTNET))).toBe(false)
  })
})