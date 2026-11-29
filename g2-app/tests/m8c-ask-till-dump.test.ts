/**
 * M8C Ask Till renderer dump: drives the REAL MerchantApp + lens formatter through every
 * Ask Till state (docs/67 §5: Ready, Listening, Processing, Answer, Charge proposal,
 * Clarification, Error) and prints the three lens regions (exactly what the native
 * containers and the companion mirror receive). Always asserts zero budget violations and
 * companion mirror parity; prints only with `TILL_DUMP_VOICE=1` (the dump is reproduced in
 * docs/69-m8c-ask-till-interface.md).
 */
import { describe, expect, it } from 'vitest'
import { renderCompanionMirror } from '../src/companion-mirror'
import { click, down, focusRow, open } from './m7b-helpers'
import {
  CUSTOMER,
  bootVoice,
  createVoiceHarness,
  listening,
  processing,
  proposal,
  transcript,
  type VoiceHarness,
} from './m8-helpers'
import { ENDPOINT, answerFrame, assistantSnapshot, captureStatsFrame, clarifyFrame } from './m8c-helpers'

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

function run(h: VoiceHarness, id: string): void {
  click(h) // [Start Listening] / [Speak Again]
  h.app.handleVoiceListening(listening(id, false, ENDPOINT))
}

describe('M8C Ask Till renderer dump', () => {
  it('renders every Ask Till state within budget (companion identical)', () => {
    const frames: string[] = []
    let h = createVoiceHarness()
    bootVoice(h, assistantSnapshot())

    // Home (focus Ask Till, the single voice entry)
    focusRow(h, 'voice')
    frames.push(frame('M8C HOME_DASHBOARD (focus Ask Till)', h))

    // Ready: shows the configured silence (endpoint.silence_ms = 700)
    click(h)
    frames.push(frame('ASK TILL READY (silence line)', h))

    // Listening (transcript tail window), then Processing
    click(h) // [Start Listening]
    h.app.handleVoiceListening(listening('v1', false, ENDPOINT))
    h.app.handleVoiceTranscript(transcript('v1', 'how much did I make today'))
    frames.push(frame('ASK TILL LISTENING (live transcript)', h))
    click(h) // [Stop Listening]
    h.app.handleVoiceProcessing(processing('v1'))
    frames.push(frame('ASK TILL PROCESSING', h))

    // Answer: title + 4 lines exactly as sent (two lines pages), then the item pages
    h.app.handleAssistantAnswer(
      answerFrame('v1', {
        title: 'TODAY',
        lines: ['3 sales', '4.5 GRAM', 'Best: 2 GRAM', 'Newest 12:00'],
        items: [
          { code: 'TILL-Q00000000001', customer: 'alex', amount_nano: '1500000000', status: 'paid', at: '2026-11-26T12:00:00Z' },
          { code: 'TILL-H00000000002', customer: 'bob', amount_nano: '2000000000', status: 'pending', at: '2026-11-26T11:00:00Z' },
        ],
      }),
    )
    frames.push(frame('ASK TILL ANSWER (title + lines 1-2)', h))
    focusRow(h, 'page:1')
    frames.push(frame('ASK TILL ANSWER (lines 3-4)', h))
    focusRow(h, 'page:2')
    frames.push(frame('ASK TILL ANSWER (items page, read-only)', h))
    h.app.handleCaptureStats(captureStatsFrame('v1', { frames: 42, audio_ms: 4200, stop_reason: 1 }))

    // Charge proposal: the M8 proposal screen and the Use -> hub flow
    h = createVoiceHarness()
    bootVoice(h, assistantSnapshot())
    open(h, 'voice')
    run(h, 'v2')
    click(h)
    h.app.handleVoiceProcessing(processing('v2'))
    h.app.handleVoiceProposal(proposal('v2', { transcript: 'charge alex three grams', customer: CUSTOMER('alex'), amount_nano: '3000000000' }))
    frames.push(frame('ASK TILL CHARGE PROPOSAL (voice_proposal)', h))
    click(h) // [Use in New Charge ->]
    frames.push(frame('NEW_CHARGE_HUB after Use (voice filled)', h))

    // Clarification: UNKNOWN_CUSTOMER after a shown proposal clears the old customer
    h = createVoiceHarness()
    bootVoice(h, assistantSnapshot())
    open(h, 'voice')
    run(h, 'v3')
    click(h)
    h.app.handleVoiceProcessing(processing('v3'))
    h.app.handleVoiceProposal(proposal('v3', { transcript: 'charge alex two grams', customer: CUSTOMER('alex'), amount_nano: '2000000000' }))
    frames.push(frame('ASK TILL PROPOSAL before clarify (@alex shown)', h))
    focusRow(h, 'again')
    run(h, 'v4')
    click(h)
    h.app.handleVoiceProcessing(processing('v4'))
    h.app.handleAssistantClarify(
      clarifyFrame('v4', {
        transcript: 'charge sam two grams',
        reason: 'UNKNOWN_CUSTOMER',
        question: 'Who did you mean?',
        heard: 'sam',
        candidates: [CUSTOMER('bob'), CUSTOMER('johaan_jis')],
      }),
    )
    frames.push(frame('ASK TILL CLARIFY UNKNOWN_CUSTOMER (old customer cleared)', h))
    focusRow(h, 'again')
    frames.push(frame('ASK TILL CLARIFY (focus Speak Again)', h))

    // Clarification without candidates: the question + Speak Again
    h = createVoiceHarness()
    bootVoice(h, assistantSnapshot())
    open(h, 'voice')
    run(h, 'v5')
    click(h)
    h.app.handleVoiceProcessing(processing('v5'))
    h.app.handleAssistantClarify(
      clarifyFrame('v5', {
        transcript: 'charge someone something',
        reason: 'UNCLEAR',
        question: 'Do you want a charge or today info?',
        heard: null,
        candidates: [],
      }),
    )
    frames.push(frame('ASK TILL CLARIFY UNCLEAR (question, no candidates)', h))

    // Error: a voice-scoped error during an assistant run, plus Speak Again
    h = createVoiceHarness()
    bootVoice(h, assistantSnapshot())
    open(h, 'voice')
    run(h, 'v6')
    click(h)
    h.app.handleServerError({ type: 'error', stage: 'voice', voice_id: 'v6', message: 'Speech service unavailable' })
    frames.push(frame('ASK TILL ERROR (seller-safe + Speak Again)', h))

    // Simulated run (companion ?preview=1 only): SIM labels, no Speak Again row
    h = createVoiceHarness({ kitFlag: false, attachHooks: false })
    bootVoice(h, assistantSnapshot())
    h.app.startSimulatedVoice('How much did I make today?')
    frames.push(frame('ASK TILL SIM STARTING', h))
    h.app.handleVoiceListening(listening('s1', true, ENDPOINT))
    h.app.handleVoiceTranscript(transcript('s1', 'How much did I make today?', false, true))
    frames.push(frame('ASK TILL SIM LISTENING', h))
    click(h)
    h.app.handleVoiceProcessing(processing('s1'))
    h.app.handleAssistantAnswer(answerFrame('s1', { simulation: true, title: 'TODAY', lines: ['3 sales', '4.5 GRAM'] }))
    frames.push(frame('ASK TILL SIM ANSWER', h))

    if (process.env.TILL_DUMP_VOICE === '1') process.stdout.write(`\n${frames.join('\n\n')}\n`)
    expect(frames.length).toBeGreaterThanOrEqual(17)
  })

  it('random answers and clarifications: within budget, mirror identical, never truncated', () => {
    const words = ['3', 'sales', '4.5', 'GRAM', 'pending', 'paid', 'alex', 'watcher', 'ok', 'x'.repeat(28)]
    let seed = 97
    const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648)
    const handles = ['alex', 'bob', 'maria_santos', 'johaan_jis', 'merchant_vip_customer_dubai_2026']
    let checked = 0
    for (let i = 0; i < 80; i += 1) {
      const h = createVoiceHarness()
      bootVoice(h, assistantSnapshot())
      open(h, 'voice')
      click(h)
      h.app.handleVoiceListening(listening(`s${i}`, false, ENDPOINT))
      click(h)
      h.app.handleVoiceProcessing(processing(`s${i}`))
      const said = Array.from({ length: Math.floor(rnd() * 10) }, () => words[Math.floor(rnd() * words.length)]).join(' ')
      if (i % 2 === 0) {
        const lineCount = 1 + Math.floor(rnd() * 4)
        const lines = Array.from({ length: lineCount }, () =>
          said
            .split(' ')
            .slice(0, 2 + Math.floor(rnd() * 5))
            .join(' ')
            .slice(0, 28),
        )
        const items = Array.from({ length: Math.floor(rnd() * 5) }, () => ({
          code: `TILL-${i}`,
          customer: handles[Math.floor(rnd() * handles.length)],
          amount_nano: String(1 + Math.floor(rnd() * 20_000_000_000)),
          status: rnd() < 0.5 ? 'paid' : 'pending',
          at: '2026-11-26',
        }))
        h.app.handleAssistantAnswer(
          answerFrame(`s${i}`, {
            transcript: said,
            title: ['TODAY', 'PENDING', 'ALEX', 'SYSTEM STATUS'][i % 4],
            lines,
            items,
          }),
        )
      } else {
        const candidates = [CUSTOMER('alex'), CUSTOMER('bob')].slice(0, Math.floor(rnd() * 3))
        h.app.handleAssistantClarify(
          clarifyFrame(`s${i}`, {
            transcript: said,
            reason: (['UNKNOWN_CUSTOMER', 'AMBIGUOUS_CUSTOMER', 'MISSING_AMOUNT', 'UNCLEAR'] as const)[i % 4],
            question: said.slice(0, 44),
            heard: rnd() < 0.5 ? 'sam' : null,
            candidates,
          }),
        )
      }
      for (const _ of h.app.getState().lensView.rowIds) {
        const view = h.app.getState().lensView
        expect(view.budgetViolations, `sweep ${i}`).toEqual([])
        const el = () => ({ textContent: '', classList: { toggle: () => true } }) as unknown as HTMLElement
        const mirror = { status: el(), primary: el(), footer: el() }
        renderCompanionMirror(mirror, view, { fallbackActive: false })
        expect([mirror.status.textContent, mirror.primary.textContent, mirror.footer.textContent]).toEqual([
          view.regions.status,
          view.regions.primary,
          view.regions.footer,
        ])
        down(h)
        checked += 1
      }
    }
    expect(checked).toBeGreaterThan(200)
  })

  it('an answer line that exceeds the lens budget is never truncated: it WRAPS onto two lens lines, all characters kept, zero violations, and the frame is not an action', () => {
    const h = createVoiceHarness()
    bootVoice(h, assistantSnapshot())
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('long', false, ENDPOINT))
    click(h)
    h.app.handleVoiceProcessing(processing('long'))
    // 44 printable chars is legal on the wire (docs/67 §3.2) but over the 28-char lens
    // line budget. M12 (docs/88 §4.C, manager order on 8f124d1): the line is WRAPPED at
    // the budget (here hard-split: a single over-long token), never the old
    // '(see companion)' placeholder, and never a dropped character.
    h.app.handleAssistantAnswer(
      answerFrame('long', { title: 'TODAY', lines: ['x'.repeat(44), 'ok line'] }),
    )
    const view = h.app.getState().lensView
    expect(view.regions.primary.split('\n')).toEqual(['x'.repeat(28), 'x'.repeat(16)])
    expect(view.budgetViolations).toEqual([])
    // The wrapped halves own both lines of page 1; the short line follows on page 2.
    down(h)
    const page2 = h.app.getState().lensView
    expect(page2.regions.primary.split('\n')).toEqual(['ok line', ''])
    expect(page2.budgetViolations).toEqual([])
    expect(h.sent.filter(c => c.type === 'prepare_charge' || c.type === 'confirm' || c.type === 'cancel')).toEqual([])
  })
})
