/**
 * M11 backend mode verification (docs/84 § "Client and wire interface").
 *
 * The client's payment-mode model is the CONFIGURED backend's verified mode, never a
 * guess: the public `GET /health` mode + simulation fields, the authenticated
 * `GET /seller/readiness` report, and the authoritative WS snapshot must AGREE. The
 * verifier is pure and FAIL CLOSED: an unknown mode, a missing or malformed source, a
 * disconnect, a mid-session mode switch, or any disagreement yields `unverified`, and
 * only a positively verified simulation may offer registration or mock actions.
 *
 * HTTP notes (mirrors `api.ts`):
 * - Only public backend origins are used (`normalizeApiBaseUrl`); no credentials in URLs.
 * - The glasses session token is sent ONLY as an `Authorization: Bearer` header for
 *   `/seller/readiness` and is never logged, echoed in an error, or stored here.
 * - Older backends without these routes report `route_unavailable` and stay fail closed.
 */

import { normalizeApiBaseUrl } from './config'
import type { SnapshotMessage } from './types'

export type FetchLike = typeof fetch

// ---------------------------------------------------------------------------
// Mode kinds, strict field parsers
// ---------------------------------------------------------------------------

export type BackendModeKind = 'mock' | 'testnet-demo'

/** The closed mode set the client can verify. Anything else is unknown (fail closed). */
export const BACKEND_MODES: readonly BackendModeKind[] = Object.freeze(['mock', 'testnet-demo'])

function isBackendMode(value: unknown): value is BackendModeKind {
  return value === 'mock' || value === 'testnet-demo'
}

/** The verified `/health` mode + simulation fields (docs/84: the existing public shape). */
export interface BackendHealthFields {
  readonly mode: BackendModeKind
  readonly network: string
  readonly simulation: boolean
}

/**
 * The verified `/seller/readiness` fields the client consumes: the top-level mode /
 * network / simulation + `ready` (no blocking requirement) and the per-merchant watcher
 * status from `providers.watcher`. The report carries no credentials or receiver data.
 */
export interface SellerReadinessFields {
  readonly mode: BackendModeKind
  readonly network: string
  readonly simulation: boolean
  readonly ready: boolean
  readonly watcherStatus: string
}

/**
 * Strict `/health` parse: `mode` must be a known mode, `simulation` an exact boolean,
 * `network` a non-empty string. Anything else is malformed (fail closed), never guessed.
 */
export function parseBackendHealthFields(raw: unknown): BackendHealthFields | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const record = raw as Record<string, unknown>
  if (!isBackendMode(record.mode)) return null
  if (typeof record.simulation !== 'boolean') return null
  if (typeof record.network !== 'string' || record.network.length === 0) return null
  return {
    mode: record.mode,
    network: record.network,
    simulation: record.simulation,
  }
}

/**
 * Strict `/seller/readiness` parse (the readiness_report shape). Only the fields M11
 * consumes are validated; extra fields are ignored, a missing or malformed consumed
 * field fails the whole report (fail closed).
 */
export function parseSellerReadinessFields(raw: unknown): SellerReadinessFields | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const record = raw as Record<string, unknown>
  if (!isBackendMode(record.mode)) return null
  if (typeof record.simulation !== 'boolean') return null
  if (typeof record.network !== 'string' || record.network.length === 0) return null
  if (typeof record.ready !== 'boolean') return null
  const providers = record.providers
  if (!providers || typeof providers !== 'object' || Array.isArray(providers)) return null
  const watcher = (providers as Record<string, unknown>).watcher
  if (!watcher || typeof watcher !== 'object' || Array.isArray(watcher)) return null
  const watcherStatus = (watcher as Record<string, unknown>).status
  if (typeof watcherStatus !== 'string' || watcherStatus.length === 0) return null
  return {
    mode: record.mode,
    network: record.network,
    simulation: record.simulation,
    ready: record.ready,
    watcherStatus,
  }
}

// ---------------------------------------------------------------------------
// HTTP clients (fail closed; no tokens in URLs, logs or errors)
// ---------------------------------------------------------------------------

export type ModeFetchFailure =
  | 'unreachable'
  | 'route_unavailable'
  | 'unauthorized'
  | 'malformed'
  | 'http_error'

export type ModeFetchResult<T> =
  | { readonly ok: true; readonly fields: T }
  | { readonly ok: false; readonly reason: ModeFetchFailure }

/** `GET /health` (public): the backend's mode + simulation + network fields. */
export async function fetchBackendHealth(
  apiBaseUrl: string,
  fetchImpl: FetchLike = globalThis.fetch,
): Promise<ModeFetchResult<BackendHealthFields>> {
  const origin = normalizeApiBaseUrl(apiBaseUrl)
  let response: Response
  try {
    response = await fetchImpl(`${origin}/health`, {
      method: 'GET',
      headers: { Accept: 'application/json' },
    })
  } catch {
    return { ok: false, reason: 'unreachable' }
  }
  if (response.status === 404) return { ok: false, reason: 'route_unavailable' }
  if (!response.ok) return { ok: false, reason: 'http_error' }
  let body: unknown
  try {
    body = await response.json()
  } catch {
    return { ok: false, reason: 'malformed' }
  }
  const fields = parseBackendHealthFields(body)
  return fields !== null ? { ok: true, fields } : { ok: false, reason: 'malformed' }
}

/**
 * `GET /seller/readiness` (authenticated with the GLASSES session bearer): the
 * per-merchant readiness report. 401 is reported as `unauthorized` (never retried with
 * the same dead token by this module); the token never appears in any message.
 */
export async function fetchSellerReadiness(
  apiBaseUrl: string,
  token: string,
  fetchImpl: FetchLike = globalThis.fetch,
): Promise<ModeFetchResult<SellerReadinessFields>> {
  const origin = normalizeApiBaseUrl(apiBaseUrl)
  let response: Response
  try {
    response = await fetchImpl(`${origin}/seller/readiness`, {
      method: 'GET',
      headers: {
        Accept: 'application/json',
        Authorization: `Bearer ${token}`,
      },
    })
  } catch {
    return { ok: false, reason: 'unreachable' }
  }
  if (response.status === 401) return { ok: false, reason: 'unauthorized' }
  if (response.status === 404) return { ok: false, reason: 'route_unavailable' }
  if (!response.ok) return { ok: false, reason: 'http_error' }
  let body: unknown
  try {
    body = await response.json()
  } catch {
    return { ok: false, reason: 'malformed' }
  }
  const fields = parseSellerReadinessFields(body)
  return fields !== null ? { ok: true, fields } : { ok: false, reason: 'malformed' }
}

// ---------------------------------------------------------------------------
// Pure fail-closed verifier
// ---------------------------------------------------------------------------

export type ModeFailClosedReason =
  | 'disconnected'
  | 'no_snapshot'
  | 'snapshot_mode_unknown'
  | 'snapshot_simulation_missing'
  | 'health_unverified'
  | 'readiness_unverified'
  | 'mode_disagreement'
  | 'simulation_disagreement'
  | 'mode_simulation_mismatch'
  | 'network_disagreement'

/** The client's verified backend mode. `unverified` is the fail-closed state. */
export type VerifiedBackendMode =
  | { readonly kind: 'mock' }
  | { readonly kind: 'testnet-demo' }
  | { readonly kind: 'unverified'; readonly reason: ModeFailClosedReason }

const unverified = (reason: ModeFailClosedReason): VerifiedBackendMode => ({
  kind: 'unverified',
  reason,
})

/** Human copy per fail-closed reason (shown verbatim in companion status lines). */
export const MODE_FAIL_CLOSED_COPY: Readonly<Record<ModeFailClosedReason, string>> = Object.freeze({
  disconnected: 'not connected to the backend',
  no_snapshot: 'no authoritative snapshot yet',
  snapshot_mode_unknown: 'the snapshot reports an unknown payment mode',
  snapshot_simulation_missing: 'the snapshot carries no simulation field',
  health_unverified: 'GET /health could not be verified',
  readiness_unverified: 'GET /seller/readiness could not be verified for this session',
  mode_disagreement: 'the snapshot, /health and /seller/readiness disagree on the mode',
  simulation_disagreement: 'the mode sources disagree on the simulation flag',
  mode_simulation_mismatch: 'the reported mode contradicts its simulation flag',
  network_disagreement: 'the mode sources disagree on the network',
})

export interface BackendModeSources {
  /** WS connection state: only `authenticated` may verify a paired session. */
  readonly connection: string
  readonly snapshot: Pick<SnapshotMessage, 'mode' | 'simulation' | 'network'> | null
  readonly health: BackendHealthFields | null
  readonly readiness: SellerReadinessFields | null
}

/**
 * The PAIRED-session verifier (docs/84): the snapshot, `/health` and `/seller/readiness`
 * must all be present and AGREE on mode + simulation (and on network where reported),
 * the connection must be `authenticated`, and the mode must be consistent with its
 * simulation flag (`mock` ⇒ simulation, `testnet-demo` ⇒ live). Anything else fails closed.
 * A mid-session backend mode switch shows up here as `mode_disagreement` against the
 * cached verification sources, so mock actions and registration go unavailable at once.
 */
export function verifyBackendMode(sources: BackendModeSources): VerifiedBackendMode {
  if (sources.connection !== 'authenticated') return unverified('disconnected')
  const snapshot = sources.snapshot
  if (snapshot === null) return unverified('no_snapshot')
  if (!isBackendMode(snapshot.mode)) return unverified('snapshot_mode_unknown')
  if (typeof snapshot.simulation !== 'boolean') return unverified('snapshot_simulation_missing')
  if (sources.health === null) return unverified('health_unverified')
  if (sources.readiness === null) return unverified('readiness_unverified')
  const mode: BackendModeKind = snapshot.mode
  if (sources.health.mode !== mode || sources.readiness.mode !== mode) {
    return unverified('mode_disagreement')
  }
  const simulation = snapshot.simulation
  if (sources.health.simulation !== simulation || sources.readiness.simulation !== simulation) {
    return unverified('simulation_disagreement')
  }
  // mock payments are simulated; testnet-demo is the live testnet mode. Never the reverse.
  if (simulation !== (mode === 'mock')) return unverified('mode_simulation_mismatch')
  const networks = [
    typeof snapshot.network === 'string' && snapshot.network.length > 0 ? snapshot.network : null,
    sources.health.network,
    sources.readiness.network,
  ].filter((value): value is string => value !== null)
  if (networks.length > 0 && networks.some(value => value !== networks[0])) {
    return unverified('network_disagreement')
  }
  return mode === 'mock' ? { kind: 'mock' } : { kind: 'testnet-demo' }
}

/**
 * The PRE-PAIR verifier (first-merchant bootstrap, docs/84 "Retain first-merchant
 * bootstrap"): before a glasses session exists there is no snapshot and no authenticated
 * `/seller/readiness`; the public `/health` mode + simulation fields are the only source.
 * The same fail-closed rules apply: only a positively verified simulation (`mock` with
 * `simulation: true`) may offer registration, `testnet-demo` never does.
 */
export function verifyUnpairedBackendMode(health: BackendHealthFields | null): VerifiedBackendMode {
  if (health === null) return unverified('health_unverified')
  if (health.simulation !== (health.mode === 'mock')) return unverified('mode_simulation_mismatch')
  return health.mode === 'mock' ? { kind: 'mock' } : { kind: 'testnet-demo' }
}

// ---------------------------------------------------------------------------
// F-2 retry policy: re-verify the public /health source while UNPAIRED (docs/84)
// ---------------------------------------------------------------------------

/** Minimum spacing between two /health re-verification attempts (the tight-loop guard). */
export const HEALTH_VERIFY_RETRY_MIN_INTERVAL_MS = 5000

export interface HealthVerificationRetryInput {
  /** True while a glasses session is paired (paired sessions verify on their first snapshot). */
  readonly paired: boolean
  /** True once the public `/health` fields are verified (nothing left to retry). */
  readonly healthVerified: boolean
  /** True while a verification request is already in flight. */
  readonly inFlight: boolean
  /** Milliseconds since the last verification attempt, or `null` when none was ever made. */
  readonly sinceLastAttemptMs: number | null
}

/**
 * F-2 (Argon review of 55be3ed): while UNPAIRED, the `/health` verification ran only at
 * boot and after session ends - a backend unreachable at first load left the mode
 * unverified (fail closed, correct) until a page reload, and clicking "Create a merchant
 * account" never retried. This pure policy decides when a retry MAY run: only while
 * unpaired, still unverified, with no attempt in flight, and at most once per
 * HEALTH_VERIFY_RETRY_MIN_INTERVAL_MS. It stays fail closed by construction: a retry only
 * refetches the public mode evidence - registration remains gated on a POSITIVE
 * verification and is never reachable from the retry path.
 */
export function shouldRetryHealthVerification(input: HealthVerificationRetryInput): boolean {
  if (input.paired) return false
  if (input.healthVerified) return false
  if (input.inFlight) return false
  if (input.sinceLastAttemptMs === null) return true
  return input.sinceLastAttemptMs >= HEALTH_VERIFY_RETRY_MIN_INTERVAL_MS
}

// ---------------------------------------------------------------------------
// Gates (pure): only positively verified simulation offers registration or mock actions
// ---------------------------------------------------------------------------

/** Registration (`POST /merchants/register`) is offered ONLY in verified simulation. */
export function canOfferRegistration(verified: VerifiedBackendMode): boolean {
  return verified.kind === 'mock'
}

export interface MockActionGateInput {
  readonly previewMode: boolean
  readonly hasSession: boolean
  readonly verified: VerifiedBackendMode
}

/** Mock actions (`/demo/*` transfers, developer scenarios) need verified simulation. */
export function canOfferMockActions(input: MockActionGateInput): boolean {
  return input.previewMode === true && input.hasSession === true && input.verified.kind === 'mock'
}

/** First failing reason (titles / status lines); `'ok'` when every gate passes. */
export function mockActionGateReason(input: MockActionGateInput): string {
  if (!input.previewMode) return 'Requires developer mode (?preview=1)'
  if (!input.hasSession) return 'Pair with the backend first'
  if (input.verified.kind === 'testnet-demo') {
    return 'Mock transfers are disabled outside verified simulation mode'
  }
  if (input.verified.kind === 'unverified') {
    return `Backend mode unverified: ${MODE_FAIL_CLOSED_COPY[input.verified.reason]}`
  }
  return 'ok'
}

// ---------------------------------------------------------------------------
// Companion status copy (honest labels; TESTNET / SIMULATION are never ambiguous)
// ---------------------------------------------------------------------------

/** One-line verified-mode status for the companion (app pill / settings / developer view). */
export function modeStatusCopy(verified: VerifiedBackendMode): string {
  switch (verified.kind) {
    case 'mock':
      return 'Verified backend mode: SIMULATION (mock payments) - registration and mock transfers are available.'
    case 'testnet-demo':
      return 'Verified backend mode: TESTNET (testnet-demo) - registration is operator-only; mock /demo/* routes are disabled.'
    default:
      return `Backend mode UNVERIFIED (${MODE_FAIL_CLOSED_COPY[verified.reason]}) - registration and mock transfers are unavailable (fail closed).`
  }
}

/**
 * The TESTNET onboarding provisioning instructions (docs/84 § "Provisioning"): additional
 * merchants are provisioned operator-only against a verified testnet database, never
 * through an HTTP registration path. Shown instead of the create flow on a testnet backend.
 */
export const TESTNET_PROVISIONING_NOTICE =
  'TESTNET - operator provisioning. This backend runs non-simulated testnet payments. ' +
  'Additional merchants are provisioned by the operator with the offline command pair ' +
  'against a verified testnet database; this page never registers a testnet merchant. ' +
  'Sign in with your merchant key, or pair with a pairing code issued for a provisioned merchant.'