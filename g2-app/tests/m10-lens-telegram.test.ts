/**
 * M10 phase 2 (docs/77 §5.9.1-2): payment-state polish and the honest Telegram request status.
 *
 * Field semantics (read from backend/app, which is read-only here):
 * - `orders.create` inserts `telegram_sync_pending = 1` with no message id (queued for the bot);
 * - `ack_notification` stores `telegram_message_id` and clears the pending flag (and the error)
 *   only when the sent state is still current, otherwise it stays pending (an edit is due);
 * - `fail_notification` stores a redacted `telegram_error` and keeps the order pending;
 * - every paid / underpaid / cancelled / expired transition sets the pending flag again (the bot
 *   edits the SAME message, e.g. into the Paid receipt);
 * - history pages (`_history_order`) omit `telegram_chat_id` and `telegram_message_id`;
 * - the mock backend's `PersistentMockTelegram` returns real message ids, so a simulated demo
 *   reaches `sent` after the bot's outbox sync.
 * The lens never claims delivery without a numeric `telegram_message_id`.
 * `TILL_DUMP_LENS=1` prints the phase-2 dump reproduced in docs/79.
 */
import { describe, expect, it } from 'vitest'
import { renderCompanionMirror } from '../src/companion-mirror'
import { telegramRequestState, type MerchantLensViewModel } from '../src/merchant-lens'
import type { OrderSnapshot, SnapshotMessage } from '../src/types'
import {
  HANDLE_32,
  OPEN_CODE,
  PAID_CODE,
  T0,
  boot,
  click,
  createHarness,
  down,
  focusRow,
  iso,
  open,
  order,
  paidOrder,
  type Harness,
} from './m7b-helpers'
import { bootVoice, createVoiceHarness, listening, processing } from './m8-helpers'
import { ENDPOINT, answerFrame } from './m8c-helpers'
import { merchantSnapshot } from './m9-helpers'

type Tg = Pick<OrderSnapshot, 'telegram_message_id' | 'telegram_sync_pending' | 'telegram_error'>

/** The Telegram field combinations the backend can serialise for a live order. */
const TG: Readonly<Record<string, Tg>> = {
  pending: { telegram_message_id: null, telegram_sync_pending: true, telegram_error: null },
  sent: { telegram_message_id: 41, telegram_sync_pending: false, telegram_error: null },
  updating: { telegram_message_id: 41, telegram_sync_pending: true, telegram_error: null },
  failed: { telegram_message_id: null, telegram_sync_pending: true, telegram_error: 'telegram delivery failed' },
  update_failed: { telegram_message_id: 41, telegram_sync_pending: true, telegram_error: 'edit failed' },
  never_queued: { telegram_message_id: null, telegram_sync_pending: false, telegram_error: null },
}

function m(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return merchantSnapshot({ today: { count: 3, total_nano: '4500000000' }, ...overrides })
}

function harness(snap: SnapshotMessage): Harness {
  const h = createHarness()
  boot(h, snap)
  return h
}

const view = (h: Harness): MerchantLensViewModel => h.app.getState().lensView
const L = (v: MerchantLensViewModel) => ({
  status: v.regions.status,
  primary: v.regions.primary.split('\n'),
  footer: v.regions.footer.split('\n'),
})

function queueOf(o: OrderSnapshot, extra: Partial<SnapshotMessage> = {}): Harness {
  const h = harness(m({ open_orders: [o], ...extra }))
  open(h, 'queue')
  return h
}

function paidOf(o: OrderSnapshot, paid: Partial<OrderSnapshot>): Harness {
  const h = harness(m({ open_orders: [o] }))
  open(h, 'queue')
  h.app.applySnapshot(
    m({
      today: { count: 4, total_nano: '5000000000' },
      open_orders: [],
      recent_terminal_orders: [
        { ...o, status: 'paid', received_nano: o.amount_nano, remaining_nano: '0', paid_at: iso(T0), terminal_at: iso(T0), ...paid },
        paidOrder(PAID_CODE),
      ],
    }),
    false,
  )
  return h
}

function detailOf(o: OrderSnapshot, snap: Partial<SnapshotMessage> = {}): Harness {
  const terminal = o.status !== 'pending' && o.status !== 'underpaid'
  const h = harness(m(terminal ? { open_orders: [], recent_terminal_orders: [o], ...snap } : { open_orders: [o], ...snap }))
  open(h, 'history')
  focusRow(h, `order:${o.code}`)
  click(h)
  return h
}

describe('telegramRequestState: honest mapping of the backend fields', () => {
  it('maps every serialised combination; delivery only with a numeric message id', () => {
    expect(telegramRequestState(order(OPEN_CODE))).toBeNull() // pre-Telegram backend: no fields
    expect(telegramRequestState(order(OPEN_CODE, TG.pending))).toBe('pending')
    expect(telegramRequestState(order(OPEN_CODE, TG.sent))).toBe('sent')
    expect(telegramRequestState(order(OPEN_CODE, TG.updating))).toBe('updating')
    expect(telegramRequestState(order(OPEN_CODE, TG.failed))).toBe('failed')
    expect(telegramRequestState(order(OPEN_CODE, TG.update_failed))).toBe('update_failed')
    expect(telegramRequestState(order(OPEN_CODE, TG.never_queued))).toBeNull()
    expect(telegramRequestState(order(OPEN_CODE, { ...TG.sent, telegram_sync_pending: 0 }))).toBe('sent')
    expect(telegramRequestState(order(OPEN_CODE, { ...TG.updating, telegram_sync_pending: 1 }))).toBe('updating')
    // Not a usable message id: never "sent".
    for (const bad of [0, -1, Number.NaN, '41' as unknown as number]) {
      expect(telegramRequestState(order(OPEN_CODE, { ...TG.sent, telegram_message_id: bad }))).not.toBe('sent')
      expect(telegramRequestState(order(OPEN_CODE, { ...TG.sent, telegram_message_id: bad }))).not.toBe('updating')
    }
    // History page copies omit the id: an error is shown, nothing is claimed otherwise.
    const page = (fields: Partial<OrderSnapshot>): OrderSnapshot => {
      const o = { ...order(OPEN_CODE), ...fields } as Partial<OrderSnapshot>
      delete o.telegram_message_id
      return o as OrderSnapshot
    }
    expect(telegramRequestState(page({ telegram_sync_pending: false, telegram_error: null }))).toBeNull()
    expect(telegramRequestState(page({ telegram_sync_pending: true, telegram_error: null }))).toBeNull()
    expect(telegramRequestState(page({ telegram_sync_pending: true, telegram_error: 'x' }))).toBe('error')
  })
})

describe('waiting queue: customer line carries the Telegram state', () => {
  it('each state reads honestly; the hero line and status row are unchanged', () => {
    const expected: Record<string, string> = {
      pending: 'TELEGRAM PENDING | @alex',
      sent: 'SENT TO @alex ON TELEGRAM',
      updating: 'TELEGRAM UPDATING | @alex',
      failed: 'TELEGRAM FAILED | @alex',
      update_failed: 'TG UPDATE FAILED | @alex',
      never_queued: '@alex',
    }
    for (const [name, fields] of Object.entries(TG)) {
      const v = view(queueOf(order(OPEN_CODE, fields)))
      expect(L(v), name).toMatchObject({
        status: 'WAITING 1/1 | ...2M6R8X 9:40',
        primary: ['DUE 0.5 GRAM', expected[name]],
      })
      expect(v.budgetViolations, name).toEqual([])
    }
  })

  it('a 32-character handle keeps its own line; the Telegram tag takes the ref slot on the status row', () => {
    const v = view(queueOf(order(OPEN_CODE, { customer: HANDLE_32, ...TG.sent })))
    expect(L(v)).toMatchObject({
      status: 'WAITING 1/1 | TG SENT 9:40',
      primary: ['DUE 0.5 GRAM', '@merchant_vip_customer_dubai_2026'],
    })
    expect(v.rowIds).toContain('cancel')
    expect(L(v).footer[1]).toBe('Down: [Cancel ...2M6R8X]') // the ref stays on the action rows
  })

  it('underpaid: remainder of the total first, the request was delivered earlier', () => {
    const v = view(
      queueOf(
        order(OPEN_CODE, {
          status: 'underpaid',
          amount_nano: '1500000000',
          received_nano: '500000000',
          remaining_nano: '1000000000',
          ...TG.updating,
        }),
      ),
    )
    expect(L(v)).toMatchObject({
      status: '! UNDERPAID 1/1 | ...2M6R8X',
      primary: ['DUE 1 OF 1.5 GRAM', 'TELEGRAM UPDATING | @alex'],
    })
  })

  it('expired on the local clock: no countdown, UNPAID or GOT x OF y', () => {
    const unpaid = view(queueOf(order(OPEN_CODE, { expires_at: iso(T0 - 1000), ...TG.sent })))
    expect(L(unpaid)).toMatchObject({ status: 'EXPIRED 1/1 | ...2M6R8X', primary: ['UNPAID 0.5 GRAM', 'SENT TO @alex ON TELEGRAM'] })
    const partial = view(
      queueOf(
        order(OPEN_CODE, {
          status: 'underpaid',
          expires_at: iso(T0 - 1000),
          amount_nano: '1500000000',
          received_nano: '500000000',
          remaining_nano: '1000000000',
        }),
      ),
    )
    expect(L(partial).primary[0]).toBe('GOT 0.5 OF 1.5 GRAM')
  })

  it('Telegram fields never change rows, focus or commands', () => {
    for (const fields of Object.values(TG)) {
      const a = queueOf(order(OPEN_CODE, fields))
      const b = queueOf(order(OPEN_CODE))
      for (const h of [a, b]) {
        focusRow(h, 'cancel')
        click(h)
        down(h)
      }
      expect(view(a).rowIds).toEqual(view(b).rowIds)
      expect(view(a).focusedRowId).toEqual(view(b).focusedRowId)
      click(a)
      click(b)
      expect(a.sent).toEqual(b.sent)
      expect(a.sent.at(-1)).toEqual({ type: 'cancel', code: OPEN_CODE })
    }
  })
})

describe('paid: receipt state, exact extra, fresh copy', () => {
  it('the receipt line follows the snapshot during the celebration (pending -> sent); rows untouched', () => {
    const o = order(OPEN_CODE, TG.sent)
    const h = paidOf(o, TG.updating)
    expect(L(view(h))).toEqual({
      status: '[OK] PAID | ...2M6R8X | SIM',
      primary: ['PAID 0.5 GRAM', 'RECEIPT PENDING | @alex'],
      footer: ['1/2 > [< Home]', 'Down: [+ New Charge]'],
    })
    const rows = view(h).rowIds
    h.app.applySnapshot(
      m({
        today: { count: 4, total_nano: '5000000000' },
        open_orders: [],
        recent_terminal_orders: [
          paidOrder(OPEN_CODE, { paid_at: iso(T0), terminal_at: iso(T0), created_at: iso(T0 - 20_000), ...TG.sent }),
          paidOrder(PAID_CODE),
        ],
      }),
      false,
    )
    expect(view(h).merchantScreen).toBe('PAID_CELEBRATION')
    expect(L(view(h)).primary).toEqual(['PAID 0.5 GRAM', 'RECEIPT SENT TO @alex'])
    expect(view(h).rowIds).toEqual(rows)
  })

  it('an overpayment keeps the exact extra (hero, or status row when the hero is full)', () => {
    const small = paidOf(order(OPEN_CODE), { received_nano: '600000000', extra_nano: '100000000' })
    expect(L(view(small)).primary[0]).toBe('PAID 0.5 GRAM +0.1 EXTRA')
    const big = paidOf(order(OPEN_CODE, { amount_nano: '19999999999', remaining_nano: '19999999999' }), {
      received_nano: '20000000000',
      extra_nano: '1',
    })
    expect(L(view(big))).toMatchObject({
      status: '[OK] +0.000000001 GRAM EXTRA',
      primary: ['PAID 19.999999999 GRAM', '@alex'],
    })
    expect(view(big).budgetViolations).toEqual([])
  })
})

describe('history and detail: state + amount first', () => {
  it('list rows lead with state and amount; the ref, time and customer follow', () => {
    const h = harness(
      m({
        open_orders: [],
        recent_terminal_orders: [
          paidOrder(PAID_CODE),
          order('TILL-CANCELLED0001', { status: 'cancelled', cancelled_at: iso(T0 - 600_000), terminal_at: iso(T0 - 600_000) }),
          order('TILL-EXPIRED00001', { status: 'expired', expires_at: iso(T0 - 900_000), terminal_at: iso(T0 - 900_000) }),
        ],
      }),
    )
    open(h, 'history')
    const seen: string[][] = []
    for (const code of [PAID_CODE, 'TILL-CANCELLED0001', 'TILL-EXPIRED00001']) {
      focusRow(h, `order:${code}`)
      seen.push(L(view(h)).primary)
      expect(view(h).budgetViolations).toEqual([])
    }
    expect(seen).toEqual([
      ['PAID 0.5 GRAM', '...EF4V8M 11:01 @alex'],
      ['CANCELLED 0.5 GRAM', '...ED0001 11:50 @alex'],
      ['EXPIRED 0.5 GRAM', '...D00001 11:45 @alex'],
    ])
  })

  it('detail P1: hero + Telegram line; a paged copy (no message id) never claims delivery', () => {
    const paid = view(detailOf(paidOrder(PAID_CODE, TG.sent)))
    expect(L(paid)).toMatchObject({ status: 'ORDER ...EF4V8M | PAID P1/2', primary: ['PAID 0.5 GRAM', 'RECEIPT SENT TO @alex'] })
    const cancelled = view(
      detailOf(order('TILL-CANCELLED0001', { status: 'cancelled', cancelled_at: iso(T0 - 600_000), terminal_at: iso(T0 - 600_000), ...TG.failed })),
    )
    expect(L(cancelled).primary).toEqual(['CANCELLED 0.5 GRAM', 'TELEGRAM FAILED | @alex'])
    const waiting = view(detailOf(order(OPEN_CODE, TG.pending)))
    expect(L(waiting)).toMatchObject({ status: '...2M6R8X WAITING P1/2', primary: ['DUE 0.5 GRAM', 'TELEGRAM PENDING | @alex'] })
    const paged = { ...paidOrder(PAID_CODE), telegram_sync_pending: false, telegram_error: null } as OrderSnapshot
    expect(L(view(detailOf(paged))).primary).toEqual(['PAID 0.5 GRAM', '@alex'])
  })
})

describe('glasses-only pointers (no companion dependency in day-to-day screens)', () => {
  it('an empty queue with alerts points to Home; the cancel card footer says what Tap does', () => {
    const q = harness(m({ open_orders: [], problems: [{ kind: 'late', code: 'TILL-LATE1', amount_nano: '1' }] }))
    open(q, 'queue')
    expect(L(view(q)).primary).toEqual(['NO OPEN ORDERS', '1 ALERT: SEE HOME'])
    const h = queueOf(order(OPEN_CODE))
    focusRow(h, 'cancel')
    click(h)
    down(h)
    expect(L(view(h)).footer).toEqual(['2/2 > [Cancel ...2M6R8X]', 'Tap: cancel order'])
  })

  it('a cancel card that cannot show the customer says the order will expire (no companion cancel exists)', () => {
    const h = queueOf(order(OPEN_CODE, { customer: '' }))
    focusRow(h, 'cancel')
    click(h)
    expect(view(h).rowIds).toEqual(['keep'])
    expect(L(view(h)).footer).toEqual(['> [Keep Order]', 'Cannot cancel: let it expire'])
    expect(view(h).combinedText.includes('companion')).toBe(false)
  })
})

describe('sweep: every Telegram state x status x handle on queue, paid and detail', () => {
  it('zero violations, printable ASCII, mirror parity; "SENT" only with a message id', () => {
    const handles = ['alex', 'bob_the_builder_2026', HANDLE_32]
    const amounts = ['1', '500000000', '19999999999', '20000000000']
    let checked = 0
    for (const [name, fields] of Object.entries(TG)) {
      for (const customer of handles) {
        for (const amount of amounts) {
          const base = order(OPEN_CODE, { customer, amount_nano: amount, remaining_nano: amount, ...fields })
          const hs = [
            queueOf(base),
            paidOf(base, fields),
            detailOf(base),
            detailOf(paidOrder(OPEN_CODE, { customer, amount_nano: amount, received_nano: amount, ...fields })),
          ]
          for (const h of hs) {
            const v = view(h)
            const where = `${name} / ${customer} / ${amount} / ${v.merchantScreen}`
            expect(v.budgetViolations, where).toEqual([])
            expect(/^[\x20-\x7e\n]*$/.test(v.combinedText), where).toBe(true)
            const el = () => ({ textContent: '', classList: { toggle: () => true } }) as unknown as HTMLElement
            const mirror = { status: el(), primary: el(), footer: el() }
            renderCompanionMirror(mirror, v, { fallbackActive: false })
            expect([mirror.status.textContent, mirror.primary.textContent, mirror.footer.textContent], where).toEqual([
              v.regions.status,
              v.regions.primary,
              v.regions.footer,
            ])
            const claims = /\bSENT\b/.test(v.combinedText.replace('Cancel sent', ''))
            if (claims) expect(fields.telegram_message_id, where).toBe(41)
            checked += 1
          }
        }
      }
    }
    expect(checked).toBe(Object.keys(TG).length * 3 * 4 * 4)
  })
})

// ---------------------------------------------------------------------------
// docs/79 phase-2 dump (TILL_DUMP_LENS=1)
// ---------------------------------------------------------------------------

function box(title: string, v: MerchantLensViewModel): string {
  const lines = (text: string): string[] => text.split('\n').map(line => `| ${line.padEnd(34)} | (${line.length})`)
  return [
    `=== ${title} [${v.merchantScreen} / focus=${v.focusedRowId} / rows=${v.rowIds.join(',')}]`,
    '+------------------------------------+',
    ...lines(v.regions.status),
    '+------------------------------------+',
    ...lines(v.regions.primary),
    '+------------------------------------+',
    ...lines(v.regions.footer),
    '+------------------------------------+',
    `violations: ${v.budgetViolations.length === 0 ? 'none' : v.budgetViolations.join('; ')}`,
  ].join('\n')
}

describe('docs/79 phase-2 dump', () => {
  it('prints with TILL_DUMP_LENS=1 (zero violations)', () => {
    const frames: Array<[string, MerchantLensViewModel]> = []
    const push = (title: string, h: Harness): void => {
      frames.push([title, view(h)])
    }
    push('QUEUE request queued (TELEGRAM PENDING)', queueOf(order(OPEN_CODE, TG.pending)))
    push('QUEUE request on Telegram (sent)', queueOf(order(OPEN_CODE, TG.sent)))
    push('QUEUE Telegram failed', queueOf(order(OPEN_CODE, TG.failed)))
    push('QUEUE Telegram edit failed', queueOf(order(OPEN_CODE, TG.update_failed)))
    push('QUEUE 32-char handle, sent (tag on status)', queueOf(order(OPEN_CODE, { customer: HANDLE_32, ...TG.sent })))
    push(
      'QUEUE underpaid, update pending',
      queueOf(order(OPEN_CODE, { status: 'underpaid', amount_nano: '1500000000', received_nano: '500000000', remaining_nano: '1000000000', ...TG.updating })),
    )
    push('QUEUE expired unpaid', queueOf(order(OPEN_CODE, { expires_at: iso(T0 - 1000), ...TG.sent })))
    {
      const q = harness(m({ open_orders: [], problems: [{ kind: 'late', code: 'TILL-LATE1', amount_nano: '1' }] }))
      open(q, 'queue')
      push('QUEUE empty with an alert', q)
    }
    {
      const h = queueOf(order(OPEN_CODE, TG.sent))
      focusRow(h, 'cancel')
      click(h)
      down(h)
      push('CANCEL card (Cancel focused)', h)
    }
    {
      const h = queueOf(order(OPEN_CODE, { customer: '' }))
      focusRow(h, 'cancel')
      click(h)
      push('CANCEL card (customer unrenderable)', h)
    }
    push('PAID receipt pending', paidOf(order(OPEN_CODE, TG.sent), TG.updating))
    push('PAID receipt sent', paidOf(order(OPEN_CODE, TG.sent), TG.sent))
    push('PAID overpaid +0.1', paidOf(order(OPEN_CODE), { received_nano: '600000000', extra_nano: '100000000' }))
    push(
      'PAID 19.999999999 overpaid by 1 nano',
      paidOf(order(OPEN_CODE, { amount_nano: '19999999999', remaining_nano: '19999999999' }), { received_nano: '20000000000', extra_nano: '1' }),
    )
    {
      const h = harness(
        m({
          open_orders: [order(OPEN_CODE)],
          recent_terminal_orders: [
            paidOrder(PAID_CODE),
            order('TILL-CANCELLED0001', { status: 'cancelled', cancelled_at: iso(T0 - 600_000), terminal_at: iso(T0 - 600_000) }),
          ],
        }),
      )
      open(h, 'history')
      for (const code of [OPEN_CODE, PAID_CODE, 'TILL-CANCELLED0001']) {
        focusRow(h, `order:${code}`)
        push(`HISTORY row ${code}`, h)
      }
    }
    push('DETAIL P1 paid, receipt sent', detailOf(paidOrder(PAID_CODE, TG.sent)))
    push('DETAIL P1 waiting, Telegram pending', detailOf(order(OPEN_CODE, TG.pending)))
    {
      const h = createVoiceHarness()
      bootVoice(
        h,
        merchantSnapshot({
          capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order', 'voice_proposal', 'voice_navigate', 'assistant', 'merchants'],
          voice: { live_configured: true, stack: 'or-parakeet', endpoint: { ...ENDPOINT } },
        }),
      )
      open(h, 'voice')
      click(h)
      h.app.handleVoiceListening(listening('d1', false, ENDPOINT))
      click(h)
      h.app.handleVoiceProcessing(processing('d1'))
      h.app.handleAssistantAnswer(
        answerFrame('d1', {
          title: 'TODAY',
          lines: ['3 sales', '4.5 GRAM'],
          items: [
            { code: 'TILL-Q00000000001', customer: 'alex', amount_nano: '1500000000', status: 'paid', at: '2026-11-26T12:00:00Z' },
            { code: 'TILL-H00000000002', customer: 'bob', amount_nano: '2000000000', status: 'pending', at: '2026-11-26T11:00:00Z' },
            { code: 'TILL-H00000000003', customer: HANDLE_32, amount_nano: '19999999999', status: 'pending', at: '2026-11-26T10:00:00Z' },
          ],
        }),
      )
      down(h)
      push('ASK TILL answer orders page', h)
      down(h)
      push('ASK TILL answer last page (long handle)', h)
      expect(L(view(h)).primary).toEqual(['@merchant_vip_customer_dubai_2026', '19.999999999 GRAM WAITING'])
    }
    const dump = frames.map(([title, v]) => box(title, v)).join('\n\n')
    if (process.env.TILL_DUMP_LENS === '1') process.stdout.write(`\n${dump}\n`)
    for (const [title, v] of frames) expect(v.budgetViolations, title).toEqual([])
    expect(dump.split('violations: none').length - 1).toBe(frames.length)
  })
})
