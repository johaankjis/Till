/**
 * Bounded PCM audio validation, alignment, chunking, the M8C pre-ACK buffer and client capture
 * counters, and explicitly labelled simulated PCM generation for voice capture.
 *
 * M8C (docs/67 §3.5, docs/68): the client has NO silence detector any more; the backend endpointer
 * is the only automatic stop. The client keeps only the hard maximum as a safety net.
 *
 * Contract bounds (docs/17-milestone-3-contracts.md & backend/app/voice_contracts.py):
 * - Verified candidate format: raw headerless PCM s16le, 16000 Hz, mono, 16-bit.
 * - Even byte alignment (2 bytes per s16le sample).
 * - Max 64,000 bytes per WebSocket binary frame; max 960,000 total bytes (30 seconds).
 * - No silent resampling, no browser getUserMedia substitution, no hidden hardware claims.
 */

import { CLIENT_CAPTURE_STAT_NAMES, PRE_ACK_BUFFER_MS } from './assistant-contract'
import {
  CANDIDATE_AUDIO_FORMAT,
  MAX_AUDIO_BYTES,
  MAX_AUDIO_FRAME_BYTES,
  type AudioFormat,
} from './types'

export const PCM_BYTES_PER_SAMPLE = 2
export const PCM_SAMPLE_RATE_HZ = CANDIDATE_AUDIO_FORMAT.sample_rate
export const PCM_BYTES_PER_SECOND = PCM_SAMPLE_RATE_HZ * PCM_BYTES_PER_SAMPLE // 32,000 bytes/sec
export const DEFAULT_SIMULATED_PCM_DURATION_MS = 100
/** At most 1.5 s of audio is held between Start and the server's `listening` ACK (48,000 bytes). */
export const PRE_ACK_BUFFER_BYTES = (PRE_ACK_BUFFER_MS * PCM_BYTES_PER_SECOND) / 1000

export const SIMULATED_PCM_LABEL =
  'SIMULATED PCM (16kHz s16le mono — browser simulation only, NOT physical G2 microphone audio)'

export interface PcmFrameValidationResult {
  valid: boolean
  reason?: string
}

export interface PcmSplitResult {
  ok: boolean
  frames: Uint8Array[]
  bytesUsed: number
  limitReached: boolean
  error?: string
}

export interface LabelledSimulatedPcmFrame {
  readonly simulated: true
  readonly label: string
  readonly audioFormat: Readonly<AudioFormat>
  readonly durationMs: number
  readonly byteLength: number
  readonly pcm: Uint8Array
}

export function isVerifiedCandidateAudioFormat(format: unknown): format is AudioFormat {
  if (!format || typeof format !== 'object') return false
  const candidate = format as Record<string, unknown>
  return (
    candidate.encoding === 's16le' &&
    candidate.sample_rate === 16000 &&
    candidate.channels === 1 &&
    candidate.sample_width_bits === 16
  )
}

/**
 * Validates a single outbound binary WebSocket PCM frame against docs/17 limits:
 * non-empty, 16-bit aligned (even length), and <= 64,000 bytes.
 */
export function validateOutboundPcmFrame(pcm: unknown): PcmFrameValidationResult {
  if (!(pcm instanceof Uint8Array)) {
    return { valid: false, reason: 'Audio frame must be a Uint8Array' }
  }
  if (pcm.byteLength === 0) {
    return { valid: false, reason: 'Audio frame must be non-empty' }
  }
  if (pcm.byteLength % PCM_BYTES_PER_SAMPLE !== 0) {
    return { valid: false, reason: 'Audio frame must have even byte alignment for s16le PCM' }
  }
  if (pcm.byteLength > MAX_AUDIO_FRAME_BYTES) {
    return {
      valid: false,
      reason: `Audio frame exceeds maximum ${MAX_AUDIO_FRAME_BYTES} bytes`,
    }
  }
  return { valid: true }
}

/**
 * Validates alignment and splits a PCM chunk into <= 64,000-byte aligned frames,
 * respecting the remaining total session byte capacity (<= 960,000 bytes).
 */
export function splitAlignedPcmFrames(
  pcm: Uint8Array,
  remainingTotalBytes: number = MAX_AUDIO_BYTES,
): PcmSplitResult {
  if (!(pcm instanceof Uint8Array)) {
    return {
      ok: false,
      frames: [],
      bytesUsed: 0,
      limitReached: false,
      error: 'Audio payload must be Uint8Array',
    }
  }
  if (pcm.byteLength % PCM_BYTES_PER_SAMPLE !== 0) {
    return {
      ok: false,
      frames: [],
      bytesUsed: 0,
      limitReached: false,
      error: 'Unaligned PCM audio frame (odd byte length)',
    }
  }
  if (pcm.byteLength === 0) {
    return {
      ok: true,
      frames: [],
      bytesUsed: 0,
      limitReached: remainingTotalBytes <= 0,
    }
  }

  const alignedRemaining = Math.max(
    0,
    Math.floor(Math.min(remainingTotalBytes, MAX_AUDIO_BYTES) / PCM_BYTES_PER_SAMPLE) *
      PCM_BYTES_PER_SAMPLE,
  )
  if (alignedRemaining === 0) {
    return {
      ok: true,
      frames: [],
      bytesUsed: 0,
      limitReached: true,
    }
  }

  const usableBytes = Math.min(pcm.byteLength, alignedRemaining)
  const limitReached = usableBytes < pcm.byteLength || usableBytes >= alignedRemaining
  const frames: Uint8Array[] = []

  for (let offset = 0; offset < usableBytes; offset += MAX_AUDIO_FRAME_BYTES) {
    const end = Math.min(offset + MAX_AUDIO_FRAME_BYTES, usableBytes)
    // Copy slice so each outbound frame owns an exact standalone ArrayBuffer backing.
    frames.push(pcm.slice(offset, end))
  }

  return {
    ok: true,
    frames,
    bytesUsed: usableBytes,
    limitReached,
  }
}

/**
 * Exact PCM duration in milliseconds for verified 16 kHz / s16le / mono bytes.
 */
export function pcmByteLengthToDurationMs(byteLength: number): number {
  if (byteLength <= 0) return 0
  return (byteLength / PCM_BYTES_PER_SECOND) * 1000
}

export type ClientCaptureStatName = (typeof CLIENT_CAPTURE_STAT_NAMES)[number]
/** Client capture counters (docs/67 §3.6), shown on the companion; never sent to the server. */
export type ClientCaptureStats = Record<ClientCaptureStatName, number>

export function emptyClientCaptureStats(): ClientCaptureStats {
  const stats = {} as ClientCaptureStats
  for (const name of CLIENT_CAPTURE_STAT_NAMES) stats[name] = 0
  return stats
}

/** Counts one frame delivered by the SDK (`audioEvent`), whatever happens to it next. */
export function recordSdkFrame(stats: ClientCaptureStats, byteLength: number): void {
  stats.sdk_frames += 1
  stats.sdk_frame_bytes_min =
    stats.sdk_frames === 1 ? byteLength : Math.min(stats.sdk_frame_bytes_min, byteLength)
  stats.sdk_frame_bytes_max = Math.max(stats.sdk_frame_bytes_max, byteLength)
}

/**
 * Frames delivered between Start and the server's `listening` ACK (E-3): kept in order up to
 * `PRE_ACK_BUFFER_BYTES` and flushed after the ACK. A frame that would exceed the bound is dropped
 * (counted by the caller); nothing is ever reordered or resampled.
 */
export class PreAckBuffer {
  private frames: Uint8Array[] = []
  private size = 0

  get byteLength(): number {
    return this.size
  }

  get length(): number {
    return this.frames.length
  }

  /** Copies and keeps `pcm`; returns false (not kept) when it would exceed the bound. */
  push(pcm: Uint8Array): boolean {
    if (this.size + pcm.byteLength > PRE_ACK_BUFFER_BYTES) return false
    this.frames.push(pcm.slice())
    this.size += pcm.byteLength
    return true
  }

  /** Returns the kept frames in arrival order and empties the buffer. */
  drain(): Uint8Array[] {
    const out = this.frames
    this.frames = []
    this.size = 0
    return out
  }

  clear(): void {
    this.frames = []
    this.size = 0
  }
}

/**
 * Builds an explicitly labelled simulated s16le 16kHz mono PCM frame for browser preview
 * and offline tests. Never claims physical G2 microphone audio or hardware cadence.
 */
export function createSimulatedPcmFrame(options?: {
  durationMs?: number
  toneHz?: number
  amplitude?: number
}): LabelledSimulatedPcmFrame {
  const durationMs = Math.max(
    10,
    Math.min(2000, Math.round(options?.durationMs ?? DEFAULT_SIMULATED_PCM_DURATION_MS)),
  )
  const sampleCount = Math.floor((PCM_SAMPLE_RATE_HZ * durationMs) / 1000)
  const byteLength = sampleCount * PCM_BYTES_PER_SAMPLE
  const pcm = new Uint8Array(byteLength)
  const toneHz = options?.toneHz ?? 0
  const amplitude = Math.max(0, Math.min(32767, Math.round(options?.amplitude ?? 0)))

  if (toneHz > 0 && amplitude > 0) {
    const view = new DataView(pcm.buffer)
    for (let i = 0; i < sampleCount; i += 1) {
      const value = Math.round(
        Math.sin((2 * Math.PI * toneHz * i) / PCM_SAMPLE_RATE_HZ) * amplitude,
      )
      view.setInt16(i * PCM_BYTES_PER_SAMPLE, value, true)
    }
  }

  return {
    simulated: true,
    label: SIMULATED_PCM_LABEL,
    audioFormat: CANDIDATE_AUDIO_FORMAT,
    durationMs,
    byteLength,
    pcm,
  }
}
