/**
 * Authenticated WebSocket client for `/ws`.
 *
 * Protocol invariants (docs/08-api-reference.md, docs/15-milestone-2-contracts.md):
 * - No tokens in the WebSocket URL query string.
 * - First outbound frame after `open` is ALWAYS `{"type":"authenticate","token":"<token>"}`.
 * - No commands (`prepare_charge`, `confirm`, `cancel`, `discard_draft`, `request_snapshot`, `request_total`)
 *   are sent until the server authenticates the socket (marked by the first authoritative `snapshot`).
 * - Reconnects with bounded backoff using the same unexpired token; stops and signals auth rejection
 *   when the token expires or the server rejects authentication.
 * - Never logs the session token.
 */

import { isValidNanoString } from './money'
import { isSessionExpired } from './storage'
import type {
  ClientCommandMessage,
  ConfirmDraftMessage,
  ServerErrorMessage,
  ServerMessage,
  SnapshotMessage,
  StoredSession,
} from './types'

export const WS_OPEN_READY_STATE = 1

export interface WebSocketLike {
  readonly readyState: number
  onopen: ((ev: unknown) => void) | null
  onmessage: ((ev: { data: unknown }) => void) | null
  onerror: ((ev: unknown) => void) | null
  onclose: ((ev: { code?: number; reason?: string }) => void) | null
  send(data: string): void
  close(code?: number, reason?: string): void
}

export type WebSocketFactory = (url: string) => WebSocketLike

export interface TimerScheduler {
  setTimeout(fn: () => void, ms: number): ReturnType<typeof setTimeout>
  clearTimeout(handle: ReturnType<typeof setTimeout>): void
}

export interface TillWsClientCallbacks {
  onConnecting(): void
  onAuthenticating(): void
  onAuthenticatedSnapshot(snapshot: SnapshotMessage, isFirstOnConnection: boolean): void
  onConfirmDraft(draft: ConfirmDraftMessage): void
  onServerError(error: ServerErrorMessage): void
  onDisconnected(reason: string): void
  onAuthRejected(reason: string): void
}

export interface TillWsClientOptions {
  wsUrl: string
  callbacks: TillWsClientCallbacks
  webSocketFactory?: WebSocketFactory
  scheduler?: TimerScheduler
  now?: () => number
  reconnectBaseDelayMs?: number
  reconnectMaxDelayMs?: number
}

const AUTH_REJECT_CLOSE_CODES = new Set([1008, 4001, 4003, 4401, 4403])

function looksLikeAuthFailure(message: string): boolean {
  const lower = message.toLowerCase()
  return (
    lower.includes('unauth') ||
    lower.includes('invalid token') ||
    lower.includes('expired') ||
    lower.includes('revoked') ||
    lower.includes('auth') ||
    lower.includes('forbidden')
  )
}

export function parseServerMessage(rawData: unknown): ServerMessage | null {
  if (typeof rawData !== 'string') return null
  let parsed: unknown
  try {
    parsed = JSON.parse(rawData)
  } catch {
    return null
  }
  if (!parsed || typeof parsed !== 'object') return null
  const record = parsed as Record<string, unknown>

  if (record.type === 'snapshot') {
    const watcher = record.watcher as Record<string, unknown> | undefined
    const today = record.today as Record<string, unknown> | undefined
    if (
      typeof record.server_time !== 'string' ||
      typeof record.business_date !== 'string' ||
      typeof record.timezone !== 'string' ||
      !watcher ||
      (watcher.status !== 'healthy' &&
        watcher.status !== 'catching_up' &&
        watcher.status !== 'error') ||
      !today ||
      typeof today.count !== 'number' ||
      !isValidNanoString(today.total_nano) ||
      !Array.isArray(record.open_orders) ||
      !Array.isArray(record.recent_terminal_orders) ||
      !Array.isArray(record.problems)
    ) {
      return null
    }
    return record as unknown as SnapshotMessage
  }

  if (record.type === 'confirm') {
    if (
      typeof record.draft_id !== 'string' ||
      record.draft_id.trim().length === 0 ||
      !isValidNanoString(record.amount_nano) ||
      typeof record.asset !== 'string' ||
      typeof record.customer !== 'string'
    ) {
      return null
    }
    return {
      type: 'confirm',
      draft_id: record.draft_id,
      amount_nano: record.amount_nano,
      asset: record.asset,
      customer: record.customer,
      alternatives: Array.isArray(record.alternatives)
        ? record.alternatives.filter((item): item is string => typeof item === 'string')
        : [],
    }
  }

  if (record.type === 'error') {
    const message =
      typeof record.message === 'string' && record.message.trim().length > 0
        ? record.message.trim()
        : 'Backend error'
    return {
      type: 'error',
      message,
      code: typeof record.code === 'string' ? record.code : undefined,
    }
  }

  return null
}

export class TillWsClient {
  private readonly wsUrl: string
  private readonly callbacks: TillWsClientCallbacks
  private readonly wsFactory: WebSocketFactory
  private readonly scheduler: TimerScheduler
  private readonly now: () => number
  private readonly reconnectBaseDelayMs: number
  private readonly reconnectMaxDelayMs: number

  private session: StoredSession | null = null
  private socket: WebSocketLike | null = null
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private reconnectAttempt = 0
  private authenticated = false
  private firstSnapshotReceived = false
  private preAuthErrorMessage: string | null = null
  private stopped = true

  constructor(options: TillWsClientOptions) {
    this.wsUrl = options.wsUrl
    this.callbacks = options.callbacks
    this.wsFactory =
      options.webSocketFactory ?? (url => new WebSocket(url) as unknown as WebSocketLike)
    this.scheduler = options.scheduler ?? {
      setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
      clearTimeout: handle => globalThis.clearTimeout(handle),
    }
    this.now = options.now ?? (() => Date.now())
    this.reconnectBaseDelayMs = options.reconnectBaseDelayMs ?? 500
    this.reconnectMaxDelayMs = options.reconnectMaxDelayMs ?? 5000
  }

  get isAuthenticated(): boolean {
    return this.authenticated
  }

  connect(session: StoredSession): void {
    this.disconnect()
    if (isSessionExpired(session, this.now())) {
      this.callbacks.onAuthRejected('Session expired; re-pair required')
      return
    }
    this.session = session
    this.stopped = false
    this.reconnectAttempt = 0
    this.openSocket()
  }

  disconnect(): void {
    this.stopped = true
    this.clearReconnectTimer()
    this.authenticated = false
    this.firstSnapshotReceived = false
    this.preAuthErrorMessage = null
    if (this.socket) {
      const active = this.socket
      this.socket = null
      active.onopen = null
      active.onmessage = null
      active.onerror = null
      active.onclose = null
      try {
        active.close(1000, 'client_disconnect')
      } catch {
        // Ignore close errors on already-closed sockets.
      }
    }
  }

  /**
   * Sends a protocol command ONLY when the socket is open AND authenticated.
   * Returns true if sent, false if blocked because authentication has not completed.
   */
  sendCommand(command: ClientCommandMessage): boolean {
    if (!this.socket || !this.authenticated || this.socket.readyState !== WS_OPEN_READY_STATE) {
      return false
    }
    this.socket.send(JSON.stringify(command))
    return true
  }

  private openSocket(): void {
    if (this.stopped || !this.session) return
    if (isSessionExpired(this.session, this.now())) {
      this.stopped = true
      this.callbacks.onAuthRejected('Session expired; re-pair required')
      return
    }

    this.authenticated = false
    this.firstSnapshotReceived = false
    this.preAuthErrorMessage = null
    this.callbacks.onConnecting()

    let ws: WebSocketLike
    try {
      ws = this.wsFactory(this.wsUrl)
    } catch {
      this.handleDisconnect('WebSocket connection error', undefined)
      return
    }

    this.socket = ws

    ws.onopen = () => {
      if (this.socket !== ws || this.stopped || !this.session) return
      this.callbacks.onAuthenticating()
      // First frame MUST be authenticate with the opaque token (never in URL query string).
      ws.send(JSON.stringify({ type: 'authenticate', token: this.session.token }))
    }

    ws.onmessage = ev => {
      if (this.socket !== ws || this.stopped) return
      const msg = parseServerMessage(ev.data)
      if (!msg) return

      if (msg.type === 'snapshot') {
        const isFirst = !this.firstSnapshotReceived
        this.firstSnapshotReceived = true
        this.authenticated = true
        this.reconnectAttempt = 0
        this.callbacks.onAuthenticatedSnapshot(msg, isFirst)
        return
      }

      if (msg.type === 'confirm') {
        if (!this.authenticated) return
        this.callbacks.onConfirmDraft(msg)
        return
      }

      if (msg.type === 'error') {
        if (!this.authenticated) {
          this.preAuthErrorMessage = msg.message
        }
        this.callbacks.onServerError(msg)
      }
    }

    ws.onerror = () => {
      // Close event handles transition and reconnect scheduling cleanly.
    }

    ws.onclose = ev => {
      if (this.socket !== ws) return
      this.socket = null
      const closeCode = typeof ev?.code === 'number' ? ev.code : undefined
      const closeReason = typeof ev?.reason === 'string' ? ev.reason : ''
      this.handleDisconnect(closeReason || 'Socket closed', closeCode)
    }
  }

  private handleDisconnect(reason: string, closeCode?: number): void {
    const wasAuthenticated = this.authenticated
    this.authenticated = false
    this.firstSnapshotReceived = false

    if (this.stopped) return

    const rejectedByCode = closeCode !== undefined && AUTH_REJECT_CLOSE_CODES.has(closeCode)
    const rejectedBeforeAuth =
      !wasAuthenticated &&
      ((this.preAuthErrorMessage !== null && looksLikeAuthFailure(this.preAuthErrorMessage)) ||
        looksLikeAuthFailure(reason))

    if (rejectedByCode || rejectedBeforeAuth) {
      const msg = this.preAuthErrorMessage ?? 'Authentication rejected; re-pair required'
      this.stopped = true
      this.clearReconnectTimer()
      this.callbacks.onAuthRejected(msg)
      return
    }

    if (!this.session || isSessionExpired(this.session, this.now())) {
      this.stopped = true
      this.clearReconnectTimer()
      this.callbacks.onAuthRejected('Session expired; re-pair required')
      return
    }

    this.callbacks.onDisconnected(reason)
    this.scheduleReconnect()
  }

  private scheduleReconnect(): void {
    this.clearReconnectTimer()
    if (this.stopped) return
    const delay = Math.min(
      this.reconnectBaseDelayMs * Math.pow(2, this.reconnectAttempt),
      this.reconnectMaxDelayMs,
    )
    this.reconnectAttempt += 1
    this.reconnectTimer = this.scheduler.setTimeout(() => {
      this.reconnectTimer = null
      this.openSocket()
    }, delay)
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      this.scheduler.clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
  }
}
