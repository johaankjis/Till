/**
 * Shared Milestone 2 & Milestone 3 Till G2 frontend protocol & state contracts.
 *
 * Aligns with `docs/15-milestone-2-contracts.md`, `docs/17-milestone-3-contracts.md`,
 * `backend/app/voice_contracts.py`, and `docs/08-api-reference.md`.
 * All JSON monetary nano values are decimal strings; arithmetic uses BigInt/strings only.
 */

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
 * PROPOSED (M7C) backend addition (b): `snapshot.customers` roster entry.
 * Not sent by the backend today; the M7B client only reads it when present
 * (capability check) and never synthesises it.
 */
export interface CustomerRosterEntry {
  customer_id: number
  username: string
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
  voice?: { live_configured: boolean }
  simulation?: boolean
  mode?: 'mock' | 'testnet-demo' | (string & {})
  network?: string
  seller_name?: string
  /** PROPOSED (M7C) addition (b); absent on today's backend. */
  customers?: CustomerRosterEntry[]
}

export interface ListeningMessage {
  type: 'listening'
  voice_id: string
  simulation: boolean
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
  | ConfirmDraftMessage
  | ServerErrorMessage

export interface ListenStartCommand {
  type: 'listen_start'
  simulation: boolean
  simulation_text?: string
  audio_format: AudioFormat
  selected_order_code?: string
}

/**
 * Client -> server commands. M7B deliberately keeps `prepare_charge` parameterless:
 * the parameterised form is PROPOSED (M7C) addition (a) and must not be sent yet.
 */
export type ClientCommandMessage =
  | { type: 'prepare_charge' }
  | ListenStartCommand
  | { type: 'listen_stop' }
  | { type: 'confirm'; draft_id: string }
  | { type: 'cancel'; code: string }
  | { type: 'discard_draft' }
  | { type: 'request_snapshot' }
  | { type: 'request_total' }

export type ClientWireMessage = { type: 'authenticate'; token: string } | ClientCommandMessage

export interface PairResponse {
  session_token: string
  expires_at: string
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
