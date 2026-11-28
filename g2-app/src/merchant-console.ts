/**
 * M9 companion "Merchant" console state (docs/72 §10).
 *
 * The merchant key is held IN MEMORY ONLY (a private field of this class) for as long as the
 * console is in use. It is never written to localStorage/sessionStorage (this module never
 * touches storage at all), never put in a URL, never logged, and never part of `getState()`.
 *
 * The one-time registration key (docs/72 §2) is returned ONCE by `register()` and NOT
 * retained here by default: the companion shows it once; after "I have saved it" it is
 * gone everywhere. M10 (docs/77 §4.2) adds an explicit opt-in (`retainKey: true`) used
 * only by the guided onboarding flow, which keeps the key in memory for the remaining
 * steps — still never persisted, displayed again, or logged.
 */

import type { FetchLike } from './api'
import {
  fetchMerchantMe,
  isPlausibleMerchantKey,
  issueMerchantPairingCode,
  MerchantApiError,
  merchantErrorCopy,
  registerMerchant,
  updateMerchantProfile,
} from './merchant-api'
import type {
  MerchantErrorCode,
  MerchantProfile,
  ProfileUpdateRequest,
  RegisterRequest,
} from './merchant-contract'

export interface IssuedPairingCode {
  readonly pairingCode: string
  readonly expiresAt: string
}

export interface MerchantConsoleState {
  /** True when a merchant key is held in memory (the key itself is never exposed). */
  readonly hasKey: boolean
  readonly profile: MerchantProfile | null
  readonly lastIssuedCode: IssuedPairingCode | null
}

/** `register()` options (M10, docs/77 §4.2). */
export interface RegisterOptions {
  /**
   * Onboarding keeps the ONE-TIME registration key in memory for the remaining
   * onboarding steps (invite link + pairing code). The key still never leaves
   * `MerchantConsole` memory (docs/77 §2.7: no storage, URL, log or persistent UI);
   * the DOM reveal is still destroy-on-Continue. Default `false`: the key is returned
   * once and NOT retained (docs/72 §2, M9 U-11).
   */
  readonly retainKey?: boolean
}

export type ConsoleOk<T> = { ok: true; value: T }
export type ConsoleFail = { ok: false; message: string; code: MerchantErrorCode | null }
export type ConsoleResult<T> = ConsoleOk<T> | ConsoleFail

export interface MerchantConsoleOptions {
  readonly apiBaseUrl: string
  readonly fetchImpl?: FetchLike
  /** Called after every state change; the state NEVER contains key material. */
  readonly onChange?: (state: MerchantConsoleState) => void
}

export class MerchantConsole {
  private readonly apiBaseUrl: string
  private readonly fetchImpl: FetchLike
  private readonly onChange?: (state: MerchantConsoleState) => void

  /** In-memory merchant key (never persisted, never displayed after `useMerchantKey`). */
  private merchantKey: string | null = null
  private profile: MerchantProfile | null = null
  private lastIssuedCode: IssuedPairingCode | null = null

  constructor(options: MerchantConsoleOptions) {
    this.apiBaseUrl = options.apiBaseUrl
    this.fetchImpl = options.fetchImpl ?? globalThis.fetch
    this.onChange = options.onChange
  }

  getState(): MerchantConsoleState {
    return {
      hasKey: this.merchantKey !== null,
      profile: this.profile,
      lastIssuedCode: this.lastIssuedCode,
    }
  }

  /** True while a merchant key is held in memory. */
  hasKey(): boolean {
    return this.merchantKey !== null
  }

  /**
   * Drops the merchant key from memory (docs/72 §10: switch merchant, key rejected, or
   * explicit lock). Also forgets the profile and the last issued pairing code.
   */
  clearKey(): void {
    this.merchantKey = null
    this.profile = null
    this.lastIssuedCode = null
    this.emit()
  }

  private emit(): void {
    this.onChange?.(this.getState())
  }

  private fail(error: unknown): ConsoleFail {
    if (error instanceof MerchantApiError) {
      if (error.unauthorized && this.merchantKey !== null) {
        // Fail-safe: an invalid/revoked key is dropped from memory immediately.
        this.merchantKey = null
        this.profile = null
        this.lastIssuedCode = null
      }
      const fallback = error.message
      return {
        ok: false,
        message:
          error.code !== null ? merchantErrorCopy(error.code, fallback) : fallback,
        code: error.code,
      }
    }
    return { ok: false, message: error instanceof Error ? error.message : 'Request failed', code: null }
  }

  /**
   * `POST /merchants/register`. The registration key is returned ONCE in the result.
   * Key-material-like wallet input is refused before any network call. By default this
   * console keeps NO copy of the key (docs/72 §2); with `retainKey: true` (M10 guided
   * onboarding, docs/77 §4.2) the key is held IN MEMORY ONLY so the remaining onboarding
   * steps can issue a pairing code — the DOM reveal is still destroy-on-Continue.
   */
  async register(
    req: RegisterRequest,
    options?: RegisterOptions,
  ): Promise<ConsoleResult<{ profile: MerchantProfile; merchantKey: string }>> {
    try {
      const res = await registerMerchant(this.apiBaseUrl, req, this.fetchImpl)
      this.profile = res.merchant
      if (options?.retainKey === true) {
        this.merchantKey = res.merchant_key
      }
      this.emit()
      return { ok: true, value: { profile: res.merchant, merchantKey: res.merchant_key } }
    } catch (err) {
      return this.fail(err)
    }
  }

  /**
   * "Use merchant key": validates the shape, holds the key in memory, and fetches the
   * profile. The caller must clear the input field BEFORE calling this (same as the pairing
   * code today); the key value itself is never shown again.
   */
  async useMerchantKey(key: string): Promise<ConsoleResult<MerchantProfile>> {
    const trimmed = key.trim()
    if (!isPlausibleMerchantKey(trimmed)) {
      return {
        ok: false,
        message: 'That does not look like a merchant key (expected till_mk_ followed by 43 characters).',
        code: null,
      }
    }
    try {
      const profile = await fetchMerchantMe(this.apiBaseUrl, trimmed, this.fetchImpl)
      this.merchantKey = trimmed
      this.profile = profile
      this.lastIssuedCode = null
      this.emit()
      return { ok: true, value: profile }
    } catch (err) {
      return this.fail(err)
    }
  }

  /** Refreshes the profile (`GET /merchant/me`) with the held key. */
  async refreshProfile(): Promise<ConsoleResult<MerchantProfile>> {
    if (this.merchantKey === null) {
      return { ok: false, message: 'No merchant key in use; paste a key first.', code: null }
    }
    try {
      const profile = await fetchMerchantMe(this.apiBaseUrl, this.merchantKey, this.fetchImpl)
      this.profile = profile
      this.emit()
      return { ok: true, value: profile }
    } catch (err) {
      return this.fail(err)
    }
  }

  /** `POST /merchant/profile`: optional display name / timezone edit (the wallet is immutable). */
  async saveProfile(req: ProfileUpdateRequest): Promise<ConsoleResult<MerchantProfile>> {
    if (this.merchantKey === null) {
      return { ok: false, message: 'No merchant key in use; paste a key first.', code: null }
    }
    try {
      const profile = await updateMerchantProfile(this.apiBaseUrl, this.merchantKey, req, this.fetchImpl)
      this.profile = profile
      this.emit()
      return { ok: true, value: profile }
    } catch (err) {
      return this.fail(err)
    }
  }

  /** `POST /merchant/pairing-code`: a fresh code for this merchant (shown for another device). */
  async issuePairingCode(): Promise<ConsoleResult<IssuedPairingCode>> {
    if (this.merchantKey === null) {
      return { ok: false, message: 'No merchant key in use; paste a key first.', code: null }
    }
    try {
      const res = await issueMerchantPairingCode(this.apiBaseUrl, this.merchantKey, this.fetchImpl)
      this.lastIssuedCode = { pairingCode: res.pairing_code, expiresAt: res.expires_at }
      this.emit()
      return { ok: true, value: this.lastIssuedCode }
    } catch (err) {
      return this.fail(err)
    }
  }

  /**
   * Pairs THIS companion using the most recently issued code (the caller injects the same
   * `POST /pair` path the pairing form uses). The issued code stays displayed for the other
   * device; the merchant key never leaves memory.
   */
  async pairThisCompanion(
    pair: (pairingCode: string) => Promise<void>,
  ): Promise<ConsoleResult<true>> {
    const issued = this.lastIssuedCode
    if (issued === null) {
      return { ok: false, message: 'Issue a pairing code first.', code: null }
    }
    try {
      await pair(issued.pairingCode)
      return { ok: true, value: true }
    } catch (err) {
      return { ok: false, message: err instanceof Error ? err.message : 'Pairing failed', code: null }
    }
  }
}
