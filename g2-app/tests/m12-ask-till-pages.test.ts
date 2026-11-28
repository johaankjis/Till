/**
 * M12 Ask Till answer-page investigation (docs/87 observation 4, docs/88 §4.C).
 *
 * "The answer on page one was correct. Whether the later pages are useful and not blank
 * must be checked." Every case below renders through the REAL `MerchantApp` (a booted
 * voice harness, a real run, a real `assistant_answer`), then walks EVERY page with Down:
 *
 * - no page is fully blank (both primary lines empty);
 * - no page repeats the previous page's content verbatim (no redundant pagination);
 * - short answers stay on ONE page;
 * - every page row stays read-only (Click sends nothing, moves nowhere);
 * - a line the server sent as an EMPTY string carries nothing to read: it is dropped at
 *   acceptance so it can never produce a blank line page (the M11 fix covered the
 *   no-lines case; this closes the empty-STRING case);
 * - items with long handles keep their complete handle-only line (safe identity).
 */
import { describe, expect, it } from 'vitest'
import { answerPageCount } from '../src/merchant-model'
import { answerFrame, assistantSnapshot, ENDPOINT } from './m8c-helpers'
import { bootVoice, createVoiceHarness, type VoiceHarness } from './m8-helpers'
import { click, down, type Harness } from './m7b-helpers'
import type { AssistantAnswerMessage } from '../src/types'

const HANDLE_32 = 'merchant_vip_customer_dubai_2026'

const item = (code: string, customer: string, amountNano: string, status = 'paid') => ({
  code,
  customer,
  amount_nano: amountNano,
  status,
  at: '2026-11-26T12:00:00Z',
})

interface RenderedPage {
  status: string
  primary: string[]
  footer: string[]
}

const linesOf = (h: Harness): RenderedPage => {
  const v = h.app.getState().lensView
  return {
    status: v.regions.status,
    primary: v.regions.primary.split('\n'),
    footer: v.regions.footer.split('\n'),
  }
}

/** Boots a real harness and drives a run to the finished ANSWER (simulated path: no mic). */
function runToAnswer(answer: AssistantAnswerMessage): VoiceHarness {
  const h = createVoiceHarness({ kitFlag: false, attachHooks: false })
  bootVoice(h, assistantSnapshot())
  const started = h.app.startSimulatedVoice('How much did I make today?')
  expect(started.started, 'simulated run started').toBe(true)
  h.app.handleVoiceListening({ type: 'listening', voice_id: 'v1', simulation: true, endpoint: ENDPOINT })
  click(h) // [Stop Listening]
  h.app.handleVoiceProcessing({ type: 'processing', voice_id: 'v1' })
  h.app.handleAssistantAnswer(answer)
  expect(h.app.getState().nav.voice.phase, 'answer frame accepted').toBe('ANSWER')
  return h
}

/** Walks every page of the current answer with Down; returns each rendered page in order. */
function walkPages(h: VoiceHarness): RenderedPage[] {
  const rows = h.app.getState().lensView.rowIds.filter(id => id.startsWith('page:'))
  const pages: RenderedPage[] = []
  for (let i = 0; i < rows.length; i += 1) {
    if (i > 0) down(h)
    pages.push(linesOf(h))
  }
  expect(pages.length).toBe(rows.length)
  return pages
}

/** The observation-4 invariants: no blank page, no redundant page, budgets hold. */
function assertUsefulPages(h: VoiceHarness): RenderedPage[] {
  const pages = walkPages(h)
  expect(pages.length).toBeGreaterThan(0)
  for (const [i, page] of pages.entries()) {
    expect(
      page.primary.some(l => l.length > 0),
      `page ${i + 1} is not blank`,
    ).toBe(true)
    expect(h.app.getState().lensView.budgetViolations).toEqual([])
    if (i > 0) {
      expect(
        page.primary.join('\n') === pages[i - 1].primary.join('\n') && page.status === pages[i - 1].status,
        `page ${i + 1} repeats page ${i}`,
      ).toBe(false)
    }
  }
  return pages
}

describe('M12 observation 4: real answers, every page rendered', () => {
  it('a short answer stays on ONE page (no redundant pagination)', () => {
    const h = runToAnswer(answerFrame('v1', { title: 'TODAY', lines: ['3 sales', '4.5 GRAM'], items: [] }))
    expect(answerPageCount(h.app.getState().nav.voice.answer)).toBe(1)
    const pages = assertUsefulPages(h)
    expect(pages).toHaveLength(1)
    expect(pages[0].status).toBe('ASK TILL | TODAY')
    expect(pages[0].primary).toEqual(['3 sales', '4.5 GRAM'])
    expect(pages[0].footer).toEqual(['Page 1/1 | read only', 'Down: [+ New Charge]'])
  })

  it('a one-line answer still stays on one page (the second line is simply blank)', () => {
    const h = runToAnswer(answerFrame('v1', { lines: ['2 pending'], items: [] }))
    expect(answerPageCount(h.app.getState().nav.voice.answer)).toBe(1)
    const pages = assertUsefulPages(h)
    expect(pages[0].primary).toEqual(['2 pending', ''])
  })

  it('lines + items: every page carries content, pages advance, nothing is blank', () => {
    const h = runToAnswer(
      answerFrame('v1', {
        lines: ['3 sales', '4.5 GRAM', 'Best: 2 GRAM'],
        items: [item('TILL-000000000001', 'alex', '1500000000'), item('TILL-000000000002', 'bob', '2000000000', 'pending')],
      }),
    )
    expect(answerPageCount(h.app.getState().nav.voice.answer)).toBe(3) // 2 line pages + 1 item page
    const pages = assertUsefulPages(h)
    expect(pages[0].primary).toEqual(['3 sales', '4.5 GRAM'])
    expect(pages[1].primary).toEqual(['Best: 2 GRAM', ''])
    expect(pages[2].status).toBe('ASK TILL | TODAY | ORDERS')
    expect(pages[2].primary).toEqual(['@alex 1.5 GRAM PAID', '@bob 2 GRAM WAITING'])
    expect(pages[2].footer).toEqual(['Page 3/3 | read only', 'Down: [+ New Charge]'])
  })

  it('an items-only answer starts its pages at page 0 (no blank first page)', () => {
    const h = runToAnswer(
      answerFrame('v1', {
        title: 'CUSTOMERS',
        lines: [],
        items: [item('TILL-Q00000000001', 'alex', '1500000000'), item('TILL-H00000000002', 'bob', '2000000000', 'pending')],
      }),
    )
    expect(answerPageCount(h.app.getState().nav.voice.answer)).toBe(1)
    const pages = assertUsefulPages(h)
    expect(pages[0].primary).toEqual(['@alex 1.5 GRAM PAID', '@bob 2 GRAM WAITING'])
    expect(pages[0].footer).toEqual(['Page 1/1 | read only', 'Down: [+ New Charge]'])
  })

  it('five items page in pairs; the odd last page keeps its single item (never blank)', () => {
    const h = runToAnswer(
      answerFrame('v1', {
        lines: [],
        items: [
          item('TILL-000000000001', 'alex', '100000000'),
          item('TILL-000000000002', 'bob', '200000000'),
          item('TILL-000000000003', 'maria_santos', '300000000'),
          item('TILL-000000000004', 'johaan_jis', '400000000'),
          item('TILL-000000000005', 'maria_coffee_roasters', '500000000', 'pending'),
        ],
      }),
    )
    expect(answerPageCount(h.app.getState().nav.voice.answer)).toBe(3)
    const pages = assertUsefulPages(h)
    expect(pages[2].primary[0]).toBe('@maria_coffee_roasters 0.5') // the 22-char handle leaves no room for GRAM WAITING
    expect(pages[2].footer[0]).toBe('Page 3/3 | read only')
  })

  it('a lone item with a 32-character handle keeps its full handle line AND its detail', () => {
    const h = runToAnswer(
      answerFrame('v1', {
        lines: [],
        items: [item('TILL-000000000001', HANDLE_32, '3000000000')],
      }),
    )
    const pages = assertUsefulPages(h)
    expect(pages[0].primary).toEqual([`@${HANDLE_32}`, '3 GRAM PAID'])
  })

  it('EMPTY sent lines are dropped: they can never create a blank line page', () => {
    const h = runToAnswer(
      answerFrame('v1', {
        lines: ['3 sales', '', '4.5 GRAM'],
        items: [],
      }),
    )
    // The two REAL lines stay; the empty one is gone, so one page, none blank.
    expect(h.app.getState().nav.voice.answer?.lines).toEqual(['3 sales', '4.5 GRAM'])
    expect(answerPageCount(h.app.getState().nav.voice.answer)).toBe(1)
    const pages = assertUsefulPages(h)
    expect(pages[0].primary).toEqual(['3 sales', '4.5 GRAM'])
  })

  it('an answer of ONLY empty lines has no line pages at all (honest, not blank)', () => {
    const h = runToAnswer(
      answerFrame('v1', {
        lines: ['', ''],
        items: [item('TILL-000000000001', 'alex', '1500000000')],
      }),
    )
    expect(h.app.getState().nav.voice.answer?.lines).toEqual([])
    expect(answerPageCount(h.app.getState().nav.voice.answer)).toBe(1)
    const pages = assertUsefulPages(h)
    expect(pages[0].primary).toEqual(['@alex 1.5 GRAM PAID', ''])
  })

  it('every page stays read-only: Click on a page sends nothing and moves nowhere', () => {
    const h = runToAnswer(
      answerFrame('v1', {
        lines: ['3 sales', '4.5 GRAM', 'Best: 2 GRAM'],
        items: [item('TILL-000000000001', 'alex', '1500000000')],
      }),
    )
    const before = h.sent.length
    for (const rowId of h.app.getState().lensView.rowIds.filter(id => id.startsWith('page:'))) {
      // Focus the page row (Down only; the row ring is stable) and Click it.
      while (h.app.getState().lensView.focusedRowId !== rowId) down(h)
      click(h)
      expect(h.app.getState().merchantScreen).toBe('VOICE_CHARGE')
    }
    expect(h.sent.length).toBe(before)
    expect(
      h.sent.filter(c => c.type === 'prepare_charge' || c.type === 'confirm' || c.type === 'cancel'),
    ).toEqual([])
  })
})

describe('M12 observation 4 finding (docs/87 §2.4): page-1 correctness is preserved', () => {
  it('page 1 of a rich answer shows the title and the first sent lines, exactly as sent', () => {
    const h = runToAnswer(
      answerFrame('v1', {
        lines: ['3 sales', '4.5 GRAM', 'Best: 2 GRAM', 'Newest 12:00'],
        items: [item('TILL-000000000001', 'alex', '1500000000')],
      }),
    )
    const first = linesOf(h)
    expect(first.status).toBe('ASK TILL | TODAY')
    expect(first.primary).toEqual(['3 sales', '4.5 GRAM'])
    expect(first.footer).toEqual(['Page 1/3 | read only', 'Down: more'])
    // The stored answer keeps the server's lines verbatim (only true empty strings drop).
    expect(h.app.getState().nav.voice.answer?.lines).toEqual(['3 sales', '4.5 GRAM', 'Best: 2 GRAM', 'Newest 12:00'])
  })
})
