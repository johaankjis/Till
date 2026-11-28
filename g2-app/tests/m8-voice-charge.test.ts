/**
 * M8 VOICE_CHARGE (docs/58 + manager decisions, docs/59): state machine and lens text for every
 * sub-state (capable and pre-M8 backends), the merge rule (partial never erases), ambiguity
 * pick, refusals, stale/late frames, mic gates, the format check, double-tap, disconnect and
 * the hub handoff (voice never prepares or confirms).
 */
import { describe, expect, it } from 'vitest'
import { formatTranscriptLines, heardLine } from '../src/merchant-lens'
import { TAIL_GRACE_MS } from '../src/assistant-contract'
import { MIC_FORMAT_ERROR, classifyVoiceError } from '../src/merchant-nav'
import { VOICE_CHARGE_SUBSTATES, voiceChargeSubstate } from '../src/merchant-model'
import { parseServerMessage } from '../src/ws-client'
import { HANDLE_32, click, confirmFrame, down, focusOf, focusRow, open, screenOf, up } from './m7b-helpers'
import {
  CUSTOMER,
  bootVoice,
  createVoiceHarness,
  frame3200,
  listening,
  preM8Snapshot,
  processing,
  proposal,
  refusal,
  transcript,
  voiceSnapshot,
  type VoiceHarness,
} from './m8-helpers'
import { answerFrame, assistantSnapshot, clarifyFrame } from './m8c-helpers'

const lines = (h: VoiceHarness) => {
  const v = h.app.getState().lensView
  return { status: v.regions.status, primary: v.regions.primary.split('\n'), footer: v.regions.footer.split('\n') }
}
const sub = (h: VoiceHarness) => {
  const s = h.app.getState()
  return voiceChargeSubstate({ nav: s.nav, flow: s.flow, nativeAudioAttached: h.app.store.hasNativeAudioHooks() })
}
const sentTypes = (h: VoiceHarness) => h.sent.map(c => c.type)
const financial = (h: VoiceHarness) => h.sent.filter(c => c.type === 'prepare_charge' || c.type === 'confirm' || c.type === 'cancel')
const micStarts = (h: VoiceHarness) => h.mic.calls.filter(c => c.kind === 'start').length

function voiceHarness(snap = voiceSnapshot()): VoiceHarness {
  const h = createVoiceHarness()
  bootVoice(h, snap)
  return h
}

/** Home -> [Voice Charge] -> [Start Listening] -> server ACK. */
function listenOn(h: VoiceHarness, id: string): void {
  if (screenOf(h) !== 'VOICE_CHARGE') open(h, 'voice')
  click(h)
  h.app.handleVoiceListening(listening(id))
}

function finish(h: VoiceHarness, id: string, frame = proposal(id)): void {
  click(h) // [Stop Listening]
  h.app.handleVoiceProcessing(processing(id))
  h.app.handleVoiceProposal(frame)
}

describe('M8 VOICE_CHARGE entry and lens text per sub-state', () => {
  it('Home row 1 is [Ask Till] (M8C); the New Charge hub keeps exactly 4 rows', () => {
    const h = voiceHarness()
    expect(h.app.getState().lensView.rowIds).toEqual(['voice', 'new', 'queue', 'history', 'summary', 'status'])
    focusRow(h, 'voice')
    expect(lines(h).footer[0]).toBe('1/6 > [Ask Till]')
    open(h, 'new')
    expect(h.app.getState().lensView.rowIds).toEqual(['prepare', 'customer', 'amount', 'home'])
  })

  it('pre-M8 backend: Voice not configured, mic never opens, simulated run refused', () => {
    const h = voiceHarness(preM8Snapshot())
    open(h, 'voice')
    expect(sub(h)).toBe('NOT_CONFIGURED')
    expect(lines(h)).toEqual({
      status: 'ASK TILL | VOICE OFF',
      primary: ['Voice not configured', 'Backend has no voice form'],
      footer: ['1/2 > [+ New Charge]', 'Down: [< Home]'],
    })
    expect(h.app.startSimulatedVoice('Twelve gram to at Alex')).toEqual({ started: false, reason: 'Backend has no voice form' })
    click(h) // [+ New Charge]: the only actions are navigation
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    h.app.handleVoiceListening(listening('forged'))
    expect(micStarts(h)).toBe(0)
    expect(sentTypes(h)).not.toContain('listen_start')
  })

  it('capable backend without the kit flag / live voice / bridge: each says why, mic never opens', () => {
    const cases: Array<[string, () => VoiceHarness, string]> = [
      ['no kit flag', () => { const h = createVoiceHarness({ kitFlag: false }); bootVoice(h); return h }, 'Needs ?voice=sim kit flag'],
      ['live voice off', () => { const h = createVoiceHarness(); bootVoice(h, voiceSnapshot({ voice: { live_configured: false } })); return h }, 'Backend voice is offline'],
      ['no bridge', () => { const h = createVoiceHarness({ attachHooks: false }); bootVoice(h); return h }, 'No glasses mic bridge'],
    ]
    for (const [label, make, reason] of cases) {
      const h = make()
      open(h, 'voice')
      expect(sub(h), label).toBe('NOT_CONFIGURED')
      expect(lines(h).primary, label).toEqual(['Voice not configured', reason])
      click(h)
      expect(micStarts(h), label).toBe(0)
      expect(sentTypes(h), label).not.toContain('listen_start')
    }
  })

  it('READY -> STARTING -> LISTENING -> PROCESSING exact text; Click stops; no financial command', () => {
    const h = voiceHarness()
    open(h, 'voice')
    expect(sub(h)).toBe('READY')
    expect(lines(h)).toEqual({
      status: 'ASK TILL | READY',
      primary: ['Tap to speak a charge', 'Say customer and GRAM amt'],
      footer: ['1/3 > [Start Listening]', 'Down: [+ New Charge]'],
    })
    click(h)
    expect(h.sent.at(-1)).toMatchObject({ type: 'listen_start', simulation: false })
    expect(h.sent.at(-1)).not.toHaveProperty('simulation_text')
    expect(sub(h)).toBe('STARTING')
    expect(lines(h)).toEqual({
      status: 'ASK TILL | STARTING',
      primary: ['Opening microphone...', 'Wait for LISTENING prompt'],
      footer: ['1/2 > [Cancel Voice]', 'Down: [< Home]'],
    })
    expect(micStarts(h)).toBe(1) // M8C (E-3): the mic opens at Start; frames wait for the ACK
    h.app.handleVoiceListening(listening('v1'))
    expect(micStarts(h)).toBe(1)
    expect(lines(h)).toEqual({
      status: '* ASK TILL | LISTENING',
      primary: ['Speak customer and amount', 'Example: Johaan 0.3 grams'],
      // M8C (docs/68, docs/70): no client silence detector; the backend endpoint is stated.
      footer: ['1/2 > [Stop Listening]', 'Stops after 0.7s quiet'],
    })
    expect(h.app.getState().lensView.screen).toBe('LISTENING')
    expect(h.app.getState().lensView.cadenceHint).toBe('transcript')
    h.app.handleVoiceTranscript(transcript('v1', 'charge johaan zero point three grams'))
    expect(lines(h).primary).toEqual(['charge johaan zero point', 'three grams'])
    expect(lines(h).status).toBe('* ASK TILL | LISTENING')
    click(h)
    // M8C (E-4): PROCESSING at once; the mic keeps forwarding for the tail grace, then closes.
    expect(sub(h)).toBe('PROCESSING')
    expect(h.sent.at(-1)).not.toEqual({ type: 'listen_stop' })
    h.clock.advance(TAIL_GRACE_MS)
    expect(h.sent.at(-1)).toEqual({ type: 'listen_stop' })
    expect(h.mic.calls.at(-1)).toEqual({ kind: 'stop', arg: 'tap' })
    expect(sub(h)).toBe('PROCESSING')
    expect(lines(h)).toEqual({
      status: 'ASK TILL | THINKING',
      // M10 (docs/77 §5.2): the heard tail plus the mic-closed line, always visible.
      primary: ['Heard: ...point three grams', 'Mic closed | thinking...'],
      footer: ['1/2 > [Cancel Voice]', 'Down: [< Home]'],
    })
    expect(financial(h)).toEqual([])
  })

  it('PROPOSAL_COMPLETE text, then Use fills the hub (focus Prepare) and sends nothing', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    finish(h, 'v1', proposal('v1', { transcript: 'charge johaan 0.3', customer: CUSTOMER('johaan_jis'), amount_nano: '300000000' }))
    expect(sub(h)).toBe('PROPOSAL_COMPLETE')
    expect(lines(h)).toEqual({
      status: 'ASK TILL | SET BOTH',
      primary: ['@johaan_jis', '0.3 GRAM'],
      footer: ['1/3 > [Use in New Charge ->]', 'Heard: charge johaan 0.3'],
    })
    expect(h.app.getState().lensView.styles.variant).not.toBe('confirm-card')
    const before = h.sent.length
    click(h)
    expect(h.sent.length).toBe(before)
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(focusOf(h)).toBe('prepare')
    expect(h.app.getState().nav.selection).toEqual({ customer: { customerId: 1005, username: 'johaan_jis' }, amountNano: '300000000' })
    expect(lines(h)).toEqual({
      status: 'NEW CHARGE | VOICE FILLED',
      primary: ['@johaan_jis', '0.3 GRAM'],
      footer: ['1/4 > [Prepare Draft ->]', 'Voice: tap Prepare to check'],
    })
    // Explicit Prepare -> card (Discard focused) -> Down -> Send is the only order path.
    click(h)
    expect(h.sent.at(-1)).toEqual({ type: 'prepare_charge', customer_id: 1005, amount_nano: '300000000' })
    h.app.handleConfirmDraft(confirmFrame('d1', { customer: 'johaan_jis', amount_nano: '300000000' }))
    expect(screenOf(h)).toBe('CONFIRM_CHARGE')
    expect(focusOf(h)).toBe('discard')
    expect(h.sent.some(c => c.type === 'confirm')).toBe(false)
    down(h)
    click(h)
    expect(h.sent.at(-1)).toEqual({ type: 'confirm', draft_id: 'd1' })
  })

  it('every sub-state is reachable and within budget', () => {
    const seen = new Set<string>()
    const record = (h: VoiceHarness) => {
      seen.add(sub(h))
      expect(h.app.getState().lensView.budgetViolations).toEqual([])
    }
    let h = voiceHarness(preM8Snapshot())
    open(h, 'voice')
    record(h)
    h = voiceHarness()
    open(h, 'voice')
    record(h)
    click(h)
    record(h)
    h.app.handleVoiceListening(listening('a'))
    record(h)
    click(h)
    record(h)
    h.app.handleVoiceProposal(proposal('a', { customer: CUSTOMER('bob'), amount_nano: '1000000000' }))
    record(h)
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('b'))
    finish(h, 'b', proposal('b', { candidates: [CUSTOMER('maria_santos'), CUSTOMER('maria_coffee_roasters')] }))
    record(h)
    h = voiceHarness()
    listenOn(h, 'c')
    finish(h, 'c', proposal('c', { amount_nano: '300000000' }))
    record(h)
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('d'))
    finish(h, 'd', refusal('d', 'Only GRAM charges are supported', 'five dollars'))
    record(h)
    focusRow(h, 'again')
    click(h)
    h.app.handleServerError({ type: 'error', stage: 'voice', message: 'Voice unavailable or invalid audio; use offline voice simulation' })
    record(h)
    // M8C: the two assistant result sub-states (ANSWER, CLARIFY) need the `assistant`
    // capability; they are covered with an assistant-capable snapshot here so the union
    // still equals the full VOICE_CHARGE_SUBSTATES list.
    h = voiceHarness(assistantSnapshot())
    listenOn(h, 'e')
    click(h) // [Stop Listening]
    h.app.handleVoiceProcessing(processing('e'))
    h.app.handleAssistantAnswer(answerFrame('e', { title: 'TODAY', lines: ['3 sales', '4.5 GRAM'] }))
    record(h)
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('f'))
    h.app.handleAssistantClarify(
      clarifyFrame('f', { reason: 'UNKNOWN_CUSTOMER', question: 'Who did you mean?', candidates: [CUSTOMER('alex')] }),
    )
    record(h)
    expect([...seen].sort()).toEqual([...VOICE_CHARGE_SUBSTATES].sort())
  })
})

describe('M8 merge rule: stated fields overwrite, unstated fields keep the current value', () => {
  it('amount-only result keeps the hub customer (never erased) and shows it as kept', () => {
    const h = voiceHarness()
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1002') // @bob
    open(h, 'home')
    listenOn(h, 'v1')
    finish(h, 'v1', proposal('v1', { transcript: 'make it three grams', amount_nano: '3000000000' }))
    expect(sub(h)).toBe('PROPOSAL_COMPLETE')
    expect(lines(h).status).toBe('ASK TILL | SET AMOUNT')
    expect(lines(h).primary).toEqual(['@bob', '3 GRAM'])
    click(h)
    expect(h.app.getState().nav.selection).toEqual({ customer: { customerId: 1002, username: 'bob' }, amountNano: '3000000000' })
    expect(focusOf(h)).toBe('prepare')
  })

  it('customer-only result keeps the hub amount ("(kept)"), not "Amount: not heard"', () => {
    const h = voiceHarness()
    open(h, 'new')
    open(h, 'amount')
    open(h, 'preset:5000000000')
    open(h, 'home')
    listenOn(h, 'v1')
    finish(h, 'v1', proposal('v1', { transcript: 'charge johaan', customer: CUSTOMER('johaan_jis') }))
    expect(lines(h).status).toBe('ASK TILL | SET CUSTOMER')
    expect(lines(h).primary).toEqual(['@johaan_jis', '5 GRAM (kept)'])
    click(h)
    expect(h.app.getState().nav.selection).toEqual({ customer: { customerId: 1005, username: 'johaan_jis' }, amountNano: '5000000000' })
  })

  it('"Customer: not heard" only when no current customer exists; Use focuses [Customer]', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    finish(h, 'v1', proposal('v1', { transcript: 'three grams', amount_nano: '3000000000' }))
    expect(sub(h)).toBe('PROPOSAL_PARTIAL')
    expect(lines(h)).toEqual({
      status: 'ASK TILL | NO CUSTOMER',
      primary: ['Customer: not heard', '3 GRAM'],
      footer: ['1/3 > [Use in New Charge ->]', 'Heard: three grams'],
    })
    click(h)
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(focusOf(h)).toBe('customer')
    expect(lines(h).status).toBe('NEW CHARGE | PICK CUSTOMER')
    expect(lines(h).primary).toEqual(['Customer: not heard', '3 GRAM'])
    expect(financial(h)).toEqual([])
  })

  it('Speak Again: the new utterance overwrites only what it states and the screen shows the change', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    finish(h, 'v1', proposal('v1', { customer: CUSTOMER('johaan_jis'), amount_nano: '300000000' }))
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('v2'))
    finish(h, 'v2', proposal('v2', { transcript: 'make it one gram', amount_nano: '1000000000' }))
    expect(lines(h)).toEqual({
      status: 'ASK TILL | NEW AMOUNT',
      primary: ['@johaan_jis', '1 GRAM'],
      footer: ['1/3 > [Use in New Charge ->]', 'Changed: 0.3 -> 1 GRAM'],
    })
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('v3'))
    finish(h, 'v3', proposal('v3', { transcript: 'for bob', customer: CUSTOMER('bob') }))
    expect(lines(h).status).toBe('ASK TILL | NEW CUSTOMER')
    expect(lines(h).primary).toEqual(['@bob', '1 GRAM'])
    expect(lines(h).footer[1]).toBe('Changed from @johaan_jis')
    click(h)
    expect(h.app.getState().nav.selection).toEqual({ customer: { customerId: 1002, username: 'bob' }, amountNano: '1000000000' })
  })

  it('a refused correction keeps the prior proposal ([Back to Proposal]) and the hub unchanged', () => {
    const h = voiceHarness()
    const hubBefore = h.app.getState().nav.selection
    listenOn(h, 'v1')
    finish(h, 'v1', proposal('v1', { customer: CUSTOMER('johaan_jis'), amount_nano: '300000000' }))
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('v2'))
    finish(h, 'v2', refusal('v2', 'Amount exceeds the voice charge limit', 'make it 25 grams'))
    expect(sub(h)).toBe('REFUSED')
    expect(h.app.getState().lensView.rowIds).toEqual(['again', 'previous', 'new', 'home'])
    expect(h.app.getState().nav.selection).toEqual(hubBefore)
    open(h, 'previous')
    expect(sub(h)).toBe('PROPOSAL_COMPLETE')
    expect(lines(h).primary).toEqual(['@johaan_jis', '0.3 GRAM'])
    // Speak Again from the refusal still merges onto the prior proposal.
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('v3'))
    finish(h, 'v3', proposal('v3', { amount_nano: '2000000000' }))
    expect(lines(h).primary).toEqual(['@johaan_jis', '2 GRAM'])
  })
})

describe('M8 ambiguity and refusals', () => {
  it('ambiguity lists candidates (customer-select layout), a pick goes to the hub with the heard amount', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    finish(
      h,
      'v1',
      proposal('v1', {
        transcript: 'charge maria one and a half grams',
        amount_nano: '1500000000',
        candidates: [CUSTOMER('maria_coffee_roasters'), CUSTOMER('maria_santos')],
        message: 'Several customers match; pick one',
      }),
    )
    expect(lines(h)).toEqual({
      status: 'ASK TILL | CHECK (1/4) 1.5G',
      primary: ['> @maria_coffee_roasters', '  @maria_santos'],
      footer: ['1/4 > [Use Customer ->]', 'Amount: 1.5 GRAM'],
    })
    down(h)
    const before = h.sent.length
    click(h)
    expect(h.sent.length).toBe(before)
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(focusOf(h)).toBe('prepare')
    expect(h.app.getState().nav.selection).toEqual({ customer: { customerId: 1006, username: 'maria_santos' }, amountNano: '1500000000' })
  })

  it('a 32-char candidate keeps the one-character focus marker (never clipped)', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    finish(h, 'v1', proposal('v1', { candidates: [CUSTOMER('alex'), CUSTOMER(HANDLE_32)] }))
    down(h)
    expect(lines(h).primary).toEqual([`>@${HANDLE_32}`, '  [Speak Again]'])
    expect(lines(h).primary[0]).toHaveLength(34)
    expect(lines(h).status).toBe('ASK TILL | CHECK (2/4) 0.5G')
    expect(lines(h).footer[1]).toBe('Amount: 0.5 GRAM') // the hub amount is kept, not erased
    expect(h.app.getState().lensView.budgetViolations).toEqual([])
  })

  it('refusals leave the hub unchanged and show seller-safe copy', () => {
    const cases: Array<[string, string, string, string]> = [
      ['Only GRAM charges are supported', 'charge bob five dollars', 'ASK TILL | REFUSED CURRENCY', 'Only GRAM charges supported'],
      ["Customer is not one of this seller's customers", 'charge carol one gram', 'ASK TILL | REFUSED CUSTOMER', 'Customer not in roster'],
      ['Amount exceeds the voice charge limit', '25 grams to bob', 'ASK TILL | REFUSED', 'Amount over 20 GRAM limit'],
      ['Amount must be greater than zero', 'zero grams to bob', 'ASK TILL | REFUSED AMOUNT', 'Amount must be over 0 GRAM'],
      ['Only voice charges are supported here', 'cancel the last order', 'ASK TILL | REFUSED COMMAND', 'Voice only fills charges'],
      ['Could not understand the charge', 'send it', 'ASK TILL | REFUSED UNCLEAR', 'Could not resolve charge'],
    ]
    for (const [message, said, status, line] of cases) {
      const h = voiceHarness()
      open(h, 'new')
      open(h, 'customer')
      open(h, 'customer:1001')
      open(h, 'home')
      const hubBefore = h.app.getState().nav.selection
      listenOn(h, 'v1')
      finish(h, 'v1', refusal('v1', message, said))
      expect(lines(h).status, message).toBe(status)
      expect(lines(h).primary[0], message).toBe(line)
      expect(lines(h).primary[1], message).toBe(heardLine(said))
      expect(lines(h).primary[1].length).toBeLessThanOrEqual(28)
      expect(focusOf(h)).toBe('again')
      open(h, 'new')
      expect(h.app.getState().nav.selection, message).toEqual(hubBefore)
      expect(h.app.getState().nav.voiceFilled).toBeNull()
      expect(financial(h), message).toEqual([])
    }
  })

  it('the client re-validates: unknown customer, >20 GRAM or >5 candidates become refusals', () => {
    const bad = [
      proposal('v1', { customer: { customer_id: 9999, username: 'attacker' }, amount_nano: '100000000' }),
      proposal('v1', { customer: { customer_id: 1001, username: 'not_alex' } }),
      proposal('v1', { amount_nano: '20000000001' }),
      proposal('v1', { amount_nano: '0' }),
      proposal('v1', { candidates: ROSTER_ALL() }),
      proposal('v1', { customer: CUSTOMER('alex'), candidates: [CUSTOMER('bob')] }),
    ]
    for (const frame of bad) {
      const h = voiceHarness()
      const hubBefore = h.app.getState().nav.selection
      listenOn(h, 'v1')
      finish(h, 'v1', frame)
      expect(sub(h), JSON.stringify(frame)).toBe('REFUSED')
      expect(h.app.getState().nav.selection).toEqual(hubBefore)
    }
  })
})

function ROSTER_ALL() {
  return ['alex', 'bob', 'maria_coffee_roasters', 'johaan_jis', 'maria_santos', HANDLE_32].map(CUSTOMER)
}

describe('M8 stale, late and unsolicited voice frames', () => {
  it('frames for another voice_id, after Cancel, after Back Home or after double-tap are ignored', () => {
    const scenarios: Array<[string, (h: VoiceHarness) => void]> = [
      ['stale id', h => h.app.handleVoiceProposal(proposal('OLD', { customer: CUSTOMER('bob'), amount_nano: '1000000000' }))],
      ['after cancel', h => { focusRow(h, 'cancel'); click(h) }],
      ['after home', h => { click(h); h.app.handleVoiceProcessing(processing('v1')); focusRow(h, 'home'); click(h) }],
      ['after double tap', h => h.app.handleDoubleTapExit()],
    ]
    for (const [label, act] of scenarios) {
      const h = voiceHarness()
      const hubBefore = h.app.getState().nav.selection
      listenOn(h, 'v1')
      act(h)
      if (label === 'stale id') {
        expect(sub(h)).toBe('LISTENING')
        expect(h.app.getState().nav.voice.proposal).toBeNull()
        expect(financial(h)).toEqual([])
        continue
      }
      const late = proposal('v1', { customer: CUSTOMER('bob'), amount_nano: '1000000000', transcript: 'send it' })
      h.app.handleVoiceProposal(late)
      h.app.handleVoiceTranscript(transcript('v1', 'yes send the request', true))
      h.app.handleConfirmDraft(confirmFrame('voice-draft', { voice_id: 'v1' }))
      expect(h.app.getState().nav.voice.proposal, label).toBeNull()
      expect(h.app.getState().nav.selection, label).toEqual(hubBefore)
      expect(financial(h), label).toEqual([])
      expect(screenOf(h), label).not.toBe('CONFIRM_CHARGE')
    }
  })

  it('a voice-scoped confirm frame (pre-M8 server behaviour) is never shown as a card', () => {
    const h = voiceHarness(preM8Snapshot())
    open(h, 'new')
    h.app.handleConfirmDraft(confirmFrame('v-draft', { voice_id: 'x' }))
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(sentTypes(h)).toContain('discard_draft')
  })

  it('voice_metrics after the proposal are still accepted for the companion (same voice_id)', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    finish(h, 'v1', proposal('v1', { customer: CUSTOMER('bob'), amount_nano: '1000000000' }))
    h.app.handleVoiceMetrics({ type: 'voice_metrics', voice_id: 'v1', simulation: false, metrics: { parse_ms: 12 } })
    expect(h.app.getState().flow.lastVoiceMetrics?.voiceId).toBe('v1')
  })
})

describe('M8 mic gates, format check, double-tap, disconnect and watcher', () => {
  it('startCapture (audioControl(true)) is never called unless every gate holds', () => {
    const combos: Array<{ kit: boolean; cap: boolean; live: boolean; hooks: boolean }> = []
    for (const kit of [false, true]) for (const cap of [false, true]) for (const live of [false, true]) for (const hooks of [false, true]) combos.push({ kit, cap, live, hooks })
    for (const c of combos) {
      const h = createVoiceHarness({ kitFlag: c.kit, attachHooks: c.hooks })
      bootVoice(h, c.cap ? voiceSnapshot({ voice: { live_configured: c.live } }) : preM8Snapshot({ voice: { live_configured: c.live } }))
      open(h, 'voice')
      click(h)
      h.app.handleVoiceListening(listening('v1'))
      const all = c.kit && c.cap && c.live && c.hooks
      expect(micStarts(h), JSON.stringify(c)).toBe(all ? 1 : 0)
      expect(sentTypes(h).includes('listen_start'), JSON.stringify(c)).toBe(all)
    }
  })

  it('a server simulation ACK to a native start is refused (the mic opened at Start is closed)', () => {
    const h = voiceHarness()
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v1', true))
    expect(micStarts(h)).toBe(1)
    expect(h.mic.calls.at(-1)?.kind).toBe('stop')
    expect(sub(h)).toBe('VOICE_ERROR')
    expect(sentTypes(h)).toContain('discard_draft')
  })

  it('format check: first frames must be 3200 B even s16le; otherwise the mic stops with "Mic format error"', () => {
    const bad = [new Uint8Array(0), new Uint8Array(3201), new Uint8Array(6400), new Uint8Array(1600)]
    for (const pcm of bad) {
      const h = voiceHarness()
      listenOn(h, 'v1')
      const result = h.app.sendVoiceAudioFrame(pcm, { source: 'native' })
      expect(result.rejectedReason).toBe(MIC_FORMAT_ERROR)
      expect(h.mic.calls.at(-1)?.kind).toBe('stop')
      expect(h.audio).toHaveLength(0)
      expect(sentTypes(h)).toContain('discard_draft')
      expect(sentTypes(h)).not.toContain('listen_stop')
      expect(sub(h)).toBe('VOICE_ERROR')
      expect(lines(h).status).toBe('! ASK TILL | MIC FORMAT')
      expect(lines(h).primary[0]).toBe('Mic format error')
      expect(focusOf(h)).toBe('new')
    }
    // Correct frames pass; after the check window an odd frame still stops capture.
    const h = voiceHarness()
    listenOn(h, 'v1')
    for (let i = 0; i < 5; i += 1) expect(h.app.sendVoiceAudioFrame(frame3200(), { source: 'native' }).sentBytes).toBe(3200)
    expect(h.app.sendVoiceAudioFrame(new Uint8Array(6400), { source: 'native' }).sentBytes).toBe(6400)
    expect(h.app.sendVoiceAudioFrame(new Uint8Array(3199), { source: 'native' }).rejectedReason).toBe(MIC_FORMAT_ERROR)
    expect(sub(h)).toBe('VOICE_ERROR')
  })

  it('M8C: silence never stops the client; the server endpointer\'s processing closes the mic', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    h.app.sendVoiceAudioFrame(frame3200(true), { source: 'native' })
    for (let i = 0; i < 30; i += 1) h.app.sendVoiceAudioFrame(frame3200(), { source: 'native' })
    expect(sentTypes(h)).not.toContain('listen_stop')
    expect(h.mic.calls.at(-1)?.kind).toBe('start')
    h.app.handleVoiceProcessing(processing('v1'))
    expect(h.mic.calls.at(-1)).toEqual({ kind: 'stop', arg: 'processing' })
    expect(sub(h)).toBe('PROCESSING')
  })

  it('the 30 s cap stops capture', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    h.clock.advance(30_000)
    expect(h.sent.at(-1)).toEqual({ type: 'listen_stop' })
    expect(sub(h)).toBe('PROCESSING')
  })

  it('double-tap from every voice sub-state closes the mic first, discards, never navigates or sends a financial command', () => {
    const steps: Array<(h: VoiceHarness) => void> = [
      h => open(h, 'voice'),
      h => { open(h, 'voice'); click(h) },
      h => listenOn(h, 'v1'),
      h => { listenOn(h, 'v1'); click(h) },
      h => { listenOn(h, 'v1'); finish(h, 'v1', proposal('v1', { customer: CUSTOMER('bob'), amount_nano: '1000000000' })) },
      h => { listenOn(h, 'v1'); finish(h, 'v1', refusal('v1', 'Could not understand the charge', 'send it')) },
    ]
    for (const step of steps) {
      const h = voiceHarness()
      step(h)
      const wasListening = h.app.getState().flow.voice?.phase === 'listening'
      const route = h.app.getState().nav.route
      h.app.handleDoubleTapExit()
      if (wasListening) expect(h.mic.calls.at(-1)).toEqual({ kind: 'stop', arg: 'double_tap_exit' })
      expect(h.app.getState().flow.voice).toBeNull()
      expect(h.app.getState().nav.voice.phase).toBe('IDLE')
      expect(h.app.getState().nav.route).toBe(route)
      expect(financial(h)).toEqual([])
    }
  })

  it('disconnect while listening closes the mic; after reconnect the screen is READY with a notice', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    h.connected = false
    h.app.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 })
    expect(h.mic.calls.at(-1)).toEqual({ kind: 'stop', arg: 'disconnected' })
    expect(screenOf(h)).toBe('GUARD_OFFLINE')
    bootVoice(h)
    expect(screenOf(h)).toBe('VOICE_CHARGE')
    expect(sub(h)).toBe('READY')
    expect(lines(h).footer[1]).toBe('Disconnected: speak again')
    h.app.handleVoiceProposal(proposal('v1', { customer: CUSTOMER('bob'), amount_nano: '1000000000' }))
    expect(sub(h)).toBe('READY')
  })

  it('watcher unhealthy while listening stops capture and shows Charges paused', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    h.app.applySnapshot(voiceSnapshot({ watcher: { status: 'catching_up', last_checked_at: null } }), false)
    expect(h.mic.calls.at(-1)?.kind).toBe('stop')
    expect(sub(h)).toBe('VOICE_ERROR')
    expect(lines(h).primary[0]).toBe('Charges paused: watcher')
    expect(focusOf(h)).toBe('new')
  })

  it('provider failures are seller-safe and leave the hub unchanged', () => {
    const msgs = ['Charge parser timed out', 'Charge parser unavailable', 'No speech recognized', 'Voice spend limit reached']
    for (const message of msgs) {
      const h = voiceHarness()
      const hubBefore = h.app.getState().nav.selection
      listenOn(h, 'v1')
      click(h)
      h.app.handleServerError({ type: 'error', stage: 'voice', voice_id: 'v1', message })
      expect(sub(h)).toBe('VOICE_ERROR')
      const text = h.app.getState().lensView.combinedText
      expect(text).not.toMatch(/deepgram|anthropic|claude|401|429|500|sk-/i)
      expect(h.app.getState().nav.selection).toEqual(hubBefore)
    }
    expect(classifyVoiceError('Mic format error')).toBe('format')
    expect(classifyVoiceError('G2 microphone failed to open')).toBe('mic')
    expect(classifyVoiceError('Voice spend limit reached')).toBe('limit')
  })

  it('long press and menu stay gated off by default on VOICE_CHARGE', () => {
    const h = voiceHarness()
    listenOn(h, 'v1')
    expect(h.app.getState().nav.voice.phase).toBe('ACTIVE')
    h.app.handleMenuItem(2)
    expect(screenOf(h)).toBe('VOICE_CHARGE') // menu jumps are blocked on VOICE_CHARGE
  })
})

describe('M8 simulated run (companion ?preview=1 only)', () => {
  it('runs end to end without a mic or keys; results are labelled SIM; the glasses cannot start one', () => {
    const h = createVoiceHarness({ kitFlag: false, attachHooks: false })
    bootVoice(h)
    open(h, 'voice')
    expect(sub(h)).toBe('NOT_CONFIGURED')
    expect(h.app.getState().lensView.rowIds).not.toContain('listen')
    const r = h.app.startSimulatedVoice('Twelve gram to at Alex')
    expect(r.started).toBe(true)
    expect(h.sent.at(-1)).toMatchObject({ type: 'listen_start', simulation: true, simulation_text: 'Twelve gram to at Alex' })
    expect(lines(h).status).toBe('ASK TILL | SIM STARTING')
    h.app.handleVoiceListening(listening('s1', true))
    expect(h.mic.calls).toEqual([])
    expect(lines(h).status).toBe('* ASK TILL | SIM LISTENING')
    click(h)
    h.app.handleVoiceProcessing(processing('s1'))
    h.app.handleVoiceProposal(proposal('s1', { customer: CUSTOMER('alex'), amount_nano: '12000000000', simulation: true, transcript: 'Twelve gram to at Alex' }))
    expect(lines(h).status).toBe('ASK TILL | SIM SET BOTH')
    expect(h.app.getState().lensView.rowIds).toEqual(['use', 'home']) // no glasses Speak Again for SIM
    click(h)
    expect(lines(h).status).toBe('NEW CHARGE | SIM VOICE')
    expect(financial(h)).toEqual([])
  })

  it('is refused off Home / hub / voice screens and while a run is active', () => {
    const h = voiceHarness()
    open(h, 'history')
    expect(h.app.startSimulatedVoice('x').started).toBe(false)
    open(h, 'home')
    expect(h.app.startSimulatedVoice('Twelve gram to at Alex').started).toBe(true)
    expect(h.app.startSimulatedVoice('again').reason).toBe('Voice already active')
  })
})

describe('M8 transcript windows and ws parsing', () => {
  it('formatTranscriptLines keeps <= 28 chars and the last character visible for any length', () => {
    const words = ['charge', 'johaan', 'zero', 'point', 'three', 'no', HANDLE_32, 'grams', 'x'.repeat(40), 'ok']
    let seed = 7
    const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648)
    for (let i = 0; i < 2000; i += 1) {
      const n = Math.floor(rnd() * 40)
      const text = Array.from({ length: n }, () => words[Math.floor(rnd() * words.length)]).join(rnd() < 0.2 ? '  ' : ' ')
      const [a, b] = formatTranscriptLines(text, ['A', 'B'], 'C')
      expect(a.length).toBeLessThanOrEqual(28)
      expect(b.length).toBeLessThanOrEqual(28)
      const clean = text.replace(/\s+/g, ' ').trim()
      if (clean.length > 0 && clean.length > 28) expect(`${a} ${b}`.endsWith(clean.slice(-1))).toBe(true)
      const heard = heardLine(text)
      if (heard !== null) expect(heard.length).toBeLessThanOrEqual(28)
    }
    expect(formatTranscriptLines('half a gram to bob no wait sorry make that seven tenths of a gram now', ['', ''], '')).toEqual([
      '...no wait sorry make that',
      'seven tenths of a gram now',
    ])
  })

  it('parses voice_proposal frames and rejects malformed ones', () => {
    const ok = parseServerMessage(JSON.stringify(proposal('v1', { customer: CUSTOMER('bob'), amount_nano: '1000000000' })))
    expect(ok).toMatchObject({ type: 'voice_proposal', voice_id: 'v1', customer: { customer_id: 1002, username: 'bob' } })
    const bad = [
      { ...proposal('v1'), voice_id: '' },
      { ...proposal('v1'), amount_nano: '1.5' },
      { ...proposal('v1'), customer: { customer_id: '1', username: 'bob' } },
      { ...proposal('v1'), candidates: 'bob' },
      { ...proposal('v1'), simulation: 'no' },
      { ...proposal('v1'), message: 5 },
    ]
    for (const frame of bad) expect(parseServerMessage(JSON.stringify(frame))).toBeNull()
  })
})

void up
