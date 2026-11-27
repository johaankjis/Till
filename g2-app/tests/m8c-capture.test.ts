/**
 * M8C capture path (docs/67 §1 E-3..E-5, §3.5): store-level reproductions on the M8B code.
 * Recorded in docs/68 §1. Store-level so the Ask Till UI (built in parallel) does not matter.
 */
import { describe, expect, it } from 'vitest'
import { TillFlowStore, type NativeAudioHooks } from '../src/flow-state'
import type { ClientCommandMessage } from '../src/types'
import { pcmHasSpeechEnergy } from '../src/voice-audio'
import { ManualClock } from './m7b-helpers'
import { voiceSnapshot } from './m8-helpers'

interface Rig {
  store: TillFlowStore
  clock: ManualClock
  sent: ClientCommandMessage[]
  audio: Uint8Array[]
  mic: Array<{ kind: 'start' | 'stop'; arg: string }>
  /** Ordered log of mic events and sent commands. */
  log: string[]
}

function rig(): Rig {
  const clock = new ManualClock()
  const sent: ClientCommandMessage[] = []
  const audio: Uint8Array[] = []
  const mic: Rig['mic'] = []
  const log: string[] = []
  const store = new TillFlowStore({
    sendCommand: cmd => {
      sent.push(cmd)
      log.push(`cmd:${cmd.type}`)
      return true
    },
    sendBinaryAudio: pcm => {
      audio.push(pcm)
      log.push(`pcm:${pcm.byteLength}`)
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
  store.applySnapshot(voiceSnapshot(), true)
  return { store, clock, sent, audio, mic, log }
}

/** 100 ms frame whose samples alternate +/-amp. */
function frame(amp: number, bytes = 3200): Uint8Array {
  const pcm = new Uint8Array(bytes)
  const view = new DataView(pcm.buffer)
  for (let i = 0; i < bytes / 2; i += 1) view.setInt16(i * 2, i % 2 === 0 ? amp : -amp, true)
  return pcm
}

describe('M8C E-3..E-5 reproductions on the M8B capture path (legacy)', () => {
  it('E-3: the mic opens only at the ACK and frames before it are rejected, never sent', () => {
    const r = rig()
    expect(r.store.startMerchantVoice({ simulation: false }).started).toBe(true)
    expect(r.mic).toEqual([]) // nothing captured between the tap and the ACK
    const early = r.store.sendVoiceAudioFrame(frame(4000), { source: 'native' })
    expect(early.rejectedReason).toMatch(/outside active listening/)
    r.store.handleVoiceListening({ type: 'listening', voice_id: 'v1', simulation: false })
    expect(r.audio).toHaveLength(0) // the early frame is lost
  })

  it('E-4: a manual Stop closes the mic first; frames in flight are rejected (last words lost)', () => {
    const r = rig()
    r.store.startMerchantVoice({ simulation: false })
    r.store.handleVoiceListening({ type: 'listening', voice_id: 'v1', simulation: false })
    r.store.sendVoiceAudioFrame(frame(4000), { source: 'native' })
    r.store.stopMerchantVoice()
    expect(r.log.slice(-2)).toEqual(['mic:stop(tap)', 'cmd:listen_stop'])
    const inFlight = r.store.sendVoiceAudioFrame(frame(4000), { source: 'native' })
    expect(inFlight.rejectedReason).toMatch(/outside active listening/)
    expect(r.audio).toHaveLength(1)
  })

  it('E-5: the client runs its own detector (peak >= 250, 1.5 s) apart from the backend one (peak > 300, endpoint ms)', () => {
    expect(pcmHasSpeechEnergy(frame(280))).toBe(true) // the backend rule (> 300) calls this silence
    const r = rig()
    r.store.startMerchantVoice({ simulation: false })
    r.store.handleVoiceListening({ type: 'listening', voice_id: 'v1', simulation: false })
    r.store.sendVoiceAudioFrame(frame(4000), { source: 'native' })
    for (let i = 0; i < 14; i += 1) r.store.sendVoiceAudioFrame(frame(0), { source: 'native' })
    expect(r.sent.filter(c => c.type === 'listen_stop')).toHaveLength(0)
    r.store.sendVoiceAudioFrame(frame(0), { source: 'native' })
    expect(r.sent.at(-1)).toEqual({ type: 'listen_stop' }) // the client stopped by itself at 1.5 s
  })
})
