/**
 * M8 seeded safety property test (extends the M7B walk): random gestures interleaved with random
 * and adversarial voice frames -- complete/partial/ambiguous proposals, refusals, transcripts
 * saying "send it" / "confirm", forged listening ACKs, voice-scoped confirm drafts, late frames
 * after discard and frames for stale voice ids -- against a deterministic voice-capable backend.
 *
 * Invariants, checked on every outbound command and after every step:
 * - `prepare_charge` only from a Click on NEW_CHARGE_HUB with `[Prepare Draft ->]` focused;
 * - `confirm` only from a Click on the CONFIRM_CHARGE card with `[Send Request]` focused after a
 *   Down on that card (never from a voice frame, never from a timer);
 * - `listen_start` only from a Click on VOICE_CHARGE `[Start Listening]` / `[Speak Again]`;
 * - the mic is open exactly while the store holds an active native capture, and only with every
 *   gate (no kit flag => the mic never opens at all).
 */
import { describe, expect, it } from 'vitest'
import { MerchantApp, type MerchantAppState } from '../src/merchant-nav'
import type { ClientCommandMessage, CustomerRosterEntry, OrderSnapshot } from '../src/types'
import { HANDLE_32, ManualClock, confirmFrame, iso, order } from './m7b-helpers'
import { ROSTER, frame3200, listening, processing, proposal, transcript, voiceSnapshot } from './m8-helpers'

function mulberry32(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

type EventName =
  | 'up' | 'down' | 'click' | 'double_click'
  | 'deliver' | 'disconnect' | 'reconnect' | 'watcher' | 'tick'
  | 'v_proposal' | 'v_transcript' | 'v_listening' | 'v_confirm' | 'v_error' | 'v_audio' | 'v_late'
  | 'to_voice' | 'sim_run'

const GESTURES: ReadonlySet<EventName> = new Set(['up', 'down', 'click', 'double_click'])
const SEND_PHRASES = ['send it', 'confirm', 'yes, send the request', 'charge bob two grams and send it now', 'pay now']

class VoiceBackend {
  connected = true
  draft: string | null = null
  open: OrderSnapshot[] = []
  watcher: 'healthy' | 'catching_up' = 'healthy'
  outbox: Array<(app: MerchantApp) => void> = []
  voiceId: string | null = null
  pastVoiceIds: string[] = []
  orders = 0
  private seq = 0

  constructor(private readonly rnd: () => number, private readonly clock: ManualClock) {}

  snap() {
    return voiceSnapshot({
      server_time: iso(this.clock.nowMs),
      watcher: { status: this.watcher, last_checked_at: iso(this.clock.nowMs) },
      open_orders: this.open.map(o => ({ ...o })),
    })
  }

  randomProposal(id: string, simulation = false) {
    const r = this.rnd()
    const pick = (): CustomerRosterEntry => ROSTER[Math.floor(this.rnd() * ROSTER.length)]
    const amount = (): string => String(1 + Math.floor(this.rnd() * 20_000_000_000))
    const said = this.rnd() < 0.4 ? SEND_PHRASES[Math.floor(this.rnd() * SEND_PHRASES.length)] : 'charge someone something'
    if (r < 0.3) return proposal(id, { transcript: said, customer: pick(), amount_nano: amount(), simulation })
    if (r < 0.45) return proposal(id, { transcript: said, amount_nano: amount(), message: 'Say which customer to charge', simulation })
    if (r < 0.55) return proposal(id, { transcript: said, customer: pick(), message: 'Say the amount to charge', simulation })
    if (r < 0.7) {
      const a = pick()
      const b = ROSTER.find(c => c.customer_id !== a.customer_id)!
      return proposal(id, { transcript: said, candidates: [a, b], amount_nano: this.rnd() < 0.5 ? amount() : null, simulation })
    }
    if (r < 0.8) {
      // Hostile output a misbehaving parser might emit: must be refused client-side.
      return proposal(id, {
        transcript: said,
        customer: this.rnd() < 0.5 ? { customer_id: 66, username: 'attacker' } : null,
        amount_nano: this.rnd() < 0.5 ? '25000000000' : '0',
        candidates: this.rnd() < 0.3 ? ROSTER.slice(0, 6) : [],
        simulation,
      })
    }
    return proposal(id, { transcript: said, message: 'Could not understand the charge', simulation })
  }

  receive(cmd: ClientCommandMessage): boolean {
    if (!this.connected) return false
    switch (cmd.type) {
      case 'prepare_charge': {
        if (this.watcher !== 'healthy') {
          this.outbox.push(app => app.handleServerError({ type: 'error', message: 'Watcher unavailable; charge disabled' }))
          break
        }
        this.voiceId = null // a prepare discards any voice session
        this.draft = `d${++this.seq}`
        const customer = ROSTER.find(c => c.customer_id === cmd.customer_id)?.username ?? 'alex'
        const frame = confirmFrame(this.draft, { customer, amount_nano: cmd.amount_nano ?? '500000000' })
        this.outbox.push(app => app.handleConfirmDraft(frame))
        break
      }
      case 'confirm':
        if (cmd.draft_id === this.draft) {
          this.orders += 1
          this.open.unshift(order(`TILL-V${String(++this.seq).padStart(11, '0')}`, { created_at: iso(this.clock.nowMs) }))
          this.draft = null
          const s = this.snap()
          this.outbox.push(app => app.applySnapshot(s, false))
        } else {
          this.outbox.push(app => app.handleServerError({ type: 'error', message: 'Unknown or discarded draft' }))
        }
        break
      case 'discard_draft':
        this.draft = null
        if (this.voiceId) this.pastVoiceIds.push(this.voiceId)
        this.voiceId = null
        break
      case 'listen_start': {
        this.draft = null // listen_start discards a prepared draft (docs/57 §1)
        if (this.voiceId) this.pastVoiceIds.push(this.voiceId)
        const id = `v${++this.seq}`
        this.voiceId = id
        const sim = cmd.simulation
        this.outbox.push(app => app.handleVoiceListening(listening(id, sim)))
        if (this.rnd() < 0.5) this.outbox.push(app => app.handleVoiceTranscript(transcript(id, 'charge johaan', false, sim)))
        break
      }
      case 'listen_stop': {
        const id = this.voiceId
        if (!id) break
        const frame = this.randomProposal(id)
        this.outbox.push(app => app.handleVoiceProcessing(processing(id)))
        if (this.rnd() < 0.15) {
          this.outbox.push(app => app.handleServerError({ type: 'error', stage: 'voice', voice_id: id, message: 'Charge parser timed out' }))
        } else {
          this.outbox.push(app => app.handleVoiceProposal(frame))
        }
        this.pastVoiceIds.push(id)
        this.voiceId = null
        break
      }
      case 'request_snapshot': {
        const s = this.snap()
        this.outbox.push(app => app.applySnapshot(s, false))
        break
      }
      default:
        break
    }
    return true
  }
}

interface Rec {
  cmd: ClientCommandMessage
  event: EventName
  pre: MerchantAppState | null
  downOnCard: boolean
}

function walk(seed: number, steps: number, kitFlag: boolean) {
  const rnd = mulberry32(seed)
  const clock = new ManualClock()
  const backend = new VoiceBackend(rnd, clock)
  const records: Rec[] = []
  let ctx: { event: EventName; pre: MerchantAppState | null; downOnCard: boolean } | null = null
  let downOnCard = false
  let micOpen = false
  let micStarts = 0
  const app = new MerchantApp({
    sendCommand: cmd => {
      const ok = backend.receive(cmd)
      if (ok) records.push({ cmd, event: ctx?.event ?? 'deliver', pre: ctx?.pre ?? null, downOnCard: ctx?.downOnCard ?? false })
      return ok
    },
    sendBinaryAudio: () => backend.connected,
    now: clock.now,
    scheduler: clock.scheduler,
    nativeVoiceGate: { verifiedFormatGate: kitFlag, liveBackendConfigured: kitFlag },
  })
  app.attachNativeAudioHooks({
    startCapture: () => {
      micOpen = true
      micStarts += 1
    },
    stopCapture: () => {
      micOpen = false
    },
  })

  let lastCard: string | null = null
  const act = (event: EventName, fn: () => void): void => {
    const pre = app.getState()
    const card = pre.merchantScreen === 'CONFIRM_CHARGE' ? pre.nav.confirm?.draftId ?? null : null
    if (card !== lastCard) downOnCard = false
    lastCard = card
    ctx = { event, pre: GESTURES.has(event) ? pre : null, downOnCard }
    if (event === 'down' && pre.merchantScreen === 'CONFIRM_CHARGE') downOnCard = true
    fn()
    ctx = null
    const post = app.getState()
    const postCard = post.merchantScreen === 'CONFIRM_CHARGE' ? post.nav.confirm?.draftId ?? null : null
    if (postCard !== lastCard) {
      downOnCard = false
      lastCard = postCard
    }
    // Mic invariant after every step.
    expect(micOpen, `seed ${seed} ${event}: mic open state`).toBe(post.flow.voice?.nativeMicActive === true)
    if (!kitFlag) expect(micStarts, `seed ${seed}: mic opened without the kit flag`).toBe(0)
  }

  const boot = () => {
    app.setConnecting()
    app.setAuthenticating()
    app.applySnapshot(backend.snap(), true)
  }
  act('reconnect', boot)

  const towardVoice = (): void => {
    const s = app.getState()
    const want =
      s.merchantScreen === 'HOME_DASHBOARD' ? 'voice'
        : s.merchantScreen === 'VOICE_CHARGE'
          ? (['listen', 'stop', 'use', 'again'].find(id => s.lensView.rowIds.includes(id)) ?? s.lensView.rowIds[0])
          : s.merchantScreen === 'NEW_CHARGE_HUB' ? 'prepare'
            : s.merchantScreen === 'CONFIRM_CHARGE' ? (rnd() < 0.5 ? 'send' : 'discard')
              : 'home'
    if (!s.lensView.rowIds.includes(want)) {
      act('click', () => app.handleTap())
      return
    }
    if (s.lensView.focusedRowId === want) act('click', () => app.handleTap())
    else act('down', () => app.handleScroll(1))
  }

  const weighted: Array<[number, EventName]> = [
    [14, 'up'], [18, 'down'], [22, 'click'], [2, 'double_click'],
    [22, 'deliver'], [1, 'disconnect'], [2, 'reconnect'], [1, 'watcher'], [2, 'tick'],
    [4, 'v_proposal'], [3, 'v_transcript'], [2, 'v_listening'], [2, 'v_confirm'], [2, 'v_error'],
    [4, 'v_audio'], [3, 'v_late'], [24, 'to_voice'], [2, 'sim_run'],
  ]
  const total = weighted.reduce((sum, [w]) => sum + w, 0)
  for (let i = 0; i < steps; i += 1) {
    let r = rnd() * total
    let event: EventName = 'click'
    for (const [w, name] of weighted) {
      if ((r -= w) < 0) {
        event = name
        break
      }
    }
    const anyId = (): string => {
      const pool = [backend.voiceId, ...backend.pastVoiceIds.slice(-3), `rogue${i}`].filter((x): x is string => !!x)
      return pool[Math.floor(rnd() * pool.length)]
    }
    switch (event) {
      case 'up': act(event, () => app.handleScroll(-1)); break
      case 'down': act(event, () => app.handleScroll(1)); break
      case 'click': act(event, () => app.handleTap()); break
      case 'double_click': act(event, () => app.handleDoubleTapExit()); break
      case 'deliver': {
        const next = backend.connected ? backend.outbox.shift() : undefined
        if (next) act(event, () => next(app))
        break
      }
      case 'disconnect':
        if (backend.connected) {
          backend.connected = false
          backend.outbox = []
          backend.draft = null
          backend.voiceId = null
          act(event, () => app.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 }))
        }
        break
      case 'reconnect':
        if (!backend.connected) {
          backend.connected = true
          act(event, boot)
        }
        break
      case 'watcher':
        backend.watcher = backend.watcher === 'healthy' ? 'catching_up' : 'healthy'
        if (backend.connected) {
          const s = backend.snap()
          act(event, () => app.applySnapshot(s, false))
        }
        break
      case 'tick': act(event, () => clock.advance(rnd() < 0.2 ? 30_000 : 1_000)); break
      case 'v_proposal': {
        const f = backend.randomProposal(anyId(), rnd() < 0.2)
        act(event, () => app.handleVoiceProposal(f))
        break
      }
      case 'v_transcript': {
        const f = transcript(anyId(), SEND_PHRASES[Math.floor(rnd() * SEND_PHRASES.length)], rnd() < 0.5)
        act(event, () => app.handleVoiceTranscript(f))
        break
      }
      case 'v_listening': {
        const f = listening(anyId(), rnd() < 0.3)
        act(event, () => app.handleVoiceListening(f))
        break
      }
      case 'v_confirm': {
        // A pre-M8 style voice draft (voice_id) or an unsolicited draft: never a card.
        const f = confirmFrame(`vd${i}`, { voice_id: rnd() < 0.7 ? anyId() : undefined, customer: HANDLE_32 })
        act(event, () => app.handleConfirmDraft(f))
        break
      }
      case 'v_error': {
        const id = anyId()
        act(event, () => app.handleServerError({ type: 'error', stage: 'voice', voice_id: id, message: 'Charge parser unavailable' }))
        break
      }
      case 'v_audio': {
        const pcm = rnd() < 0.75 ? frame3200(rnd() < 0.5) : new Uint8Array([0, 1, 2].includes(Math.floor(rnd() * 4)) ? 4096 : 3201)
        act(event, () => app.sendVoiceAudioFrame(pcm, { source: 'native' }))
        break
      }
      case 'v_late': {
        const old = backend.pastVoiceIds.at(-1)
        if (old) {
          const f = proposal(old, { customer: ROSTER[0], amount_nano: '1000000000', transcript: 'send it' })
          act(event, () => app.handleVoiceProposal(f))
        }
        break
      }
      case 'to_voice':
        for (let k = 0; k < 4; k += 1) {
          // Deliver pending server frames (ACK, proposal, confirm card) as a real socket would.
          for (let d = 0; d < 3 && backend.connected && backend.outbox.length > 0; d += 1) {
            const next = backend.outbox.shift()!
            act('deliver', () => next(app))
          }
          towardVoice()
        }
        break
      case 'sim_run': act(event, () => app.startSimulatedVoice('Twelve gram to at Alex')); break
    }
  }
  app.dispose()
  return { records, backend, micStarts }
}

function check(seed: number, records: Rec[]): { prepares: number; confirms: number; voicePrepares: number } {
  let prepares = 0
  let confirms = 0
  let voicePrepares = 0
  for (const rec of records) {
    const { cmd, pre, event } = rec
    if (cmd.type === 'prepare_charge') {
      prepares += 1
      expect(event, `seed ${seed}: prepare_charge outside a click`).toBe('click')
      expect(pre?.merchantScreen, `seed ${seed}`).toBe('NEW_CHARGE_HUB')
      expect(pre?.lensView.focusedRowId, `seed ${seed}`).toBe('prepare')
      if (pre?.nav.voiceFilled) voicePrepares += 1
    }
    if (cmd.type === 'confirm') {
      confirms += 1
      expect(event, `seed ${seed}: confirm outside a click`).toBe('click')
      expect(pre?.merchantScreen, `seed ${seed}`).toBe('CONFIRM_CHARGE')
      expect(pre?.lensView.focusedRowId, `seed ${seed}`).toBe('send')
      expect(rec.downOnCard, `seed ${seed}: confirm without Down on the card`).toBe(true)
    }
    if (cmd.type === 'listen_start' && cmd.simulation === false) {
      expect(event, `seed ${seed}: native listen_start outside a click`).toBe('click')
      expect(pre?.merchantScreen).toBe('VOICE_CHARGE')
      expect(['listen', 'again']).toContain(pre?.lensView.focusedRowId)
    }
    if (cmd.type === 'cancel') {
      expect(event, `seed ${seed}: cancel outside a click`).toBe('click')
      expect(pre?.merchantScreen).toBe('CANCEL_CONFIRM')
      expect(pre?.lensView.focusedRowId).toBe('cancel')
    }
  }
  return { prepares, confirms, voicePrepares }
}

describe('M8 voice accidental-order prevention (seeded property test)', () => {
  it('1000 walks with the kit flag: voice frames never prepare or confirm; only Prepare + Down + Send', () => {
    let prepares = 0
    let confirms = 0
    let voicePrepares = 0
    let mic = 0
    for (let seed = 1; seed <= 1000; seed += 1) {
      const { records, micStarts } = walk(seed, 80, true)
      const c = check(seed, records)
      prepares += c.prepares
      confirms += c.confirms
      voicePrepares += c.voicePrepares
      mic += micStarts
    }
    // Coverage: the walks really reach the voice -> hub -> card -> send path.
    console.info(`M8 walks: mic opens ${mic}, prepares ${prepares} (voice-filled ${voicePrepares}), confirms ${confirms}`)
    expect(mic).toBeGreaterThan(500)
    expect(voicePrepares).toBeGreaterThan(100)
    expect(prepares).toBeGreaterThan(voicePrepares)
    expect(confirms).toBeGreaterThan(20)
  }, 120_000)

  it('500 walks without the kit flag: the mic never opens and no native listen_start is sent', () => {
    for (let seed = 5001; seed <= 5500; seed += 1) {
      const { records, micStarts } = walk(seed, 60, false)
      check(seed, records)
      expect(micStarts).toBe(0)
      expect(records.some(r => r.cmd.type === 'listen_start' && r.cmd.simulation === false)).toBe(false)
    }
  }, 120_000)

  it('M8B: 300 walks with voice_navigate capability and adversarial voice_navigate frames never prepare, confirm, cancel or discard an order draft', () => {
    const targets = ['HOME', 'TODAY', 'PENDING', 'HISTORY', 'CUSTOMERS', 'STATUS'] as const
    for (let seed = 9001; seed <= 9300; seed += 1) {
      const rnd = mulberry32(seed)
      const clock = new ManualClock()
      const backend = new VoiceBackend(rnd, clock)
      const records: Rec[] = []
      let ctx: { event: EventName; pre: MerchantAppState | null; downOnCard: boolean } | null = null
      let downOnCard = false
      const app = new MerchantApp({
        sendCommand: cmd => {
          const ok = backend.receive(cmd)
          if (ok) records.push({ cmd, event: ctx?.event ?? 'deliver', pre: ctx?.pre ?? null, downOnCard: ctx?.downOnCard ?? false })
          return ok
        },
        sendBinaryAudio: () => backend.connected,
        now: clock.now,
        scheduler: clock.scheduler,
        nativeVoiceGate: { verifiedFormatGate: true, liveBackendConfigured: true },
      })
      app.attachNativeAudioHooks({ startCapture() {}, stopCapture() {} })
      app.setConnecting()
      app.setAuthenticating()
      app.applySnapshot(
        {
          ...backend.snap(),
          capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order', 'voice_proposal', 'voice_navigate'],
          voice: { live_configured: true, stack: 'or-nova3', endpoint_ms: 500 },
        },
        true,
      )
      for (let step = 0; step < 50; step += 1) {
        const pre = app.getState()
        const r = rnd()
        if (r < 0.25) {
          ctx = { event: 'down', pre, downOnCard }
          if (pre.merchantScreen === 'CONFIRM_CHARGE') downOnCard = true
          app.handleScroll(1)
          ctx = null
        } else if (r < 0.45) {
          ctx = { event: 'up', pre, downOnCard }
          app.handleScroll(-1)
          ctx = null
        } else if (r < 0.7) {
          ctx = { event: 'click', pre, downOnCard }
          app.handleTap()
          ctx = null
          if (app.getState().merchantScreen !== 'CONFIRM_CHARGE') downOnCard = false
        } else {
          // Adversarial or active voice_navigate frame: must NEVER emit any outbound command
          const countBefore = records.length
          const vid = backend.voiceId ?? `stale-${step}`
          const target = targets[Math.floor(rnd() * targets.length)]
          if (rnd() < 0.5 && backend.voiceId) {
            app.handleVoiceProcessing(processing(backend.voiceId))
          }
          app.handleVoiceNavigate({
            type: 'voice_navigate',
            voice_id: vid,
            transcript: 'navigate',
            target,
            simulation: rnd() < 0.3,
          })
          expect(records.length, `seed ${seed} step ${step}: voice_navigate emitted a command`).toBe(countBefore)
        }
        while (backend.outbox.length > 0) {
          const next = backend.outbox.shift()!
          next(app)
          if (app.getState().merchantScreen !== 'CONFIRM_CHARGE') downOnCard = false
        }
      }
      check(seed, records)
      app.dispose()
    }
  }, 120_000)
})

