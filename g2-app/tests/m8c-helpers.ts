/**
 * Shared M8C Ask Till test helpers (not a test file): an assistant-capable backend snapshot
 * (docs/67 §3.1), server assistant frames (§3.2), and the endpointer config fixture.
 */
import type {
  AssistantAnswerMessage,
  AssistantClarifyMessage,
  EndpointConfig,
} from '../src/assistant-contract'
import type { SnapshotMessage } from '../src/types'
import { voiceSnapshot } from './m8-helpers'

/** docs/67 §3.1: the endpointer config the backend reports in `voice` and the listening ACK. */
export const ENDPOINT: EndpointConfig = {
  silence_ms: 700,
  no_speech_ms: 6000,
  max_ms: 30000,
  mode: 'rms-adaptive',
}

/** An M8 voice backend that ALSO advertises the M8C `assistant` capability. */
export function assistantSnapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return voiceSnapshot({
    capabilities: [
      'prepare_params',
      'customers',
      'list_orders',
      'get_order',
      'voice_proposal',
      'voice_navigate',
      'assistant',
    ],
    voice: { live_configured: true, stack: 'or-parakeet', endpoint: { ...ENDPOINT } },
    ...overrides,
  })
}

export function answerFrame(
  voiceId: string,
  fields: Partial<Omit<AssistantAnswerMessage, 'type' | 'voice_id'>> = {},
): AssistantAnswerMessage {
  return {
    type: 'assistant_answer',
    voice_id: voiceId,
    transcript: 'how much did I make today',
    query: 'TODAY_SALES',
    title: 'TODAY',
    lines: ['3 sales', '4.5 GRAM'],
    items: [],
    simulation: false,
    ...fields,
  }
}

export function clarifyFrame(
  voiceId: string,
  fields: Partial<Omit<AssistantClarifyMessage, 'type' | 'voice_id'>> = {},
): AssistantClarifyMessage {
  return {
    type: 'assistant_clarify',
    voice_id: voiceId,
    transcript: 'charge sam three grams',
    reason: 'UNKNOWN_CUSTOMER',
    question: 'Who did you mean?',
    heard: 'sam',
    candidates: [],
    amount_nano: null,
    simulation: false,
    ...fields,
  }
}

export function captureStatsFrame(
  voiceId: string,
  stats: Record<string, number> = { frames: 42, bytes: 134400, audio_ms: 4200, stop_reason: 1 },
) {
  return { type: 'capture_stats' as const, voice_id: voiceId, stats }
}
