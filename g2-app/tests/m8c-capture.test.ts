/**
 * M8C capture path (docs/67 §1 E-3..E-5, §3.5, §3.6; docs/68). Store-level, so the Ask Till UI
 * (built in parallel) does not matter. The pre-fix reproductions (commit f7bb6e4) are recorded in
 * docs/68 §1; these tests assert the fixed behaviour.
 */
import { describe, expect, it } from 'vitest'
import {
  CLIENT_CAPTURE_STAT_NAMES,
  MAX_CAPTURE_MS,
  PRE_ACK_BUFFER_MS,
  TAIL_GRACE_MS,
} from '../src/assistant-contract'
import { TillFlowStore, type NativeAudioHooks } from '../src/flow-state'
import type { ClientCommandMessage } from '../src/types'
import { PRE_ACK_BUFFER_BYTES, PreAckBuffer, emptyClientCaptureStats } from '../src/voice-audio'
import * as voiceAudio from '../src/voice-audio'
import { ManualClock } from './m7b-helpers'
import { voiceSnapshot } from './m8-helpers'

interface Rig {
  store: TillFlowStore
  clock: ManualClock
  sent: ClientCommandMessage[]
  audio: Uint8Array[]
  mic: Array<{ kind: 'start' | 'stop'; arg: string }>
  /** Ordered log of mic events, sent commands and sent PCM. */
  log: string[]
  micOpen: () => boolean
}

function rig(options: { connected?: () => boolean } = {}): Rig {
  const clock = new ManualClock()
  const sent: ClientCommandMessage[] = []
  const audio: Uint8Array[] = []
  const mic: Rig['mic'] = []
  const log: string[] = []
  const connected = options.connected ?? (() => true)
  const store = new TillFlowStore({
    sendCommand: cmd => {
      if (!connected()) return false
      sent.push(cmd)
      log.push(`cmd:${cmd.type}`)
      return true
    },
    sendBinaryAudio: pcm => {
      audio.push(pcm)
      log.push(`pcm:${pcm[0]}`)
      return true
    },
    now: clock.now,
    scheduler: clock.scheduler,
    merchantNavigation: true,
    nativeVoiceGate: { verifiedFormatGate: true, liveBackendConfigured: true },
  })
  const hooks: NativeAudioHooks = {
    startCapture: id => {
      mic.push({ kind: 'start', arg: id })
      log.push('mic:start')
    },
    stopCapture: reason => {
      mic.push({ kind: 'stop', arg: reason })
      log.push(`mic:stop(${reason})`)
    },
  }
  store.attachNativeAudioHooks(hooks)
  store.setConnecting()
  store.setAuthenticating()
  store.applySnapshot(voiceSnapshot({ capabilities: [...voiceSnapshot().capabilities!, 'assistant'] }), true)
  const micOpen = () => {
    let open = false
    for (const call of mic) open = call.kind === 'start'
    return open
  }
  return { store, clock, sent, audio, mic, log, micOpen }
}

/** 100 ms s16le frame; byte 0 carries `tag` so the order of sent frames is visible. */
function frame(tag: number, bytes = 3200): Uint8Array {
  const pcm = new Uint8Array(bytes)
  pcm[0] = tag
  return pcm
}

function start(r: Rig): void {
  expect(r.store.startMerchantVoice({ simulation: false }).started).toBe(true)
}

function ack(r: Rig, id = 'v1'): void {
  r.store.handleVoiceListening({ type: 'listening', voice_id: id, simulation: false })
}

const stats = (r: Rig) => r.store.getState().clientCaptureStats

describe('M8C E-3: frames between Start and the ACK are buffered and flushed in order', () => {
  it('the mic opens at Start; early frames are sent right after the ACK, in order, before later ones', () => {
    const r = rig()
    start(r)
    expect(r.mic).toEqual([{ kind: 'start', arg: 'pending-ack' }])
    for (const tag of [1, 2, 3]) {
      const result = r.store.sendVoiceAudioFrame(frame(tag), { source: 'native' })
      expect(result).toEqual({ sentBytes: 0, framesSent: 0, stopped: false })
    }
    expect(r.audio).toHaveLength(0) // nothing leaves before the server is listening
    ack(r)
    expect(r.audio.map(f => f[0])).toEqual([1, 2, 3])
    r.store.sendVoiceAudioFrame(frame(4), { source: 'native' })
    expect(r.audio.map(f => f[0])).toEqual([1, 2, 3, 4])
    expect(r.mic.filter(c => c.kind === 'start')).toHaveLength(1) // not reopened at the ACK
    expect(stats(r).pre_ack_frames_buffered).toBe(3)
    expect(stats(r).pre_ack_frames_dropped).toBe(0)
  })

  it('keeps at most PRE_ACK_BUFFER_MS (1.5 s); later pre-ACK frames are dropped and counted', () => {
    expect(PRE_ACK_BUFFER_BYTES).toBe((PRE_ACK_BUFFER_MS * 32000) / 1000)
    const r = rig()
    start(r)
    for (let i = 0; i < 20; i += 1) r.store.sendVoiceAudioFrame(frame(i), { source: 'native' })
    expect(stats(r).pre_ack_frames_buffered).toBe(15)
    expect(stats(r).pre_ack_frames_dropped).toBe(5)
    ack(r)
    expect(r.audio.map(f => f[0])).toEqual([...Array(15).keys()])
  })

  it('PreAckBuffer copies frames and keeps their order', () => {
    const buffer = new PreAckBuffer()
    const pcm = frame(7)
    expect(buffer.push(pcm)).toBe(true)
    pcm[0] = 9
    const [kept] = buffer.drain()
    expect(kept[0]).toBe(7)
    expect(buffer.length).toBe(0)
  })

  it('an odd pre-ACK frame fails closed: mic off, discard_draft, nothing sent', () => {
    const r = rig()
    start(r)
    const result = r.store.sendVoiceAudioFrame(new Uint8Array(17), { source: 'native' })
    expect(result.stopped).toBe(true)
    expect(r.micOpen()).toBe(false)
    expect(r.sent.at(-1)).toEqual({ type: 'discard_draft' })
    expect(r.audio).toHaveLength(0)
  })

  it('without an ACK the run is abandoned with the mic closed', () => {
    const r = rig()
    start(r)
    r.store.sendVoiceAudioFrame(frame(1), { source: 'native' })
    r.clock.advance(6000)
    expect(r.micOpen()).toBe(false)
    expect(r.store.getState().voice).toBeNull()
    expect(r.sent.at(-1)).toEqual({ type: 'discard_draft' })
    expect(r.audio).toHaveLength(0)
  })
})

describe('M8C E-4: a manual Stop shows Processing at once and keeps forwarding for the tail grace', () => {
  it('PROCESSING immediately; frames in flight are sent; then mic off, then listen_stop', () => {
    const r = rig()
    start(r)
    ack(r)
    r.store.sendVoiceAudioFrame(frame(1), { source: 'native' })
    r.store.stopMerchantVoice()
    expect(r.store.getState().voice?.phase).toBe('stopping') // rendered as PROCESSING
    expect(r.sent.filter(c => c.type === 'listen_stop')).toHaveLength(0)
    expect(r.micOpen()).toBe(true)
    r.store.sendVoiceAudioFrame(frame(2), { source: 'native' })
    r.store.sendVoiceAudioFrame(frame(3), { source: 'native' })
    expect(r.audio.map(f => f[0])).toEqual([1, 2, 3])
    r.clock.advance(TAIL_GRACE_MS - 1)
    expect(r.sent.filter(c => c.type === 'listen_stop')).toHaveLength(0)
    r.clock.advance(1)
    expect(r.log.slice(-2)).toEqual(['mic:stop(tap)', 'cmd:listen_stop'])
    const late = r.store.sendVoiceAudioFrame(frame(4), { source: 'native' })
    expect(late.rejectedReason).toBeTruthy()
    expect(r.audio).toHaveLength(3)
    expect(stats(r).tail_frames_sent).toBe(2)
    expect(stats(r).post_stop_frames_dropped).toBe(1)
  })

  it('a server processing frame during the tail closes the mic and ends the tail without listen_stop', () => {
    const r = rig()
    start(r)
    ack(r)
    r.store.stopMerchantVoice()
    r.store.handleVoiceProcessing({ type: 'processing', voice_id: 'v1' })
    expect(r.micOpen()).toBe(false)
    r.clock.advance(TAIL_GRACE_MS * 2)
    expect(r.sent.filter(c => c.type === 'listen_stop')).toHaveLength(0)
    expect(r.store.sendVoiceAudioFrame(frame(9), { source: 'native' }).rejectedReason).toBeTruthy()
  })

  it('a simulated run (no mic) sends listen_stop at once', () => {
    const r = rig()
    expect(r.store.startMerchantVoice({ simulation: true, simulationText: 'how much did i make today' }).started).toBe(true)
    r.store.handleVoiceListening({ type: 'listening', voice_id: 's1', simulation: true })
    r.store.stopMerchantVoice()
    expect(r.sent.at(-1)).toEqual({ type: 'listen_stop' })
    expect(r.mic).toEqual([])
  })
})

describe('M8C E-5: no client silence detector; only the hard maximum', () => {
  it('silence after speech never stops the client', () => {
    expect('pcmHasSpeechEnergy' in voiceAudio).toBe(false)
    const r = rig()
    start(r)
    ack(r)
    const loud = new Uint8Array(3200)
    new DataView(loud.buffer).setInt16(0, 20000, true)
    r.store.sendVoiceAudioFrame(loud, { source: 'native' })
    for (let i = 0; i < 100; i += 1) r.store.sendVoiceAudioFrame(frame(0), { source: 'native' })
    r.clock.advance(10_000)
    expect(r.sent.filter(c => c.type === 'listen_stop')).toHaveLength(0)
    expect(r.store.getState().voice?.phase).toBe('listening')
  })

  it('the hard maximum stops capture at MAX_CAPTURE_MS: mic off, listen_stop at once (no tail)', () => {
    const r = rig()
    start(r)
    ack(r)
    r.clock.advance(MAX_CAPTURE_MS - 1)
    expect(r.micOpen()).toBe(true)
    r.clock.advance(1)
    expect(r.log.slice(-2)).toEqual(['mic:stop(max_duration)', 'cmd:listen_stop'])
  })
})

describe('M8C client capture counters (docs/67 §3.6)', () => {
  it('exposes exactly CLIENT_CAPTURE_STAT_NAMES, numeric, through the store state; reset per run', () => {
    const r = rig()
    expect(Object.keys(stats(r)).sort()).toEqual([...CLIENT_CAPTURE_STAT_NAMES].sort())
    expect(emptyClientCaptureStats()).toEqual(stats(r))
    start(r)
    r.store.sendVoiceAudioFrame(frame(1, 3200), { source: 'native' })
    ack(r)
    r.store.sendVoiceAudioFrame(frame(2, 6400), { source: 'native' })
    r.store.sendVoiceAudioFrame(frame(3, 1600), { source: 'native' })
    expect(stats(r)).toMatchObject({ sdk_frames: 3, sdk_frame_bytes_min: 1600, sdk_frame_bytes_max: 6400 })
    for (const value of Object.values(stats(r))) expect(typeof value).toBe('number')
    r.store.cancelMerchantVoice()
    start(r)
    expect(stats(r).sdk_frames).toBe(0)
  })
})

describe('M8C: the mic is off on every exit path', () => {
  const exits: Array<[string, (r: Rig) => void]> = [
    ['cancel / leaving the screen', r => r.store.cancelMerchantVoice()],
    ['double-tap', r => r.store.handleDoubleTapExit()],
    ['disconnect', r => r.store.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 })],
    ['native mic error', r => r.store.handleNativeAudioFailure('G2 microphone open error')],
    ['server voice error', r => r.store.handleServerError({ type: 'error', stage: 'voice', voice_id: 'v1', message: 'x' })],
    ['dispose', r => r.store.dispose()],
  ]
  for (const phase of ['starting', 'listening', 'tail'] as const) {
    for (const [label, exit] of exits) {
      it(`${label} while ${phase}`, () => {
        const r = rig()
        start(r)
        if (phase !== 'starting') ack(r)
        if (phase === 'tail') r.store.stopMerchantVoice()
        expect(r.micOpen()).toBe(true)
        exit(r)
        expect(r.micOpen()).toBe(false)
        r.clock.advance(TAIL_GRACE_MS * 4)
        expect(r.micOpen()).toBe(false)
        expect(r.mic.filter(c => c.kind === 'start')).toHaveLength(1)
        expect(r.sent.some(c => c.type === 'prepare_charge' || c.type === 'confirm' || c.type === 'cancel')).toBe(false)
      })
    }
  }

  it('double-tap closes the mic before anything else is sent', () => {
    const r = rig()
    start(r)
    ack(r)
    r.store.handleDoubleTapExit()
    const micStop = r.log.indexOf('mic:stop(double_tap_exit)')
    expect(micStop).toBeGreaterThanOrEqual(0)
    expect(r.log.slice(micStop + 1)).toEqual(['cmd:discard_draft'])
  })
})

describe('M8C assistant opt-in on listen_start (contract §3.1)', () => {
  it('startVoiceListen carries assistant and context only when asked', () => {
    const r = rig()
    // The Ask Till UI (another worker) calls the private startVoiceListen with the new fields.
    const listen = (r.store as unknown as { startVoiceListen(p: Record<string, unknown>): void }).startVoiceListen.bind(r.store)
    listen({ simulation: true, simulationText: 'has alex paid', assistant: true, context: { customer_id: 1001, amount_nano: '3000000000' } })
    expect(r.sent.at(-1)).toMatchObject({ type: 'listen_start', assistant: true, context: { customer_id: 1001, amount_nano: '3000000000' } })
    r.store.cancelMerchantVoice()
    listen({ simulation: true, simulationText: 'home' })
    expect(r.sent.at(-1)).not.toHaveProperty('assistant')
    expect(r.sent.at(-1)).not.toHaveProperty('context')
  })
})
