/**
 * M8C Ask Till contract (docs/67 §3). Manager-owned: change only through the manager.
 * Mirrors backend/app/assistant_contracts.py. Types and constants only; no logic.
 */

export const ASSISTANT_CAPABILITY = 'assistant' as const

export const QUERY_KINDS = [
  'TODAY_SALES',
  'PENDING',
  'CUSTOMER_STATUS',
  'CUSTOMERS',
  'SYSTEM_STATUS',
  'PAYMENTS',
] as const
export type QueryKind = (typeof QUERY_KINDS)[number]

export const CLARIFY_REASONS = [
  'UNKNOWN_CUSTOMER',
  'AMBIGUOUS_CUSTOMER',
  'MISSING_CUSTOMER',
  'MISSING_AMOUNT',
  'UNCLEAR',
] as const
export type ClarifyReason = (typeof CLARIFY_REASONS)[number]

export const MAX_TITLE_CHARS = 24
export const MAX_LINES = 4
export const MAX_LINE_CHARS = 44
export const MAX_ITEMS = 20
export const MAX_QUESTION_CHARS = 44
export const MAX_HEARD_CHARS = 32
export const MAX_CANDIDATES = 5

export const DEFAULT_SILENCE_MS = 700
export const PRE_ACK_BUFFER_MS = 1500
export const TAIL_GRACE_MS = 250
export const MAX_CAPTURE_MS = 30_000

/** Designed but disabled until the long-press input event is verified on the simulator (docs/67 §5). */
export const ASSISTANT_LONG_PRESS_ENABLED = false

export interface EndpointConfig {
  silence_ms: number
  no_speech_ms: number
  max_ms: number
  mode: 'rms-adaptive'
}

/** `listen_start` additions (sent only when the backend advertises `assistant`). */
export interface AssistantListenFields {
  assistant: true
  context?: { customer_id: number | null; amount_nano: string | null }
}

export interface AssistantItem {
  code: string
  customer: string
  amount_nano: string
  status: string
  at: string
}

export interface AssistantAnswerMessage {
  type: 'assistant_answer'
  voice_id: string
  transcript: string
  query: QueryKind
  title: string
  lines: string[]
  items: AssistantItem[]
  simulation: boolean
}

export interface AssistantCandidate {
  customer_id: number
  username: string
}

export interface AssistantClarifyMessage {
  type: 'assistant_clarify'
  voice_id: string
  transcript: string
  reason: ClarifyReason
  question: string
  heard: string | null
  candidates: AssistantCandidate[]
  /** docs/70 amendment: the exact amount already stated with this clarification ("<digits>"), or null. */
  amount_nano: string | null
  simulation: boolean
}

/** Server stats names: see CAPTURE_STAT_NAMES in backend/app/assistant_contracts.py. */
export interface CaptureStatsMessage {
  type: 'capture_stats'
  voice_id: string
  stats: Record<string, number>
}

export interface AssistantResetCommand {
  type: 'assistant_reset'
}

export const STOP_REASONS = ['tap', 'silence', 'no_speech', 'max_duration', 'max_bytes'] as const

/** Server `capture_stats.stats` names (mirrors CAPTURE_STAT_NAMES; docs/70 adds `late_frames`). */
export const CAPTURE_STAT_NAMES = [
  'frames', 'bytes', 'audio_ms', 'frame_bytes_min', 'frame_bytes_max', 'gap_ms_p50', 'gap_ms_max',
  'rms_dbfs_p10', 'rms_dbfs_p50', 'rms_dbfs_p90', 'peak_dbfs_max', 'noise_floor_dbfs', 'speech_ms',
  'first_speech_ms', 'last_speech_ms', 'stop_reason', 'stop_ms', 'uploaded', 'transcript_chars',
  'legacy_peak_speech_frames', 'late_frames',
] as const

export const CLIENT_CAPTURE_STAT_NAMES = [
  'pre_ack_frames_buffered',
  'pre_ack_frames_dropped',
  'tail_frames_sent',
  'post_stop_frames_dropped',
  'sdk_frames',
  'sdk_frame_bytes_min',
  'sdk_frame_bytes_max',
] as const

/** Home rows in order (docs/67 §5). Ask Till is the single voice entry point. */
export const HOME_ROWS = ['Ask Till', 'New Charge', 'Active Queue', 'History', 'Today Summary', 'System Status'] as const
