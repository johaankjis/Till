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
import { parseMerchantSummary } from './merchant-api'
import { isSessionExpired } from './storage'
import {
  CLARIFY_REASONS,
  MAX_CANDIDATES,
  MAX_HEARD_CHARS,
  MAX_ITEMS,
  MAX_LINE_CHARS,
  MAX_LINES,
  MAX_QUESTION_CHARS,
  MAX_TITLE_CHARS,
  QUERY_KINDS,
  type AssistantAnswerMessage,
  type AssistantClarifyMessage,
  type AssistantCandidate,
  type AssistantItem,
  type CaptureStatsMessage,
  type ClarifyReason,
  type EndpointConfig,
  type QueryKind,
} from './assistant-contract'
import {
  MAX_TRANSCRIPT_CHARS,
  type ClientCommandMessage,
  type ConfirmDraftMessage,
  type ListeningMessage,
  type ExceptionPayment,
  type OrderDetailMessage,
  type OrderExceptions,
  type OrderReconciliation,
  type OrderSnapshot,
  type OrdersPageMessage,
  type ProcessingMessage,
  type ServerErrorMessage,
  type ServerMessage,
  type SnapshotMessage,
  type StoredSession,
  type TranscriptMessage,
  type VoiceMetricsMessage,
  type VoiceNavigateMessage,
  type VoiceNavigateTarget,
  type VoiceProposalMessage,
  type CustomerRosterEntry,
} from './types'
import { validateOutboundPcmFrame } from './voice-audio'

export const WS_OPEN_READY_STATE = 1

export interface WebSocketLike {
  readonly readyState: number
  onopen: ((ev: unknown) => void) | null
  onmessage: ((ev: { data: unknown }) => void) | null
  onerror: ((ev: unknown) => void) | null
  onclose: ((ev: { code?: number; reason?: string }) => void) | null
  send(data: string | Uint8Array): void
  close(code?: number, reason?: string): void
}

export type WebSocketFactory = (url: string) => WebSocketLike

export interface TimerScheduler {
  setTimeout(fn: () => void, ms: number): ReturnType<typeof setTimeout>
  clearTimeout(handle: ReturnType<typeof setTimeout>): void
}

export interface WsDisconnectMeta {
  attempt: number
  retryInMs: number
  closeCode?: number
}

export interface TillWsClientCallbacks {
  onConnecting(): void
  onAuthenticating(): void
  onAuthenticatedSnapshot(snapshot: SnapshotMessage, isFirstOnConnection: boolean): void
  onConfirmDraft(draft: ConfirmDraftMessage): void
  onServerError(error: ServerErrorMessage): void
  onDisconnected(reason: string, meta?: WsDisconnectMeta): void
  onAuthRejected(reason: string): void
  onOriginRejected?(reason: string): void
  onVoiceListening?(message: ListeningMessage): void
  onVoiceTranscript?(message: TranscriptMessage): void
  onVoiceProcessing?(message: ProcessingMessage): void
  onVoiceMetrics?(message: VoiceMetricsMessage): void
  /** M8: a finished voice interaction proposes form values only (never a draft or order). */
  onVoiceProposal?(message: VoiceProposalMessage): void
  /** M8B: a finished voice interaction requests a top-level screen jump (never a draft or order). */
  onVoiceNavigate?(message: VoiceNavigateMessage): void
  /** M8C (docs/67 §3.2): a finished assistant query run (read-only answer, never a draft or order). */
  onAssistantAnswer?(message: AssistantAnswerMessage): void
  /** M8C (docs/67 §3.2): the run needs seller input (pick list / repeat); never keeps an unknown customer. */
  onAssistantClarify?(message: AssistantClarifyMessage): void
  /** M8C (docs/67 §3.6): per-run capture diagnostics (companion only; never on the lens). */
  onCaptureStats?(message: CaptureStatsMessage): void
  /** M7C (c) `orders_page` (read-only history page). */
  onOrdersPage?(message: OrdersPageMessage): void
  /** M7C (d) `order_detail` (read-only detail + reconciliation provenance). */
  onOrderDetail?(message: OrderDetailMessage): void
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

const AUTH_REJECT_CLOSE_CODES = new Set([1008, 4001, 4401])
const ORIGIN_REJECT_CLOSE_CODES = new Set([4003, 4403])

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

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

const ORDER_STATUSES = new Set(['pending', 'underpaid', 'paid', 'expired', 'cancelled'])
const ORDER_CODE_RE = /^TILL-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{12}$/
const CURSOR_RE = /^[A-Za-z0-9_-]{1,64}$/
const TS_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/

/** Strict shape check for an order in an M7C history page or detail (never trusted blindly). */
function parseHistoryOrder(value: unknown): OrderSnapshot | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const o = value as Record<string, unknown>
  if (
    typeof o.code !== 'string' ||
    !ORDER_CODE_RE.test(o.code) ||
    typeof o.customer !== 'string' ||
    !isValidNanoString(o.amount_nano) ||
    !isValidNanoString(o.received_nano) ||
    !isValidNanoString(o.remaining_nano) ||
    !isValidNanoString(o.extra_nano) ||
    typeof o.status !== 'string' ||
    !ORDER_STATUSES.has(o.status) ||
    typeof o.created_at !== 'string' ||
    typeof o.expires_at !== 'string'
  ) {
    return null
  }
  return value as OrderSnapshot
}

function parseCursor(value: unknown): string | null | undefined {
  if (value === null) return null
  if (typeof value === 'string' && CURSOR_RE.test(value)) return value
  return undefined
}

function parseReconciliation(value: unknown): OrderReconciliation | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const r = value as Record<string, unknown>
  const ts = (v: unknown): v is string => typeof v === 'string' && TS_RE.test(v)
  if (r.kind === 'standard') return { kind: 'standard' }
  if (r.kind === 'delayed_confirmation' && ts(r.chain_time) && ts(r.processed_at)) {
    return { kind: 'delayed_confirmation', chain_time: r.chain_time, processed_at: r.processed_at }
  }
  if (r.kind === 'allocation_correction' && ts(r.chain_time) && ts(r.observed_at) && ts(r.corrected_at)) {
    return {
      kind: 'allocation_correction',
      chain_time: r.chain_time,
      observed_at: r.observed_at,
      corrected_at: r.corrected_at,
    }
  }
  return null
}

/**
 * M12 (docs/88 §2.1): strict parse of the OPTIONAL `order_detail.exceptions` object.
 * Back-compat: `undefined` (absent) means an older server and the client keeps the M11
 * detail. A PRESENT but malformed object is dropped entirely (`null`) — never partially
 * trusted; every amount is a decimal nano string and every count a non-negative integer.
 */
export function parseOrderExceptions(value: unknown): OrderExceptions | null {
  if (value === undefined) return null
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const e = value as Record<string, unknown>
  const nano = (v: unknown): v is string => typeof v === 'string' && isValidNanoString(v)
  const count = (v: unknown): v is number =>
    typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
  if (
    !nano(e.requested_nano) ||
    !nano(e.applied_nano) ||
    !nano(e.extra_nano) ||
    !nano(e.late_nano) ||
    !count(e.late_count) ||
    !nano(e.after_paid_nano) ||
    !count(e.after_paid_count) ||
    typeof e.truncated !== 'boolean' ||
    !Array.isArray(e.payments)
  ) {
    return null
  }
  const payments: ExceptionPayment[] = []
  for (const raw of e.payments) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
    const p = raw as Record<string, unknown>
    if (
      (p.kind !== 'allocated' && p.kind !== 'late' && p.kind !== 'after_paid') ||
      !nano(p.amount_nano) ||
      typeof p.chain_time !== 'string' ||
      !TS_RE.test(p.chain_time) ||
      typeof p.tx_ref !== 'string' ||
      p.tx_ref.length === 0 ||
      !/^[A-Za-z0-9_-]{1,64}$/.test(p.tx_ref)
    ) {
      return null
    }
    const payment: ExceptionPayment =
      typeof p.observed_at === 'string' && TS_RE.test(p.observed_at)
        ? { kind: p.kind, amount_nano: p.amount_nano, chain_time: p.chain_time, observed_at: p.observed_at, tx_ref: p.tx_ref }
        : { kind: p.kind, amount_nano: p.amount_nano, chain_time: p.chain_time, tx_ref: p.tx_ref }
    payments.push(payment)
  }
  return {
    requested_nano: e.requested_nano,
    applied_nano: e.applied_nano,
    extra_nano: e.extra_nano,
    late_nano: e.late_nano,
    late_count: e.late_count,
    after_paid_nano: e.after_paid_nano,
    after_paid_count: e.after_paid_count,
    payments,
    truncated: e.truncated,
  }
}

function parseRosterEntry(raw: unknown): CustomerRosterEntry | null | undefined {
  if (raw === null) return null
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return undefined
  const entry = raw as Record<string, unknown>
  if (
    typeof entry.customer_id !== 'number' ||
    !Number.isSafeInteger(entry.customer_id) ||
    entry.customer_id <= 0 ||
    typeof entry.username !== 'string' ||
    entry.username.trim().length === 0
  ) {
    return undefined
  }
  return { customer_id: entry.customer_id, username: entry.username }
}

// ---------------------------------------------------------------------------
// M8C (docs/67 §3.1-§3.2): assistant frames and the endpointer config.
// Everything here is strict: a frame that is malformed or over the §3.2 budget
// is dropped (returns null) and never reaches the state machine.
// ---------------------------------------------------------------------------

const PRINTABLE_ASCII_RE = /^[\x20-\x7e]*$/

function isPrintableAscii(value: unknown, maxChars: number): value is string {
  return typeof value === 'string' && value.length <= maxChars && PRINTABLE_ASCII_RE.test(value)
}

/**
 * M8C (docs/67 §3.1): `{silence_ms, no_speech_ms, max_ms, mode: "rms-adaptive"}`.
 * Anything malformed is dropped (the snapshot/ACK keeps its other fields).
 */
export function parseEndpointConfig(value: unknown): EndpointConfig | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const e = value as Record<string, unknown>
  const positiveInt = (v: unknown): v is number =>
    typeof v === 'number' && Number.isSafeInteger(v) && v > 0
  if (!positiveInt(e.silence_ms) || !positiveInt(e.no_speech_ms) || !positiveInt(e.max_ms)) {
    return null
  }
  if (e.mode !== 'rms-adaptive') return null
  return {
    silence_ms: e.silence_ms,
    no_speech_ms: e.no_speech_ms,
    max_ms: e.max_ms,
    mode: 'rms-adaptive',
  }
}

/** One read-only answer item `{code, customer, amount_nano, status, at}` (docs/67 §3.2). */
function parseAssistantItem(raw: unknown): AssistantItem | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const it = raw as Record<string, unknown>
  if (
    !isPrintableAscii(it.code, 64) ||
    !isPrintableAscii(it.customer, 64) ||
    !isPrintableAscii(it.status, 32) ||
    !isPrintableAscii(it.at, 40) ||
    typeof it.amount_nano !== 'string' ||
    !isValidNanoString(it.amount_nano)
  ) {
    return null
  }
  return {
    code: it.code,
    customer: it.customer,
    amount_nano: it.amount_nano,
    status: it.status,
    at: it.at,
  }
}

/**
 * M8C `assistant_answer` (docs/67 §3.2): strict shape + budget check.
 * `title <= 24`, `lines <= 4` of `<= 44` printable-ASCII chars, `items <= 20`;
 * anything else is dropped as malformed or over budget.
 */
export function parseAssistantAnswer(record: Record<string, unknown>): AssistantAnswerMessage | null {
  if (
    !isNonEmptyString(record.voice_id) ||
    typeof record.transcript !== 'string' ||
    typeof record.simulation !== 'boolean' ||
    typeof record.query !== 'string' ||
    !QUERY_KINDS.includes(record.query as QueryKind) ||
    !isPrintableAscii(record.title, MAX_TITLE_CHARS) ||
    !Array.isArray(record.lines) ||
    record.lines.length > MAX_LINES ||
    !record.lines.every((line: unknown) => isPrintableAscii(line, MAX_LINE_CHARS)) ||
    !Array.isArray(record.items) ||
    record.items.length > MAX_ITEMS
  ) {
    return null
  }
  const items: AssistantItem[] = []
  for (const raw of record.items) {
    const item = parseAssistantItem(raw)
    if (item === null) return null
    items.push(item)
  }
  return {
    type: 'assistant_answer',
    voice_id: record.voice_id,
    transcript: record.transcript.slice(0, MAX_TRANSCRIPT_CHARS),
    query: record.query as QueryKind,
    title: record.title,
    lines: [...record.lines as string[]],
    items,
    simulation: record.simulation,
  }
}

/**
 * M8C `assistant_clarify` (docs/67 §3.2): strict shape + budget check.
 * `question <= 44`, `heard` sanitized ASCII `<= 32` or null, `candidates <= 5`
 * roster-style entries.
 */
export function parseAssistantClarify(record: Record<string, unknown>): AssistantClarifyMessage | null {
  if (
    !isNonEmptyString(record.voice_id) ||
    typeof record.transcript !== 'string' ||
    typeof record.simulation !== 'boolean' ||
    typeof record.reason !== 'string' ||
    !CLARIFY_REASONS.includes(record.reason as ClarifyReason) ||
    !isPrintableAscii(record.question, MAX_QUESTION_CHARS) ||
    !Array.isArray(record.candidates) ||
    record.candidates.length > MAX_CANDIDATES
  ) {
    return null
  }
  if (record.heard !== null && !isPrintableAscii(record.heard, MAX_HEARD_CHARS)) {
    return null
  }
  // docs/70: optional for older M8C backends; when present it must be exact positive nano digits.
  const amountNano = record.amount_nano === undefined || record.amount_nano === null ? null : record.amount_nano
  if (amountNano !== null && (typeof amountNano !== 'string' || !/^[1-9][0-9]{0,19}$/.test(amountNano))) {
    return null
  }
  const candidates: AssistantCandidate[] = []
  const seen = new Set<number>()
  for (const raw of record.candidates) {
    const entry = parseRosterEntry(raw)
    if (!entry || seen.has(entry.customer_id)) return null
    seen.add(entry.customer_id)
    candidates.push({ customer_id: entry.customer_id, username: entry.username })
  }
  return {
    type: 'assistant_clarify',
    voice_id: record.voice_id,
    transcript: record.transcript.slice(0, MAX_TRANSCRIPT_CHARS),
    reason: record.reason as ClarifyReason,
    question: record.question,
    heard: record.heard as string | null,
    amount_nano: amountNano,
    candidates,
    simulation: record.simulation,
  }
}

/**
 * M8C `capture_stats` (docs/67 §3.2/§3.6): `{voice_id, stats: {<name>: number}}`.
 * Non-numeric entries are dropped (like `voice_metrics`); a missing/non-object
 * `stats` or a missing `voice_id` drops the whole frame.
 */
export function parseCaptureStats(record: Record<string, unknown>): CaptureStatsMessage | null {
  if (!isNonEmptyString(record.voice_id)) return null
  if (!record.stats || typeof record.stats !== 'object' || Array.isArray(record.stats)) return null
  const stats: Record<string, number> = {}
  for (const [key, val] of Object.entries(record.stats as Record<string, unknown>)) {
    if (typeof val === 'number' && Number.isFinite(val)) stats[key] = val
  }
  return { type: 'capture_stats', voice_id: record.voice_id, stats }
}

/**
 * M8 `voice_proposal` (docs/57 §1). Shape-checked only; the merchant navigator re-validates the
 * customer/candidates against the CURRENT roster and the amount against the 20 GRAM limit.
 * Candidates are capped at 16 here so a hostile frame cannot grow memory; > 5 is refused later.
 */
function parseVoiceProposal(record: Record<string, unknown>): VoiceProposalMessage | null {
  if (
    !isNonEmptyString(record.voice_id) ||
    typeof record.transcript !== 'string' ||
    typeof record.simulation !== 'boolean' ||
    !Array.isArray(record.candidates) ||
    record.candidates.length > 16 ||
    (record.message !== null && typeof record.message !== 'string') ||
    (record.amount_nano !== null && !isValidNanoString(record.amount_nano))
  ) {
    return null
  }
  const customer = parseRosterEntry(record.customer)
  if (customer === undefined) return null
  const candidates: CustomerRosterEntry[] = []
  for (const raw of record.candidates) {
    const entry = parseRosterEntry(raw)
    if (!entry) return null
    candidates.push(entry)
  }
  return {
    type: 'voice_proposal',
    voice_id: record.voice_id,
    transcript: record.transcript.slice(0, MAX_TRANSCRIPT_CHARS),
    customer,
    amount_nano: record.amount_nano as string | null,
    candidates,
    message: typeof record.message === 'string' ? record.message.slice(0, 200) : null,
    simulation: record.simulation,
  }
}

export const VOICE_NAVIGATE_TARGETS: ReadonlySet<VoiceNavigateTarget> = new Set<VoiceNavigateTarget>([
  'HOME',
  'TODAY',
  'PENDING',
  'HISTORY',
  'CUSTOMERS',
  'STATUS',
])

/**
 * M8B `voice_navigate` (docs/61 §3 C-2). Strict shape check: `target` must be one of the six
 * closed-enum values; anything else is dropped as malformed.
 */
function parseVoiceNavigate(record: Record<string, unknown>): VoiceNavigateMessage | null {
  if (
    !isNonEmptyString(record.voice_id) ||
    typeof record.transcript !== 'string' ||
    typeof record.simulation !== 'boolean' ||
    typeof record.target !== 'string' ||
    !VOICE_NAVIGATE_TARGETS.has(record.target as VoiceNavigateTarget)
  ) {
    return null
  }
  return {
    type: 'voice_navigate',
    voice_id: record.voice_id,
    transcript: record.transcript.slice(0, MAX_TRANSCRIPT_CHARS),
    target: record.target as VoiceNavigateTarget,
    simulation: record.simulation,
  }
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
    // M8C (docs/67 §3.1): `voice.endpoint` is strictly validated; a malformed object is
    // dropped (the field is removed, the rest of the snapshot stays authoritative).
    const voice = record.voice as Record<string, unknown> | undefined
    if (voice && 'endpoint' in voice) {
      const endpoint = parseEndpointConfig(voice.endpoint)
      if (endpoint !== null) {
        voice.endpoint = endpoint
      } else {
        delete voice.endpoint
      }
    }
    // M9 (docs/72 §5/§8): `merchant` is strictly validated the same way; a malformed
    // object is dropped as a field (older servers omit it entirely) and the snapshot
    // itself stays authoritative.
    const merchant = parseMerchantSummary(record.merchant)
    if (merchant !== null) {
      record.merchant = merchant
    } else if ('merchant' in record) {
      delete record.merchant
    }
    return record as unknown as SnapshotMessage
  }

  if (record.type === 'listening') {
    if (!isNonEmptyString(record.voice_id) || typeof record.simulation !== 'boolean') {
      return null
    }
    const msg: ListeningMessage = {
      type: 'listening',
      voice_id: record.voice_id,
      simulation: record.simulation,
    }
    // M8C (docs/67 §3.1): the ACK may carry the same `endpoint` object; malformed -> omitted.
    const endpoint = parseEndpointConfig(record.endpoint)
    if (endpoint !== null) msg.endpoint = endpoint
    return msg
  }

  if (record.type === 'transcript') {
    if (
      !isNonEmptyString(record.voice_id) ||
      typeof record.text !== 'string' ||
      typeof record.is_final !== 'boolean' ||
      typeof record.simulation !== 'boolean'
    ) {
      return null
    }
    return {
      type: 'transcript',
      voice_id: record.voice_id,
      text: record.text.slice(0, MAX_TRANSCRIPT_CHARS),
      is_final: record.is_final,
      simulation: record.simulation,
    }
  }

  if (record.type === 'processing') {
    if (!isNonEmptyString(record.voice_id)) {
      return null
    }
    return {
      type: 'processing',
      voice_id: record.voice_id,
    }
  }

  if (record.type === 'voice_metrics') {
    if (
      !isNonEmptyString(record.voice_id) ||
      typeof record.simulation !== 'boolean' ||
      !record.metrics ||
      typeof record.metrics !== 'object' ||
      Array.isArray(record.metrics)
    ) {
      return null
    }
    const sanitizedMetrics: Record<string, number> = {}
    for (const [key, val] of Object.entries(record.metrics as Record<string, unknown>)) {
      if (typeof val === 'number' && Number.isFinite(val)) {
        sanitizedMetrics[key] = val
      }
    }
    return {
      type: 'voice_metrics',
      voice_id: record.voice_id,
      simulation: record.simulation,
      metrics: sanitizedMetrics,
    }
  }

  if (record.type === 'voice_proposal') {
    return parseVoiceProposal(record)
  }

  if (record.type === 'voice_navigate') {
    return parseVoiceNavigate(record)
  }

  if (record.type === 'assistant_answer') {
    return parseAssistantAnswer(record)
  }

  if (record.type === 'assistant_clarify') {
    return parseAssistantClarify(record)
  }

  if (record.type === 'capture_stats') {
    return parseCaptureStats(record)
  }

  if (record.type === 'confirm') {
    if (
      !isNonEmptyString(record.draft_id) ||
      !isValidNanoString(record.amount_nano) ||
      typeof record.asset !== 'string' ||
      typeof record.customer !== 'string'
    ) {
      return null
    }
    const confirmMsg: ConfirmDraftMessage = {
      type: 'confirm',
      draft_id: record.draft_id,
      amount_nano: record.amount_nano,
      asset: record.asset,
      customer: record.customer,
      alternatives: Array.isArray(record.alternatives)
        ? record.alternatives.filter((item): item is string => typeof item === 'string')
        : [],
    }
    if (isNonEmptyString(record.voice_id)) {
      confirmMsg.voice_id = record.voice_id
    }
    if (typeof record.simulation === 'boolean') {
      confirmMsg.simulation = record.simulation
    }
    return confirmMsg
  }

  if (record.type === 'orders_page') {
    const before = parseCursor(record.before)
    const nextBefore = parseCursor(record.next_before)
    if (before === undefined || nextBefore === undefined || !Array.isArray(record.orders)) return null
    const orders = record.orders.map(parseHistoryOrder)
    if (orders.some(o => o === null)) return null
    return { type: 'orders_page', before, orders: orders as OrderSnapshot[], next_before: nextBefore }
  }

  if (record.type === 'order_detail') {
    const order = parseHistoryOrder(record.order)
    const reconciliation = parseReconciliation(record.reconciliation)
    if (!order || !reconciliation) return null
    // M12 (docs/88 §2.1): the exceptions object is optional; malformed => dropped (M11 detail).
    const exceptions = parseOrderExceptions(record.exceptions)
    const detail: OrderDetailMessage = { type: 'order_detail', order, reconciliation }
    if (exceptions !== null) detail.exceptions = exceptions
    return detail
  }

  if (record.type === 'error') {
    const message =
      typeof record.message === 'string' && record.message.trim().length > 0
        ? record.message.trim()
        : 'Backend error'
    const errorMsg: ServerErrorMessage = {
      type: 'error',
      message,
      code: typeof record.code === 'string' ? record.code : undefined,
    }
    if (isNonEmptyString(record.stage)) {
      errorMsg.stage = record.stage
    }
    if (isNonEmptyString(record.voice_id)) {
      errorMsg.voice_id = record.voice_id
    }
    return errorMsg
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

  /**
   * Sends a raw binary PCM frame ONLY when authenticated, open, non-empty,
   * even-byte aligned (s16le), and <= 64,000 bytes.
   */
  sendBinaryAudio(pcm: Uint8Array): boolean {
    if (!this.socket || !this.authenticated || this.socket.readyState !== WS_OPEN_READY_STATE) {
      return false
    }
    if (!validateOutboundPcmFrame(pcm).valid) {
      return false
    }
    this.socket.send(pcm)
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

      if (msg.type === 'listening') {
        if (!this.authenticated) return
        this.callbacks.onVoiceListening?.(msg)
        return
      }

      if (msg.type === 'transcript') {
        if (!this.authenticated) return
        this.callbacks.onVoiceTranscript?.(msg)
        return
      }

      if (msg.type === 'processing') {
        if (!this.authenticated) return
        this.callbacks.onVoiceProcessing?.(msg)
        return
      }

      if (msg.type === 'voice_metrics') {
        if (!this.authenticated) return
        this.callbacks.onVoiceMetrics?.(msg)
        return
      }

      if (msg.type === 'voice_proposal') {
        if (!this.authenticated) return
        this.callbacks.onVoiceProposal?.(msg)
        return
      }

      if (msg.type === 'voice_navigate') {
        if (!this.authenticated) return
        this.callbacks.onVoiceNavigate?.(msg)
        return
      }

      if (msg.type === 'assistant_answer') {
        if (!this.authenticated) return
        this.callbacks.onAssistantAnswer?.(msg)
        return
      }

      if (msg.type === 'assistant_clarify') {
        if (!this.authenticated) return
        this.callbacks.onAssistantClarify?.(msg)
        return
      }

      if (msg.type === 'capture_stats') {
        if (!this.authenticated) return
        this.callbacks.onCaptureStats?.(msg)
        return
      }

      if (msg.type === 'confirm') {
        if (!this.authenticated) return
        this.callbacks.onConfirmDraft(msg)
        return
      }

      if (msg.type === 'orders_page') {
        if (!this.authenticated) return
        this.callbacks.onOrdersPage?.(msg)
        return
      }

      if (msg.type === 'order_detail') {
        if (!this.authenticated) return
        this.callbacks.onOrderDetail?.(msg)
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
      const closeReason = typeof ev?.reason === 'string' ? ev.reason.trim() : ''
      const readableReason =
        closeReason ||
        (closeCode === 1001
          ? 'Backend shutting down or restarting'
          : closeCode === 1006
            ? 'Connection dropped or backend unreachable (code 1006)'
            : closeCode === 1009
              ? 'Message exceeded frame size limit (code 1009)'
              : closeCode !== undefined
                ? `Socket closed (code ${closeCode})`
                : 'Socket closed')
      this.handleDisconnect(readableReason, closeCode)
    }
  }

  /**
   * Immediately attempts reconnection using the active unexpired session (resets backoff).
   */
  reconnectNow(): boolean {
    if (!this.session) return false
    if (isSessionExpired(this.session, this.now())) {
      this.stopped = true
      this.clearReconnectTimer()
      this.callbacks.onAuthRejected('Session expired; re-pair required')
      return false
    }
    this.stopped = false
    this.reconnectAttempt = 0
    this.clearReconnectTimer()
    if (this.socket) {
      const active = this.socket
      this.socket = null
      active.onopen = null
      active.onmessage = null
      active.onerror = null
      active.onclose = null
      try {
        active.close(1000, 'client_reconnect')
      } catch {
        // Ignore close errors.
      }
    }
    this.openSocket()
    return true
  }

  private handleDisconnect(reason: string, closeCode?: number): void {
    const wasAuthenticated = this.authenticated
    this.authenticated = false
    this.firstSnapshotReceived = false

    if (this.stopped) return

    if (closeCode !== undefined && ORIGIN_REJECT_CLOSE_CODES.has(closeCode)) {
      const msg = `WebSocket origin rejected by backend (code ${closeCode}); verify backend ALLOWED_ORIGINS includes this frontend origin`
      this.stopped = true
      this.clearReconnectTimer()
      if (this.callbacks.onOriginRejected) {
        this.callbacks.onOriginRejected(msg)
      } else {
        this.callbacks.onAuthRejected(msg)
      }
      return
    }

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

    const retryInMs = this.computeReconnectDelayMs()
    const nextAttempt = this.reconnectAttempt + 1
    this.callbacks.onDisconnected(reason, {
      attempt: nextAttempt,
      retryInMs,
      closeCode,
    })
    this.scheduleReconnect(retryInMs)
  }

  private computeReconnectDelayMs(): number {
    return Math.min(
      this.reconnectBaseDelayMs * Math.pow(2, this.reconnectAttempt),
      this.reconnectMaxDelayMs,
    )
  }

  private scheduleReconnect(delayMs?: number): void {
    this.clearReconnectTimer()
    if (this.stopped) return
    const delay = delayMs ?? this.computeReconnectDelayMs()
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
