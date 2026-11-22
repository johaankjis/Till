// Timing instrumentation for a streaming-STT session.
//
// Clock: performance.now() (monotonic, ms). Wall time is only ever used relative to the
// session's own first-audio-byte instant ("t0"), never compared across machines.
//
// Terminology
//   audio time   = seconds of audio *submitted so far* (bytes sent / bytes-per-second)
//   wall time    = ms elapsed on the monotonic clock since t0 (first audio byte sent)
//   result end   = Results.start + Results.duration (seconds of audio the transcript covers)
//   transcript lag (Deepgram's method, "Measuring STT latency" doc) = audio submitted - result end,
//                  computed on INTERIM results only (finals are delayed by endpointing).
//   Deepgram's own start/duration are "not guaranteed accurate at millisecond precision" (same doc),
//   so lag is an approximation, and we also record wall-clock-based marks.

export class SessionTimer {
  /**
   * @param {object} o
   * @param {number} o.bytesPerSecond  from the manifest (null => audio time unknowable; throws)
   * @param {'mock-server'|'deepgram'} o.service  who produced the responses
   * @param {number} [o.paceFactor=1]  >1 means audio was sent faster than real time
   * @param {() => number} [o.now]      injectable clock for tests
   * @param {{speech_start_ms:number, speech_end_ms:number}|null} [o.groundTruth]
   */
  constructor({ bytesPerSecond, service, paceFactor = 1, now = () => performance.now(), groundTruth = null }) {
    if (!bytesPerSecond) throw new Error('bytesPerSecond unknown: cannot compute audio time (format not verified)');
    if (service !== 'mock-server' && service !== 'deepgram') throw new Error('service must be mock-server|deepgram');
    if (!Number.isFinite(paceFactor) || paceFactor <= 0) throw new Error('paceFactor must be finite and positive');
    this.bps = bytesPerSecond; this.service = service; this.paceFactor = paceFactor; this.now = now; this.gt = groundTruth;
    this.t0 = null; this.bytesSent = 0;
    this.m = {
      connect_started_ms: null, ws_open_ms: null, // relative to session creation; handshake cost
      audio_first_byte_ms: null, audio_last_byte_ms: null, // relative to t0 (first_byte is 0 by definition)
      audio_sent_s: 0,
      pacing_drift_ms_max: 0, // wall elapsed - (audio elapsed / paceFactor), worst case at send time
      first_interim: null, first_final: null, first_speech_final: null, first_speech_started: null, utterance_end: null,
      finalize_sent_ms: null, finalize_ack_ms: null, close_stream_sent_ms: null, metadata_ms: null, close_ms: null,
      interim_lags_ms: [], results_seen: 0, errors: [],
    };
    this.created = now();
  }
  rel() { return this.t0 === null ? null : this.now() - this.t0; }
  markConnectStart() { this.m.connect_started_ms = this.now() - this.created; }
  markOpen() { this.m.ws_open_ms = this.now() - this.created; }

  /** Call immediately before/after each ws.send(frame). */
  onAudioSent(byteLength) {
    if (byteLength === 0) throw new Error('refusing to account for an empty frame (Deepgram docs: empty frames cause unexpected closure)');
    if (this.t0 === null) { this.t0 = this.now(); this.m.audio_first_byte_ms = 0; }
    this.bytesSent += byteLength;
    this.m.audio_sent_s = this.bytesSent / this.bps;
    this.m.audio_last_byte_ms = this.rel();
    const drift = this.rel() - (this.m.audio_sent_s * 1000) / this.paceFactor;
    if (drift > this.m.pacing_drift_ms_max) this.m.pacing_drift_ms_max = drift;
  }
  onFinalizeSent() { this.m.finalize_sent_ms = this.rel(); }
  onCloseStreamSent() { this.m.close_stream_sent_ms = this.rel(); }

  /** Feed every parsed server JSON message. */
  onMessage(msg) {
    const rel = this.rel(); // null before any audio sent (e.g. SDK handshake messages)
    switch (msg?.type) {
      case 'Results': {
        this.m.results_seen++;
        const resultEnd = msg.start + msg.duration;
        const snap = { wall_ms: rel, audio_sent_s_at_receipt: this.m.audio_sent_s, result_start_s: msg.start, result_end_s: resultEnd };
        if (msg.from_finalize && this.m.finalize_ack_ms === null) this.m.finalize_ack_ms = rel;
        if (!msg.is_final) {
          this.m.first_interim ??= snap;
          this.m.interim_lags_ms.push(Math.round((this.m.audio_sent_s - resultEnd) * 1000));
        } else {
          this.m.first_final ??= snap;
          if (msg.speech_final) this.m.first_speech_final ??= snap;
        }
        break;
      }
      case 'SpeechStarted': this.m.first_speech_started ??= { wall_ms: rel, audio_sent_s_at_receipt: this.m.audio_sent_s, timestamp_s: msg.timestamp }; break;
      case 'UtteranceEnd': this.m.utterance_end ??= { wall_ms: rel, audio_sent_s_at_receipt: this.m.audio_sent_s, last_word_end_s: msg.last_word_end }; break;
      case 'Metadata': this.m.metadata_ms ??= rel; break;
      case 'Error': this.m.errors.push({ variant: msg.variant, description: msg.description }); break;
      default: break;
    }
  }
  onClose() { this.m.close_ms ??= this.rel(); }

  /** Produce the report. Latency numbers are labelled with the service that produced them. */
  report() {
    const m = this.m;
    const lag = m.interim_lags_ms;
    const sorted = [...lag].sort((a, b) => a - b);
    const pct = (p) => (sorted.length ? sorted[Math.min(sorted.length - 1, Math.floor((p / 100) * sorted.length))] : null);
    const performanceEligible = this.service === 'deepgram' && this.paceFactor === 1
      && this.bytesSent > 0 && m.first_final !== null && m.errors.length === 0;
    const r = {
      service: this.service,
      // HARD RULE: only a run against the real service may be quoted as Deepgram performance.
      valid_as_deepgram_performance: performanceEligible,
      pace_factor: this.paceFactor,
      realtime_paced: this.paceFactor === 1,
      audio: { start_wall_ms: m.audio_first_byte_ms, end_wall_ms: m.audio_last_byte_ms, total_s: m.audio_sent_s },
      handshake_ms: m.ws_open_ms !== null && m.connect_started_ms !== null ? m.ws_open_ms - m.connect_started_ms : null,
      first_interim_wall_ms: m.first_interim?.wall_ms ?? null,
      first_interim_audio_sent_s: m.first_interim?.audio_sent_s_at_receipt ?? null,
      first_final_wall_ms: m.first_final?.wall_ms ?? null,
      first_final_audio_sent_s: m.first_final?.audio_sent_s_at_receipt ?? null,
      first_speech_final_wall_ms: m.first_speech_final?.wall_ms ?? null,
      transcript_lag_ms: { comparable_across_runs: performanceEligible && lag.length > 0, method: 'audio_submitted - (Results.start+Results.duration), interim only', n: lag.length, p50: pct(50), p95: pct(95), max: sorted.at(-1) ?? null },
      pacing_drift_ms_max: Math.round(m.pacing_drift_ms_max * 10) / 10,
      finalize: { sent_ms: m.finalize_sent_ms, ack_ms: m.finalize_ack_ms },
      close: { close_stream_sent_ms: m.close_stream_sent_ms, metadata_ms: m.metadata_ms, close_ms: m.close_ms },
      errors: m.errors,
    };
    if (this.gt) {
      // Distances from ground-truth speech END (known only for simulated clips) to server events, in audio time and wall time.
      // Audio-time based: robust to pace_factor. Wall-time based: meaningful only when realtime_paced.
      const endS = this.gt.speech_end_ms / 1000;
      r.relative_to_ground_truth = {
        speech_start_s: this.gt.speech_start_ms / 1000, speech_end_s: endS,
        first_interim_audio_s_after_speech_start: m.first_interim ? round(m.first_interim.audio_sent_s_at_receipt - this.gt.speech_start_ms / 1000) : null,
        first_final_audio_s_after_speech_end: m.first_final ? round(m.first_final.audio_sent_s_at_receipt - endS) : null,
        first_final_wall_ms_after_speech_end: this.paceFactor === 1 && m.first_final ? Math.round(m.first_final.wall_ms - this.gt.speech_end_ms) : null,
        note: 'ground truth exists only for simulated clips; wall-based value requires pace_factor=1',
      };
    }
    if (this.service === 'mock-server') {
      r.WARNING = 'MOCK SERVER TIMINGS VALIDATE INSTRUMENTATION ONLY. They are not Deepgram performance and must not be quoted as such.';
    }
    return r;
  }
}
const round = (x) => Math.round(x * 1000) / 1000;
