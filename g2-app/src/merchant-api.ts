/**
 * M9 multi-merchant HTTP client (docs/72 §4-§5) + client-side credential hygiene.
 *
 * Key-material rule (docs/72 §4, binding): Till never needs a seed phrase or private key.
 * The wallet input is scanned BEFORE anything is sent; seed-phrase-like input (>= 12 words)
 * and bare 64/128-hex private keys are refused locally with `KEY_MATERIAL_MESSAGE` and never
 * reach the network. Rejected values are never echoed in errors.
 *
 * Merchant key handling (docs/72 §2, §10): the key is a bearer credential for `/merchant/*`.
 * It is held by the caller in memory only (see `merchant-console.ts`); this module only
 * forwards it as an `Authorization` header and NEVER puts it in a URL, a log line or an
 * error message.
 */

import { normalizeApiBaseUrl } from './config'
import type { FetchLike } from './api'
import {
  DISPLAY_NAME_MAX,
  KEY_MATERIAL_MESSAGE,
  MERCHANT_ERROR_CODES,
  MERCHANT_KEY_LENGTH,
  MERCHANT_KEY_PREFIX,
  ROUTES,
  SEED_PHRASE_MIN_WORDS,
  TIMEZONE_MAX,
  type MerchantErrorCode,
  type MerchantProfile,
  type MerchantSummary,
  type PairingCodeResponse,
  type ProfileUpdateRequest,
  type RegisterRequest,
  type RegisterResponse,
} from './merchant-contract'

export class MerchantApiError extends Error {
  readonly status: number
  /** Stable `MERCHANT_ERROR_CODES` entry when the server sent one; `null` otherwise. */
  readonly code: MerchantErrorCode | null
  readonly unauthorized: boolean

  constructor(message: string, status: number, code: MerchantErrorCode | null = null) {
    super(message)
    this.name = 'MerchantApiError'
    this.status = status
    this.code = code
    this.unauthorized = status === 401
  }
}

// ---------------------------------------------------------------------------
// Client-side pre-checks (docs/72 §4)
// ---------------------------------------------------------------------------

/** True when the input has >= SEED_PHRASE_MIN_WORDS whitespace-separated words. */
export function looksLikeSeedPhrase(input: string): boolean {
  const words = input.trim().split(/\s+/).filter(word => word.length > 0)
  return words.length >= SEED_PHRASE_MIN_WORDS
}

/** True for a bare 64- or 128-hex-character private key (with or without a 0x prefix). */
export function looksLikeBarePrivateKey(input: string): boolean {
  return /^(0x)?[0-9a-fA-F]{64}$|^(0x)?[0-9a-fA-F]{128}$/.test(input.trim())
}

/** `till_mk_` + 43 urlsafe characters (docs/72 §2), the exact shape the backend issues. */
export function isPlausibleMerchantKey(key: string): boolean {
  if (!key.startsWith(MERCHANT_KEY_PREFIX)) return false
  const body = key.slice(MERCHANT_KEY_PREFIX.length)
  return key.length === MERCHANT_KEY_LENGTH && /^[A-Za-z0-9_-]{43}$/.test(body)
}

/** Collapses whitespace and refuses empty / over-budget / control-character names. */
export function normalizeDisplayName(name: string): string | null {
  const collapsed = name.replace(/\s+/g, ' ').trim()
  if (collapsed.length === 0 || collapsed.length > DISPLAY_NAME_MAX) return null
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f]/.test(collapsed)) return null
  return collapsed
}

/** Non-empty IANA-shaped timezone name within the contract budget (the server validates it). */
export function isValidTimezoneName(tz: string): boolean {
  const trimmed = tz.trim()
  return trimmed.length > 0 && trimmed.length <= TIMEZONE_MAX
}

/**
 * Client-side registration pre-checks. Key material is refused BEFORE any network call;
 * the returned error carries the contract copy, never the input value.
 */
export function validateRegisterRequest(
  req: RegisterRequest,
): { ok: true; body: RegisterRequest } | { ok: false; code: MerchantErrorCode | null; message: string } {
  const displayName = normalizeDisplayName(req.display_name ?? '')
  if (displayName === null) {
    return {
      ok: false,
      code: 'invalid_display_name',
      message: `Enter a display name of 1-${DISPLAY_NAME_MAX} characters.`,
    }
  }
  const wallet = (req.wallet_address ?? '').trim()
  if (wallet.length === 0) {
    return {
      ok: false,
      code: 'invalid_wallet',
      message: 'Enter your receiving wallet address (raw 0:<64 hex> or the 48-character friendly form).',
    }
  }
  if (looksLikeSeedPhrase(wallet)) {
    return { ok: false, code: 'seed_phrase_refused', message: KEY_MATERIAL_MESSAGE }
  }
  if (looksLikeBarePrivateKey(wallet)) {
    return { ok: false, code: 'private_key_refused', message: KEY_MATERIAL_MESSAGE }
  }
  const timezone = (req.timezone ?? '').trim()
  if (!isValidTimezoneName(timezone)) {
    return {
      ok: false,
      code: 'invalid_timezone',
      message: `Enter a valid timezone name (e.g. Asia/Dubai), at most ${TIMEZONE_MAX} characters.`,
    }
  }
  return {
    ok: true,
    body: { display_name: displayName, wallet_address: wallet, timezone },
  }
}

// ---------------------------------------------------------------------------
// Error copy (docs/72 §5: every 4xx carries a stable `code`)
// ---------------------------------------------------------------------------

/** Clear, seller-safe copy per `MERCHANT_ERROR_CODES` entry; `fallback` for unknown codes. */
export function merchantErrorCopy(code: MerchantErrorCode, fallback: string): string {
  switch (code) {
    case 'invalid_display_name':
      return `Enter a display name of 1-${DISPLAY_NAME_MAX} characters.`
    case 'invalid_timezone':
      return `Enter a valid timezone name (e.g. Asia/Dubai), at most ${TIMEZONE_MAX} characters.`
    case 'invalid_wallet':
      return 'Enter a valid TON receiving wallet address (raw 0:<64 hex> or the 48-character friendly form).'
    case 'seed_phrase_refused':
    case 'private_key_refused':
      return KEY_MATERIAL_MESSAGE
    case 'wallet_in_use':
      return 'That wallet address is already registered to another merchant. Register with a different receiving wallet.'
    case 'wallet_immutable':
      return 'The wallet address of a registered merchant cannot be changed. Register a new merchant for a new wallet.'
    case 'unauthorized':
      return 'The merchant key is missing, invalid, or revoked. Paste a current key.'
    case 'merchant_inactive':
      return 'This merchant is suspended. Ask the operator to reactivate it.'
    case 'rate_limited':
      return 'Too many attempts. Wait a few minutes and try again.'
    case 'unsupported_field':
      return 'The request contained a field the backend does not accept (a wallet cannot be edited here).'
    case 'invalid_request':
      return 'The backend could not read the request (malformed or too large). Reload and try again.'
    default:
      return fallback
  }
}

function isMerchantErrorCode(value: unknown): value is MerchantErrorCode {
  return typeof value === 'string' && (MERCHANT_ERROR_CODES as readonly string[]).includes(value)
}

/** Never lets the bearer credential (or a rejected input) leak into a shown message. */
function safeServerMessage(raw: unknown, redact: readonly string[]): string | null {
  if (typeof raw !== 'string') return null
  const trimmed = raw.trim()
  if (trimmed.length === 0 || trimmed.length > 200) return null
  for (const secret of redact) {
    if (secret && secret.length >= 6 && trimmed.includes(secret)) return null
  }
  return trimmed
}

async function readMerchantError(
  response: Response,
  fallback: string,
  redact: readonly string[] = [],
): Promise<MerchantApiError> {
  let code: MerchantErrorCode | null = null
  let detailMessage: string | null = null
  try {
    const body = (await response.json()) as {
      detail?: unknown
    }
    if (body && typeof body.detail === 'object' && body.detail !== null) {
      const detail = body.detail as Record<string, unknown>
      if (isMerchantErrorCode(detail.code)) code = detail.code
      detailMessage = safeServerMessage(detail.message, redact)
    } else if (typeof body?.detail === 'string') {
      detailMessage = safeServerMessage(body.detail, redact)
    }
  } catch {
    // Unparseable body: use the fallback copy only.
  }
  if (code !== null && detailMessage === null) return new MerchantApiError(merchantErrorCopy(code, fallback), response.status, code)
  if (code !== null) return new MerchantApiError(merchantErrorCopy(code, detailMessage ?? fallback), response.status, code)
  return new MerchantApiError(detailMessage ?? fallback, response.status, null)
}

// ---------------------------------------------------------------------------
// Strict response parsing (a malformed field is dropped, never guessed)
// ---------------------------------------------------------------------------

function parseString(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null
}

/** `MerchantSummary` (docs/72 §5): strict shape; `null` when absent or malformed. */
export function parseMerchantSummary(raw: unknown): MerchantSummary | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const record = raw as Record<string, unknown>
  const id = record.id
  const displayName = parseString(record.display_name)
  const walletShort = parseString(record.wallet_short)
  const timezone = parseString(record.timezone)
  if (!Number.isSafeInteger(id) || (id as number) <= 0) return null
  if (displayName === null || walletShort === null || timezone === null) return null
  return {
    id: id as number,
    display_name: displayName,
    wallet_short: walletShort,
    timezone,
  }
}

/** `MerchantProfile` (docs/72 §5): strict shape; `null` when any field is malformed. */
export function parseMerchantProfile(raw: unknown): MerchantProfile | null {
  const summary = parseMerchantSummary(raw)
  if (summary === null) return null
  const record = raw as Record<string, unknown>
  const walletAddress = parseString(record.wallet_address)
  const onboardingPayload = parseString(record.onboarding_payload)
  if (walletAddress === null || onboardingPayload === null) return null
  if (record.status !== 'active' && record.status !== 'suspended') return null
  const createdAt = parseString(record.created_at)
  if (createdAt === null || !Number.isFinite(Date.parse(createdAt))) return null
  // `onboarding_link` is a URL string or null (no bot username configured); anything else is malformed.
  if (record.onboarding_link !== null && record.onboarding_link !== undefined) {
    if (typeof record.onboarding_link !== 'string' || record.onboarding_link.length === 0) return null
  }
  const onboardingLink =
    record.onboarding_link === null || record.onboarding_link === undefined
      ? null
      : (record.onboarding_link as string)
  return {
    ...summary,
    wallet_address: walletAddress,
    status: record.status,
    onboarding_payload: onboardingPayload,
    onboarding_link: onboardingLink,
    created_at: createdAt,
  }
}

// ---------------------------------------------------------------------------
// HTTP (docs/72 §5 table)
// ---------------------------------------------------------------------------

/**
 * `POST /merchants/register` (simulation only). Returns the profile and the ONE-TIME
 * merchant key. The caller shows the key once; this module and the console never retain it.
 */
export async function registerMerchant(
  apiBaseUrl: string,
  req: RegisterRequest,
  fetchImpl: FetchLike = globalThis.fetch,
): Promise<RegisterResponse> {
  const validated = validateRegisterRequest(req)
  if (!validated.ok) {
    throw new MerchantApiError(validated.message, 400, validated.code)
  }
  const origin = normalizeApiBaseUrl(apiBaseUrl)
  let response: Response
  try {
    response = await fetchImpl(`${origin}${ROUTES.register}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(validated.body),
    })
  } catch {
    throw new MerchantApiError(
      `Unable to reach backend at ${origin} for merchant registration`,
      0,
      null,
    )
  }

  if (response.status === 404) {
    throw new MerchantApiError(
      'Merchant registration is unavailable on this backend (simulation mode only).',
      404,
      null,
    )
  }
  if (!response.ok || response.status !== 201) {
    throw await readMerchantError(
      response,
      `Registration failed (HTTP ${response.status}); check the values and retry`,
      [validated.body.wallet_address],
    )
  }

  let body: unknown
  try {
    body = await response.json()
  } catch {
    throw new MerchantApiError('Invalid registration response from backend', response.status, null)
  }
  const record = (body ?? {}) as Record<string, unknown>
  const merchant = parseMerchantProfile(record.merchant)
  const merchantKey = typeof record.merchant_key === 'string' ? record.merchant_key : ''
  if (merchant === null || !isPlausibleMerchantKey(merchantKey)) {
    throw new MerchantApiError('Incomplete registration response from backend', response.status, null)
  }
  return { merchant, merchant_key: merchantKey }
}

async function keyedMerchantRequest(
  apiBaseUrl: string,
  path: string,
  method: 'GET' | 'POST',
  merchantKey: string,
  body: unknown,
  fallbackError: string,
  unavailable: string,
  fetchImpl: FetchLike,
  redact: readonly string[] = [],
): Promise<Record<string, unknown>> {
  const origin = normalizeApiBaseUrl(apiBaseUrl)
  if (!isPlausibleMerchantKey(merchantKey.trim())) {
    throw new MerchantApiError(
      `That does not look like a merchant key (expected ${MERCHANT_KEY_PREFIX} followed by 43 characters).`,
      400,
      null,
    )
  }
  const key = merchantKey.trim()
  let response: Response
  try {
    response = await fetchImpl(`${origin}${path}`, {
      method,
      headers: {
        Accept: 'application/json',
        Authorization: `Bearer ${key}`,
        ...(method === 'POST' ? { 'Content-Type': 'application/json' } : {}),
      },
      ...(method === 'POST' ? { body: JSON.stringify(body) } : {}),
    })
  } catch {
    throw new MerchantApiError(unavailable, 0, null)
  }
  if (!response.ok) {
    throw await readMerchantError(response, fallbackError, [key, ...redact])
  }
  let parsed: unknown
  try {
    parsed = await response.json()
  } catch {
    throw new MerchantApiError('Invalid response from backend', response.status, null)
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new MerchantApiError('Invalid response from backend', response.status, null)
  }
  return parsed as Record<string, unknown>
}

/** `GET /merchant/me` with the merchant key. */
export async function fetchMerchantMe(
  apiBaseUrl: string,
  merchantKey: string,
  fetchImpl: FetchLike = globalThis.fetch,
): Promise<MerchantProfile> {
  const record = await keyedMerchantRequest(
    apiBaseUrl,
    ROUTES.me,
    'GET',
    merchantKey,
    undefined,
    'Merchant profile unavailable; the key may be invalid or revoked.',
    `Unable to reach backend for the merchant profile (${ROUTES.me})`,
    fetchImpl,
  )
  const merchant = parseMerchantProfile(record.merchant)
  if (merchant === null) {
    throw new MerchantApiError('Invalid merchant profile response from backend', 200, null)
  }
  return merchant
}

/** `POST /merchant/profile` (display name / timezone only; the wallet is immutable server-side). */
export async function updateMerchantProfile(
  apiBaseUrl: string,
  merchantKey: string,
  req: ProfileUpdateRequest,
  fetchImpl: FetchLike = globalThis.fetch,
): Promise<MerchantProfile> {
  if (req.display_name !== undefined && normalizeDisplayName(req.display_name) === null) {
    throw new MerchantApiError(
      `Enter a display name of 1-${DISPLAY_NAME_MAX} characters.`,
      400,
      'invalid_display_name',
    )
  }
  if (req.timezone !== undefined && !isValidTimezoneName(req.timezone)) {
    throw new MerchantApiError(
      `Enter a valid timezone name (e.g. Asia/Dubai), at most ${TIMEZONE_MAX} characters.`,
      400,
      'invalid_timezone',
    )
  }
  if (req.display_name === undefined && req.timezone === undefined) {
    throw new MerchantApiError('Nothing to update; enter a display name or a timezone.', 400, null)
  }
  const body: Record<string, string> = {}
  if (req.display_name !== undefined) body.display_name = normalizeDisplayName(req.display_name) as string
  if (req.timezone !== undefined) body.timezone = req.timezone.trim()
  const record = await keyedMerchantRequest(
    apiBaseUrl,
    ROUTES.profile,
    'POST',
    merchantKey,
    body,
    'Profile update failed; the values were not changed.',
    `Unable to reach backend for the profile update (${ROUTES.profile})`,
    fetchImpl,
  )
  const merchant = parseMerchantProfile(record.merchant)
  if (merchant === null) {
    throw new MerchantApiError('Invalid merchant profile response from backend', 200, null)
  }
  return merchant
}

/** `POST /merchant/pairing-code`: a fresh 6-digit code bound to this merchant. */
export async function issueMerchantPairingCode(
  apiBaseUrl: string,
  merchantKey: string,
  fetchImpl: FetchLike = globalThis.fetch,
): Promise<PairingCodeResponse> {
  const record = await keyedMerchantRequest(
    apiBaseUrl,
    ROUTES.pairingCode,
    'POST',
    merchantKey,
    {},
    'Pairing code issue failed; the key may be invalid or revoked.',
    `Unable to reach backend for the pairing code (${ROUTES.pairingCode})`,
    fetchImpl,
  )
  const pairingCode = parseString(record.pairing_code)
  const expiresAt = parseString(record.expires_at)
  if (pairingCode === null || expiresAt === null || !Number.isFinite(Date.parse(expiresAt))) {
    throw new MerchantApiError('Invalid pairing-code response from backend', 200, null)
  }
  return { pairing_code: pairingCode, expires_at: expiresAt }
}

/**
 * `POST /session/logout` with the GLASSES session bearer (docs/72 §5): revokes only this
 * session. Failures are reported, but the caller must still drop the token and reset state
 * (fail-safe: a network error must not leave a stale merchant session usable).
 */
export async function logoutSession(
  apiBaseUrl: string,
  sessionToken: string,
  fetchImpl: FetchLike = globalThis.fetch,
): Promise<void> {
  const origin = normalizeApiBaseUrl(apiBaseUrl)
  let response: Response
  try {
    response = await fetchImpl(`${origin}${ROUTES.logout}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
        Authorization: `Bearer ${sessionToken}`,
      },
      body: JSON.stringify({}),
    })
  } catch {
    throw new MerchantApiError(`Unable to reach backend at ${origin} for logout`, 0, null)
  }
  if (!response.ok) {
    throw await readMerchantError(
      response,
      `Logout failed (HTTP ${response.status})`,
      [sessionToken],
    )
  }
}
