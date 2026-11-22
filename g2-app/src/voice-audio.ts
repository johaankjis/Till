/**
 * Bounded PCM audio validation, alignment, chunking, silence detection, and
 * explicitly labelled simulated PCM generation for Milestone 3 voice capture.
 *
 * Contract bounds (docs/17-milestone-3-contracts.md & backend/app/voice_contracts.py):
 * - Verified candidate format: raw headerless PCM s16le, 16000 Hz, mono, 16-bit.
 * - Even byte alignment (2 bytes per s16le sample).
 * - Max 64,000 bytes per WebSocket binary frame; max 960,000 total bytes (30 seconds).
 * - No silent resampling, no browser getUserMedia substitution, no hidden hardware claims.
 */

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
export const DEFAULT_SPEECH_PEAK_THRESHOLD = 250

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

/**
 * Checks whether an s16le PCM buffer contains sample energy at or above `peakThreshold`.
 * Used strictly for local 1.5-second silence-after-speech capture stop; never authorizes charges.
 */
export function pcmHasSpeechEnergy(
  pcm: Uint8Array,
  peakThreshold: number = DEFAULT_SPEECH_PEAK_THRESHOLD,
): boolean {
  if (pcm.byteLength < PCM_BYTES_PER_SAMPLE) return false
  const view = new DataView(pcm.buffer, pcm.byteOffset, pcm.byteLength)
  const sampleCount = Math.floor(pcm.byteLength / PCM_BYTES_PER_SAMPLE)
  for (let i = 0; i < sampleCount; i += 1) {
    const sample = view.getInt16(i * PCM_BYTES_PER_SAMPLE, true)
    if (Math.abs(sample) >= peakThreshold) {
      return true
    }
  }
  return false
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
