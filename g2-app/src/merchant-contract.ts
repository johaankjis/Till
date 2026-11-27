/**
 * M9 multi-merchant contract (docs/72). Manager-owned: change only through the manager.
 * Mirrors backend/app/merchant_contracts.py. Types and constants only; no logic.
 */

export const MERCHANT_CAPABILITY = 'merchants' as const

export const MERCHANT_KEY_PREFIX = 'till_mk_'
export const MERCHANT_KEY_LENGTH = MERCHANT_KEY_PREFIX.length + 43
export const ONBOARDING_PREFIX = 'm_'
export const DISPLAY_NAME_MAX = 64
export const TIMEZONE_MAX = 64
export const SEED_PHRASE_MIN_WORDS = 12
export const KEY_MATERIAL_MESSAGE =
  'Till never needs a seed phrase or private key. Enter only your receiving wallet address.'

export const MERCHANT_ERROR_CODES = [
  'invalid_display_name', 'invalid_timezone', 'invalid_wallet', 'seed_phrase_refused',
  'private_key_refused', 'wallet_in_use', 'wallet_immutable', 'unauthorized', 'merchant_inactive',
  'rate_limited', 'unsupported_field', 'invalid_request',
] as const
export type MerchantErrorCode = (typeof MERCHANT_ERROR_CODES)[number]

export const ROUTES = {
  register: '/merchants/register',
  me: '/merchant/me',
  profile: '/merchant/profile',
  pairingCode: '/merchant/pairing-code',
  revokeSessions: '/merchant/sessions/revoke',
  logout: '/session/logout',
  pair: '/pair',
} as const

export type MerchantStatus = 'active' | 'suspended'

export interface MerchantProfile {
  id: number
  display_name: string
  /** canonical raw "0:<64 hex>" */
  wallet_address: string
  wallet_short: string
  timezone: string
  status: MerchantStatus
  onboarding_payload: string
  onboarding_link: string | null
  created_at: string
}

export interface MerchantSummary {
  id: number
  display_name: string
  wallet_short: string
  timezone: string
}

export interface RegisterRequest {
  display_name: string
  wallet_address: string
  timezone: string
}

/** 201: the key is shown once and never again. */
export interface RegisterResponse {
  merchant: MerchantProfile
  merchant_key: string
}

export interface MerchantProfileResponse {
  merchant: MerchantProfile
}

export interface ProfileUpdateRequest {
  display_name?: string
  timezone?: string
}

export interface PairingCodeResponse {
  pairing_code: string
  expires_at: string
}

export interface RevokeSessionsResponse {
  revoked: number
}

/** `POST /pair` response (M9 adds `merchant`; older servers omit it). */
export interface PairResponseM9 {
  session_token: string
  expires_at: string
  merchant?: MerchantSummary
}

/** 4xx body for merchant routes. */
export interface MerchantErrorBody {
  detail: { code: MerchantErrorCode; message: string } | string
}
