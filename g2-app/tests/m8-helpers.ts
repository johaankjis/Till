/**
 * Shared M8 voice test helpers (not a test file): a voice-capable backend snapshot, a harness
 * with the `?voice=sim` kit gate and fake native audio hooks, and server voice frames.
 */
import type { NativeAudioHooks } from '../src/flow-state'
import type { MerchantAppOptions } from '../src/merchant-nav'
import type {
  CustomerRosterEntry,
  ListeningMessage,
  ProcessingMessage,
  SnapshotMessage,
  TranscriptMessage,
  VoiceProposalMessage,
} from '../src/types'
import { HANDLE_32, boot, createHarness, snapshot, type Harness } from './m7b-helpers'

export const ROSTER: CustomerRosterEntry[] = [
  { customer_id: 1001, username: 'alex' },
  { customer_id: 1002, username: 'bob' },
  { customer_id: 1003, username: 'maria_coffee_roasters' },
  { customer_id: 1005, username: 'johaan_jis' },
  { customer_id: 1006, username: 'maria_santos' },
  { customer_id: 1007, username: HANDLE_32 },
]

export const CUSTOMER = (username: string): CustomerRosterEntry => {
  const entry = ROSTER.find(c => c.username === username)
  if (!entry) throw new Error(`no fixture customer ${username}`)
  return entry
}

export function voiceSnapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return snapshot({
    capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order', 'voice_proposal'],
    customers: ROSTER,
    voice: { live_configured: true },
    ...overrides,
  })
}

/** Pre-M8 (M7C) backend: no `voice_proposal` capability. */
export function preM8Snapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return snapshot({
    capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order'],
    customers: ROSTER,
    voice: { live_configured: true },
    ...overrides,
  })
}

export interface MicLog {
  readonly calls: Array<{ kind: 'start' | 'stop'; arg: string }>
}

export interface VoiceHarness extends Harness {
  readonly mic: MicLog
  /** Binary PCM frames the store sent to the backend. */
  readonly audio: Uint8Array[]
  readonly hooks: NativeAudioHooks
}

/** A merchant harness with the explicit kit flag and fake native audio hooks (no SDK). */
export function createVoiceHarness(
  options: Partial<MerchantAppOptions> & { kitFlag?: boolean; attachHooks?: boolean } = {},
): VoiceHarness {
  const { kitFlag = true, attachHooks = true, ...rest } = options
  const audio: Uint8Array[] = []
  let harness: Harness | null = null
  const h = createHarness({
    nativeVoiceGate: { verifiedFormatGate: kitFlag, liveBackendConfigured: kitFlag },
    sendBinaryAudio: pcm => {
      if (harness !== null && !harness.connected) return false
      audio.push(pcm)
      return true
    },
    ...rest,
  }) as VoiceHarness
  harness = h
  ;(h as { audio: Uint8Array[] }).audio = audio
  const mic: MicLog = { calls: [] }
  const hooks: NativeAudioHooks = {
    startCapture: voiceId => mic.calls.push({ kind: 'start', arg: voiceId }),
    stopCapture: reason => mic.calls.push({ kind: 'stop', arg: reason }),
  }
  ;(h as { mic: MicLog }).mic = mic
  ;(h as { hooks: NativeAudioHooks }).hooks = hooks
  if (attachHooks) h.app.attachNativeAudioHooks(hooks)
  return h
}

export function bootVoice(h: Harness, snap: SnapshotMessage = voiceSnapshot()): void {
  boot(h, snap)
}

export const listening = (voiceId: string, simulation = false, endpoint?: ListeningMessage['endpoint']): ListeningMessage => ({
  type: 'listening',
  voice_id: voiceId,
  simulation,
  ...(endpoint !== undefined ? { endpoint } : {}),
})

export const transcript = (voiceId: string, text: string, isFinal = false, simulation = false): TranscriptMessage => ({
  type: 'transcript',
  voice_id: voiceId,
  text,
  is_final: isFinal,
  simulation,
})

export const processing = (voiceId: string): ProcessingMessage => ({ type: 'processing', voice_id: voiceId })

export function proposal(
  voiceId: string,
  fields: Partial<Omit<VoiceProposalMessage, 'type' | 'voice_id'>> = {},
): VoiceProposalMessage {
  return {
    type: 'voice_proposal',
    voice_id: voiceId,
    transcript: 'charge johaan zero point three grams',
    customer: null,
    amount_nano: null,
    candidates: [],
    message: null,
    simulation: false,
    ...fields,
  }
}

export const refusal = (voiceId: string, message: string, transcriptText: string, simulation = false): VoiceProposalMessage =>
  proposal(voiceId, { transcript: transcriptText, message, simulation })

/** One 100 ms / 3200-byte s16le frame (silence unless `loud`). */
export function frame3200(loud = false): Uint8Array {
  const pcm = new Uint8Array(3200)
  if (loud) {
    const view = new DataView(pcm.buffer)
    for (let i = 0; i < 1600; i += 1) view.setInt16(i * 2, i % 2 === 0 ? 4000 : -4000, true)
  }
  return pcm
}
