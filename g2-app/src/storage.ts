/**
 * Origin-scoped local session persistence for Till G2 pairing tokens.
 *
 * Tokens are scoped strictly by normalized API origin (`till.g2.session.v1::<origin>`)
 * and are NEVER logged to console or error outputs.
 */

import { normalizeApiBaseUrl } from './config'
import type { StoredSession } from './types'

const STORAGE_KEY_PREFIX = 'till.g2.session.v1::'

export interface StorageLike {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
  removeItem(key: string): void
}

function defaultStorage(): StorageLike | null {
  try {
    if (typeof globalThis !== 'undefined' && 'localStorage' in globalThis && globalThis.localStorage) {
      return globalThis.localStorage
    }
  } catch {
    return null
  }
  return null
}

export function sessionStorageKey(apiOrigin: string): string {
  return `${STORAGE_KEY_PREFIX}${normalizeApiBaseUrl(apiOrigin)}`
}

export function isSessionExpired(session: StoredSession, nowMs: number = Date.now()): boolean {
  const expiresAtMs = Date.parse(session.expires_at)
  if (!Number.isFinite(expiresAtMs)) return true
  return expiresAtMs <= nowMs
}

export function loadSession(
  apiOrigin: string,
  storage: StorageLike | null = defaultStorage(),
  nowMs: number = Date.now(),
): StoredSession | null {
  if (!storage) return null
  const key = sessionStorageKey(apiOrigin)
  let raw: string | null = null
  try {
    raw = storage.getItem(key)
  } catch {
    return null
  }
  if (!raw) return null

  try {
    const parsed = JSON.parse(raw) as Partial<StoredSession>
    if (
      typeof parsed.token !== 'string' ||
      parsed.token.trim().length === 0 ||
      typeof parsed.expires_at !== 'string'
    ) {
      clearSession(apiOrigin, storage)
      return null
    }
    const session: StoredSession = {
      token: parsed.token,
      expires_at: parsed.expires_at,
    }
    if (isSessionExpired(session, nowMs)) {
      clearSession(apiOrigin, storage)
      return null
    }
    return session
  } catch {
    clearSession(apiOrigin, storage)
    return null
  }
}

export function saveSession(
  apiOrigin: string,
  session: StoredSession,
  storage: StorageLike | null = defaultStorage(),
): boolean {
  if (!storage) return false
  if (!session.token || !session.expires_at) return false
  const key = sessionStorageKey(apiOrigin)
  try {
    storage.setItem(
      key,
      JSON.stringify({
        token: session.token,
        expires_at: session.expires_at,
      }),
    )
    return true
  } catch {
    return false
  }
}

export function clearSession(
  apiOrigin: string,
  storage: StorageLike | null = defaultStorage(),
): void {
  if (!storage) return
  try {
    storage.removeItem(sessionStorageKey(apiOrigin))
  } catch {
    // Ignore storage removal errors in restricted WebViews.
  }
}

const ANIMATIONS_KEY_PREFIX = 'till.g2.animations.v1::'

export function animationsStorageKey(apiOrigin: string): string {
  return `${ANIMATIONS_KEY_PREFIX}${normalizeApiBaseUrl(apiOrigin)}`
}

export function loadAnimationsPreference(
  apiOrigin: string,
  storage: StorageLike | null = defaultStorage(),
): boolean {
  if (!storage) return false
  try {
    const raw = storage.getItem(animationsStorageKey(apiOrigin))
    if (raw === 'true' || raw === '1') return true
    if (raw === 'false' || raw === '0') return false
    if (!raw) return false
    const parsed = JSON.parse(raw) as { enabled?: unknown } | boolean
    if (typeof parsed === 'boolean') return parsed
    return parsed?.enabled === true
  } catch {
    return false
  }
}

export function saveAnimationsPreference(
  apiOrigin: string,
  enabled: boolean,
  storage: StorageLike | null = defaultStorage(),
): boolean {
  if (!storage) return false
  try {
    storage.setItem(
      animationsStorageKey(apiOrigin),
      JSON.stringify({ enabled: enabled === true }),
    )
    return true
  } catch {
    return false
  }
}

