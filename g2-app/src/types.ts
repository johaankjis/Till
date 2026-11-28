/**
 * Shared Milestone 2 & Milestone 3 Till G2 frontend protocol & state contracts.
 *
 * Aligns with `docs/15-milestone-2-contracts.md`, `docs/17-milestone-3-contracts.md`,
 * `backend/app/voice_contracts.py`, and `docs/08-api-reference.md`.
 * All JSON monetary nano values are decimal strings; arithmetic uses BigInt/strings only.
 *
 * M8C (docs/67 §3): the assistant frame and command types live in `assistant-contract.ts`
 * (manager-owned) and are re-exported here so `ServerMessage`/`ClientCommandMessage` stay the
 * single protocol unions.
 */

import type { MerchantSummary } from './merchant-contract'
import type {
  AssistantAnswerMessage,
  AssistantClarifyMessage,
  CaptureStatsMessage,
  EndpointConfig,
} from './assistant-contract'

export type {
  AssistantAnswerMessage,
  AssistantClarifyMessage,
  CaptureStatsMessage,
  EndpointConfig,
} from './assistant-contract'
export type { MerchantSummary } from './merchant-contract'

export const MAX_TRANSCRIPT_CHARS = 500
export const MAX_AUDIO_FRAME_BYTES = 64000
export const MAX_AUDIO_BYTES = 960000
export const MAX_VOICE_SECONDS = 30
export const VOICE_SILENCE_STOP_MS = 1500
export const MAX_ORDER_NANO = '20000000000'
export const DEFAULT_SIMULATION_VOICE_TEXT = 'Twelve gram to at Alex'

export interface AudioFormat {
  encoding: 's16le'
  sample_rate: 16000
  channels: 1
  sample_width_bits: 16
}

export const CANDIDATE_AUDIO_FORMAT: Readonly<AudioFormat> = Object.freeze({
  encoding: 's16le',
  sample_rate: 16000,
  channels: 1,
  sample_width_bits: 16,
})

export type ChargeInputMode = 'hardcoded_m2' | 'voice_simulation' | 'voice_native'
export type VoicePhase = 'starting' | 'listening' | 'stopping' | 'processing'

export interface NativeVoiceGateConfig {
  /** Must remain false unless physical G2 PCM format and cadence have been verified. */
  verifiedFormatGate: boolean
  /** Must remain false unless connected to a configured non-mock live voice backend. */
  liveBackendConfigured: boolean
}

export type OrderStatus = 'pending' | 'underpaid' | 'paid' | 'expired' | 'cancelled'
export type WatcherStatus = 'healthy' | 'catching_up' | 'error'
export type FrontendScreen =
  | 'OFFLINE'
  | 'IDLE'
  | 'LISTENING'
  | 'CONFIRM'
  | 'WAITING'
  | 'PAID'
  | 'PROBLEM'

export interface OrderSnapshot {
  code: string
  display_ref?: string | null
  seller_id?: number
  customer_id?: number
  customer: string
  amount_nano: string
  received_nano: string
  remaining_nano: string
  extra_nano: string
  status: OrderStatus
  created_at: string
  expires_at: string
  paid_at: string | null
  cancelled_at?: string | null
  terminal_at?: string | null
  telegram_chat_id?: number | null
  telegram_message_id?: number | null
  telegram_sync_pending?: boolean | number
  telegram_error?: string | null
}

export type ProblemKind =
  | 'unknown_code'
  | 'invalid_comment'
  | 'predates_order'
  | 'late'
  | 'after_paid'
  | 'partial_closed'
  | 'delivery_error'
  | 'watcher_error'
  | 'underpaid'
  | 'server_error'
  | 'voice_error'
  | (string & {})

export interface ProblemSnapshot {
  payment_id?: number | string | null
  kind: ProblemKind
  code?: string | null
  referenced_code?: string | null
  display_ref?: string | null
  amount_nano?: string | null
  received_nano?: string | null
  customer?: string | null
  message?: string | null
  observed_at?: string | null
}

export interface WatcherSummary {
  status: WatcherStatus
  last_checked_at: string | null
}

export interface TodaySummary {
  count: number
  total_nano: string
}

export type PaymentModeKind = 'unknown' | 'mock' | 'testnet-demo'
export type BackendVoiceCapability = 'unknown' | 'offline_only' | 'live_configured'

/**
 * M7C backend addition (b): `snapshot.customers` roster entry (docs/49 §2, docs/52).
 * Seller-scoped, usernames only (no chat ids). Older servers omit it; the client reads it
 * only when present (capability check) and never synthesises it.
 */
export interface CustomerRosterEntry {
  customer_id: number
  username: string
}

/**
 * M7C capability marker advertised in every snapshot (`snapshot.capabilities`). A server
 * without it (e.g. the deployed fe29b70 backend) gets exactly the M7B parameterless protocol.
 */
export type BackendCapability =
  | 'prepare_params'
  | 'customers'
  | 'list_orders'
  | 'get_order'
  /** M8: voice yields `voice_proposal` (form fill only); absent on pre-M8 backends. */
  | 'voice_proposal'
  /** M8B: voice also yields `voice_navigate` (top-level screen jumps only); absent on pre-M8B backends. */
  | 'voice_navigate'
  /** M8C: assistant answers/clarifications (`assistant_answer`, `assistant_clarify`); docs/67 §3.1. */
  | 'assistant'
  /** M9 (docs/72 §5): multi-merchant backend; the snapshot carries `merchant`. */
  | 'merchants'
  | (string & {})

export type VoiceStackId =
  | 'offline'
  | 'or-nova3'
  | 'or-parakeet'
  | 'or-gemini-audio'
  | 'direct'
  | (string & {})

export type VoiceNavigateTarget =
  | 'HOME'
  | 'TODAY'
  | 'PENDING'
  | 'HISTORY'
  | 'CUSTOMERS'
  | 'STATUS'

/** M7C (d) read-only reconciliation provenance (display only; docs/42-44). */
export type OrderReconciliation =
  | { kind: 'standard' }
  | { kind: 'delayed_confirmation'; chain_time: string; processed_at: string }
  | { kind: 'allocation_correction'; chain_time: string; observed_at: string; corrected_at: string }

// ---------------------------------------------------------------------------
// M12 (docs/88 §2.1): optional `order_detail.exceptions`
// ---------------------------------------------------------------------------

/** Ledger-row classification of an exceptional payment (docs/88 §2.1; display only). */
export type ExceptionPaymentKind = 'allocated' | 'late' | 'after_paid'

/** One ledger row referenced by this order: kind, amount, chain time and `tx_ref` (display only). */
export interface ExceptionPayment {
  readonly kind: ExceptionPaymentKind
  readonly amount_nano: string
  readonly chain_time: string
  readonly observed_at?: string
  /** Last 8 characters of the transaction hash (display only; never a full hash). */
  readonly tx_ref: string
}

/**
 * The optional `exceptions` object the backend MAY add to `order_detail` (docs/88 §2.1).
 * Older servers omit it; the client then keeps the exact M11 detail. Amounts are decimal
 * nano strings; counts are integers. Read-only and display-only.
 */
export interface OrderExceptions {
  /** The order's `amount_nano`. */
  readonly requested_nano: string
  /** Ledger rows allocated to this order (equals the order's `received_nano`). */
  readonly applied_nano: string
  /** Overpayment above the requested amount (never counted in sales totals). */
  readonly extra_nano: string
  /** Sum / count of `late` rows (arrived after expiry or cancellation; never allocated). */
  readonly late_nano: string
  readonly late_count: number
  /** Sum / count of `after_paid` rows (arrived after the order was already paid). */
  readonly after_paid_nano: string
  readonly after_paid_count: number
  /** Referenced ledger rows, oldest first, at most 20 (`truncated` true when more exist). */
  readonly payments: readonly ExceptionPayment[]
  readonly truncated: boolean
}

/** M7C (c) `list_orders` reply. `before` echoes the request cursor (null = first page). */
export interface OrdersPageMessage {
  type: 'orders_page'
  before: string | null
  orders: OrderSnapshot[]
  next_before: string | null
}

/** M7C (d) `get_order` reply. */
export interface OrderDetailMessage {
  type: 'order_detail'
  order: OrderSnapshot
  reconciliation: OrderReconciliation
  /** M12 (docs/88 §2.1): optional; an older server omits it and the client keeps the M11 detail. */
  exceptions?: OrderExceptions
}

export interface SnapshotMessage {
  type: 'snapshot'
  server_time: string
  business_date: string
  timezone: string
  watcher: WatcherSummary
  today: TodaySummary
  open_orders: OrderSnapshot[]
  recent_terminal_orders: OrderSnapshot[]
  problems: ProblemSnapshot[]
  voice?: {
    live_configured: boolean
    /** M8B: active voice stack name (`offline` | `or-nova3` | `or-parakeet` | `or-gemini-audio` | `direct`); optional. */
    stack?: VoiceStackId
    /** M8B: server silence endpointing window in ms; optional. */
    endpoint_ms?: number
    /** M8C (docs/67 §3.1): backend endpointer configuration; optional, strictly parsed. */
    endpoint?: EndpointConfig
  }
  simulation?: boolean
  mode?: 'mock' | 'testnet-demo' | (string & {})
  network?: string
  seller_name?: string
  /** M7C addition (b); absent on pre-M7C backends. */
  customers?: CustomerRosterEntry[]
  /** M7C capability marker; absent on pre-M7C backends. */
  capabilities?: BackendCapability[]
  /**
   * M9 (docs/72 §5): summary of the session's merchant. Absent on pre-M9 servers; strictly
   * parsed (a malformed object is dropped, docs/72 §8). Identity display only.
   */
  merchant?: MerchantSummary
}

export interface ListeningMessage {
  type: 'listening'
  voice_id: string
  simulation: boolean
  /** M8C (docs/67 §3.1): the same `endpoint` object the snapshot `voice` carries; optional. */
  endpoint?: EndpointConfig
}

export interface TranscriptMessage {
  type: 'transcript'
  voice_id: string
  text: string
  is_final: boolean
  simulation: boolean
}

export interface ProcessingMessage {
  type: 'processing'
  voice_id: string
}

export interface VoiceMetricsMessage {
  type: 'voice_metrics'
  voice_id: string
  simulation: boolean
  metrics: Record<string, number>
}

export interface ConfirmDraftMessage {
  type: 'confirm'
  draft_id: string
  amount_nano: string
  asset: string
  customer: string
  alternatives?: string[]
  voice_id?: string
  simulation?: boolean
}

/**
 * M8 (docs/57 §1, docs/58): a finished voice interaction yields a New Charge FORM proposal,
 * never a draft or an order. A refusal is every field null/empty plus `message`.
 */
export interface VoiceProposalMessage {
  type: 'voice_proposal'
  voice_id: string
  transcript: string
  customer: CustomerRosterEntry | null
  amount_nano: string | null
  candidates: CustomerRosterEntry[]
  message: string | null
  simulation: boolean
}

/**
 * M8B (docs/61 §3 C-2, docs/63): a finished voice interaction yields a top-level screen jump,
 * never a draft or an order. Only the six closed-enum targets are accepted.
 */
export interface VoiceNavigateMessage {
  type: 'voice_navigate'
  voice_id: string
  transcript: string
  target: VoiceNavigateTarget
  simulation: boolean
}

export interface ServerErrorMessage {
  type: 'error'
  message: string
  code?: string
  stage?: string
  voice_id?: string
}

export type ServerMessage =
  | SnapshotMessage
  | ListeningMessage
  | TranscriptMessage
  | ProcessingMessage
  | VoiceMetricsMessage
  | VoiceProposalMessage
  | VoiceNavigateMessage
  | AssistantAnswerMessage
  | AssistantClarifyMessage
  | CaptureStatsMessage
  | ConfirmDraftMessage
  | ServerErrorMessage
  | OrdersPageMessage
  | OrderDetailMessage

export interface ListenStartCommand {
  type: 'listen_start'
  simulation: boolean
  simulation_text?: string
  audio_format: AudioFormat
  selected_order_code?: string
  /**
   * M8C (docs/67 §3.1): sent ONLY while the snapshot advertises the `assistant` capability
   * (Ask Till runs). Without it the client sends exactly the M8B command.
   */
  assistant?: true
  /** What the Ask Till screen currently shows (validated server-side against the roster). */
  context?: { customer_id: number | null; amount_nano: string | null }
}

/**
 * M7C (a) parameterised `prepare_charge`. Sent ONLY when the snapshot advertises the
 * `prepare_params` capability; an omitted field means "server default for that field".
 * The server resolves and stores the terms; `confirm {draft_id}` can never change them.
 */
export interface PrepareChargeCommand {
  type: 'prepare_charge'
  customer_id?: number
  amount_nano?: string
}

/**
 * Client -> server commands. Without the M7C capability the client sends exactly the M7B
 * set: parameterless `prepare_charge`, and never `list_orders` / `get_order`.
 */
export type ClientCommandMessage =
  | PrepareChargeCommand
  | { type: 'list_orders'; before?: string; limit?: number }
  | { type: 'get_order'; code: string }
  | ListenStartCommand
  | { type: 'listen_stop' }
  | { type: 'confirm'; draft_id: string }
  | { type: 'cancel'; code: string }
  | { type: 'discard_draft' }
  | { type: 'request_snapshot' }
  | { type: 'request_total' }
  /** M8C (docs/67 §3.3): clears the server-side assistant context when the seller leaves Ask Till. */
  | { type: 'assistant_reset' }

export type ClientWireMessage = { type: 'authenticate'; token: string } | ClientCommandMessage

export interface PairResponse {
  session_token: string
  expires_at: string
}

/**
 * M9 (docs/72 §5): `POST /pair` plus the optional `merchant` summary. Older servers omit
 * `merchant` (the companion then derives identity from the snapshot, or shows none).
 */
export interface PairedSession extends StoredSession {
  merchant?: MerchantSummary
}

export interface StoredSession {
  token: string
  expires_at: string
}

export interface DemoTransactionRequest {
  code: string
  amount_nano: string
}

export interface DemoTransactionResponse {
  simulation?: boolean
  mock?: boolean
  tx_hash?: string
  tx_lt?: string
  code?: string
  amount_nano?: string
  [key: string]: unknown
}

export interface DemoMessageEntry {
  message_id?: number | string | null
  chat_id?: number | string | null
  text: string
  action?: string
  timestamp?: string | null
  reply_markup?: unknown
}

export interface DemoMessagesResponse {
  simulation: boolean
  messages: DemoMessageEntry[]
}

export interface ResolvedProblem {
  key: string
  kind: ProblemKind
  dismissible: boolean
  fullCode: string | null
  displayRef: string | null
  customer: string | null
  amountNano: string | null
  receivedNano: string | null
  remainingNano: string | null
  message: string | null
  observedAt: string | null
}
