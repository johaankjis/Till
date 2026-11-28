/**
 * M12 answer-line wrap tests (docs/87 observation 4, kit rehearsal on the REAL backend;
 * manager order after 8f124d1).
 *
 * Backend answer lines may be up to MAX_LINE_CHARS = 44 (the shared Ask Till contract,
 * `assistant-contract.ts` / `assistant_contracts.py`, unchanged). The lens line budget
 * is 28; before M12 any 29-44 char line rendered the useless `(see companion)`
 * placeholder (the kit-rehearsal "useless page 2" of a TODAY_SALES answer).
 *
 * The fix: answer lines WRAP at word boundaries onto lens lines (a single over-long
 * token is hard-split; characters are never dropped silently - only an explicit
 * trailing `..` when even two lines cannot hold it), then paginate as usual.
 *
 * These tests drive the REAL `MerchantApp` (booted voice harness, real run, real
 * `assistant_answer`) with the EXACT backend line templates of every query kind
 * (`backend/app/assistant_queries.py`, read-only reference) at 28/31/38/44-char lengths
 * and four time zones, and assert:
 * - never `(see companion)` for an answer line;
 * - zero budget violations on every page;
 * - no blank and no duplicate page;
 * - every character of every line is on the lens (wrapped exactly as `wrapAnswerLine`);
 * - short answers stay on one page; footer/page grammar and read-only pages unchanged.
 */
import { describe, expect, it } from 'vitest'
import { answerPageCount, wrapAnswerLine, wrappedAnswerLines, type AssistantAnswerView } from '../src/merchant-model'
import { formatGram } from '../src/money'
import { answerFrame, assistantSnapshot, ENDPOINT } from './m8c-helpers'
import { bootVoice, createVoiceHarness, type VoiceHarness } from './m8-helpers'
import { click, down, type Harness } from './m7b-helpers'
import type { AssistantAnswerMessage } from '../src/types'

const HANDLE_32 = 'merchant_vip_customer_dubai_2026'
const ZONES = ['Asia/Dubai', 'Europe/London', 'America/Argentina/Buenos_Aires', 'America/Indiana/Indianapolis']

// ---------------------------------------------------------------------------
// Backend template helpers (assistant_queries.py, read-only reference) so every
// fixture line below is EXACTLY what the real backend serialises.
// ---------------------------------------------------------------------------

/** `fit` (assistant_queries.py): ASCII, at most `limit` chars, else cut + trailing '..'. */
const fit = (text: string, limit = 44): string => (text.length <= limit ? text : `${text.slice(0, limit - 2)}..`)

/** `name_part` (assistant_queries.py): a username cut to `limit` with '..'. */
const namePart = (name: string, limit = 20): string =>
  name.length <= limit ? name : `${name.slice(0, limit - 2)}..`

/** `plural` (assistant_queries.py). */
const plural = (n: number, word: string): string => `${n} ${word}${n === 1 ? '' : 's'}`

/** `gram` (assistant_queries.py): `format_gram` + ' GRAM'. */
const gram = (nano: string): string => `${formatGram(nano)} GRAM`

/** TODAY_SALES line 3 (assistant_queries.py:_today_sales): the business day + zone. */
const businessDayLine = (date: string, zone: string): string =>
  fit(`Business day ${date} (${zone.split('/').slice(-1)[0].replace(/_/g, ' ')})`)

/** The CUSTOMERS line builder (assistant_queries.py:_customers), faithfully. */
const buildCustomerLines = (names: string[]): string[] => {
  const lines = [plural(names.length, 'customer')]
  let shown = 0
  for (let i = 0; i < 3; i += 1) {
    if (shown >= names.length) break
    let line = ''
    while (shown < names.length) {
      const piece = namePart(names[shown], 30)
      const candidate = line ? `${line}, ${piece}` : piece
      if (candidate.length > 44) break
      line = candidate
      shown += 1
    }
    lines.push(line)
  }
  if (shown < names.length) {
    const more = `+${names.length - shown} more`
    const last = lines[lines.length - 1]
    lines[lines.length - 1] = last.length + 2 + more.length <= 44 ? `${last}, ${more}` : more
  }
  return lines
}

const item = (code: string, customer: string, amountNano: string, status = 'paid') => ({
  code,
  customer,
  amount_nano: amountNano,
  status,
  at: '2026-11-28T12:00:00Z',
})

const linesOf = (h: Harness) => {
  const v = h.app.getState().lensView
  return {
    status: v.regions.status,
    primary: v.regions.primary.split('\n'),
    footer: v.regions.footer.split('\n'),
    rows: v.rowIds as readonly string[],
    violations: v.budgetViolations as readonly string[],
  }
}

/** Boots a real harness and drives a simulated run to the finished ANSWER. */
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

/** Walks every page with Down; returns the rendered page list. */
function walkPages(h: VoiceHarness) {
  const rows = h.app.getState().lensView.rowIds.filter(id => id.startsWith('page:'))
  const pages = []
  for (let i = 0; i < rows.length; i += 1) {
    if (i > 0) down(h)
    pages.push(linesOf(h))
  }
  return { pages, rows }
}

/**
 * The observation-4 invariants for a full answer, plus the exact reconstruction: the
 * concatenated primary lines of the LINE pages equal `wrappedAnswerLines` (every
 * character of every line is on the lens), and the item pages render the items.
 * Returns the walked pages so callers can assert exact page contents.
 */
function assertAnswerPages(h: VoiceHarness) {
  const view = h.app.getState().nav.voice.answer as AssistantAnswerView
  const { pages, rows } = walkPages(h)
  const expected = answerPageCount(view)
  expect(rows.length, 'row count matches the page count').toBe(expected)
  expect(pages.length).toBe(expected)
  expect(expected).toBeGreaterThan(0)

  const wrapped = wrappedAnswerLines(view)
  const linesPages = wrapped.length > 0 ? Math.ceil(wrapped.length / 2) : 0
  const itemsPages = Math.ceil(view.items.length / 2)
  expect(linesPages + itemsPages).toBe(expected)

  const seenPrimaries: string[] = []
  for (const [i, page] of pages.entries()) {
    // Never the placeholder, never a violation, never blank, never a duplicate page.
    for (const region of [page.status, page.primary.join('\n'), page.footer.join('\n')]) {
      expect(region, `page ${i + 1}: no placeholder`).not.toContain('see companion')
    }
    expect(page.violations, `page ${i + 1}: zero budget violations`).toEqual([])
    expect(page.primary.some(l => l.length > 0), `page ${i + 1}: not blank`).toBe(true)
    if (i > 0) {
      const duplicate =
        page.primary.join('\n') === pages[i - 1].primary.join('\n') && page.status === pages[i - 1].status
      expect(duplicate, `page ${i + 1}: not a duplicate page`).toBe(false)
    }
    // The page footer grammar stays `Page n/N | read only`.
    expect(page.footer[0]).toBe(`Page ${i + 1}/${expected} | read only`)
    if (i < linesPages) {
      seenPrimaries.push(...page.primary)
    }
  }
  // The line pages hold exactly the wrapped lens lines (padded with '' on an odd page).
  expect(seenPrimaries).toEqual([...wrapped, ...(wrapped.length % 2 === 1 ? [''] : [])])
  // Read-only: Click on every page row sends nothing.
  const before = h.sent.length
  for (const rowId of rows) {
    while (h.app.getState().lensView.focusedRowId !== rowId) down(h)
    click(h)
    expect(h.app.getState().merchantScreen).toBe('VOICE_CHARGE')
  }
  expect(h.sent.length).toBe(before)
  return pages
}

// ---------------------------------------------------------------------------
// Pure wrap: exact outputs for the backend line shapes
// ---------------------------------------------------------------------------

describe('M12 wrapAnswerLine: word-boundary wrap at the 28-char lens budget', () => {
  it('fits lines up to 28 chars on one lens line (the boundary included)', () => {
    expect(wrapAnswerLine('Still due: 19.999999999 GRAM')).toEqual(['Still due: 19.999999999 GRAM']) // exactly 28
    expect(wrapAnswerLine('Paid today: 1 order')).toEqual(['Paid today: 1 order'])
    expect(wrapAnswerLine('')).toEqual([])
  })

  it('wraps the TODAY_SALES business-day line at the word boundary for every zone', () => {
    for (const zone of ZONES) {
      const line = businessDayLine('2026-11-28', zone)
      expect(line.length, `${zone}: the backend line fits the 44-char wire budget`).toBeLessThanOrEqual(44)
      const wrapped = wrapAnswerLine(line)
      expect(wrapped, `${zone}: two lens lines`).toHaveLength(2)
      expect(wrapped[0].length).toBeLessThanOrEqual(28)
      expect(wrapped[1].length).toBeLessThanOrEqual(28)
      // Word boundary: the split space is the only character not repeated.
      expect(line.startsWith(wrapped[0])).toBe(true)
      expect(line.endsWith(wrapped[1])).toBe(true)
      expect(line.length - wrapped[0].length - wrapped[1].length).toBe(1)
    }
    expect(wrapAnswerLine(businessDayLine('2026-11-28', 'Asia/Dubai'))).toEqual([
      'Business day 2026-11-28',
      '(Dubai)',
    ])
    expect(wrapAnswerLine(businessDayLine('2026-11-28', 'America/Argentina/Buenos_Aires'))).toEqual([
      'Business day 2026-11-28',
      '(Buenos Aires)',
    ])
    expect(wrapAnswerLine(businessDayLine('2026-11-28', 'America/Indiana/Indianapolis'))).toEqual([
      'Business day 2026-11-28',
      '(Indianapolis)',
    ])
    expect(wrapAnswerLine(businessDayLine('2026-11-28', 'Europe/London'))).toEqual([
      'Business day 2026-11-28',
      '(London)',
    ])
  })

  it('wraps the SYSTEM_STATUS watcher line at its word boundary', () => {
    expect(wrapAnswerLine('Server: connected; watcher healthy')).toEqual([
      'Server: connected; watcher',
      'healthy',
    ])
    expect(wrapAnswerLine('Server: connected; watcher error')).toEqual([
      'Server: connected; watcher',
      'error',
    ])
    expect(wrapAnswerLine('Charges: blocked (watcher)')).toEqual(['Charges: blocked (watcher)'])
    expect(wrapAnswerLine('Payments: simulation (mock)')).toEqual(['Payments: simulation (mock)'])
    expect(wrapAnswerLine('Voice: or-parakeet')).toEqual(['Voice: or-parakeet'])
  })

  it('wraps the CUSTOMER_STATUS long figures at the figure boundary', () => {
    expect(wrapAnswerLine('Open: 10, due 19.999999999 GRAM')).toEqual(['Open: 10, due 19.999999999', 'GRAM'])
    expect(wrapAnswerLine('Paid today: 9 (19.999999999 GRAM)')).toEqual([
      'Paid today: 9 (19.999999999',
      'GRAM)',
    ])
    // The 30-char name_part token has no spaces: hard-split (its own '..' rides line 2).
    expect(wrapAnswerLine(namePart(HANDLE_32, 30))).toEqual(['merchant_vip_customer_dubai_', '..'])
  })

  it('wraps the CUSTOMERS comma lines at their word boundaries', () => {
    expect(wrapAnswerLine('alex, johaan_jis, maria_coffee_roasters')).toEqual([
      'alex, johaan_jis,', // the comma stays on line 1; the space is the split point
      'maria_coffee_roasters',
    ])
    // No split space fits both halves (the 30-char name part has none): hard-split.
    expect(wrapAnswerLine('maria_santos, merchant_vip_customer_dubai_..')).toEqual([
      'maria_santos, merchant_vip_c',
      'ustomer_dubai_..',
    ])
  })

  it('hard-splits a single over-long token without dropping a character', () => {
    expect(wrapAnswerLine('x'.repeat(44))).toEqual(['x'.repeat(28), 'x'.repeat(16)])
    expect(wrapAnswerLine('x'.repeat(45))).toEqual(['x'.repeat(28), 'x'.repeat(17)])
    expect(wrapAnswerLine('x'.repeat(56))).toEqual(['x'.repeat(28), 'x'.repeat(28)])
    // A realistic 44-char fit() line whose only spaces sit before the long token.
    const line = fit(`No orders for ${namePart(HANDLE_32, 30)} yet`)
    expect(line).toBe('No orders for merchant_vip_customer_dubai_..')
    expect(line.length).toBe(44)
    expect(wrapAnswerLine(line)).toEqual(['No orders for merchant_vip_c', 'ustomer_dubai_..'])
  })

  it('keeps every character of any line up to 56 chars (the wire caps lines at 44)', () => {
    for (let len = 29; len <= 56; len += 1) {
      for (const line of [`x`.repeat(len), `word ${'y'.repeat(len - 5)}`, `a b ${'z'.repeat(len - 7)}`]) {
        const wrapped = wrapAnswerLine(line)
        expect(wrapped.length, JSON.stringify(line)).toBeLessThanOrEqual(2)
        const [a, b = ''] = wrapped
        expect(a.length, JSON.stringify(line)).toBeLessThanOrEqual(28)
        expect(b.length, JSON.stringify(line)).toBeLessThanOrEqual(28)
        expect(line.startsWith(a), JSON.stringify(line)).toBe(true)
        if (b.length > 0) expect(line.endsWith(b), JSON.stringify(line)).toBe(true)
        // All characters present except at most the single split space.
        expect(line.length - a.length - b.length, JSON.stringify(line)).toBeLessThanOrEqual(1)
      }
    }
  })

  it('only ever drops characters with an explicit trailing .. (beyond two lens lines)', () => {
    // Defensive path: unreachable through the wire parse (MAX_LINE_CHARS = 44).
    expect(wrapAnswerLine('x'.repeat(57))).toEqual(['x'.repeat(28), `${'x'.repeat(26)}..`])
    const wrapped = wrapAnswerLine('x'.repeat(120))
    expect(wrapped).toHaveLength(2)
    expect(wrapped[0]).toHaveLength(28)
    expect(wrapped[1]).toHaveLength(28)
    expect(wrapped[1].endsWith('..')).toBe(true)
  })
})

// ---------------------------------------------------------------------------
// Real MerchantApp: every query kind with the exact backend templates
// ---------------------------------------------------------------------------

describe('M12 real answers with 29-44 char backend lines: every page on the lens', () => {
  it('TODAY_SALES (the kit-rehearsal defect): the business-day line WRAPS for every zone; the page dump is exact', () => {
    const answer = answerFrame('v1', {
      title: "Today's sales",
      lines: ['Paid today: 1 order', 'Total: 3 GRAM', businessDayLine('2026-11-28', 'Asia/Dubai')],
      items: [item('TILL-7F3K9Q2M6R8X', 'alex', '3000000000')],
    })
    const h = runToAnswer(answer)
    const pages = assertAnswerPages(h)
    // The exact page dump for the evidence scenario: three pages, every character of
    // every line on the lens, and NO '(see companion)' placeholder page.
    expect(pages).toHaveLength(3)
    expect(pages[0]).toMatchObject({
      status: "ASK TILL | Today's sales",
      primary: ['Paid today: 1 order', 'Total: 3 GRAM'],
      footer: ['Page 1/3 | read only', 'Down: more'],
    })
    expect(pages[1]).toMatchObject({
      status: "ASK TILL | Today's sales",
      primary: ['Business day 2026-11-28', '(Dubai)'],
      footer: ['Page 2/3 | read only', 'Down: more'],
    })
    expect(pages[2]).toMatchObject({
      status: 'ASK TILL | ORDERS',
      primary: ['@alex 3 GRAM PAID', ''],
      footer: ['Page 3/3 | read only', 'Down: [+ New Charge]'],
    })
    // Every other zone renders the same answer with no placeholder either.
    for (const zone of ZONES) {
      const zoneAnswer = answerFrame('v1', {
        title: "Today's sales",
        lines: ['Paid today: 1 order', 'Total: 3 GRAM', businessDayLine('2026-11-28', zone)],
        items: [item('TILL-7F3K9Q2M6R8X', 'alex', '3000000000')],
      })
      assertAnswerPages(runToAnswer(zoneAnswer))
    }
  })

  it('TODAY_SALES with no paid orders still keeps the (wrapped) business-day line', () => {
    const answer = answerFrame('v1', {
      title: "Today's sales",
      lines: ['No paid orders yet today', 'Total: 0 GRAM', businessDayLine('2026-11-28', 'America/Argentina/Buenos_Aires')],
      items: [],
    })
    const h = runToAnswer(answer)
    const pages = assertAnswerPages(h)
    expect(pages).toHaveLength(2)
    expect(pages[1].primary).toEqual(['Business day 2026-11-28', '(Buenos Aires)'])
  })

  it('PENDING: all short templates stay unwrapped; the 28-char boundary stays one line', () => {
    const answer = answerFrame('v1', {
      title: 'Pending payments',
      lines: ['Pending: 2 payments', 'Still due: 19.999999999 GRAM', 'Underpaid: 1'],
      items: [item('TILL-000000000001', 'alex', '1500000000', 'pending'), item('TILL-000000000002', 'bob', '2000000000', 'underpaid')],
    })
    const h = runToAnswer(answer)
    const pages = assertAnswerPages(h)
    expect(pages).toHaveLength(3) // 2 line pages + 1 item page
    expect(pages[0].primary).toEqual(['Pending: 2 payments', 'Still due: 19.999999999 GRAM'])
    expect(pages[1].primary).toEqual(['Underpaid: 1', ''])
    expect(pages[2].primary).toEqual(['@alex 1.5 GRAM WAITING', '@bob 2 GRAM UNDERPAID'])
  })

  it('CUSTOMER_STATUS: the long open/due and paid-today lines wrap, nothing is lost', () => {
    const answer = answerFrame('v1', {
      title: 'alex',
      lines: [
        'Latest: 3 GRAM PAID',
        fit('Open: 10, due 19.999999999 GRAM'),
        fit(`Paid today: 9 (${gram('19999999999')})`),
      ],
      items: [item('TILL-000000000001', 'alex', '3000000000')],
    })
    const h = runToAnswer(answer)
    const pages = assertAnswerPages(h)
    // The wrap splits at the figure boundary: the GRAM word moves to the next line.
    expect(pages[0].primary).toEqual(['Latest: 3 GRAM PAID', 'Open: 10, due 19.999999999'])
    expect(pages[1].primary).toEqual(['GRAM', 'Paid today: 9 (19.999999999'])
    expect(pages[2].primary).toEqual(['GRAM)', ''])
  })

  it('CUSTOMER_STATUS with an unknown 32-char customer: the 44-char fit line hard-splits', () => {
    const line = fit(`No orders for ${namePart(HANDLE_32, 30)} yet`)
    expect(line).toBe('No orders for merchant_vip_customer_dubai_..')
    expect(line.length).toBe(44)
    const answer = answerFrame('v1', { title: fit(namePart(HANDLE_32, 24), 24), lines: [line], items: [] })
    const h = runToAnswer(answer)
    const pages = assertAnswerPages(h)
    expect(pages).toHaveLength(1)
    expect(pages[0].primary).toEqual(['No orders for merchant_vip_c', 'ustomer_dubai_..'])
  })

  it('CUSTOMERS: the faithful backend line builder output wraps at word boundaries', () => {
    const lines = buildCustomerLines(
      ['alex', 'johaan_jis', 'maria_coffee_roasters', 'maria_santos', HANDLE_32].slice().sort(),
    )
    expect(lines).toEqual([
      '5 customers',
      'alex, johaan_jis, maria_coffee_roasters',
      'maria_santos, merchant_vip_customer_dubai_..',
    ])
    const answer = answerFrame('v1', { title: 'Customers', lines, items: [] })
    const h = runToAnswer(answer)
    const pages = assertAnswerPages(h)
    expect(pages).toHaveLength(3)
    expect(pages[0].primary).toEqual(['5 customers', 'alex, johaan_jis,'])
    expect(pages[1].primary).toEqual(['maria_coffee_roasters', 'maria_santos, merchant_vip_c'])
    expect(pages[2].primary).toEqual(['ustomer_dubai_..', ''])
  })

  it('SYSTEM_STATUS: the 34-char watcher line wraps; the short lines stay whole', () => {
    const answer = answerFrame('v1', {
      title: 'System status',
      lines: [
        'Server: connected; watcher healthy',
        'Charges: enabled',
        'Payments: simulation (mock)',
        'Voice: offline',
      ],
      items: [],
    })
    const h = runToAnswer(answer)
    const pages = assertAnswerPages(h)
    expect(pages).toHaveLength(3)
    expect(pages[0].primary).toEqual(['Server: connected; watcher', 'healthy'])
    expect(pages[1].primary).toEqual(['Charges: enabled', 'Payments: simulation (mock)'])
    expect(pages[2].primary).toEqual(['Voice: offline', ''])
  })

  it('PAYMENTS: mixed short lines and items stay correctly paginated', () => {
    const answer = answerFrame('v1', {
      title: 'Recent payments',
      lines: ['Showing 5 of 12', 'Paid 3, open 2, closed 7', 'Down: page the list'],
      items: [1, 2, 3, 4, 5].map(i => item(`TILL-00000000000${i}`, `customer_${i}`, `${i}000000000`, i % 2 ? 'paid' : 'pending')),
    })
    const h = runToAnswer(answer)
    const pages = assertAnswerPages(h)
    expect(pages).toHaveLength(5) // 2 line pages + 3 item pages
    expect(pages[0].primary).toEqual(['Showing 5 of 12', 'Paid 3, open 2, closed 7'])
    expect(pages[1].primary).toEqual(['Down: page the list', ''])
  })

  it('a single 44-char line plus items: every wrapped page intact', () => {
    const answer = answerFrame('v1', {
      title: 'TODAY',
      lines: ['x'.repeat(44), 'ok line'],
      items: [item('TILL-000000000001', 'alex', '1500000000'), item('TILL-000000000002', 'bob', '2000000000', 'pending')],
    })
    const h = runToAnswer(answer)
    const pages = assertAnswerPages(h)
    expect(pages[0].primary).toEqual(['x'.repeat(28), 'x'.repeat(16)])
    expect(pages[1].primary).toEqual(['ok line', ''])
    expect(pages[2].primary).toEqual(['@alex 1.5 GRAM PAID', '@bob 2 GRAM WAITING'])
  })

  it('short answers still stay on one page (no redundant pagination from wrapping)', () => {
    const answer = answerFrame('v1', { title: "Today's sales", lines: ['Paid today: 1 order', 'Total: 3 GRAM'], items: [] })
    const h = runToAnswer(answer)
    const pages = assertAnswerPages(h)
    expect(pages).toHaveLength(1)
    expect(pages[0].footer).toEqual(['Page 1/1 | read only', 'Down: [+ New Charge]'])
  })
})

describe('M12 page-count parity: wrapped counting is the single source of truth', () => {
  it('answerPageCount counts wrapped lens lines (rows and footer share it)', () => {
    const mk = (lines: string[]): AssistantAnswerView =>
      ({ voiceId: 'v', query: 'TODAY_SALES', title: 'TODAY', lines, items: [], transcript: '', simulation: false }) as AssistantAnswerView
    expect(answerPageCount(mk([]))).toBe(0)
    expect(answerPageCount(mk(['a']))).toBe(1)
    expect(answerPageCount(mk(['a', 'b', 'c', 'd']))).toBe(2)
    expect(answerPageCount(mk(['x'.repeat(44)]))).toBe(1) // wraps to 2 lens lines = one page
    expect(answerPageCount(mk(['x'.repeat(44), 'ok']))).toBe(2) // 3 wrapped lens lines
    expect(answerPageCount(mk([businessDayLine('2026-11-28', 'Asia/Dubai')]))).toBe(1)
    expect(answerPageCount(mk(['a', 'b', 'c']))).toBe(2)
  })
})
