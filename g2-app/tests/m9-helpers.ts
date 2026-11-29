/**
 * Shared M9 test helpers (not a test file): merchant fixtures (docs/72 §5), a fetch recorder
 * for the `/merchant/*` HTTP surface, and poisoned storage spies for the in-memory-only key
 * invariant.
 */
import type { FetchLike } from '../src/api'
import type { MerchantProfile, MerchantSummary } from '../src/merchant-contract'
import { MERCHANT_KEY_PREFIX } from '../src/merchant-contract'
import { snapshot, standardSnapshot, T0, iso, type Harness } from './m7b-helpers'
import type { SnapshotMessage } from '../src/types'

export const MERCHANT_KEY_BODY = 'AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcde'
export const MERCHANT_KEY = `${MERCHANT_KEY_PREFIX}${MERCHANT_KEY_BODY}`
export const MERCHANT_KEY_2 = `${MERCHANT_KEY_PREFIX}zYxWvUtSrQpOnMlKjIhGfEdCbA9876543210_-zyxwv`

export function merchantSummary(overrides: Partial<MerchantSummary> = {}): MerchantSummary {
  return {
    id: 1,
    display_name: 'Merchant One (SIMULATION)',
    wallet_short: '0:abcd...wxyz',
    timezone: 'Asia/Dubai',
    ...overrides,
  }
}

export function merchantProfile(overrides: Partial<MerchantProfile> = {}): MerchantProfile {
  return {
    id: 1,
    display_name: 'Merchant One (SIMULATION)',
    wallet_address: '0:1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef',
    wallet_short: '0:abcd...wxyz',
    timezone: 'Asia/Dubai',
    status: 'active',
    onboarding_payload: 'm_abcdefghij12',
    onboarding_link: 'https://t.me/tillbot?start=m_abcdefghij12',
    created_at: iso(T0),
    ...overrides,
  }
}

/** `pairWithBackend` success body: M9 servers add `merchant`; older servers omit it. */
export function pairBody(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    session_token: 'session-token-1',
    expires_at: iso(T0 + 3_600_000),
    ...overrides,
  }
}

/** An M9 snapshot: the standard shift plus `merchant` and the `merchants` capability. */
export function merchantSnapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  const base = standardSnapshot({
    capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order', 'merchants'],
    ...overrides,
  })
  return { ...base, merchant: merchantSummary(), ...overrides } as SnapshotMessage
}

export function registerBody(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    merchant: merchantProfile(),
    merchant_key: MERCHANT_KEY,
    ...overrides,
  }
}

export interface RecordedFetch extends FetchLike {
  readonly calls: Array<{ url: string; init: RequestInit }>
}

/** A fetch stub that replays canned `Response`s (or errors) in order and records every call. */
export function recordedFetch(responses: Array<Response | Error>): RecordedFetch {
  const calls: Array<{ url: string; init: RequestInit }> = []
  let index = 0
  const impl = (async (_url: string, _init?: RequestInit) => {
    calls.push({ url: _url, init: _init ?? ({} as RequestInit) })
    const next = responses[Math.min(index, responses.length - 1)]
    index += 1
    if (next instanceof Error) throw next
    return next
  }) as unknown as FetchLike
  return Object.assign(impl, { calls }) as RecordedFetch
}

export function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

/** True when `key` never appears anywhere in the given texts (key-material hygiene). */
export function noneContain(key: string, texts: readonly string[]): boolean {
  return texts.every(text => !text.includes(key))
}

/** Boots a harness with an M9 merchant snapshot (convenience). */
export function bootMerchant(h: Harness, snap: SnapshotMessage = merchantSnapshot()): void {
  h.connected = true
  h.app.setConnecting()
  h.app.setAuthenticating()
  h.app.applySnapshot(snap, true)
}

export { snapshot as baseSnapshot }
