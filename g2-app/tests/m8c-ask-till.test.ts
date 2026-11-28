/**
 * M8C Ask Till (docs/67 §3, §5): the assistant interface on the glasses.
 *
 * Covered here:
 * - BUILD 1: Home rows (Ask Till first), unchanged default-focus rules, no voice row on any
 *   other screen, with and without the `assistant` capability.
 * - BUILD 2/3: the Ask Till states (Ready incl. the configured silence line, Listening,
 *   Processing, Answer, Charge proposal, Clarification, Error); strict frame parsing and
 *   the stale-run rules (active voice_id + still on Ask Till).
 * - §3.1: `listen_start` gains `assistant: true` + context ONLY with the capability;
 *   §3.3: `assistant_reset` when the seller leaves Ask Till.
 * - §3.4 rule 2: UNKNOWN_CUSTOMER clears the previously shown customer, never keeps it; a
 *   stated amount may be kept but the proposal is incomplete until a roster pick.
 * - §3.6: `capture_stats` (companion only; never on the lens).
 * - BUILD 5: the long press is designed but INERT (`ASSISTANT_LONG_PRESS_ENABLED === false`);
 *   double-tap stays native exit with the mic closed first.
 * - Safety (§3.4 rule 1): no assistant frame, stale or fresh, ever produces `prepare_charge`,
 *   `confirm`, `cancel` or `discard_draft` of an order draft.
 */
import { describe, expect, it } from 'vitest'
import { renderCompanionMirror } from '../src/companion-mirror'
import {
  ASSISTANT_LONG_PRESS_BLOCKED_SCREENS,
  VOICE_CHARGE_SUBSTATES,
  voiceChargeSubstate,
  type MerchantScreenId,
} from '../src/merchant-model'
import { ASSISTANT_LONG_PRESS_ENABLED } from '../src/assistant-contract'
import { parseServerMessage } from '../src/ws-client'
import {
  GUARD_SCREENS,
  MERCHANT_ROUTE_SCREENS,
  click,
  confirmFrame,
  down,
  driveTo,
  focusOf,
  focusRow,
  open,
  order,
  screenOf,
  up,
} from './m7b-helpers'
import {
  CUSTOMER,
  ROSTER,
  bootVoice,
  createVoiceHarness,
  listening,
  processing,
  proposal,
  refusal,
  transcript,
  voiceSnapshot,
  type VoiceHarness,
} from './m8-helpers'
import {
  ENDPOINT,
  answerFrame,
  assistantSnapshot,
  captureStatsFrame,
  clarifyFrame,
} from './m8c-helpers'
import type { AssistantAnswerMessage, AssistantClarifyMessage } from '../src/types'

const lines = (h: VoiceHarness) => {
  const v = h.app.getState().lensView
  return { status: v.regions.status, primary: v.regions.primary.split('\n'), footer: v.regions.footer.split('\n') }
}
const sub = (h: VoiceHarness) => {
  const s = h.app.getState()
  return voiceChargeSubstate({ nav: s.nav, flow: s.flow, nativeAudioAttached: h.app.store.hasNativeAudioHooks() })
}
const sentTypes = (h: VoiceHarness) => h.sent.map(c => c.type)
const orderMutating = (h: VoiceHarness) =>
  h.sent.filter(c => c.type === 'prepare_charge' || c.type === 'confirm' || c.type === 'cancel')
const assistantHarness = (snap = assistantSnapshot()): VoiceHarness => {
  const h = createVoiceHarness()
  bootVoice(h, snap)
  return h
}

/** Home -> Ask Till -> [Start Listening] -> server ACK. */
function askAndListen(h: VoiceHarness, id: string, endpoint = ENDPOINT): void {
  if (screenOf(h) !== 'VOICE_CHARGE') open(h, 'voice')
  click(h)
  h.app.handleVoiceListening(listening(id, false, endpoint))
}

function askAndProcess(h: VoiceHarness, id: string): void {
  askAndListen(h, id)
  click(h) // [Stop Listening]
  h.app.handleVoiceProcessing(processing(id))
}

function assertMirrorAndBudget(h: VoiceHarness): void {
  const view = h.app.getState().lensView
  expect(view.budgetViolations).toEqual([])
  const el = () => ({ textContent: '', classList: { toggle: () => true } }) as unknown as HTMLElement
  const mirror = { status: el(), primary: el(), footer: el() }
  renderCompanionMirror(mirror, view, { fallbackActive: false })
  expect([mirror.status.textContent, mirror.primary.textContent, mirror.footer.textContent]).toEqual([
    view.regions.status,
    view.regions.primary,
    view.regions.footer,
  ])
}

// ---------------------------------------------------------------------------
// BUILD 1: Home rows, entry, default focus
// ---------------------------------------------------------------------------

describe('M8C Home and entry (docs/67 §5)', () => {
  it('Home rows are exactly [Ask Till, + New Charge, Active Queue, History, Today Summary, System Status]', () => {
    const h = assistantHarness()
    expect(h.app.getState().lensView.rowIds).toEqual(['voice', 'new', 'queue', 'history', 'summary', 'status'])
    focusRow(h, 'voice')
    expect(h.app.getState().lensView.regions.footer).toContain('1/6 > [Ask Till]')
  })

  it('default focus is unchanged: Active Queue when alerts exist, otherwise New Charge', () => {
    const h = assistantHarness(
      assistantSnapshot({ open_orders: [order('TILL-U00000000001', { status: 'underpaid', received_nano: '100000000' })] }),
    )
    expect(focusOf(h)).toBe('queue')
    const h2 = assistantHarness()
    expect(focusOf(h2)).toBe('new')
  })

  it('Ask Till is the ONLY voice entry: no other screen offers a voice row (assistant AND voice_navigate present)', () => {
    const h = assistantHarness(
      assistantSnapshot({
        open_orders: [order('TILL-Q00000000001')],
        recent_terminal_orders: [order('TILL-H00000000002', { status: 'paid' })],
      }),
    )
    open(h, 'new')
    expect(h.app.getState().lensView.rowIds).toEqual(['prepare', 'customer', 'amount', 'home'])
    open(h, 'home')
    open(h, 'queue')
    expect(h.app.getState().lensView.rowIds).not.toContain('voice')
    open(h, 'home')
    open(h, 'history')
    expect(h.app.getState().lensView.rowIds).not.toContain('voice')
    open(h, 'home')
    open(h, 'summary')
    expect(h.app.getState().lensView.rowIds).not.toContain('voice')
    open(h, 'home')
    open(h, 'status')
    expect(h.app.getState().lensView.rowIds).not.toContain('voice')
  })

  it('without the assistant capability the layout is the same M8C Home (Ask Till row 1) and no assistant command is sent', () => {
    const h = assistantHarness(voiceSnapshot()) // voice_proposal only
    expect(h.app.getState().lensView.rowIds).toEqual(['voice', 'new', 'queue', 'history', 'summary', 'status'])
    open(h, 'voice')
    click(h) // [Start Listening]
    const start = h.sent.at(-1)
    expect(start).toMatchObject({ type: 'listen_start' })
    expect(start).not.toHaveProperty('assistant')
    expect(start).not.toHaveProperty('context')
    h.app.handleVoiceListening(listening('v1'))
    click(h)
    h.app.handleVoiceProcessing(processing('v1'))
    // Assistant frames are dropped entirely without the capability: the run stays PROCESSING.
    h.app.handleAssistantAnswer(answerFrame('v1'))
    expect(sub(h)).toBe('PROCESSING')
    h.app.handleAssistantClarify(clarifyFrame('v1'))
    expect(sub(h)).toBe('PROCESSING')
    // Leaving Ask Till sends no assistant_reset without the capability.
    open(h, 'home')
    expect(sentTypes(h)).not.toContain('assistant_reset')
  })
})

// ---------------------------------------------------------------------------
// §3.1 listen_start assistant fields, §3.3 assistant_reset
// ---------------------------------------------------------------------------

describe('M8C listen_start context and assistant_reset (docs/67 §3.1, §3.3)', () => {
  it('sends assistant:true with the hub context when the capability is advertised', () => {
    const h = assistantHarness()
    open(h, 'voice')
    click(h)
    expect(h.sent.at(-1)).toEqual({
      type: 'listen_start',
      simulation: false,
      audio_format: { encoding: 's16le', sample_rate: 16000, channels: 1, sample_width_bits: 16 },
      assistant: true,
      context: { customer_id: null, amount_nano: '500000000' },
    })
  })

  it('context mirrors what Ask Till shows: the hub selection, then the shown proposal, then the kept clarify amount', () => {
    const h = assistantHarness()
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1001') // @alex
    open(h, 'amount')
    open(h, 'preset:2000000000') // 2 GRAM
    open(h, 'home')
    open(h, 'voice')
    click(h)
    expect(h.sent.at(-1)).toMatchObject({
      assistant: true,
      context: { customer_id: 1001, amount_nano: '2000000000' },
    })
    h.app.handleVoiceListening(listening('v1'))
    click(h)
    h.app.handleVoiceProcessing(processing('v1'))
    h.app.handleVoiceProposal(proposal('v1', { customer: CUSTOMER('johaan_jis'), amount_nano: '300000000' }))
    // Speak Again: the context is the shown proposal.
    focusRow(h, 'again')
    click(h)
    expect(h.sent.at(-1)).toMatchObject({
      assistant: true,
      context: { customer_id: 1005, amount_nano: '300000000' },
    })
    h.app.handleVoiceListening(listening('v2'))
    click(h)
    h.app.handleVoiceProcessing(processing('v2'))
    h.app.handleAssistantClarify(
      clarifyFrame('v2', { reason: 'UNKNOWN_CUSTOMER', candidates: [CUSTOMER('bob')] }),
    )
    // After the clarify the customer is cleared: the context customer is null, amount kept.
    focusRow(h, 'again')
    click(h)
    expect(h.sent.at(-1)).toMatchObject({
      assistant: true,
      context: { customer_id: null, amount_nano: '300000000' },
    })
    expect(orderMutating(h)).toEqual([])
  })

  it('sends assistant_reset when the seller leaves Ask Till, and never when entering', () => {
    const h = assistantHarness()
    open(h, 'voice')
    expect(sentTypes(h)).not.toContain('assistant_reset')
    open(h, 'home') // Back Home
    expect(h.sent.at(-1)).toEqual({ type: 'assistant_reset' })
    open(h, 'voice')
    open(h, 'new') // Go to + New Charge
    expect(h.sent.at(-1)).toEqual({ type: 'assistant_reset' })
    open(h, 'home')
    open(h, 'voice')
    // A voice_navigate jump away from Ask Till also resets the assistant context.
    askAndProcess(h, 'v1')
    h.app.handleVoiceNavigate({
      type: 'voice_navigate',
      voice_id: 'v1',
      transcript: 'go home',
      target: 'HOME',
      simulation: false,
    })
    expect(h.sent.at(-1)).toEqual({ type: 'assistant_reset' })
    expect(orderMutating(h)).toEqual([])
  })

  it('does not send assistant_reset when the socket cannot deliver it (the server clears context on disconnect)', () => {
    const h = assistantHarness()
    open(h, 'voice')
    h.connected = false // the command sink now refuses; the app is still authenticated
    open(h, 'home')
    expect(screenOf(h)).toBe('HOME_DASHBOARD')
    expect(sentTypes(h)).not.toContain('assistant_reset')
  })
})

// ---------------------------------------------------------------------------
// BUILD 3: strict frame parsing (ws-client)
// ---------------------------------------------------------------------------

describe('M8C strict frame parsing (docs/67 §3.1-§3.2)', () => {
  it('parses a valid assistant_answer and drops malformed or over-budget frames', () => {
    const good = parseServerMessage(JSON.stringify(answerFrame('v1')))
    expect(good).toMatchObject({ type: 'assistant_answer', voice_id: 'v1', query: 'TODAY_SALES', title: 'TODAY' })
    const bad: Array<Record<string, unknown>> = [
      { ...answerFrame('v1'), title: 'x'.repeat(25) }, // title > 24
      { ...answerFrame('v1'), lines: ['a', 'b', 'c', 'd', 'e'] }, // > 4 lines
      { ...answerFrame('v1'), lines: ['x'.repeat(45)] }, // line > 44 chars
      { ...answerFrame('v1'), lines: ['ok', 'bad \u00e9 char'] }, // non-printable-ASCII line
      { ...answerFrame('v1'), items: Array.from({ length: 21 }, () => ({
        code: 'TILL-X', customer: 'alex', amount_nano: '1', status: 'paid', at: '2026-11-26',
      })) }, // > 20 items
      { ...answerFrame('v1'), items: [{ code: 'TILL-X', customer: 'alex', amount_nano: '1.5', status: 'paid', at: 'x' }] },
      { ...answerFrame('v1'), items: [{ code: 'TILL-X', customer: 'alex', amount_nano: '1', status: 'paid' }] }, // missing at
      { ...answerFrame('v1'), query: 'EVERYTHING' }, // unknown QueryKind
      { ...answerFrame('v1'), simulation: 'yes' },
      { ...answerFrame(''), voice_id: '' },
      { ...answerFrame('v1'), transcript: 5 },
    ]
    for (const frame of bad) expect(parseServerMessage(JSON.stringify(frame)), JSON.stringify(frame)).toBeNull()
    // A 20-item, 4-line, 24-char-title answer is in budget.
    expect(
      parseServerMessage(
        JSON.stringify(
          answerFrame('v1', {
            title: 'x'.repeat(24),
            lines: ['a', 'b', 'c', 'd'],
            items: Array.from({ length: 20 }, (_, i) => ({
              code: `TILL-${i}`, customer: 'alex', amount_nano: '100000000', status: 'paid', at: '2026-11-26',
            })),
          }),
        ),
      ),
    ).not.toBeNull()
  })

  it('parses a valid assistant_clarify and drops malformed or over-budget frames', () => {
    const good = parseServerMessage(
      JSON.stringify(clarifyFrame('v1', { candidates: [CUSTOMER('alex'), CUSTOMER('bob')] })),
    )
    expect(good).toMatchObject({ type: 'assistant_clarify', reason: 'UNKNOWN_CUSTOMER', heard: 'sam' })
    const bad: Array<Record<string, unknown>> = [
      { ...clarifyFrame('v1'), reason: 'WHATEVER' }, // unknown ClarifyReason
      { ...clarifyFrame('v1'), question: 'q'.repeat(45) }, // > 44 chars
      { ...clarifyFrame('v1'), heard: 'h'.repeat(33) }, // > 32 chars
      { ...clarifyFrame('v1'), heard: 7 }, // not a string
      { ...clarifyFrame('v1'), candidates: ROSTER.slice(0, 6) }, // > 5 candidates
      { ...clarifyFrame('v1'), candidates: [{ customer_id: 0, username: 'alex' }] },
      { ...clarifyFrame('v1'), candidates: [{ customer_id: 1.5, username: 'alex' }] },
      { ...clarifyFrame('v1'), candidates: [{ customer_id: 1, username: '' }] },
      { ...clarifyFrame('v1'), candidates: [CUSTOMER('alex'), CUSTOMER('alex')] }, // duplicate id
      { ...clarifyFrame('v1'), simulation: null },
      { ...clarifyFrame(''), voice_id: '' },
    ]
    for (const frame of bad) expect(parseServerMessage(JSON.stringify(frame)), JSON.stringify(frame)).toBeNull()
  })

  it('parses capture_stats, skipping non-numeric entries, and drops frames without stats/voice_id', () => {
    const good = parseServerMessage(JSON.stringify(captureStatsFrame('v1', { frames: 10, bytes: 32000, stop_reason: 1 })))
    expect(good).toEqual({ type: 'capture_stats', voice_id: 'v1', stats: { frames: 10, bytes: 32000, stop_reason: 1 } })
    expect(
      parseServerMessage(JSON.stringify({ type: 'capture_stats', voice_id: 'v1', stats: { a: 1, b: 'x', c: null } })),
    ).toEqual({ type: 'capture_stats', voice_id: 'v1', stats: { a: 1 } })
    expect(parseServerMessage(JSON.stringify({ type: 'capture_stats', voice_id: 'v1' }))).toBeNull()
    expect(parseServerMessage(JSON.stringify({ type: 'capture_stats', voice_id: '', stats: { a: 1 } }))).toBeNull()
    expect(parseServerMessage(JSON.stringify({ type: 'capture_stats', voice_id: 'v1', stats: [1] }))).toBeNull()
  })

  it('strictly parses the endpoint object in the snapshot voice and the listening ACK', () => {
    const snap = parseServerMessage(
      JSON.stringify(assistantSnapshot({ voice: { live_configured: true, endpoint: { ...ENDPOINT } } })),
    )
    expect(snap).toMatchObject({ voice: { endpoint: ENDPOINT } })
    // malformed endpoint objects are dropped (the field is removed, the snapshot survives)
    for (const endpoint of [
      { silence_ms: 700, no_speech_ms: 6000, max_ms: 30000, mode: 'peak' },
      { silence_ms: -1, no_speech_ms: 6000, max_ms: 30000, mode: 'rms-adaptive' },
      { silence_ms: 700.5, no_speech_ms: 6000, max_ms: 30000, mode: 'rms-adaptive' },
      { silence_ms: 700, max_ms: 30000, mode: 'rms-adaptive' },
      null,
      42,
    ] as unknown[]) {
      const parsed = parseServerMessage(
        JSON.stringify(assistantSnapshot({ voice: { live_configured: true, endpoint: endpoint as never } })),
      ) as { voice?: { endpoint?: unknown } } | null
      expect(parsed, JSON.stringify(endpoint)).not.toBeNull()
      expect(parsed?.voice?.endpoint).toBeUndefined()
    }
    // listening ACK keeps a valid endpoint and omits a malformed one
    const ack = parseServerMessage(
      JSON.stringify({ type: 'listening', voice_id: 'v1', simulation: false, endpoint: { ...ENDPOINT } }),
    )
    expect(ack).toMatchObject({ type: 'listening', endpoint: ENDPOINT })
    const badAck = parseServerMessage(
      JSON.stringify({ type: 'listening', voice_id: 'v1', simulation: false, endpoint: { silence_ms: 0, no_speech_ms: 1, max_ms: 1, mode: 'rms-adaptive' } }),
    )
    expect(badAck).toMatchObject({ type: 'listening', voice_id: 'v1' })
    expect((badAck as { endpoint?: unknown }).endpoint).toBeUndefined()
  })
})

// ---------------------------------------------------------------------------
// BUILD 2: the Answer state
// ---------------------------------------------------------------------------

describe('M8C Answer state (docs/67 §5)', () => {
  it('shows the title and lines exactly as sent; Down pages the items read-only with no actions', () => {
    const h = assistantHarness()
    askAndProcess(h, 'v1')
    h.app.handleAssistantAnswer(
      answerFrame('v1', {
        title: 'TODAY',
        lines: ['3 sales', '4.5 GRAM', 'Best: 2 GRAM', 'Newest 12:00'],
        items: [
          { code: 'TILL-A', customer: 'alex', amount_nano: '1500000000', status: 'paid', at: '2026-11-26T12:00:00Z' },
          { code: 'TILL-B', customer: 'bob', amount_nano: '2000000000', status: 'pending', at: '2026-11-26T11:00:00Z' },
        ],
      }),
    )
    expect(sub(h)).toBe('ANSWER')
    expect(h.app.getState().nav.voice.phase).toBe('ANSWER')
    // Page 0: title + the first two lines, exactly as sent.
    expect(lines(h)).toEqual({
      status: 'ASK TILL | TODAY',
      primary: ['3 sales', '4.5 GRAM'],
      footer: ['Page 1/3 | read only', 'Down: more'],
    })
    assertMirrorAndBudget(h)
    // Page 1: the remaining two lines, exactly as sent.
    down(h)
    expect(lines(h)).toEqual({
      status: 'ASK TILL | TODAY',
      primary: ['Best: 2 GRAM', 'Newest 12:00'],
      footer: ['Page 2/3 | read only', 'Down: more'],
    })
    // Item pages: read-only list, two items per page.
    down(h)
    expect(lines(h)).toEqual({
      status: 'ASK TILL | TODAY | ORDERS',
      primary: ['@alex 1.5 GRAM PAID', '@bob 2 GRAM WAITING'],
      footer: ['Page 3/3 | read only', 'Down: [Speak Again]'],
    })
    assertMirrorAndBudget(h)
    // Click on any page row does nothing and sends nothing (the other rows are ordinary
    // navigation / Speak Again and are covered elsewhere).
    const before = h.sent.length
    for (const rowId of [...h.app.getState().lensView.rowIds]) {
      if (!rowId.startsWith('page:')) continue
      focusRow(h, rowId)
      click(h)
      expect(screenOf(h)).toBe('VOICE_CHARGE')
    }
    expect(h.sent.length).toBe(before)
    expect(orderMutating(h)).toEqual([])
    expect(h.app.getState().lensView.budgetViolations).toEqual([])
  })

  it('answers render exactly the sent lines and fit the budgets (full 4-line answer, minimal answer)', () => {
    const cases: Array<{ title: string; lines: string[]; want: string[][] }> = [
      { title: 'TODAY', lines: ['3 sales', '4.5 GRAM', 'Best: 2 GRAM', 'Newest 12:00'], want: [['3 sales', '4.5 GRAM'], ['Best: 2 GRAM', 'Newest 12:00']] },
      { title: 'PENDING', lines: ['2 pending'], want: [['2 pending', '']] },
      { title: 'SYSTEM STATUS', lines: ['Watcher healthy', 'Mock payments', 'Telegram ok', 'Voice offline'], want: [['Watcher healthy', 'Mock payments'], ['Telegram ok', 'Voice offline']] },
    ]
    for (const c of cases) {
      const h = assistantHarness()
      askAndProcess(h, `a-${c.title}`)
      h.app.handleAssistantAnswer(answerFrame(`a-${c.title}`, { title: c.title, lines: c.lines }))
      expect(sub(h)).toBe('ANSWER')
      // M10 (docs/77 §5.2): the title, exactly as sent, behind the shared Ask Till header.
      expect(lines(h).status).toBe(`ASK TILL | ${c.title}`)
      for (let page = 0; page < c.want.length; page += 1) {
        focusRow(h, `page:${page}`)
        expect(lines(h).primary, `${c.title} page ${page}`).toEqual(c.want[page])
        assertMirrorAndBudget(h)
      }
    }
  })

  it('drops stale answer frames: wrong voice_id, before/after the run, off Ask Till, and after cancel', () => {
    // wrong voice_id
    let h = assistantHarness()
    askAndProcess(h, 'v1')
    h.app.handleAssistantAnswer(answerFrame('rogue'))
    expect(sub(h)).toBe('PROCESSING')
    expect(h.app.getState().flow.voice).not.toBeNull()
    // after Cancel
    h = assistantHarness()
    askAndProcess(h, 'v1')
    focusRow(h, 'cancel')
    click(h)
    expect(sub(h)).toBe('READY')
    h.app.handleAssistantAnswer(answerFrame('v1'))
    expect(sub(h)).toBe('READY')
    // off the Ask Till route (seller went Home during processing)
    h = assistantHarness()
    askAndProcess(h, 'v1')
    focusRow(h, 'home')
    click(h)
    expect(screenOf(h)).toBe('HOME_DASHBOARD')
    h.app.handleAssistantAnswer(answerFrame('v1'))
    expect(screenOf(h)).toBe('HOME_DASHBOARD')
    // simulated run: an answer for a SIM run is labelled SIM and shows no Speak Again row
    const simH = createVoiceHarness({ kitFlag: false, attachHooks: false })
    bootVoice(simH, assistantSnapshot())
    simH.app.startSimulatedVoice('How much did I make today?')
    simH.app.handleVoiceListening(listening('s1', true))
    click(simH)
    simH.app.handleVoiceProcessing(processing('s1'))
    simH.app.handleAssistantAnswer(answerFrame('s1', { simulation: true, transcript: 'How much did I make today?' }))
    expect(sub(simH)).toBe('ANSWER')
    expect(simH.app.getState().lensView.rowIds).not.toContain('again')
    assertMirrorAndBudget(simH)
  })

  it('accepts capture_stats for the answered run (companion only; never on the lens)', () => {
    const h = assistantHarness()
    askAndProcess(h, 'v1')
    h.app.handleAssistantAnswer(answerFrame('v1'))
    h.app.handleCaptureStats(captureStatsFrame('v1', { frames: 42, stop_reason: 1 }))
    expect(h.app.getState().flow.lastCaptureStats).toEqual({ voiceId: 'v1', stats: { frames: 42, stop_reason: 1 } })
    expect(h.app.getState().lensView.combinedText).not.toMatch(/frames=42|capture_stats/i)
    // a rogue id is dropped
    h.app.handleCaptureStats(captureStatsFrame('rogue'))
    expect(h.app.getState().flow.lastCaptureStats?.voiceId).toBe('v1')
  })
})

// ---------------------------------------------------------------------------
// BUILD 2: the Clarification state (§3.4 rule 2)
// ---------------------------------------------------------------------------

describe('M8C Clarification state (docs/67 §3.4 rule 2, §5)', () => {
  it('UNKNOWN_CUSTOMER clears the previously shown customer, never keeps it; the next context is customer null', () => {
    const h = assistantHarness()
    // A charge proposal for @alex is shown...
    askAndProcess(h, 'v1')
    h.app.handleVoiceProposal(proposal('v1', { customer: CUSTOMER('alex'), amount_nano: '300000000' }))
    expect(sub(h)).toBe('PROPOSAL_COMPLETE')
    expect(h.app.getState().nav.voice.proposal?.customer?.username).toBe('alex')
    // ...then the seller speaks an unknown name: the old customer MUST be cleared.
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('v2'))
    click(h)
    h.app.handleVoiceProcessing(processing('v2'))
    h.app.handleAssistantClarify(
      clarifyFrame('v2', { reason: 'UNKNOWN_CUSTOMER', question: 'Who did you mean?', heard: 'sam', candidates: [CUSTOMER('bob'), CUSTOMER('johaan_jis')] }),
    )
    expect(sub(h)).toBe('CLARIFY')
    const v = h.app.getState().nav.voice
    expect(v.proposal).toBeNull() // cleared, never kept
    expect(v.clarify?.candidates.map(c => c.username)).toEqual(['bob', 'johaan_jis'])
    expect(v.clarify?.amountNano).toBe('300000000') // stated amount may be kept
    // The lens shows the pick list, never the old customer.
    const text = h.app.getState().lensView.combinedText
    expect(text).not.toContain('@alex')
    expect(text).toContain('@bob')
    assertMirrorAndBudget(h)
    // The next run's context has customer_id null (the old customer is gone).
    focusRow(h, 'again')
    click(h)
    expect(h.sent.at(-1)).toMatchObject({ assistant: true, context: { customer_id: null, amount_nano: '300000000' } })
    expect(orderMutating(h)).toEqual([])
  })

  it('a candidate pick completes the proposal: picked customer + kept amount -> hub, nothing sent', () => {
    const h = assistantHarness()
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1001')
    open(h, 'amount')
    open(h, 'preset:2000000000') // 2 GRAM on the hub
    open(h, 'home')
    askAndProcess(h, 'v1')
    h.app.handleAssistantClarify(
      clarifyFrame('v1', { reason: 'AMBIGUOUS_CUSTOMER', question: 'Which Maria?', heard: 'maria', candidates: [CUSTOMER('maria_santos'), CUSTOMER('maria_coffee_roasters')] }),
    )
    expect(sub(h)).toBe('CLARIFY')
    expect(lines(h).status).toBe('ASK TILL | CHECK (1/4) 2G')
    expect(lines(h).primary).toEqual(['> @maria_santos', '  @maria_coffee_roasters'])
    assertMirrorAndBudget(h)
    const before = h.sent.length
    open(h, 'candidate:1006') // pick @maria_santos
    expect(h.sent.length).toBe(before + 1) // assistant_reset only (leaving Ask Till)
    expect(h.sent.at(-1)).toEqual({ type: 'assistant_reset' })
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(focusOf(h)).toBe('prepare')
    expect(h.app.getState().nav.selection).toEqual({
      customer: { customerId: 1006, username: 'maria_santos' },
      amountNano: '2000000000',
    })
    expect(h.app.getState().nav.voiceFilled).toEqual({ customer: true, amount: true, simulation: false })
    expect(orderMutating(h)).toEqual([])
  })

  it('a MISSING_AMOUNT clarification still needs the pick; the pick fills the customer and keeps the shown amount', () => {
    const h = assistantHarness()
    askAndProcess(h, 'v1')
    h.app.handleAssistantClarify(
      clarifyFrame('v1', { reason: 'MISSING_AMOUNT', question: 'How much should I charge?', heard: null, candidates: [CUSTOMER('alex')] }),
    )
    expect(sub(h)).toBe('CLARIFY')
    // The pick completes the customer; the kept amount is whatever Ask Till showed at run
    // start (the assistant_clarify frame carries no amount of its own, docs/67 §3.2).
    const before = h.sent.length
    open(h, 'candidate:1001')
    expect(h.sent.length).toBe(before + 1) // assistant_reset only (leaving Ask Till)
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.app.getState().nav.selection.customer).toEqual({ customerId: 1001, username: 'alex' })
    expect(orderMutating(h)).toEqual([])
  })

  it('keeps the stated amount across Speak Again from a clarification (merge base)', () => {
    const h = assistantHarness()
    askAndProcess(h, 'v1')
    h.app.handleAssistantClarify(
      clarifyFrame('v1', { reason: 'UNKNOWN_CUSTOMER', candidates: [CUSTOMER('bob')] }),
    )
    expect(h.app.getState().nav.voice.clarify?.amountNano).toBe('500000000') // hub default shown at run start
    // Speak Again: the run keeps the shown amount as its merge base.
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('v2'))
    click(h)
    h.app.handleVoiceProcessing(processing('v2'))
    h.app.handleVoiceProposal(proposal('v2', { customer: CUSTOMER('bob'), amount_nano: null, transcript: 'charge him three grams' }))
    // The stated-amount merge rule: the clarify's kept amount survives as the base.
    expect(h.app.getState().nav.voice.proposal).toMatchObject({ amountNano: '500000000' })
  })

  it('shows the question with Speak Again when there is nothing to pick; unknown candidates are dropped', () => {
    const h = assistantHarness()
    askAndProcess(h, 'v1')
    h.app.handleAssistantClarify(
      clarifyFrame('v1', { reason: 'UNCLEAR', question: 'Do you want a charge or today info?', heard: 'hmm', candidates: [] }),
    )
    expect(sub(h)).toBe('CLARIFY')
    expect(lines(h)).toEqual({
      status: 'ASK TILL | CHECK',
      primary: ['Do you want a charge or', 'today info?'],
      footer: ['1/2 > [Speak Again]', 'Heard: ...sam three grams'],
    })
    assertMirrorAndBudget(h)
    // Candidates that are not in the CURRENT roster are dropped (the frame still applies).
    const h2 = assistantHarness()
    askAndProcess(h2, 'v2')
    h2.app.handleAssistantClarify(
      clarifyFrame('v2', { candidates: [{ customer_id: 66, username: 'attacker' }, CUSTOMER('alex')] }),
    )
    expect(h2.app.getState().nav.voice.clarify?.candidates.map(c => c.username)).toEqual(['alex'])
    assertMirrorAndBudget(h2)
  })

  it('drops stale clarify frames: wrong voice_id, off route, after cancel, without the capability', () => {
    const h = assistantHarness()
    askAndProcess(h, 'v1')
    h.app.handleAssistantClarify(clarifyFrame('rogue'))
    expect(sub(h)).toBe('PROCESSING')
    focusRow(h, 'cancel')
    click(h)
    h.app.handleAssistantClarify(clarifyFrame('v1'))
    expect(sub(h)).toBe('READY')
    const h2 = assistantHarness(voiceSnapshot())
    askAndProcess(h2, 'v2')
    h2.app.handleAssistantClarify(clarifyFrame('v2'))
    expect(sub(h2)).toBe('PROCESSING')
    expect(h2.app.getState().nav.voice.clarify).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// Ready / Listening / Error states, silence line, guard screens
// ---------------------------------------------------------------------------

describe('M8C Ready, Listening and Error states (docs/67 §3.5-§3.7)', () => {
  it('Ready shows the configured silence from the backend endpoint (ACK overrides, snapshot next, default last)', () => {
    const h = assistantHarness()
    open(h, 'voice')
    expect(lines(h)).toEqual({
      status: 'ASK TILL | READY',
      primary: ['Ask a charge or today info', 'E.g. how much did I make?'],
      footer: ['1/3 > [Start Listening]', 'Stops after 0.7s quiet'],
    })
    assertMirrorAndBudget(h)
    // The listening ACK's endpoint overrides the snapshot value.
    click(h)
    h.app.handleVoiceListening(listening('v1', false, { ...ENDPOINT, silence_ms: 1200 }))
    expect(lines(h).status).toBe('* ASK TILL | LISTENING')
    expect(lines(h).footer).toEqual(['1/2 > [Stop Listening]', 'Stops after 1.2s quiet'])
    assertMirrorAndBudget(h)
    // A snapshot without endpoint data falls back to the contract default 700 ms.
    const h2 = createVoiceHarness()
    bootVoice(h2, voiceSnapshot({ capabilities: [...(voiceSnapshot().capabilities ?? []), 'assistant'] }))
    open(h2, 'voice')
    expect(lines(h2).footer[1]).toBe('Stops after 0.7s quiet')
    // Without the assistant capability the M8B text is unchanged.
    const h3 = createVoiceHarness()
    bootVoice(h3, voiceSnapshot())
    open(h3, 'voice')
    expect(lines(h3)).toEqual({
      status: 'ASK TILL | READY',
      primary: ['Tap to speak a charge', 'Say customer and GRAM amt'],
      footer: ['1/3 > [Start Listening]', 'Down: [+ New Charge]'],
    })
  })

  it('a voice error during an assistant run shows seller-safe copy plus Speak Again, and guard screens still win', () => {
    const h = assistantHarness()
    askAndListen(h, 'v1')
    h.app.handleServerError({ type: 'error', stage: 'voice', voice_id: 'v1', message: 'Speech service unavailable' })
    expect(sub(h)).toBe('VOICE_ERROR')
    expect(h.app.getState().lensView.rowIds).toContain('again')
    expect(lines(h).status).toBe('! ASK TILL | UNAVAILABLE')
    expect(lines(h).primary).toEqual(['Speech service unavailable', 'Speak again or use the hub'])
    assertMirrorAndBudget(h)
    expect(orderMutating(h)).toEqual([])

    // Guard screens win: a disconnect mid-run shows GUARD_OFFLINE and a late answer is dropped.
    const h2 = assistantHarness()
    askAndListen(h2, 'v2')
    h2.connected = false
    h2.app.handleDisconnected('socket lost', { attempt: 1, retryInMs: 500 })
    expect(screenOf(h2)).toBe('GUARD_OFFLINE')
    h2.app.handleAssistantAnswer(answerFrame('v2'))
    expect(screenOf(h2)).toBe('GUARD_OFFLINE')
    expect(h2.app.getState().flow.lastCaptureStats).toBeNull()
    // reconnect -> the run was aborted; Ask Till is READY again with the honest notice
    h2.connected = true
    bootVoice(h2, assistantSnapshot())
    expect(screenOf(h2)).toBe('VOICE_CHARGE')
    expect(sub(h2)).toBe('READY')
  })

  it('a charge proposal on Ask Till reuses the M8 proposal and Use -> hub flow (merge rule intact)', () => {
    const h = assistantHarness()
    askAndProcess(h, 'v1')
    h.app.handleVoiceProposal(proposal('v1', { customer: CUSTOMER('johaan_jis'), amount_nano: '300000000' }))
    expect(sub(h)).toBe('PROPOSAL_COMPLETE')
    expect(lines(h).status).toBe('ASK TILL | SET BOTH')
    click(h) // [Use in New Charge ->]
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(focusOf(h)).toBe('prepare')
    expect(h.app.getState().nav.selection).toEqual({
      customer: { customerId: 1005, username: 'johaan_jis' },
      amountNano: '300000000',
    })
    // "Actually, make that five": a fresh run from Ready merges onto the hub selection
    // (which Use just filled with the proposal values).
    open(h, 'home')
    open(h, 'voice')
    click(h) // [Start Listening]
    h.app.handleVoiceListening(listening('v2'))
    click(h)
    h.app.handleVoiceProcessing(processing('v2'))
    h.app.handleVoiceProposal(proposal('v2', { transcript: 'actually make that five', customer: null, amount_nano: '5000000000' }))
    expect(sub(h)).toBe('PROPOSAL_COMPLETE')
    expect(lines(h).status).toBe('ASK TILL | SET AMOUNT')
    expect(lines(h).primary).toEqual(['@johaan_jis', '5 GRAM'])
    assertMirrorAndBudget(h)
    expect(orderMutating(h)).toEqual([])
  })
})

// ---------------------------------------------------------------------------
// BUILD 5: long press (inert) and double-tap
// ---------------------------------------------------------------------------

describe('M8C long press (designed, disabled) and double-tap (docs/67 §5)', () => {
  it('ASSISTANT_LONG_PRESS_ENABLED stays false and the blocked set covers every financial/guard screen', () => {
    expect(ASSISTANT_LONG_PRESS_ENABLED).toBe(false)
    for (const screen of ['CONFIRM_CHARGE', 'CONFIRM_BLOCKED', 'CANCEL_CONFIRM', 'PAID_CELEBRATION', ...GUARD_SCREENS] as MerchantScreenId[]) {
      expect(ASSISTANT_LONG_PRESS_BLOCKED_SCREENS.has(screen), screen).toBe(true)
    }
  })

  it('the long press is inert from every screen: no navigation, no commands', () => {
    const needsBoot = (screen: MerchantScreenId): boolean =>
      screen !== 'BOOT_CONNECTING' && screen !== 'GUARD_UNPAIRED' && screen !== 'GUARD_ORIGIN'
    for (const screen of [...MERCHANT_ROUTE_SCREENS, ...GUARD_SCREENS]) {
      const h = needsBoot(screen) ? assistantHarness() : createVoiceHarness()
      driveTo(h, screen)
      const before = h.sent.length
      h.app.handleAssistantLongPress()
      expect(screenOf(h), screen).toBe(screen)
      expect(h.sent.slice(before), screen).toEqual([])
    }
  })

  it('double-tap during an assistant run closes the mic first, never navigates, and never sends a financial command', () => {
    const h = assistantHarness()
    askAndListen(h, 'v1')
    const micStopCount = h.mic.calls.filter(c => c.kind === 'stop').length
    h.app.handleDoubleTapExit()
    // docs/68 C-1: the mic opens at Start (before the ACK) so early words can be buffered.
    expect(h.mic.calls[0]).toEqual({ kind: 'start', arg: 'pending-ack' })
    expect(h.mic.calls.filter(c => c.kind === 'stop').length).toBe(micStopCount + 1)
    expect(h.app.getState().flow.voice).toBeNull()
    expect(h.app.getState().nav.voice.phase).toBe('IDLE')
    expect(orderMutating(h)).toEqual([])
    expect(h.mic.calls.at(-1)?.kind).toBe('stop')
  })
})

// ---------------------------------------------------------------------------
// §3.4 rule 1: safety — no assistant frame ever mutates an order draft
// ---------------------------------------------------------------------------

describe('M8C safety: assistant frames never mutate orders (docs/67 §3.4 rule 1)', () => {
  it('delivering any assistant frame (fresh or stale) sends zero outbound commands from every state', () => {
    for (const screen of ['HOME_DASHBOARD', 'NEW_CHARGE_HUB', 'VOICE_CHARGE', 'CONFIRM_CHARGE', 'ACTIVE_ORDER_QUEUE', 'HISTORY_LIST'] as const) {
      for (const id of ['fresh', 'rogue']) {
          const h = assistantHarness()
          if (screen === 'CONFIRM_CHARGE') {
            open(h, 'new')
            focusRow(h, 'prepare')
            click(h) // [Prepare Draft]
            h.app.handleConfirmDraft(confirmFrame('d1'))
            expect(screenOf(h)).toBe('CONFIRM_CHARGE')
          } else if (screen !== 'HOME_DASHBOARD') {
            driveTo(h, screen)
          }
          // Some screens hold an active run; deliver frames both mid-run and idle.
          const before = h.sent.length
          h.app.handleAssistantAnswer(answerFrame(id) as AssistantAnswerMessage)
          h.app.handleAssistantClarify(clarifyFrame(id) as AssistantClarifyMessage)
          h.app.handleCaptureStats(captureStatsFrame(id))
          expect(h.sent.slice(before), `${screen}/${id}`).toEqual([])
          expect(screenOf(h), `${screen}/${id}`).toBe(screen)
        }
      }
  })

  it('a fresh answer/clarify on an active run ends it without any order-mutating command (walked with gestures)', () => {
    // Deterministic walk: interleave gestures with assistant frames on an active run. The
    // invariant is precise: the assistant frames themselves send NOTHING (no prepare_charge,
    // confirm, cancel, discard_draft, or any other command), and the read-only ANSWER rows
    // stay inert under Click. Financial commands remain reachable only through the explicit
    // hub -> card -> Down -> Send path, untouched here.
    let seed = 20261127
    const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648)
    for (let walk = 0; walk < 60; walk += 1) {
      const h = assistantHarness()
      open(h, 'voice')
      click(h) // STARTING (listen_start sent)
      h.app.handleVoiceListening(listening(`w${walk}`))
      if (rnd() < 0.4) h.app.handleVoiceTranscript(transcript(`w${walk}`, 'how much did I make today'))
      click(h) // [Stop Listening] -> listen_stop
      h.app.handleVoiceProcessing(processing(`w${walk}`))
      const before = h.sent.length
      if (rnd() < 0.5) {
        h.app.handleAssistantAnswer(
          answerFrame(`w${walk}`, {
            title: 'TODAY',
            lines: ['3 sales', '4.5 GRAM'],
            items: [
              { code: 'TILL-A', customer: 'alex', amount_nano: '1500000000', status: 'paid', at: '2026-11-26' },
              { code: 'TILL-B', customer: 'bob', amount_nano: '2000000000', status: 'pending', at: '2026-11-26' },
            ],
          }),
        )
        expect(sub(h), `walk ${walk}`).toBe('ANSWER')
        h.app.handleCaptureStats(captureStatsFrame(`w${walk}`))
        expect(h.sent.slice(before), `walk ${walk}`).toEqual([])
        // ANSWER rows are inert: click every page row, send nothing, go nowhere.
        for (const rowId of [...h.app.getState().lensView.rowIds]) {
          if (rowId.startsWith('page:')) {
            focusRow(h, rowId)
            click(h)
            expect(screenOf(h)).toBe('VOICE_CHARGE')
          }
        }
        expect(h.sent.slice(before), `walk ${walk}`).toEqual([])
        assertMirrorAndBudget(h)
      } else {
        h.app.handleAssistantClarify(
          clarifyFrame(`w${walk}`, { candidates: [CUSTOMER('alex'), CUSTOMER('bob')] }),
        )
        expect(sub(h), `walk ${walk}`).toBe('CLARIFY')
        h.app.handleCaptureStats(captureStatsFrame(`w${walk}`))
        expect(h.sent.slice(before), `walk ${walk}`).toEqual([])
        assertMirrorAndBudget(h)
        // Focus walks the pick list; nothing is sent until an explicit pick.
        down(h)
        down(h)
        expect(h.sent.slice(before), `walk ${walk}`).toEqual([])
      }
      expect(orderMutating(h), `walk ${walk}`).toEqual([])
      expect(h.sent.filter(c => c.type === 'discard_draft'), `walk ${walk}`).toEqual([])
    }
  })

  it('every sub-state (M8 + M8C) is within budget with the assistant capability', () => {
    const seen = new Set<string>()
    const h = assistantHarness()
    open(h, 'voice')
    seen.add(sub(h))
    click(h)
    seen.add(sub(h))
    h.app.handleVoiceListening(listening('a'))
    seen.add(sub(h))
    click(h)
    h.app.handleVoiceProcessing(processing('a'))
    seen.add(sub(h))
    h.app.handleAssistantAnswer(answerFrame('a'))
    seen.add(sub(h))
    assertMirrorAndBudget(h)
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('b'))
    click(h)
    h.app.handleVoiceProcessing(processing('b'))
    h.app.handleAssistantClarify(clarifyFrame('b', { candidates: [CUSTOMER('alex'), CUSTOMER('bob')] }))
    seen.add(sub(h))
    assertMirrorAndBudget(h)
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('c'))
    click(h)
    h.app.handleVoiceProcessing(processing('c'))
    h.app.handleVoiceProposal(proposal('c', { customer: CUSTOMER('bob'), amount_nano: '1000000000' }))
    seen.add(sub(h))
    // PROPOSAL_PARTIAL: amount heard, customer not (fresh harness: hub selection has no
    // customer and the roster has more than one, so the merge keeps customer null).
    const partial = assistantHarness()
    open(partial, 'voice')
    click(partial)
    partial.app.handleVoiceListening(listening('d'))
    click(partial)
    partial.app.handleVoiceProcessing(processing('d'))
    partial.app.handleVoiceProposal(proposal('d', { amount_nano: '2000000000' }))
    seen.add(sub(partial))
    assertMirrorAndBudget(partial)
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('e'))
    click(h)
    h.app.handleVoiceProcessing(processing('e'))
    h.app.handleVoiceProposal(proposal('e', { candidates: [CUSTOMER('alex'), CUSTOMER('bob')] }))
    seen.add(sub(h))
    focusRow(h, 'again')
    click(h)
    h.app.handleVoiceListening(listening('f'))
    click(h)
    h.app.handleVoiceProcessing(processing('f'))
    h.app.handleVoiceProposal(refusal('f', 'Only GRAM charges are supported', 'five dollars'))
    seen.add(sub(h))
    focusRow(h, 'again')
    click(h)
    h.app.handleServerError({ type: 'error', stage: 'voice', message: 'parser failed' })
    seen.add(sub(h))
    // NOT_CONFIGURED: assistant capability but the mic gates closed (no ?voice=sim flag).
    const gated = createVoiceHarness({ kitFlag: false })
    bootVoice(gated, assistantSnapshot())
    open(gated, 'voice')
    seen.add(sub(gated))
    assertMirrorAndBudget(gated)
    expect([...seen].sort()).toEqual([...VOICE_CHARGE_SUBSTATES].sort())
  })
})

void focusOf
void up
