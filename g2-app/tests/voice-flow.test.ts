import { describe, expect, it, vi } from 'vitest'
import { TillFlowStore, type NativeAudioHooks } from '../src/flow-state'
import {
  CANDIDATE_AUDIO_FORMAT,
  MAX_AUDIO_BYTES,
  MAX_AUDIO_FRAME_BYTES,
  MAX_VOICE_SECONDS,
  VOICE_SILENCE_STOP_MS,
  type ClientCommandMessage,
  type ConfirmDraftMessage,
  type ListeningMessage,
  type OrderSnapshot,
  type SnapshotMessage,
  type TranscriptMessage,
  type VoiceMetricsMessage,
} from '../src/types'
import {
  createSimulatedPcmFrame,
  pcmHasSpeechEnergy,
  SIMULATED_PCM_LABEL,
  splitAlignedPcmFrames,
} from '../src/voice-audio'
import { TillWsClient, type TimerScheduler, type WebSocketLike } from '../src/ws-client'

class FakeWebSocket implements WebSocketLike {
  readyState = 0
  onopen: (() => void) | null = null
  onmessage: ((event: { data: unknown }) => void) | null = null
  onclose: ((event: { code?: number; reason?: string }) => void) | null = null
  onerror: (() => void) | null = null
  sentStrings: string[] = []
  sentBinaries: Uint8Array[] = []
  closedWith: Array<{ code?: number; reason?: string }> = []

  send(data: string | Uint8Array): void {
    if (typeof data === 'string') {
      this.sentStrings.push(data)
    } else {
      this.sentBinaries.push(new Uint8Array(data))
    }
  }

  close(code?: number, reason?: string): void {
    this.readyState = 3
    this.closedWith.push({ code, reason })
  }

  triggerOpen(): void {
    this.readyState = 1
    this.onopen?.()
  }

  triggerMessage(payload: unknown): void {
    this.onmessage?.({ data: JSON.stringify(payload) })
  }

  triggerClose(code = 1006, reason = 'lost'): void {
    this.readyState = 3
    this.onclose?.({ code, reason })
  }
}

class FakeClock {
  nowMs = Date.parse('2026-11-22T12:00:00Z')
  private nextId = 1
  private tasks = new Map<number, { dueMs: number; fn: () => void }>()

  readonly scheduler: TimerScheduler = {
    setTimeout: (fn, ms) => {
      const id = this.nextId++
      this.tasks.set(id, { dueMs: this.nowMs + ms, fn })
      return id as unknown as ReturnType<typeof setTimeout>
    },
    clearTimeout: handle => {
      this.tasks.delete(handle as unknown as number)
    },
  }

  advanceBy(ms: number): void {
    const target = this.nowMs + ms
    while (true) {
      let nextId: number | null = null
      let nextDue = Infinity
      for (const [id, task] of this.tasks.entries()) {
        if (task.dueMs <= target && task.dueMs < nextDue) {
          nextDue = task.dueMs
          nextId = id
        }
      }
      if (nextId === null) break
      const task = this.tasks.get(nextId)!
      this.tasks.delete(nextId)
      this.nowMs = task.dueMs
      task.fn()
    }
    this.nowMs = target
  }
}

function makeOrder(overrides: Partial<OrderSnapshot> = {}): OrderSnapshot {
  return {
    code: 'TILL-A1B2C3D4',
    customer: 'alex',
    amount_nano: '12000000000',
    received_nano: '0',
    remaining_nano: '12000000000',
    extra_nano: '0',
    status: 'pending',
    created_at: '2026-11-22T12:00:00Z',
    expires_at: '2026-11-22T12:05:00Z',
    paid_at: null,
    telegram_error: null,
    ...overrides,
  }
}

function makeSnapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return {
    voice: { live_configured: overrides.simulation === false },
    type: 'snapshot',
    server_time: '2026-11-22T12:00:00Z',
    business_date: '2026-11-22',
    timezone: 'UTC',
    simulation: true,
    seller_name: 'Demo Seller',
    today: { count: 0, total_nano: '0' },
    watcher: { status: 'healthy', last_checked_at: '2026-11-22T12:00:00Z' },
    open_orders: [],
    recent_terminal_orders: [],
    problems: [],
    ...overrides,
  }
}

function makeSpeechPcm(byteLength = 3200, sampleValue = 4000): Uint8Array {
  const bytes = new Uint8Array(byteLength)
  const view = new DataView(bytes.buffer)
  for (let i = 0; i < byteLength; i += 2) {
    view.setInt16(i, sampleValue, true)
  }
  return bytes
}

function makeSilentPcm(byteLength = 3200): Uint8Array {
  return new Uint8Array(byteLength)
}

describe('voice-audio PCM helpers', () => {
  it('enforces even s16le alignment, <=64000B chunking, remaining-byte cap, and explicit simulated PCM label', () => {
    const empty = splitAlignedPcmFrames(new Uint8Array(0), MAX_AUDIO_BYTES)
    expect(empty.ok).toBe(true)
    expect(empty.frames).toEqual([])
    expect(splitAlignedPcmFrames(new Uint8Array(3), MAX_AUDIO_BYTES).ok).toBe(false)

    const large = makeSpeechPcm(MAX_AUDIO_FRAME_BYTES * 2 + 1000)
    const split = splitAlignedPcmFrames(large, MAX_AUDIO_BYTES)
    expect(split.ok).toBe(true)
    expect(split.frames.map(f => f.byteLength)).toEqual([
      MAX_AUDIO_FRAME_BYTES,
      MAX_AUDIO_FRAME_BYTES,
      1000,
    ])
    expect(split.limitReached).toBe(false)

    const capped = splitAlignedPcmFrames(makeSpeechPcm(6400), 3200)
    expect(capped.ok).toBe(true)
    expect(capped.frames.map(f => f.byteLength)).toEqual([3200])
    expect(capped.limitReached).toBe(true)

    expect(pcmHasSpeechEnergy(makeSilentPcm(3200))).toBe(false)
    expect(pcmHasSpeechEnergy(makeSpeechPcm(3200))).toBe(true)

    const sim = createSimulatedPcmFrame()
    expect(sim.simulated).toBe(true)
    expect(sim.label).toBe(SIMULATED_PCM_LABEL)
    expect(sim.pcm.byteLength % 2).toBe(0)
    expect(sim.pcm.byteLength).toBeLessThanOrEqual(MAX_AUDIO_FRAME_BYTES)
  })
})

describe('TillWsClient M3 voice protocol & binary audio framing', () => {
  it('routes M3 voice messages, sanitizes voice_metrics, and validates binary PCM frames strictly', () => {
    const sockets: FakeWebSocket[] = []
    const listening: ListeningMessage[] = []
    const transcripts: TranscriptMessage[] = []
    const processing: string[] = []
    const metrics: VoiceMetricsMessage[] = []
    const drafts: ConfirmDraftMessage[] = []
    const errors: Array<{ message: string; voice_id?: string; stage?: string }> = []

    const client = new TillWsClient({
      wsUrl: 'ws://127.0.0.1:8000/ws',
      now: () => Date.parse('2026-11-22T12:00:00Z'),
      webSocketFactory: () => {
        const ws = new FakeWebSocket()
        sockets.push(ws)
        return ws
      },
      callbacks: {
        onConnecting: () => {},
        onAuthenticating: () => {},
        onAuthenticatedSnapshot: () => {},
        onVoiceListening: m => listening.push(m),
        onVoiceTranscript: m => transcripts.push(m),
        onVoiceProcessing: m => processing.push(m.voice_id),
        onVoiceMetrics: m => metrics.push(m),
        onConfirmDraft: d => drafts.push(d),
        onServerError: e => errors.push(e),
        onDisconnected: () => {},
        onAuthRejected: () => {},
      },
    })

    client.connect({ token: 'tok-m3', expires_at: '2026-11-23T00:00:00Z' })
    const ws = sockets[0]
    ws.triggerOpen()

    // Before first authenticated snapshot, binary audio MUST be refused.
    expect(client.sendBinaryAudio(makeSpeechPcm(3200))).toBe(false)
    expect(ws.sentBinaries).toHaveLength(0)

    ws.triggerMessage(makeSnapshot())

    // Invalid binary PCM sizes MUST be refused even after authentication.
    expect(client.sendBinaryAudio(new Uint8Array(0))).toBe(false)
    expect(client.sendBinaryAudio(new Uint8Array(101))).toBe(false)
    expect(client.sendBinaryAudio(new Uint8Array(MAX_AUDIO_FRAME_BYTES + 2))).toBe(false)
    expect(ws.sentBinaries).toHaveLength(0)

    // Valid aligned <=64k frame sends raw binary bytes.
    const validPcm = makeSpeechPcm(3200)
    expect(client.sendBinaryAudio(validPcm)).toBe(true)
    expect(ws.sentBinaries).toHaveLength(1)
    expect(ws.sentBinaries[0].byteLength).toBe(3200)

    // Server M3 voice events parse exact docs/17 fields.
    ws.triggerMessage({ type: 'listening', voice_id: 'v-100', simulation: true })
    ws.triggerMessage({
      type: 'transcript',
      voice_id: 'v-100',
      text: 'Twelve gram to at Alex',
      is_final: false,
      simulation: true,
    })
    ws.triggerMessage({ type: 'processing', voice_id: 'v-100' })
    ws.triggerMessage({
      type: 'voice_metrics',
      voice_id: 'v-100',
      simulation: true,
      metrics: { stt_ms: 42, parse_ms: 11, bad_text: 'ignored', bad_nan: Number.NaN },
    })
    ws.triggerMessage({
      type: 'confirm',
      draft_id: 'draft-voice-1',
      amount_nano: '12000000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
      voice_id: 'v-100',
      simulation: true,
    })
    ws.triggerMessage({
      type: 'error',
      stage: 'voice',
      voice_id: 'v-100',
      message: 'Could not understand charge',
    })

    expect(listening).toEqual([{ type: 'listening', voice_id: 'v-100', simulation: true }])
    expect(transcripts).toEqual([
      {
        type: 'transcript',
        voice_id: 'v-100',
        text: 'Twelve gram to at Alex',
        is_final: false,
        simulation: true,
      },
    ])
    expect(processing).toEqual(['v-100'])
    expect(metrics).toEqual([
      {
        type: 'voice_metrics',
        voice_id: 'v-100',
        simulation: true,
        metrics: { stt_ms: 42, parse_ms: 11 },
      },
    ])
    expect(drafts).toEqual([
      {
        type: 'confirm',
        draft_id: 'draft-voice-1',
        amount_nano: '12000000000',
        asset: 'GRAM',
        customer: 'alex',
        alternatives: [],
        voice_id: 'v-100',
        simulation: true,
      },
    ])
    expect(errors).toEqual([
      {
        type: 'error',
        stage: 'voice',
        voice_id: 'v-100',
        message: 'Could not understand charge',
      },
    ])

    client.disconnect()
  })
})

describe('TillFlowStore M3 voice state machine', () => {
  it('preserves M2 hardcoded prepare_charge as default input mode', () => {
    const sent: ClientCommandMessage[] = []
    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
    })
    flow.applySnapshot(makeSnapshot(), true)
    expect(flow.getState().inputMode).toBe('hardcoded_m2')
    expect(flow.getState().lensText).toContain('Tap to charge')

    flow.handleTap()
    expect(sent).toEqual([{ type: 'prepare_charge' }])
  })

  it('runs simulated voice flow: listen_start -> waiting ACK -> optional PCM -> partial/final transcript -> listen_stop -> processing -> confirm -> explicit M2 confirm', () => {
    const clock = new FakeClock()
    const sent: ClientCommandMessage[] = []
    const binaries: Uint8Array[] = []
    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      sendBinaryAudio: pcm => {
        binaries.push(new Uint8Array(pcm))
        return true
      },
      now: () => clock.nowMs,
      scheduler: clock.scheduler,
    })

    flow.applySnapshot(makeSnapshot(), true)
    flow.setInputMode('voice_simulation')
    flow.setSimulationText('Twelve gram to at Alex')
    expect(flow.getState().lensText).toContain('Tap to speak (SIM)')

    // Tap 1: sends listen_start with simulation:true, simulation_text, audio_format
    flow.handleTap()
    expect(sent).toEqual([
      {
        type: 'listen_start',
        simulation: true,
        simulation_text: 'Twelve gram to at Alex',
        audio_format: CANDIDATE_AUDIO_FORMAT,
      },
    ])
    expect(flow.getState().screen).toBe('LISTENING')
    expect(flow.getState().voice?.phase).toBe('starting')

    // Binary PCM MUST be rejected before server `listening` ACK.
    const beforeAck = flow.sendVoiceAudioFrame(createSimulatedPcmFrame().pcm, {
      source: 'simulated',
    })
    expect(beforeAck.sentBytes).toBe(0)
    expect(beforeAck.rejectedReason).toBeTruthy()
    expect(binaries).toHaveLength(0)

    // Tap before ACK is ignored (must not send premature listen_stop).
    flow.handleTap()
    expect(sent).toHaveLength(1)

    // Server sends `listening` ACK
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-sim-1', simulation: true })
    expect(flow.getState().voice?.phase).toBe('listening')
    expect(flow.getState().voice?.voiceId).toBe('v-sim-1')
    expect(flow.getState().lensView.regions.status).toContain('Sim voice')
    expect(flow.getState().lensView.regions.primary).toBe('Sim voice ready')

    // Optional labelled simulated PCM frame now succeeds
    const simFrame = createSimulatedPcmFrame()
    const afterAck = flow.sendVoiceAudioFrame(simFrame.pcm, { source: 'simulated' })
    expect(afterAck.sentBytes).toBe(simFrame.pcm.byteLength)
    expect(afterAck.framesSent).toBe(1)
    expect(binaries).toHaveLength(1)

    // Partial transcript updates LISTENING screen
    flow.handleVoiceTranscript({
      type: 'transcript',
      voice_id: 'v-sim-1',
      text: 'Twelve gram',
      is_final: false,
      simulation: true,
    })
    expect(flow.getState().lensText).toContain('"Twelve gram"')

    // Tap 2: sends listen_stop
    flow.handleTap()
    expect(sent[1]).toEqual({ type: 'listen_stop' })
    expect(flow.getState().voice?.phase).toBe('stopping')

    // Binary audio MUST be refused after listen_stop
    expect(flow.sendVoiceAudioFrame(simFrame.pcm, { source: 'simulated' }).sentBytes).toBe(0)

    // Final transcript + processing + metrics + voice-scoped confirm
    flow.handleVoiceTranscript({
      type: 'transcript',
      voice_id: 'v-sim-1',
      text: 'Twelve gram to at Alex',
      is_final: true,
      simulation: true,
    })
    flow.handleVoiceProcessing({ type: 'processing', voice_id: 'v-sim-1' })
    expect(flow.getState().screen).toBe('LISTENING')
    expect(flow.getState().voice?.phase).toBe('processing')
    expect(flow.getState().lensText).toContain('Processing...')

    flow.handleVoiceMetrics({
      type: 'voice_metrics',
      voice_id: 'v-sim-1',
      simulation: true,
      metrics: { stt_ms: 8, parse_ms: 4 },
    })
    expect(flow.getState().lastVoiceMetrics).toEqual({
      voiceId: 'v-sim-1',
      simulation: true,
      metrics: { stt_ms: 8, parse_ms: 4 },
    })

    flow.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'draft-12g',
      amount_nano: '12000000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
      voice_id: 'v-sim-1',
      simulation: true,
    })
    expect(flow.getState().screen).toBe('CONFIRM')
    expect(flow.getState().voice).toBeNull()
    expect(flow.getState().lensText).toContain('12 GRAM -> @alex')
    expect(flow.getState().lensText).toContain('Tap to send')

    // Reuses exact M2 explicit one-shot confirm + same-draft_id retry
    flow.handleTap()
    flow.handleTap() // ignored while in-flight
    expect(sent.filter(c => c.type === 'confirm')).toEqual([
      { type: 'confirm', draft_id: 'draft-12g' },
    ])

    clock.advanceBy(10_000)
    expect(flow.getState().confirmTimedOut).toBe(true)
    flow.handleTap() // retries with exact same draft_id
    expect(sent.filter(c => c.type === 'confirm')).toEqual([
      { type: 'confirm', draft_id: 'draft-12g' },
      { type: 'confirm', draft_id: 'draft-12g' },
    ])

    // Order created -> WAITING
    flow.applySnapshot(
      makeSnapshot({ open_orders: [makeOrder({ code: 'TILL-12GRAM01' })] }),
      false,
    )
    expect(flow.getState().screen).toBe('WAITING')
    expect(flow.getState().selectedOrderCode).toBe('TILL-12GRAM01')
  })

  it('auto-stops on 1.5s PCM silence after speech, 30s hard timer, and 960000B hard byte cap, and fails closed on unaligned PCM', () => {
    const clock = new FakeClock()
    const sent: ClientCommandMessage[] = []
    let binaryBytes = 0
    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      sendBinaryAudio: pcm => {
        binaryBytes += pcm.byteLength
        return true
      },
      now: () => clock.nowMs,
      scheduler: clock.scheduler,
    })
    flow.applySnapshot(makeSnapshot(), true)
    flow.setInputMode('voice_simulation')

    // 1) Silence after speech (1.5s = 48000 bytes at 16kHz s16le mono)
    flow.handleTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-sil', simulation: true })
    // Silent frames BEFORE speech do NOT trigger silence stop
    expect(flow.sendVoiceAudioFrame(makeSilentPcm(48000)).stopped).toBe(false)
    expect(flow.getState().voice?.phase).toBe('listening')
    // Speech detected
    expect(flow.sendVoiceAudioFrame(makeSpeechPcm(3200)).stopped).toBe(false)
    // 1.5s of silence AFTER speech triggers listen_stop
    expect(flow.sendVoiceAudioFrame(makeSilentPcm(48000)).stopped).toBe(true)
    expect(sent[sent.length - 1]).toEqual({ type: 'listen_stop' })
    expect(flow.getState().voice?.phase).toBe('stopping')

    // 2) 30-second hard timer bound
    flow.discardDraft()
    sent.length = 0
    flow.handleTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-30s', simulation: true })
    clock.advanceBy(MAX_VOICE_SECONDS * 1000 - 1)
    expect(sent.filter(c => c.type === 'listen_stop')).toHaveLength(0)
    clock.advanceBy(1)
    expect(sent.filter(c => c.type === 'listen_stop')).toHaveLength(1)

    // 3) Silence timer bound (when no more PCM frames arrive for 1.5s after speech)
    flow.discardDraft()
    sent.length = 0
    flow.handleTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-sil-timer', simulation: true })
    flow.sendVoiceAudioFrame(makeSpeechPcm(3200))
    clock.advanceBy(VOICE_SILENCE_STOP_MS)
    expect(sent.filter(c => c.type === 'listen_stop')).toHaveLength(1)

    // 4) 960,000-byte hard cap
    flow.discardDraft()
    sent.length = 0
    binaryBytes = 0
    flow.handleTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-cap', simulation: true })
    // Send 15 * 64000 = 960000 bytes (exact cap)
    for (let i = 0; i < 14; i += 1) {
      expect(flow.sendVoiceAudioFrame(makeSpeechPcm(MAX_AUDIO_FRAME_BYTES)).stopped).toBe(false)
    }
    const finalChunk = flow.sendVoiceAudioFrame(makeSpeechPcm(MAX_AUDIO_FRAME_BYTES + 2000))
    expect(finalChunk.stopped).toBe(true)
    expect(binaryBytes).toBe(MAX_AUDIO_BYTES)
    expect(sent.filter(c => c.type === 'listen_stop')).toHaveLength(1)

    // 5) Odd / unaligned PCM fails closed, aborts voice, sends discard_draft, surfaces voice_error
    flow.discardDraft()
    sent.length = 0
    flow.handleTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-odd', simulation: true })
    const bad = flow.sendVoiceAudioFrame(new Uint8Array(17))
    expect(bad.stopped).toBe(true)
    expect(bad.rejectedReason).toMatch(/odd|unaligned/i)
    expect(sent[sent.length - 1]).toEqual({ type: 'discard_draft' })
    expect(flow.getState().screen).toBe('PROBLEM')
    expect(flow.getState().lensText).toContain('Voice error')
  })

  it('supports error/correction repeat recovery and discard_draft without cancelling persisted orders', () => {
    const sent: ClientCommandMessage[] = []
    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
    })
    flow.applySnapshot(makeSnapshot(), true)
    flow.setInputMode('voice_simulation')
    flow.setSimulationText('25 gram to @alex')

    // Attempt 1: backend returns voice_error (exceeds 20 GRAM max)
    flow.handleTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-err-1', simulation: true })
    flow.handleTap()
    flow.handleServerError({
      type: 'error',
      stage: 'voice',
      voice_id: 'v-err-1',
      message: 'Amount exceeds 20 GRAM max',
    })
    expect(flow.getState().screen).toBe('PROBLEM')
    expect(flow.getState().voice).toBeNull()
    expect(flow.getState().lensText).toContain('Voice error')
    expect(flow.getState().lensText).toContain('Tap to dismiss')

    // Tap dismisses voice error back to IDLE
    flow.handleTap()
    expect(flow.getState().screen).toBe('IDLE')

    // Attempt 2: repeat with corrected utterance -> CONFIRM -> discard to correct again
    flow.setSimulationText('Twelve gram to at Alex')
    flow.handleTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-ok-2', simulation: true })
    flow.handleTap()
    flow.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'draft-12',
      amount_nano: '12000000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
      voice_id: 'v-ok-2',
      simulation: true,
    })
    expect(flow.getState().screen).toBe('CONFIRM')

    // Seller corrects before confirming via discard_draft
    flow.discardDraft()
    expect(sent[sent.length - 1]).toEqual({ type: 'discard_draft' })
    expect(flow.getState().screen).toBe('IDLE')
    expect(flow.getState().draft).toBeNull()

    // Attempt 3: final corrected utterance
    flow.setSimulationText('Fifteen gram to at Alex')
    flow.handleTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-ok-3', simulation: true })
    flow.handleTap()
    flow.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'draft-15',
      amount_nano: '15000000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
      voice_id: 'v-ok-3',
      simulation: true,
    })
    expect(flow.getState().screen).toBe('CONFIRM')
    expect(flow.getState().lensText).toContain('15 GRAM -> @alex')
  })

  it('prevents background snapshots from clobbering LISTENING/processing/CONFIRM, ignores stale voice events, and discards transient voice on disconnect', () => {
    const clock = new FakeClock()
    const sent: ClientCommandMessage[] = []
    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
      now: () => clock.nowMs,
      scheduler: clock.scheduler,
    })

    const existingOrder = makeOrder({ code: 'TILL-BG000001', amount_nano: '500000000' })
    flow.applySnapshot(makeSnapshot({ open_orders: [existingOrder] }), true)
    flow.setInputMode('voice_simulation')

    // Start listening while an open order exists
    flow.handleTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-cur', simulation: true })
    expect(flow.getState().screen).toBe('LISTENING')

    // Stale voice events from older voice_id MUST be ignored
    flow.handleVoiceTranscript({
      type: 'transcript',
      voice_id: 'v-old',
      text: 'WRONG STALE TEXT',
      is_final: true,
      simulation: true,
    })
    flow.handleVoiceProcessing({ type: 'processing', voice_id: 'v-old' })
    flow.handleVoiceMetrics({
      type: 'voice_metrics',
      voice_id: 'v-old',
      simulation: true,
      metrics: { stt_ms: 999 },
    })
    flow.handleServerError({
      type: 'error',
      stage: 'voice',
      voice_id: 'v-old',
      message: 'Stale error',
    })
    flow.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'draft-stale',
      amount_nano: '999000000',
      asset: 'GRAM',
      customer: 'eve',
      alternatives: [],
      voice_id: 'v-old',
      simulation: true,
    })
    expect(flow.getState().screen).toBe('LISTENING')
    expect(flow.getState().voice?.phase).toBe('listening')
    expect(flow.getState().voice?.transcriptText).toBe('')
    expect(flow.getState().draft).toBeNull()
    expect(flow.getState().lastVoiceMetrics).toBeNull()

    // Background snapshot: existing order settles to PAID + an unmatched problem arrives during LISTENING
    flow.applySnapshot(
      makeSnapshot({
        open_orders: [],
        recent_terminal_orders: [
          makeOrder({
            code: 'TILL-BG000001',
            amount_nano: '500000000',
            received_nano: '500000000',
            remaining_nano: '0',
            status: 'paid',
            paid_at: '2026-11-22T12:00:10Z',
          }),
        ],
        problems: [
          {
            kind: 'unknown_code',
            referenced_code: 'TILL-NOPE0001',
            amount_nano: '100000000',
            message: 'Unknown code',
          },
        ],
        today: { count: 1, total_nano: '500000000' },
      }),
      false,
    )
    // LISTENING MUST NOT be clobbered by background PAID or PROBLEM
    expect(flow.getState().screen).toBe('LISTENING')
    expect(flow.getState().voice?.voiceId).toBe('v-cur')

    // Move to processing -> background snapshot still must not clobber
    flow.handleTap()
    flow.handleVoiceProcessing({ type: 'processing', voice_id: 'v-cur' })
    flow.applySnapshot(
      makeSnapshot({
        today: { count: 2, total_nano: '1000000000' },
        recent_terminal_orders: [
          makeOrder({
            code: 'TILL-BG000002',
            amount_nano: '500000000',
            received_nano: '500000000',
            remaining_nano: '0',
            status: 'paid',
            paid_at: '2026-11-22T12:00:12Z',
          }),
        ],
      }),
      false,
    )
    expect(flow.getState().screen).toBe('LISTENING')
    expect(flow.getState().voice?.phase).toBe('processing')

    // Move to CONFIRM -> background snapshot still must not clobber
    flow.handleConfirmDraft({
      type: 'confirm',
      draft_id: 'draft-cur',
      amount_nano: '12000000000',
      asset: 'GRAM',
      customer: 'alex',
      alternatives: [],
      voice_id: 'v-cur',
      simulation: true,
    })
    expect(flow.getState().screen).toBe('CONFIRM')
    flow.applySnapshot(
      makeSnapshot({
        today: { count: 3, total_nano: '1500000000' },
        recent_terminal_orders: [
          makeOrder({
            code: 'TILL-BG000003',
            amount_nano: '500000000',
            received_nano: '500000000',
            remaining_nano: '0',
            status: 'paid',
            paid_at: '2026-11-22T12:00:14Z',
          }),
        ],
      }),
      false,
    )
    expect(flow.getState().screen).toBe('CONFIRM')
    expect(flow.getState().draft?.draft_id).toBe('draft-cur')

    // Disconnect discards transient draft & voice state cleanly
    flow.discardDraft()
    flow.handleTap()
    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-disc', simulation: true })
    flow.handleDisconnected('socket lost')
    expect(flow.getState().screen).toBe('OFFLINE')
    expect(flow.getState().voice).toBeNull()
    expect(flow.getState().draft).toBeNull()
  })

  it('refuses native capture fail-closed when format gate, live backend gate, hooks, or non-mock backend are missing', () => {
    const sent: ClientCommandMessage[] = []
    const startCapture = vi.fn()
    const stopCapture = vi.fn()
    const hooks: NativeAudioHooks = { startCapture, stopCapture }

    const flow = new TillFlowStore({
      sendCommand: cmd => {
        sent.push(cmd)
        return true
      },
    })
    flow.attachNativeAudioHooks(hooks)
    flow.applySnapshot(makeSnapshot({ simulation: true }), true)
    flow.setInputMode('voice_native')

    // 1) Default gates OFF -> refused
    expect(flow.canStartNativeVoice().allowed).toBe(false)
    flow.handleTap()
    expect(sent).toHaveLength(0)
    expect(startCapture).not.toHaveBeenCalled()
    expect(flow.getState().screen).toBe('PROBLEM')
    expect(flow.getState().lensText).toContain('Voice error')

    // Dismiss voice error
    flow.handleTap()

    // 2) Format gate ON, liveBackendConfigured still OFF -> refused
    flow.setNativeVoiceGate({ verifiedFormatGate: true, liveBackendConfigured: false })
    expect(flow.canStartNativeVoice().allowed).toBe(false)
    flow.handleTap()
    expect(sent).toHaveLength(0)
    flow.handleTap()

    // 3) Both gates ON, but backend snapshot is still default mock (`simulation: true`) -> refused!
    flow.setNativeVoiceGate({ verifiedFormatGate: true, liveBackendConfigured: true })
    expect(flow.canStartNativeVoice().allowed).toBe(false)
    expect(flow.canStartNativeVoice().reason).toContain('Mock backend')
    flow.handleTap()
    expect(sent).toHaveLength(0)
    expect(startCapture).not.toHaveBeenCalled()
    flow.handleTap()

    // 4) Backend reports live (`simulation: false`), but server unexpectedly ACKs `simulation: true` -> refused & discarded without opening mic!
    flow.applySnapshot(makeSnapshot({ simulation: false }), false)
    expect(flow.canStartNativeVoice().allowed).toBe(true)
    flow.handleTap()
    expect(sent).toEqual([
      {
        type: 'listen_start',
        simulation: false,
        audio_format: CANDIDATE_AUDIO_FORMAT,
      },
    ])
    // Notice simulation_text is NOT sent in live mode
    expect('simulation_text' in sent[0]).toBe(false)
    expect(startCapture).not.toHaveBeenCalled()

    flow.handleVoiceListening({ type: 'listening', voice_id: 'v-fake', simulation: true })
    expect(startCapture).not.toHaveBeenCalled()
    expect(sent[sent.length - 1]).toEqual({ type: 'discard_draft' })
    expect(flow.getState().voice).toBeNull()
    expect(flow.getState().screen).toBe('PROBLEM')
    expect(flow.getState().lensText).toContain('mock mode')
  })
})

it('keeps live voice capability separate from simulated payment provenance', () => {
  const flow = new TillFlowStore({ sendCommand: () => true })
  flow.attachNativeAudioHooks({ startCapture: vi.fn(), stopCapture: vi.fn() })
  flow.setNativeVoiceGate({ verifiedFormatGate: true, liveBackendConfigured: true })
  flow.applySnapshot(makeSnapshot({ simulation: true, voice: { live_configured: true } }), true)
  expect(flow.canStartNativeVoice().allowed).toBe(true)
  flow.applySnapshot(makeSnapshot({ simulation: false, voice: { live_configured: false } }), false)
  expect(flow.canStartNativeVoice().allowed).toBe(false)
  flow.dispose()
})
