// Deterministic SIMULATED audio. Original code, nothing recorded or copied: redistributable.
// It is tones + silence, NOT speech. It can exercise framing, pacing and the timing
// instrumentation, but it cannot test transcription quality or real Deepgram latency.

/**
 * @param {object} o
 * @param {number} [o.sampleRate=16000]
 * @param {number} [o.leadSilenceMs=500]
 * @param {number} [o.burstMs=1200]   "speech-like" burst (3 modulated tones, 220/440/880 Hz)
 * @param {number} [o.trailSilenceMs=1500]
 * @param {number} [o.noiseAmp=20]    tiny deterministic noise floor (int16 units)
 * @returns {{pcm: Buffer, groundTruth: {speech_start_ms:number, speech_end_ms:number, total_ms:number}, format: object}}
 */
export function synthesizeClip({ sampleRate = 16000, leadSilenceMs = 500, burstMs = 1200, trailSilenceMs = 1500, noiseAmp = 20 } = {}) {
  const ms = (n) => Math.round((sampleRate * n) / 1000);
  const lead = ms(leadSilenceMs), burst = ms(burstMs), trail = ms(trailSilenceMs);
  const total = lead + burst + trail;
  const pcm = Buffer.alloc(total * 2);
  let seed = 0x1234abcd; // xorshift32: deterministic across platforms
  const rnd = () => { seed ^= seed << 13; seed >>>= 0; seed ^= seed >>> 17; seed ^= seed << 5; seed >>>= 0; return seed / 0xffffffff; };
  for (let i = 0; i < total; i++) {
    let s = (rnd() * 2 - 1) * noiseAmp;
    if (i >= lead && i < lead + burst) {
      const t = i / sampleRate;
      const env = Math.sin((Math.PI * (i - lead)) / burst) ** 0.5; // smooth attack/decay
      const am = 0.6 + 0.4 * Math.sin(2 * Math.PI * 4 * t); // syllable-rate modulation
      s += 9000 * env * am * (0.5 * Math.sin(2 * Math.PI * 220 * t) + 0.3 * Math.sin(2 * Math.PI * 440 * t) + 0.2 * Math.sin(2 * Math.PI * 880 * t));
    }
    pcm.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round(s))), i * 2);
  }
  return {
    pcm,
    groundTruth: { speech_start_ms: leadSilenceMs, speech_end_ms: leadSilenceMs + burstMs, total_ms: leadSilenceMs + burstMs + trailSilenceMs },
    format: { encoding: 'pcm_s16le', sample_rate_hz: sampleRate, channels: 1, sample_width_bits: 16, byte_order: 'little' },
  };
}

/** Split a PCM buffer into fixed-size frames (last frame may be short). Never emits empty frames. */
export function* frames(pcm, frameBytes) {
  if (!Number.isInteger(frameBytes) || frameBytes <= 0) throw new Error('frameBytes must be a positive integer');
  for (let off = 0; off < pcm.length; off += frameBytes) yield pcm.subarray(off, Math.min(off + frameBytes, pcm.length));
}

/** Wrap raw PCM16 in a 44-byte WAV header (used only to demonstrate the containerized request variant). */
export function wrapWav(pcm, { sampleRate, channels = 1, bits = 16 }) {
  const h = Buffer.alloc(44);
  h.write('RIFF', 0); h.writeUInt32LE(36 + pcm.length, 4); h.write('WAVE', 8); h.write('fmt ', 12);
  h.writeUInt32LE(16, 16); h.writeUInt16LE(1, 20); h.writeUInt16LE(channels, 22); h.writeUInt32LE(sampleRate, 24);
  h.writeUInt32LE((sampleRate * channels * bits) / 8, 28); h.writeUInt16LE((channels * bits) / 8, 32); h.writeUInt16LE(bits, 34);
  h.write('data', 36); h.writeUInt32LE(pcm.length, 40);
  return Buffer.concat([h, pcm]);
}
