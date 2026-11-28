/**
 * M11 concise Ask Till answer page tests (docs/84 § "Client and wire interface").
 *
 * "Avoid redundant answer pagination when the answer fits; preserve safe identity and
 * overflow handling." These tests pin:
 * - the parity cases the M10 tour froze: a two-line answer stays ONE read-only page with
 *   its `Page 1/1` footer, and a 4-line + 4-item answer keeps its four pages;
 * - the M11 fix: an answer with NO lines never pads a blank first page - items start at
 *   page 0 and a fully empty answer shows no page rows at all (and stays honest);
 * - safe identity + overflow: items render exactly as sent, a 32-character handle stays
 *   a complete handle-only line, and every page row stays read-only (Click sends nothing).
 */
import { describe, expect, it } from 'vitest'
import { answerPageCount, voiceChargeSubstate } from '../src/merchant-model'
import { answerFrame, assistantSnapshot, ENDPOINT } from './m8c-helpers'
import { bootVoice, createVoiceHarness, listening, processing, type VoiceHarness } from './m8-helpers'
import { click, down, open, type Harness } from './m7b-helpers'
import type { AssistantAnswerView } from '../src/merchant-model'
import type { AssistantAnswerMessage } from '../src/types'

const HANDLE_32 = 'merchant_vip_customer_dubai_2026'

const answerBody = (fields: Partial<Omit<AssistantAnswerMessage, 'type' | 'voice_id'>>): AssistantAnswerMessage =>
  answerFrame('v1', fields)

/** The stored read-only answer view (docs/67 §3.2) built from a wire frame. */
const answerView = (frame: AssistantAnswerMessage): AssistantAnswerView => ({
  voiceId: frame.voice_id,
  query: frame.query,
  title: frame.title,
  lines: [...frame.lines],
  items: [...frame.items],
  transcript: frame.transcript,
  simulation: frame.simulation,
})

const lines = (h: Harness) => {
  const v = h.app.getState().lensView
  return {
    status: v.regions.status,
    primary: v.regions.primary.split('\n'),
    footer: v.regions.footer.split('\n'),
    rowIds: v.rowIds as readonly string[],
    focused: v.focusedRowId,
  }
}

/** Drives a booted harness to a finished ANSWER. `sim` runs the offline simulated voice path
 *  (the only path a `{ kitFlag: false }` harness can start); otherwise the native run. */
function driveToAnswer(h: VoiceHarness, answer: AssistantAnswerMessage, sim = false): void {
  if (sim) {
    const started = h.app.startSimulatedVoice('How much did I make today?')
    expect(started.started, 'simulated run started').toBe(true)
    h.app.handleVoiceListening(listening('v1', true, ENDPOINT))
  } else {
    open(h, 'voice') // Ask Till (the single voice entry point)
    click(h) // [Start Listening]
    h.app.handleVoiceListening(listening('v1', false, ENDPOINT))
  }
  click(h) // [Stop Listening]
  h.app.handleVoiceProcessing(processing('v1'))
  h.app.handleAssistantAnswer(answer)
  expect(h.app.getState().nav.voice.phase, 'answer frame accepted').toBe('ANSWER')
}

const answerHarness = (
  answer: AssistantAnswerMessage,
  options?: Parameters<typeof createVoiceHarness>[0],
  sim = false,
) => {
  const h = createVoiceHarness(options)
  bootVoice(h, assistantSnapshot())
  driveToAnswer(h, answer, sim)
  return h
}

const sub = (h: VoiceHarness) =>
  voiceChargeSubstate({ nav: h.app.getState().nav, flow: h.app.getState().flow, nativeAudioAttached: false })

describe('M11 answerPageCount (concise pages; no redundant blank first page)', () => {
  it('counts pages only for actual lines and item pairs', () => {
    expect(answerPageCount(null)).toBe(0)
    expect(answerPageCount(answerView(answerBody({ lines: ['3 sales', '4.5 GRAM'], items: [] })))).toBe(1)
    expect(answerPageCount(answerView(answerBody({ lines: ['2 pending'], items: [] })))).toBe(1)
    expect(answerPageCount(answerView(answerBody({ lines: ['a', 'b', 'c'], items: [] })))).toBe(2)
    expect(answerPageCount(answerView(answerBody({ lines: ['a', 'b', 'c', 'd'], items: [] })))).toBe(2)
    expect(
      answerPageCount(
        answerView(
          answerBody({
            lines: ['a', 'b', 'c', 'd'],
            items: [{ code: 'TILL-A', customer: 'alex', amount_nano: '1', status: 'paid', at: '2026-11-26' }],
          }),
        ),
      ),
    ).toBe(3)
    // M11: no blank first page when the answer has no lines.
    expect(
      answerPageCount(
        answerView(
          answerBody({
            lines: [],
            items: [{ code: 'TILL-A', customer: 'alex', amount_nano: '1', status: 'paid', at: '2026-11-26' }],
          }),
        ),
      ),
    ).toBe(1)
    expect(
      answerPageCount(
        answerView(
          answerBody({
            lines: [],
            items: [1, 2, 3, 4].map(i => ({ code: `TILL-${i}`, customer: 'alex', amount_nano: '1', status: 'paid', at: '2026-11-26' })),
          }),
        ),
      ),
    ).toBe(2)
    // M11: a fully empty answer has no pagination at all.
    expect(answerPageCount(answerView(answerBody({ lines: [], items: [] })))).toBe(0)
  })
})

describe('M11 answer pages: parity with the frozen M10 tour', () => {
  it('keeps a two-line answer a single read-only page (Page 1/1 footer)', () => {
    const h = answerHarness(answerBody({ title: 'TODAY', lines: ['3 sales', '4.5 GRAM'] }), {
      kitFlag: false,
      attachHooks: false,
    }, true)
    expect(sub(h)).toBe('ANSWER')
    const view = lines(h)
    expect(view.rowIds).toEqual(['page:0', 'new', 'home'])
    expect(view.focused).toBe('page:0')
    expect(view.status).toBe('ASK TILL | TODAY')
    expect(view.primary).toEqual(['3 sales', '4.5 GRAM'])
    expect(view.footer).toEqual(['Page 1/1 | read only', 'Down: [+ New Charge]'])
  })

  it('keeps the four pages of a 4-line + 3-item answer (overflow preserved)', () => {
    const h = answerHarness(
      answerBody({
        title: 'TODAY',
        lines: ['3 sales', '4.5 GRAM', 'Best: 2 GRAM', 'Newest 12:00'],
        items: [
          { code: 'TILL-000000000001', customer: 'customer_1', amount_nano: '1000000000', status: 'paid', at: '2026-11-26T12:00:00Z' },
          { code: 'TILL-000000000002', customer: 'customer_2', amount_nano: '2000000000', status: 'pending', at: '2026-11-26T11:00:00Z' },
          { code: 'TILL-000000000003', customer: HANDLE_32, amount_nano: '3000000000', status: 'paid', at: '2026-11-26T10:00:00Z' },
        ],
      }),
    )
    expect(answerPageCount(h.app.getState().nav.voice.answer)).toBe(4)
    expect(h.app.getState().lensView.rowIds).toEqual(['page:0', 'page:1', 'page:2', 'page:3', 'again', 'new', 'home'])
    // Pages 0/1: the sent lines, exactly as sent.
    expect(lines(h).status).toBe('ASK TILL | TODAY')
    expect(lines(h).primary).toEqual(['3 sales', '4.5 GRAM'])
    expect(lines(h).footer).toEqual(['Page 1/4 | read only', 'Down: more'])
    down(h)
    expect(lines(h).primary).toEqual(['Best: 2 GRAM', 'Newest 12:00'])
    expect(lines(h).footer).toEqual(['Page 2/4 | read only', 'Down: more'])
    // Page 3/4: the first item pair, exactly as sent.
    down(h)
    const pair = lines(h)
    expect(pair.status).toBe('ASK TILL | TODAY | ORDERS')
    expect(pair.primary).toEqual(['@customer_1 1 GRAM PAID', '@customer_2 2 GRAM WAITING'])
    expect(pair.footer).toEqual(['Page 3/4 | read only', 'Down: more'])
    // Page 4/4 (last): the lone 32-char-handle item keeps its complete handle line and its
    // amount + state on the free second line (safe identity, never truncated).
    down(h)
    const last = lines(h)
    expect(last.status).toBe('ASK TILL | TODAY | ORDERS')
    expect(last.primary).toEqual([`@${HANDLE_32}`, '3 GRAM PAID'])
    expect(last.footer).toEqual(['Page 4/4 | read only', 'Down: [Speak Again]'])
  })
})

describe('M11 answer pages: no redundant pagination when the answer fits', () => {
  it('starts item pages at page 0 when no lines were sent (no blank first page)', () => {
    const h = answerHarness(
      answerBody({
        title: 'CUSTOMERS',
        lines: [],
        items: [
          { code: 'TILL-Q00000000001', customer: 'alex', amount_nano: '1500000000', status: 'paid', at: '2026-11-26T12:00:00Z' },
          { code: 'TILL-H00000000002', customer: 'bob', amount_nano: '2000000000', status: 'pending', at: '2026-11-26T11:00:00Z' },
        ],
      }),
      { kitFlag: false, attachHooks: false },
      true,
    )
    expect(sub(h)).toBe('ANSWER')
    const view = lines(h)
    // ONE page, showing the items directly; the old behaviour padded a blank lines page first.
    expect(view.rowIds).toEqual(['page:0', 'new', 'home'])
    // The full title does not fit with the list suffix; the short list header is used.
    expect(view.status).toBe('ASK TILL | ORDERS')
    expect(view.primary).toEqual(['@alex 1.5 GRAM PAID', '@bob 2 GRAM WAITING'])
    expect(view.footer).toEqual(['Page 1/1 | read only', 'Down: [+ New Charge]'])
  })

  it('shows no page rows at all for a fully empty answer, and stays honest', () => {
    const h = answerHarness(answerBody({ title: 'TODAY', lines: [], items: [] }), {
      kitFlag: false,
      attachHooks: false,
    }, true)
    expect(sub(h)).toBe('ANSWER')
    const view = lines(h)
    expect(view.rowIds).toEqual(['new', 'home'])
    expect(view.rowIds.some(id => id.startsWith('page:'))).toBe(false)
    expect(view.status).toBe('ASK TILL | TODAY')
    expect(view.primary).toEqual(['No answer lines sent', 'Check the companion'])
    // Click on the remaining rows navigates normally; leaving Ask Till clears the
    // server-side assistant context (docs/67 §3.3) and nothing order-mutating is sent.
    const before = h.sent.length
    open(h, 'new')
    expect(h.app.getState().merchantScreen).toBe('NEW_CHARGE_HUB')
    expect(h.sent.slice(before)).toEqual([{ type: 'assistant_reset' }])
    expect(
      h.sent.filter(c => c.type === 'prepare_charge' || c.type === 'confirm' || c.type === 'cancel'),
    ).toEqual([])
  })

  it('keeps every page row read-only: Click sends nothing and goes nowhere', () => {
    const h = answerHarness(
      answerBody({
        title: 'TODAY',
        lines: [],
        items: [1, 2, 3].map(i => ({ code: `TILL-00000000000${i}`, customer: `customer_${i}`, amount_nano: `${i}`, status: 'paid', at: '2026-11-26' })),
      }),
    )
    const before = h.sent.length
    for (const rowId of h.app.getState().lensView.rowIds.filter(id => id.startsWith('page:'))) {
      open(h, rowId)
      expect(h.app.getState().merchantScreen).toBe('VOICE_CHARGE')
      expect(h.app.getState().lensView.focusedRowId).toBe(rowId)
    }
    expect(h.sent.length).toBe(before)
  })
})