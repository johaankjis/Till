/**
 * HTTP client for Till pairing (`POST /pair`) and development-preview mock demo routes
 * (`POST /demo/transactions`, `GET /demo/messages`).
 *
 * Security & privacy:
 * - Pairing codes and session tokens are NEVER logged or echoed in error messages.
 * - Authenticated routes send `Authorization: Bearer <token>` and never pass tokens in URLs.
 * - Demo routes exist only when the backend runs in explicit default mock mode.
 */

import { normalizeApiBaseUrl } from './config'
import { isPositiveNano, isValidNanoString } from './money'
import { parseMerchantSummary } from './merchant-api'
import type {
  DemoMessageEntry,
  DemoMessagesResponse,
  DemoTransactionRequest,
  DemoTransactionResponse,
  PairedSession,
  PairResponse,
} from './types'

export type FetchLike = typeof fetch

export class ApiError extends Error {
  readonly status: number
  readonly unauthorized: boolean

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.unauthorized = status === 401
  }
}

function containsSensitiveInput(text: string, redactValues: readonly string[]): boolean {
  for (const secret of redactValues) {
    if (secret && secret.length >= 6 && text.includes(secret)) {
      return true
    }
  }
  return false
}

async function readSafeErrorMessage(
  response: Response,
  fallback: string,
  redactValues: readonly string[] = [],
): Promise<string> {
  try {
    const data = (await response.json()) as { detail?: unknown; message?: unknown; error?: unknown }
    const raw =
      typeof data.detail === 'string'
        ? data.detail
        : typeof data.message === 'string'
          ? data.message
          : typeof data.error === 'string'
            ? data.error
            : null
    if (raw && raw.trim().length > 0 && raw.length <= 160) {
      const cleaned = raw.trim()
      if (!containsSensitiveInput(cleaned, redactValues)) {
        return cleaned
      }
    }
  } catch {
    // Ignore unparseable body and return safe generic fallback.
  }
  return fallback
}

/**
 * Exchanges a one-use six-digit pairing code for a session token via `POST /pair`.
 * M9 (docs/72 §5): the response MAY carry a `merchant` summary (older servers omit it;
 * a malformed one is dropped) which the companion shows once as "Paired to ...".
 */
export async function pairWithBackend(
  apiBaseUrl: string,
  pairingCode: string,
  fetchImpl: FetchLike = globalThis.fetch,
): Promise<PairedSession> {
  const origin = normalizeApiBaseUrl(apiBaseUrl)
  const trimmedCode = pairingCode.trim()
  if (!/^\d{6}$/.test(trimmedCode)) {
    throw new ApiError('Enter a valid 6-digit numeric pairing code', 400)
  }

  let response: Response
  try {
    response = await fetchImpl(`${origin}/pair`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
      },
      body: JSON.stringify({ pairing_code: trimmedCode }),
    })
  } catch {
    throw new ApiError(
      `Unable to reach backend at ${origin} for pairing (check that backend is running and allows this browser origin)`,
      0,
    )
  }

  if (!response.ok) {
    let safeMsg: string
    if (response.status === 429) {
      safeMsg = 'Too many pairing attempts; wait a minute before retrying'
    } else if (response.status === 401) {
      const serverDetail = await readSafeErrorMessage(
        response,
        'Pairing code invalid, expired, or already used',
        [trimmedCode],
      )
      safeMsg = `${serverDetail}. Issue a fresh 6-digit code from the backend CLI and retry.`
    } else if (response.status >= 500) {
      safeMsg = `Backend pairing error (HTTP ${response.status}); check backend status and retry`
    } else {
      safeMsg = await readSafeErrorMessage(
        response,
        `Pairing failed (HTTP ${response.status}); verify code and retry`,
        [trimmedCode],
      )
    }
    throw new ApiError(safeMsg, response.status)
  }

  let body: Partial<PairResponse> & { merchant?: unknown }
  try {
    body = (await response.json()) as Partial<PairResponse> & { merchant?: unknown }
  } catch {
    throw new ApiError('Invalid pairing response from backend', response.status)
  }

  if (
    typeof body.session_token !== 'string' ||
    body.session_token.trim().length === 0 ||
    typeof body.expires_at !== 'string' ||
    !Number.isFinite(Date.parse(body.expires_at))
  ) {
    throw new ApiError('Incomplete pairing session response from backend', response.status)
  }

  const session: PairedSession = {
    token: body.session_token,
    expires_at: body.expires_at,
  }
  // M9: the optional merchant summary is parsed strictly; absent/malformed -> omitted.
  const merchant = parseMerchantSummary(body.merchant)
  if (merchant !== null) {
    session.merchant = merchant
  }
  return session
}

/**
 * Enqueues a simulated payment observation in explicit mock backend mode (`POST /demo/transactions`).
 * Cannot initiate real onchain transfers.
 */
export async function submitDemoTransaction(
  apiBaseUrl: string,
  token: string,
  payload: DemoTransactionRequest,
  fetchImpl: FetchLike = globalThis.fetch,
): Promise<DemoTransactionResponse> {
  const origin = normalizeApiBaseUrl(apiBaseUrl)
  const code = payload.code.trim()
  const amountNano = payload.amount_nano.trim()
  if (!code) {
    throw new ApiError('Order code is required for simulated transfer', 400)
  }
  if (!isValidNanoString(amountNano) || !isPositiveNano(amountNano)) {
    throw new ApiError('Amount must be a positive decimal-string nano integer', 400)
  }

  let response: Response
  try {
    response = await fetchImpl(`${origin}/demo/transactions`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({
        code,
        amount_nano: amountNano,
      }),
    })
  } catch {
    throw new ApiError(`Unable to reach backend at ${origin} (/demo/transactions)`, 0)
  }

  if (!response.ok) {
    const fallback =
      response.status === 404 || response.status === 403
        ? 'Mock transaction route unavailable (disabled outside mock payment mode)'
        : response.status === 401
          ? 'Session expired or invalid; re-pair required'
          : `Simulated transaction failed (HTTP ${response.status})`
    throw new ApiError(await readSafeErrorMessage(response, fallback, [token]), response.status)
  }

  try {
    return (await response.json()) as DemoTransactionResponse
  } catch {
    return { simulation: true, code, amount_nano: amountNano }
  }
}

function normalizeMessageEntry(raw: unknown): DemoMessageEntry | null {
  if (!raw || typeof raw !== 'object') return null
  const record = raw as Record<string, unknown>
  const text =
    typeof record.text === 'string'
      ? record.text
      : typeof record.body === 'string'
        ? record.body
        : null
  if (text === null) return null

  return {
    message_id:
      typeof record.message_id === 'number' || typeof record.message_id === 'string'
        ? record.message_id
        : null,
    chat_id:
      typeof record.chat_id === 'number' || typeof record.chat_id === 'string'
        ? record.chat_id
        : null,
    text,
    action:
      typeof record.action === 'string'
        ? record.action
        : typeof record.kind === 'string'
          ? record.kind
          : undefined,
    timestamp:
      typeof record.timestamp === 'string'
        ? record.timestamp
        : typeof record.sent_at === 'string'
          ? record.sent_at
          : typeof record.updated_at === 'string'
            ? record.updated_at
            : null,
    reply_markup: record.reply_markup,
  }
}

/**
 * Fetches mock Telegram request/receipt message log (`GET /demo/messages`).
 */
export async function fetchDemoMessages(
  apiBaseUrl: string,
  token: string,
  fetchImpl: FetchLike = globalThis.fetch,
): Promise<DemoMessagesResponse> {
  const origin = normalizeApiBaseUrl(apiBaseUrl)

  let response: Response
  try {
    response = await fetchImpl(`${origin}/demo/messages`, {
      method: 'GET',
      headers: {
        Accept: 'application/json',
        Authorization: `Bearer ${token}`,
      },
    })
  } catch {
    throw new ApiError(`Unable to reach backend at ${origin} (/demo/messages)`, 0)
  }

  if (!response.ok) {
    const fallback =
      response.status === 404 || response.status === 403
        ? 'Mock Telegram messages route unavailable (disabled outside mock payment mode)'
        : response.status === 401
          ? 'Session expired or invalid; re-pair required'
          : `Failed to fetch mock messages (HTTP ${response.status})`
    throw new ApiError(await readSafeErrorMessage(response, fallback, [token]), response.status)
  }

  const raw = (await response.json()) as unknown
  let items: unknown[] = []
  let simulation = true
  if (Array.isArray(raw)) {
    items = raw
  } else if (raw && typeof raw === 'object') {
    const obj = raw as Record<string, unknown>
    if (typeof obj.simulation === 'boolean') {
      simulation = obj.simulation
    }
    if (Array.isArray(obj.messages)) {
      items = obj.messages
    } else if (Array.isArray(obj.events)) {
      items = obj.events
    }
  }

  const messages = items
    .map(normalizeMessageEntry)
    .filter((entry): entry is DemoMessageEntry => entry !== null)

  return {
    simulation,
    messages,
  }
}
