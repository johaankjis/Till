/**
 * M8 VOICE_CHARGE renderer dump: drives the REAL MerchantApp + lens formatter through every
 * voice sub-state and prints the three lens regions (exactly what the native containers and the
 * companion mirror receive). Always asserts zero budget violations; prints only with
 * `TILL_DUMP_VOICE=1` (command in docs/59).
 */
import { describe, expect, it } from 'vitest'
import { renderCompanionMirror } from '../src/companion-mirror'
import { HANDLE_32, click, down, focusRow, open } from './m7b-helpers'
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
  type VoiceHarness,
} from './m8-helpers'

const LONG =
  'charge half a gram to bob no wait sorry make that seven tenths of a gram for johaan please thanks'

function frame(title: string, h: VoiceHarness): string {
  const view = h.app.getState().lensView
  const box = (text: string): string[] => text.split('\n').map(line => `| ${line.padEnd(34)} | (${line.length})`)
  const out = [
    `=== ${title} [${view.merchantScreen} / focus=${view.focusedRowId} / rows=${view.rowIds.join(',')}]`,
    '+------------------------------------+',
    ...box(view.regions.status),
    '+------------------------------------+',
    ...box(view.regions.primary),
    '+------------------------------------+',
    ...box(view.regions.footer),
    '+------------------------------------+',
    `violations: ${view.budgetViolations.length === 0 ? 'none' : view.budgetViolations.join('; ')}`,
  ]
  // Companion parity: the mirror renders the identical three region strings.
  const el = () => ({ textContent: '', classList: { toggle: () => true } }) as unknown as HTMLElement
  const mirror = { status: el(), primary: el(), footer: el() }
  renderCompanionMirror(mirror, view, { fallbackActive: false })
  expect([mirror.status.textContent, mirror.primary.textContent, mirror.footer.textContent]).toEqual([
    view.regions.status,
    view.regions.primary,
    view.regions.footer,
  ])
  expect(view.budgetViolations).toEqual([])
  return out.join('\n')
}

function voiceScreen(h: VoiceHarness): void {
  open(h, 'voice')
}

function run(h: VoiceHarness, id: string): void {
  click(h) // [Start Listening] / [Speak Again]
  h.app.handleVoiceListening(listening(id))
}

describe('M8 VOICE_CHARGE renderer dump', () => {
  it('renders every voice state within budget (companion identical)', () => {
    const frames: string[] = []

    // NOT CONFIGURED: pre-M8 backend (no voice_proposal capability).
    let h = createVoiceHarness()
    bootVoice(h, preM8Snapshot())
    voiceScreen(h)
    frames.push(frame('NOT_CONFIGURED (pre-M8 backend)', h))

    // NOT CONFIGURED: capable backend, no ?voice=sim kit flag.
    h = createVoiceHarness({ kitFlag: false })
    bootVoice(h)
    voiceScreen(h)
    frames.push(frame('NOT_CONFIGURED (no ?voice=sim flag)', h))

    // READY, STARTING, LISTENING (empty, short, long tail), PROCESSING.
    h = createVoiceHarness()
    bootVoice(h)
    voiceScreen(h)
    frames.push(frame('READY', h))
    click(h)
    frames.push(frame('STARTING', h))
    h.app.handleVoiceListening(listening('v1'))
    frames.push(frame('LISTENING (no transcript yet)', h))
    h.app.handleVoiceTranscript(transcript('v1', 'charge johaan 0.3'))
    frames.push(frame('LISTENING (short partial)', h))
    h.app.handleVoiceTranscript(transcript('v1', LONG))
    frames.push(frame('LISTENING (long transcript tail)', h))
    h.app.sendVoiceAudioFrame(frame3200(true), { source: 'native' })
    click(h) // [Stop Listening]
    h.app.handleVoiceProcessing(processing('v1'))
    frames.push(frame('PROCESSING', h))

    // PROPOSAL_COMPLETE
    h.app.handleVoiceProposal(
      proposal('v1', { transcript: LONG, customer: CUSTOMER('johaan_jis'), amount_nano: '700000000' }),
    )
    frames.push(frame('PROPOSAL_COMPLETE', h))
    down(h)
    frames.push(frame('PROPOSAL_COMPLETE (focus Speak Again)', h))
    up(h)

    // Hub after Use
    click(h)
    frames.push(frame('NEW_CHARGE_HUB after Use (both filled)', h))

    // 32-char handle proposal + 9-decimal amount
    h = createVoiceHarness()
    bootVoice(h)
    voiceScreen(h)
    run(h, 'v2')
    click(h)
    h.app.handleVoiceProcessing(processing('v2'))
    h.app.handleVoiceProposal(
      proposal('v2', {
        transcript: 'charge merchant vip 19.999999999',
        customer: CUSTOMER(HANDLE_32),
        amount_nano: '19999999999',
      }),
    )
    frames.push(frame('PROPOSAL_COMPLETE (32-char handle)', h))

    // PARTIAL: amount only on a hub with no customer -> "Customer: not heard"
    h = createVoiceHarness()
    bootVoice(h)
    voiceScreen(h)
    run(h, 'v3')
    click(h)
    h.app.handleVoiceProposal(proposal('v3', { transcript: 'charge three grams', amount_nano: '3000000000' }))
    frames.push(frame('PROPOSAL_PARTIAL (amount heard, no customer)', h))
    click(h)
    frames.push(frame('NEW_CHARGE_HUB after Use (partial: pick customer)', h))

    // PARTIAL merge: customer only, hub already 0.5 GRAM -> amount kept
    h = createVoiceHarness()
    bootVoice(h)
    voiceScreen(h)
    run(h, 'v4')
    click(h)
    h.app.handleVoiceProposal(proposal('v4', { transcript: 'charge johaan', customer: CUSTOMER('johaan_jis') }))
    frames.push(frame('PROPOSAL (customer stated, hub amount kept)', h))

    // Speak Again correction: amount only -> customer kept from prior proposal
    focusRow(h, 'again')
    run(h, 'v5')
    click(h)
    h.app.handleVoiceProposal(proposal('v5', { transcript: 'make it one gram', amount_nano: '1000000000' }))
    frames.push(frame('PROPOSAL after Speak Again (amount changed)', h))

    // AMBIGUITY (2 candidates + amount) and 32-char candidate focused
    h = createVoiceHarness()
    bootVoice(h)
    voiceScreen(h)
    run(h, 'v6')
    click(h)
    h.app.handleVoiceProposal(
      proposal('v6', {
        transcript: 'charge maria one and a half grams',
        amount_nano: '1500000000',
        candidates: [CUSTOMER('maria_coffee_roasters'), CUSTOMER('maria_santos'), CUSTOMER(HANDLE_32)],
        message: 'Several customers match; pick one',
      }),
    )
    frames.push(frame('AMBIGUITY (focus first candidate)', h))
    down(h)
    down(h)
    frames.push(frame('AMBIGUITY (32-char candidate focused)', h))
    up(h)
    click(h)
    frames.push(frame('NEW_CHARGE_HUB after candidate pick', h))

    // REFUSED: currency, "send it"
    h = createVoiceHarness()
    bootVoice(h)
    voiceScreen(h)
    run(h, 'v7')
    click(h)
    h.app.handleVoiceProposal(refusal('v7', 'Only GRAM charges are supported', 'charge bob five dollars'))
    frames.push(frame('REFUSED (currency)', h))
    run(h, 'v8')
    click(h)
    h.app.handleVoiceProposal(refusal('v8', 'Could not understand the charge', 'yes send it now'))
    frames.push(frame('REFUSED ("send it")', h))

    // ERRORS: provider, mic format, mic open failure
    h = createVoiceHarness()
    bootVoice(h)
    voiceScreen(h)
    run(h, 'v9')
    click(h)
    h.app.handleServerError({ type: 'error', stage: 'voice', voice_id: 'v9', message: 'Charge parser timed out' })
    frames.push(frame('VOICE_ERROR (provider)', h))
    run(h, 'v10')
    h.app.sendVoiceAudioFrame(new Uint8Array(4096), { source: 'native' })
    frames.push(frame('VOICE_ERROR (mic format)', h))
    focusRow(h, 'again')
    click(h)
    h.app.handleNativeAudioFailure('G2 microphone failed to open')
    frames.push(frame('VOICE_ERROR (mic failed to open)', h))

    // SIMULATED run (companion preview path; no hooks -> not configured on the glasses)
    h = createVoiceHarness({ kitFlag: false, attachHooks: false })
    bootVoice(h)
    h.app.startSimulatedVoice('Twelve gram to at Alex')
    frames.push(frame('SIMULATED STARTING', h))
    h.app.handleVoiceListening(listening('s1', true))
    h.app.handleVoiceTranscript(transcript('s1', 'Twelve gram to at Alex', false, true))
    frames.push(frame('SIMULATED LISTENING', h))
    click(h)
    h.app.handleVoiceProcessing(processing('s1'))
    h.app.handleVoiceProposal(
      proposal('s1', {
        transcript: 'Twelve gram to at Alex',
        customer: CUSTOMER('alex'),
        amount_nano: '12000000000',
        simulation: true,
      }),
    )
    frames.push(frame('SIMULATED PROPOSAL_COMPLETE', h))
    click(h)
    frames.push(frame('NEW_CHARGE_HUB after simulated Use', h))

    // M8B: voice_navigate capability enabled — Home entry + READY + all 6 destination acknowledgements
    const m8bSnap = () =>
      preM8Snapshot({
        capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order', 'voice_proposal', 'voice_navigate'],
        voice: { live_configured: true, stack: 'or-nova3', endpoint_ms: 500 },
      })
    h = createVoiceHarness()
    bootVoice(h, m8bSnap())
    focusRow(h, 'voice')
    frames.push(frame('M8B HOME_DASHBOARD (focus Voice Charge)', h))
    click(h)
    frames.push(frame('M8B VOICE_CHARGE READY (charge or jump)', h))
    for (const target of ['HOME', 'TODAY', 'PENDING', 'HISTORY', 'CUSTOMERS', 'STATUS'] as const) {
      if (h.app.getState().merchantScreen !== 'VOICE_CHARGE') {
        if (h.app.getState().merchantScreen === 'CUSTOMER_SELECT') open(h, 'back')
        if (h.app.getState().merchantScreen !== 'HOME_DASHBOARD') open(h, 'home')
        open(h, 'voice')
      }
      run(h, `m8b-${target}`)
      click(h)
      h.app.handleVoiceProcessing(processing(`m8b-${target}`))
      h.app.handleVoiceNavigate({
        type: 'voice_navigate',
        voice_id: `m8b-${target}`,
        transcript: `navigate ${target.toLowerCase()}`,
        target,
        simulation: false,
      })
      frames.push(frame(`M8B Destination (${target})`, h))
    }

    if (process.env.TILL_DUMP_VOICE === '1') process.stdout.write(`\n${frames.join('\n\n')}\n`)
    expect(frames.length).toBeGreaterThanOrEqual(28)
  })
})

describe('M8 companion parity and budget sweep', () => {
  it('long transcripts x every roster handle x every result state: within budget, mirror identical', () => {
    const words = ['charge', 'johaan', 'zero', 'point', 'three', 'no', 'wait', HANDLE_32, 'grams', 'send', 'it', 'x'.repeat(33)]
    let seed = 11
    const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648)
    const handles = ['alex', 'bob', 'maria_coffee_roasters', 'johaan_jis', 'maria_santos', HANDLE_32]
    let checked = 0
    for (let i = 0; i < 120; i += 1) {
      const said = Array.from({ length: Math.floor(rnd() * 90) }, () => words[Math.floor(rnd() * words.length)]).join(' ').slice(0, 500)
      const handle = handles[i % handles.length]
      const h = createVoiceHarness()
      bootVoice(h)
      open(h, 'voice')
      run(h, `v${i}`)
      h.app.handleVoiceTranscript(transcript(`v${i}`, said))
      frame(`sweep listening ${i}`, h)
      click(h)
      frame(`sweep processing ${i}`, h)
      const kind = i % 4
      if (kind === 0) {
        h.app.handleVoiceProposal(proposal(`v${i}`, { transcript: said, customer: CUSTOMER(handle), amount_nano: String(1 + Math.floor(rnd() * 20_000_000_000)) }))
      } else if (kind === 1) {
        const other = handles[(i + 1) % handles.length]
        h.app.handleVoiceProposal(proposal(`v${i}`, { transcript: said, candidates: [CUSTOMER(handle), CUSTOMER(other)] }))
      } else if (kind === 2) {
        h.app.handleVoiceProposal(refusal(`v${i}`, 'Only GRAM charges are supported', said))
      } else {
        h.app.handleServerError({ type: 'error', stage: 'voice', voice_id: `v${i}`, message: said || 'x' })
      }
      for (const _ of h.app.getState().lensView.rowIds) {
        frame(`sweep result ${i}`, h)
        down(h)
        checked += 1
      }
    }
    expect(checked).toBeGreaterThan(300)
  })
})

function up(h: VoiceHarness): void {
  h.app.handleScroll(-1)
}
