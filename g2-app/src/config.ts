/**
 * Public API origin normalization, WebSocket URL derivation, and `?preview=1` mode detection.
 *
 * Only public backend origins are configured here (`VITE_API_BASE_URL`).
 * Never embed service keys, STT credentials, or query-string session tokens.
 */

export const DEFAULT_API_BASE_URL = 'http://127.0.0.1:8000'

export interface RuntimeConfig {
  apiBaseUrl: string
  wsUrl: string
  previewMode: boolean
  /**
   * M8 explicit simulator voice kit flag (`?voice=sim`). Sets the native voice gate
   * (`verifiedFormatGate` + `liveBackendConfigured`) for THIS session only. The mic still needs
   * the backend `voice_proposal` capability and `voice.live_configured === true`.
   */
  voiceSimMode: boolean
  isLoopback: boolean
  isInsecureRemote: boolean
}

export function normalizeApiBaseUrl(raw?: string | null): string {
  const candidate = raw && raw.trim().length > 0 ? raw.trim() : DEFAULT_API_BASE_URL
  let parsed: URL
  try {
    parsed = new URL(candidate)
  } catch {
    throw new Error(`Invalid VITE_API_BASE_URL: must be a valid http(s) origin`)
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new Error(`Unsupported API protocol "${parsed.protocol}": only http: and https: are allowed`)
  }
  if (parsed.username || parsed.password) {
    throw new Error('VITE_API_BASE_URL must not contain embedded credentials')
  }
  if (parsed.search || parsed.hash) {
    throw new Error('VITE_API_BASE_URL must be a public origin without query or fragment')
  }
  return parsed.origin
}

/**
 * Derives the `/ws` WebSocket endpoint from a normalized public API origin:
 * - `http://...` -> `ws://.../ws`
 * - `https://...` -> `wss://.../ws`
 * Never attaches tokens in the URL query string.
 */
export function deriveWebSocketUrl(apiBaseUrl: string): string {
  const origin = normalizeApiBaseUrl(apiBaseUrl)
  const parsed = new URL(origin)
  parsed.protocol = parsed.protocol === 'https:' ? 'wss:' : 'ws:'
  parsed.pathname = '/ws'
  parsed.search = ''
  parsed.hash = ''
  return parsed.toString()
}

export function isLoopbackOrigin(apiBaseUrl: string): boolean {
  const parsed = new URL(normalizeApiBaseUrl(apiBaseUrl))
  const host = parsed.hostname.toLowerCase()
  return host === '127.0.0.1' || host === 'localhost' || host === '::1' || host === '[::1]'
}

export function isPreviewMode(search?: string | null): boolean {
  if (!search) return false
  const params = new URLSearchParams(search)
  return params.get('preview') === '1'
}

/** `?voice=sim` exactly (no other value enables the kit flag). */
export function isVoiceSimMode(search?: string | null): boolean {
  if (!search) return false
  const params = new URLSearchParams(search)
  return params.getAll('voice').length === 1 && params.get('voice') === 'sim'
}

export function resolveRuntimeConfig(
  env?: { VITE_API_BASE_URL?: string },
  search?: string | null,
): RuntimeConfig {
  const apiBaseUrl = normalizeApiBaseUrl(env?.VITE_API_BASE_URL)
  const wsUrl = deriveWebSocketUrl(apiBaseUrl)
  const loopback = isLoopbackOrigin(apiBaseUrl)
  const isHttps = apiBaseUrl.startsWith('https://')
  return {
    apiBaseUrl,
    wsUrl,
    previewMode: isPreviewMode(search),
    // M8: the simulator voice kit flag only counts against a loopback (Mac kit) backend, so a
    // deployed build can never open the microphone from a URL parameter.
    voiceSimMode: loopback && isVoiceSimMode(search),
    isLoopback: loopback,
    isInsecureRemote: !loopback && !isHttps,
  }
}
