/**
 * Shared Milestone 2 Till G2 frontend protocol & state contracts.
 *
 * Aligns with `docs/15-milestone-2-contracts.md` and `docs/08-api-reference.md`.
 * All JSON monetary nano values are decimal strings; arithmetic uses BigInt/strings only.
 */

export type OrderStatus = 'pending' | 'underpaid' | 'paid' | 'expired' | 'cancelled'
export type WatcherStatus = 'healthy' | 'catching_up' | 'error'
export type FrontendScreen = 'OFFLINE' | 'IDLE' | 'CONFIRM' | 'WAITING' | 'PAID' | 'PROBLEM'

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
  simulation?: boolean
  seller_name?: string
}

export interface ConfirmDraftMessage {
  type: 'confirm'
  draft_id: string
  amount_nano: string
  asset: string
  customer: string
  alternatives?: string[]
}

export interface ServerErrorMessage {
  type: 'error'
  message: string
  code?: string
}

export type ServerMessage = SnapshotMessage | ConfirmDraftMessage | ServerErrorMessage

export type ClientCommandMessage =
  | { type: 'prepare_charge' }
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
  remainingNano: string | null
  message: string | null
  observedAt: string | null
}
