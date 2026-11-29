/**
 * M10 glasses UI (docs/77 §5, docs/79): drives the REAL MerchantApp + lens formatter to every
 * merchant screen in every state the M10 polish touches and checks, per frame: zero budget
 * violations, companion mirror parity, and row-id / default-focus parity with pre-M10 (the
 * expected lists below were recorded from the contract commit 0a152f2 before any text change).
 * `TILL_DUMP_LENS=1` prints the dump reproduced in docs/79-m10-glasses-ui.md.
 */
import { describe, expect, it } from 'vitest'
import { renderCompanionMirror } from '../src/companion-mirror'
import type { MerchantLensViewModel } from '../src/merchant-lens'
import type { SnapshotMessage } from '../src/types'
import {
  HANDLE_32,
  OPEN_CODE,
  PAID_CODE,
  T0,
  boot,
  click,
  confirmFrame,
  createHarness,
  down,
  focusRow,
  iso,
  open,
  order,
  paidOrder,
  snapshot,
  standardSnapshot,
  type Harness,
} from './m7b-helpers'
import {
  CUSTOMER,
  ROSTER,
  bootVoice,
  createVoiceHarness,
  listening,
  preM8Snapshot,
  processing,
  proposal,
  refusal,
  transcript,
  voiceSnapshot,
} from './m8-helpers'
import { ENDPOINT, answerFrame, assistantSnapshot, clarifyFrame } from './m8c-helpers'
import { merchantSnapshot, merchantSummary } from './m9-helpers'

interface LensFrame {
  readonly title: string
  readonly view: MerchantLensViewModel
  /** Companion mirror output (status, primary, footer) for the same view. */
  readonly mirror: readonly [string, string, string]
  /** Every command the harness sent so far (types, in order) and an FNV-1a digest of their JSON. */
  readonly sent: string
}

function fnv1a(text: string): string {
  let hash = 0x811c9dc5
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i)
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return hash.toString(16).padStart(8, '0')
}

function capture(title: string, h: Harness): LensFrame {
  const view = h.app.getState().lensView
  const el = () => ({ textContent: '', classList: { toggle: () => true } }) as unknown as HTMLElement
  const mirror = { status: el(), primary: el(), footer: el() }
  renderCompanionMirror(mirror, view, { fallbackActive: false })
  return {
    title,
    view,
    mirror: [mirror.status.textContent ?? '', mirror.primary.textContent ?? '', mirror.footer.textContent ?? ''],
    sent: `${h.sent.map(c => c.type).join('+') || '-'}#${fnv1a(JSON.stringify(h.sent))}`,
  }
}

function boxFrame(frame: LensFrame): string {
  const v = frame.view
  const box = (text: string): string[] => text.split('\n').map(line => `| ${line.padEnd(34)} | (${line.length})`)
  return [
    `=== ${frame.title} [${v.merchantScreen} / focus=${v.focusedRowId} / rows=${v.rowIds.join(',')}]`,
    '+------------------------------------+',
    ...box(v.regions.status),
    '+------------------------------------+',
    ...box(v.regions.primary),
    '+------------------------------------+',
    ...box(v.regions.footer),
    '+------------------------------------+',
    `violations: ${v.budgetViolations.length === 0 ? 'none' : v.budgetViolations.join('; ')}`,
  ].join('\n')
}

/** 25 customers: the lens lists 20 and points to the phone for the other 5. */
const ROSTER_25 = Array.from({ length: 25 }, (_, i) => ({ customer_id: 2001 + i, username: `guest_${String(i + 1).padStart(2, '0')}` }))

const LONG_NAME = 'Noor Bakery (SIMULATION) With A Really Long Display Name 2026'

function m(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  // Merchant + assistant capabilities (the M10 demo backend).
  const caps = ['prepare_params', 'customers', 'list_orders', 'get_order', 'voice_proposal', 'voice_navigate', 'assistant', 'merchants']
  return merchantSnapshot({
    capabilities: caps,
    customers: ROSTER,
    voice: { live_configured: true, stack: 'or-parakeet', endpoint: { ...ENDPOINT } },
    today: { count: 3, total_nano: '4500000000' },
    ...overrides,
  })
}

function merchantHarness(snap: SnapshotMessage = m()): Harness {
  const h = createVoiceHarness()
  bootVoice(h, snap)
  return h
}

/** Every M10 frame, in a stable order (titles are unique). */
function lensTour(): LensFrame[] {
  const frames: LensFrame[] = []
  const push = (title: string, h: Harness): void => {
    frames.push(capture(title, h))
  }

  // --- Guards ------------------------------------------------------------------------
  {
    let h = createHarness()
    h.app.setConnecting()
    push('GUARD boot connecting', h)
    h = createHarness()
    h.app.setUnpaired()
    push('GUARD unpaired', h)
    h = createHarness()
    h.app.handleAuthRejected('auth rejected')
    push('GUARD auth expired', h)
    h = createHarness()
    h.app.handleOriginRejected('origin rejected')
    push('GUARD origin blocked', h)
    h = createHarness()
    boot(h)
    h.connected = false
    h.app.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 })
    push('GUARD offline (stale snapshot)', h)
  }

  // --- Home --------------------------------------------------------------------------
  {
    let h = createHarness()
    boot(h, standardSnapshot())
    push('HOME pre-M9 (no merchant) 1 pending', h)
    h = merchantHarness()
    push('HOME merchant, 1 pending, 3 paid', h)
    focusRow(h, 'voice')
    push('HOME merchant (focus Ask Till)', h)
    h = merchantHarness(m({ open_orders: [], recent_terminal_orders: [], today: { count: 0, total_nano: '0' } }))
    push('HOME merchant, no sales yet', h)
    h = merchantHarness(m({ open_orders: [], recent_terminal_orders: [paidOrder(PAID_CODE)], today: { count: 1, total_nano: '500000000' } }))
    push('HOME merchant, 0 pending, last sale paid', h)
    h = merchantHarness(
      m({
        open_orders: [order('TILL-AAAAAAAAAAA1'), order('TILL-AAAAAAAAAAA2'), order('TILL-AAAAAAAAAAA3')],
      }),
    )
    push('HOME merchant, 3 pending', h)
    h = merchantHarness(m({ merchant: merchantSummary({ display_name: LONG_NAME }) }))
    push('HOME long merchant name', h)
    h = merchantHarness(
      m({
        merchant: merchantSummary({ display_name: LONG_NAME }),
        today: { count: 1234, total_nano: '123456789012345' },
      }),
    )
    push('HOME long name + large total', h)
    h = merchantHarness(m({ mode: 'testnet-demo', simulation: false }))
    push('HOME testnet', h)
    h = merchantHarness(
      m({
        open_orders: [
          order(OPEN_CODE, { status: 'underpaid', amount_nano: '1500000000', received_nano: '500000000', remaining_nano: '1000000000' }),
        ],
      }),
    )
    push('HOME underpaid order', h)
    h = merchantHarness(m({ problems: [{ kind: 'unknown_code', code: 'TILL-NOPE2', amount_nano: '1000000000' }] }))
    push('HOME payment alert', h)
    h = merchantHarness(m({ watcher: { status: 'catching_up', last_checked_at: iso(T0) } }))
    push('HOME watcher catching up', h)
    h = merchantHarness(m({ watcher: { status: 'error', last_checked_at: iso(T0) } }))
    push('HOME watcher error', h)
  }

  // --- New charge, customers, amounts --------------------------------------------------
  {
    let h = merchantHarness()
    open(h, 'new')
    push('HUB new charge (pick customer)', h)
    focusRow(h, 'home')
    push('HUB focus Home', h)
    open(h, 'customer')
    push('CUSTOMERS roster of 6 (first)', h)
    focusRow(h, 'customer:1007')
    push('CUSTOMERS 32-char handle focused', h)
    focusRow(h, 'back')
    push('CUSTOMERS focus Back', h)

    h = merchantHarness(m({ customers: ROSTER_25 }))
    open(h, 'new')
    open(h, 'customer')
    focusRow(h, 'customer:2020')
    push('CUSTOMERS 25 (20 shown, overflow next)', h)
    focusRow(h, 'more')
    push('CUSTOMERS overflow row focused', h)

    h = merchantHarness(m({ customers: [ROSTER[0]] }))
    open(h, 'new')
    open(h, 'customer')
    push('CUSTOMERS roster of 1', h)

    h = merchantHarness(m({ customers: [] }))
    open(h, 'new')
    open(h, 'customer')
    push('CUSTOMERS empty roster', h)

    h = createHarness()
    boot(h, standardSnapshot())
    open(h, 'new')
    open(h, 'customer')
    push('CUSTOMERS no roster (single customer server)', h)

    h = merchantHarness()
    open(h, 'new')
    open(h, 'amount')
    push('AMOUNT presets', h)
    open(h, 'custom')
    push('AMOUNT custom editing', h)
    click(h)
    click(h)
    click(h)
    push('AMOUNT custom locked', h)
  }

  // --- Confirm card ------------------------------------------------------------------------
  {
    let h = merchantHarness()
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1001')
    focusRow(h, 'prepare')
    click(h)
    h.app.handleConfirmDraft(confirmFrame('draft-m10-a', { customer: 'alex', amount_nano: '500000000' }))
    push('CONFIRM 0.5 GRAM @alex (Discard focused)', h)
    down(h)
    push('CONFIRM focus Send Request', h)
    click(h)
    push('CONFIRM sending', h)
    h.app.handleServerError({ type: 'error', message: 'Busy, try again' })
    push('CONFIRM no reply (retry)', h)

    h = merchantHarness()
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1007')
    open(h, 'amount')
    open(h, 'preset:10000000000')
    focusRow(h, 'prepare')
    click(h)
    h.app.handleConfirmDraft(confirmFrame('draft-m10-b', { customer: HANDLE_32, amount_nano: '10000000000' }))
    push('CONFIRM 10 GRAM + 32-char handle', h)
    down(h)
    push('CONFIRM 10 GRAM + 32-char handle (Send)', h)

    h = merchantHarness(m({ mode: 'testnet-demo', simulation: false }))
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1001')
    focusRow(h, 'prepare')
    click(h)
    h.app.handleConfirmDraft(confirmFrame('draft-m10-t', { customer: 'alex', amount_nano: '500000000' }))
    push('CONFIRM testnet', h)

    h = merchantHarness()
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1001')
    focusRow(h, 'prepare')
    click(h)
    h.app.handleConfirmDraft(confirmFrame('draft-m10-c', { customer: 'bob', amount_nano: '500000000' }))
    push('CONFIRM BLOCKED terms differ', h)
  }

  // --- Waiting, underpaid, cancel, paid ------------------------------------------------------
  {
    let h = merchantHarness()
    open(h, 'queue')
    push('QUEUE waiting 1/1', h)
    focusRow(h, 'cancel')
    click(h)
    push('CANCEL card (Keep focused)', h)

    h = merchantHarness(
      m({
        open_orders: [
          order(OPEN_CODE, {
            status: 'underpaid',
            customer: HANDLE_32,
            amount_nano: '19999999999',
            received_nano: '9999999999',
            remaining_nano: '10000000000',
          }),
          order('TILL-BBBBBBBBBBB2'),
        ],
      }),
    )
    open(h, 'queue')
    push('QUEUE underpaid 19.999999999 + 32-char handle', h)
    focusRow(h, 'next')
    click(h)
    push('QUEUE next order 2/2', h)

    h = merchantHarness(m({ open_orders: [] }))
    open(h, 'queue')
    push('QUEUE empty', h)

    h = merchantHarness()
    open(h, 'queue')
    h.app.applySnapshot(
      m({
        today: { count: 4, total_nano: '5000000000' },
        open_orders: [],
        recent_terminal_orders: [
          paidOrder(OPEN_CODE, { paid_at: iso(T0), terminal_at: iso(T0), created_at: iso(T0 - 20_000) }),
          paidOrder(PAID_CODE),
        ],
      }),
      false,
    )
    push('PAID 0.5 GRAM @alex', h)

    h = merchantHarness(
      m({ open_orders: [order(OPEN_CODE, { customer: HANDLE_32, amount_nano: '19999999999', remaining_nano: '19999999999' }), order('TILL-CCCCCCCCCCC3')] }),
    )
    open(h, 'queue')
    h.app.applySnapshot(
      m({
        open_orders: [order('TILL-CCCCCCCCCCC3')],
        recent_terminal_orders: [
          paidOrder(OPEN_CODE, {
            customer: HANDLE_32,
            amount_nano: '19999999999',
            paid_at: iso(T0),
            terminal_at: iso(T0),
            created_at: iso(T0 - 20_000),
          }),
        ],
      }),
      false,
    )
    push('PAID 19.999999999 + 32-char handle (more open)', h)
  }

  // --- History, summary, status ------------------------------------------------------------
  {
    let h = merchantHarness()
    open(h, 'history')
    push('HISTORY list', h)
    click(h)
    push('HISTORY detail P1', h)
    click(h)
    push('HISTORY detail P2', h)

    h = merchantHarness()
    open(h, 'summary')
    push('TODAY summary', h)

    h = merchantHarness()
    open(h, 'status')
    push('STATUS P1 healthy', h)
    click(h)
    push('STATUS P2 gates', h)

    h = merchantHarness(m({ watcher: { status: 'error', last_checked_at: iso(T0) }, problems: [{ kind: 'late', code: 'TILL-LATE1', amount_nano: '1' }] }))
    open(h, 'status')
    push('STATUS P1 watcher error + 1 problem', h)

    h = merchantHarness(m({ merchant: merchantSummary({ display_name: LONG_NAME }), mode: 'testnet-demo', simulation: false }))
    open(h, 'status')
    push('STATUS P1 testnet + long name', h)

    h = createHarness()
    boot(h, standardSnapshot())
    open(h, 'status')
    push('STATUS P1 pre-M9 (no merchant, voice off)', h)
  }

  // --- Ask Till ------------------------------------------------------------------------------
  {
    let h = merchantHarness()
    open(h, 'voice')
    push('ASK TILL ready', h)
    click(h)
    push('ASK TILL starting', h)
    h.app.handleVoiceListening(listening('v1', false, ENDPOINT))
    push('ASK TILL listening (no text yet)', h)
    h.app.handleVoiceTranscript(transcript('v1', 'how much did I make today'))
    push('ASK TILL listening (live text)', h)
    click(h)
    h.app.handleVoiceProcessing(processing('v1'))
    push('ASK TILL thinking (short transcript)', h)
    h.app.handleAssistantAnswer(
      answerFrame('v1', {
        title: 'TODAY',
        lines: ['3 sales', '4.5 GRAM', 'Best: 2 GRAM', 'Newest 12:00'],
        items: [
          { code: 'TILL-Q00000000001', customer: 'alex', amount_nano: '1500000000', status: 'paid', at: '2026-11-26T12:00:00Z' },
          { code: 'TILL-H00000000002', customer: 'bob', amount_nano: '2000000000', status: 'pending', at: '2026-11-26T11:00:00Z' },
          { code: 'TILL-H00000000003', customer: HANDLE_32, amount_nano: '19999999999', status: 'pending', at: '2026-11-26T10:00:00Z' },
        ],
      }),
    )
    push('ASK TILL answer page 1/4', h)
    down(h)
    push('ASK TILL answer page 2/4', h)
    down(h)
    push('ASK TILL answer page 3/4 (payments)', h)
    down(h)
    push('ASK TILL answer page 4/4 (payments, last)', h)
    down(h)
    push('ASK TILL answer focus Speak Again', h)

    h = merchantHarness()
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v2', false, ENDPOINT))
    h.app.handleVoiceTranscript(transcript('v2', 'charge johaan seven tenths of a gram for johaan please thanks'))
    click(h)
    h.app.handleVoiceProcessing(processing('v2'))
    push('ASK TILL thinking (long transcript)', h)
    h.app.handleVoiceProposal(
      proposal('v2', { transcript: 'charge johaan seven tenths of a gram', customer: CUSTOMER('johaan_jis'), amount_nano: '700000000' }),
    )
    push('ASK TILL charge proposal', h)
    open(h, 'use')
    push('HUB after Use (voice filled)', h)

    h = merchantHarness()
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v3', false, ENDPOINT))
    click(h)
    h.app.handleVoiceProcessing(processing('v3'))
    h.app.handleVoiceProposal(proposal('v3', { transcript: 'charge three grams', amount_nano: '3000000000' }))
    push('ASK TILL partial proposal (no customer)', h)

    h = merchantHarness()
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v4', false, ENDPOINT))
    click(h)
    h.app.handleVoiceProcessing(processing('v4'))
    h.app.handleVoiceProposal(
      proposal('v4', {
        transcript: 'charge maria one point five',
        amount_nano: '1500000000',
        candidates: [CUSTOMER('maria_coffee_roasters'), CUSTOMER('maria_santos'), CUSTOMER(HANDLE_32)],
      }),
    )
    push('ASK TILL ambiguity pick', h)
    focusRow(h, 'home')
    push('ASK TILL ambiguity focus Home', h)

    h = merchantHarness()
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v5', false, ENDPOINT))
    click(h)
    h.app.handleVoiceProcessing(processing('v5'))
    h.app.handleAssistantClarify(
      clarifyFrame('v5', {
        transcript: 'charge sam two grams',
        reason: 'UNKNOWN_CUSTOMER',
        question: 'Who did you mean?',
        heard: 'sam',
        candidates: [CUSTOMER('bob'), CUSTOMER('johaan_jis')],
        amount_nano: '2000000000',
      }),
    )
    push('ASK TILL check (pick list)', h)
    focusRow(h, 'again')
    push('ASK TILL check focus Speak Again', h)

    h = merchantHarness()
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v6', false, ENDPOINT))
    click(h)
    h.app.handleVoiceProcessing(processing('v6'))
    h.app.handleAssistantClarify(
      clarifyFrame('v6', {
        transcript: 'charge someone something',
        reason: 'UNCLEAR',
        question: 'Do you want a charge or today info?',
        heard: null,
        candidates: [],
      }),
    )
    push('ASK TILL check (question)', h)

    h = merchantHarness()
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v7', false, ENDPOINT))
    click(h)
    h.app.handleVoiceProcessing(processing('v7'))
    h.app.handleVoiceProposal(refusal('v7', 'Only GRAM charges are supported', 'charge alex five dollars'))
    push('ASK TILL refused (currency)', h)

    h = merchantHarness()
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v8', false, ENDPOINT))
    click(h)
    h.app.handleServerError({ type: 'error', stage: 'voice', voice_id: 'v8', message: 'Speech service unavailable' })
    push('ASK TILL error (service)', h)

    // Simulated run (companion ?preview=1 only)
    h = createVoiceHarness({ kitFlag: false, attachHooks: false })
    bootVoice(h, m())
    h.app.startSimulatedVoice('How much did I make today?')
    push('ASK TILL SIM starting', h)
    h.app.handleVoiceListening(listening('s1', true, ENDPOINT))
    h.app.handleVoiceTranscript(transcript('s1', 'How much did I make today?', false, true))
    push('ASK TILL SIM listening', h)
    click(h)
    h.app.handleVoiceProcessing(processing('s1'))
    push('ASK TILL SIM thinking', h)
    h.app.handleAssistantAnswer(answerFrame('s1', { simulation: true, title: 'TODAY', lines: ['3 sales', '4.5 GRAM'] }))
    push('ASK TILL SIM answer (single page)', h)

    // Pre-assistant / gated backends
    h = createVoiceHarness()
    bootVoice(h, voiceSnapshot())
    open(h, 'voice')
    push('ASK TILL ready (pre-assistant backend)', h)
    h = createVoiceHarness()
    bootVoice(h, preM8Snapshot())
    open(h, 'voice')
    push('ASK TILL not configured (pre-M8 backend)', h)
    h = createVoiceHarness({ kitFlag: false })
    bootVoice(h, assistantSnapshot())
    open(h, 'voice')
    push('ASK TILL not configured (no kit flag)', h)
  }

  void snapshot
  return frames
}

/**
 * Pre-M10 behaviour recorded at the contract commit 0a152f2 (before any M10 text change):
 * [frame title, row ids in order, focused row id, commands sent so far + FNV-1a digest].
 * M10 changes visible text only, so every entry must stay identical.
 */
const PRE_M10_PARITY: ReadonlyArray<readonly [string, string, string | null, string]> = [
  ['GUARD boot connecting', 'retry', 'retry', '-#741638a5'],
  ['GUARD unpaired', 'retry', 'retry', '-#741638a5'],
  ['GUARD auth expired', 'retry', 'retry', '-#741638a5'],
  ['GUARD origin blocked', 'retry', 'retry', '-#741638a5'],
  ['GUARD offline (stale snapshot)', 'retry', 'retry', '-#741638a5'],
  ['HOME pre-M9 (no merchant) 1 pending', 'voice,new,queue,history,summary,status', 'new', '-#741638a5'],
  ['HOME merchant, 1 pending, 3 paid', 'voice,new,queue,history,summary,status', 'new', '-#741638a5'],
  ['HOME merchant (focus Ask Till)', 'voice,new,queue,history,summary,status', 'voice', '-#741638a5'],
  ['HOME merchant, no sales yet', 'voice,new,queue,history,summary,status', 'new', '-#741638a5'],
  ['HOME merchant, 0 pending, last sale paid', 'voice,new,queue,history,summary,status', 'new', '-#741638a5'],
  ['HOME merchant, 3 pending', 'voice,new,queue,history,summary,status', 'new', '-#741638a5'],
  ['HOME long merchant name', 'voice,new,queue,history,summary,status', 'new', '-#741638a5'],
  ['HOME long name + large total', 'voice,new,queue,history,summary,status', 'new', '-#741638a5'],
  ['HOME testnet', 'voice,new,queue,history,summary,status', 'new', '-#741638a5'],
  ['HOME underpaid order', 'voice,new,queue,history,summary,status', 'queue', '-#741638a5'],
  ['HOME payment alert', 'voice,new,queue,history,summary,status', 'queue', '-#741638a5'],
  ['HOME watcher catching up', 'voice,new,queue,history,summary,status', 'new', '-#741638a5'],
  ['HOME watcher error', 'voice,new,queue,history,summary,status', 'new', '-#741638a5'],
  ['HUB new charge (pick customer)', 'prepare,customer,amount,home', 'customer', '-#741638a5'],
  ['HUB focus Home', 'prepare,customer,amount,home', 'home', '-#741638a5'],
  ['CUSTOMERS roster of 6 (first)', 'customer:1001,customer:1002,customer:1003,customer:1005,customer:1006,customer:1007,back', 'customer:1001', '-#741638a5'],
  ['CUSTOMERS 32-char handle focused', 'customer:1001,customer:1002,customer:1003,customer:1005,customer:1006,customer:1007,back', 'customer:1007', '-#741638a5'],
  ['CUSTOMERS focus Back', 'customer:1001,customer:1002,customer:1003,customer:1005,customer:1006,customer:1007,back', 'back', '-#741638a5'],
  ['CUSTOMERS 25 (20 shown, overflow next)', 'customer:2001,customer:2002,customer:2003,customer:2004,customer:2005,customer:2006,customer:2007,customer:2008,customer:2009,customer:2010,customer:2011,customer:2012,customer:2013,customer:2014,customer:2015,customer:2016,customer:2017,customer:2018,customer:2019,customer:2020,more,back', 'customer:2020', '-#741638a5'],
  ['CUSTOMERS overflow row focused', 'customer:2001,customer:2002,customer:2003,customer:2004,customer:2005,customer:2006,customer:2007,customer:2008,customer:2009,customer:2010,customer:2011,customer:2012,customer:2013,customer:2014,customer:2015,customer:2016,customer:2017,customer:2018,customer:2019,customer:2020,more,back', 'more', '-#741638a5'],
  ['CUSTOMERS roster of 1', 'customer:1001,back', 'customer:1001', '-#741638a5'],
  ['CUSTOMERS empty roster', 'refresh,back', 'refresh', '-#741638a5'],
  ['CUSTOMERS no roster (single customer server)', 'server,back', 'server', '-#741638a5'],
  ['AMOUNT presets', 'preset:500000000,preset:1000000000,preset:2000000000,preset:5000000000,preset:10000000000,custom,back', 'preset:500000000', '-#741638a5'],
  ['AMOUNT custom editing', 'adjust', 'adjust', '-#741638a5'],
  ['AMOUNT custom locked', 'use,edit,back', 'use', '-#741638a5'],
  ['CONFIRM 0.5 GRAM @alex (Discard focused)', 'discard,send', 'discard', 'prepare_charge#7cc9c685'],
  ['CONFIRM focus Send Request', 'discard,send', 'send', 'prepare_charge#7cc9c685'],
  ['CONFIRM sending', 'discard,send', 'send', 'prepare_charge+confirm#a7fb053a'],
  ['CONFIRM no reply (retry)', 'discard,send', 'send', 'prepare_charge+confirm#a7fb053a'],
  ['CONFIRM 10 GRAM + 32-char handle', 'discard,send', 'discard', 'prepare_charge#200e54c3'],
  ['CONFIRM 10 GRAM + 32-char handle (Send)', 'discard,send', 'send', 'prepare_charge#200e54c3'],
  ['CONFIRM testnet', 'discard,send', 'discard', 'prepare_charge#7cc9c685'],
  ['CONFIRM BLOCKED terms differ', 'reprepare,home', 'reprepare', 'prepare_charge#7cc9c685'],
  ['QUEUE waiting 1/1', 'new,cancel,inspect,home', 'new', '-#741638a5'],
  ['CANCEL card (Keep focused)', 'keep,cancel', 'keep', '-#741638a5'],
  ['QUEUE underpaid 19.999999999 + 32-char handle', 'inspect,cancel,next,new,home', 'inspect', '-#741638a5'],
  ['QUEUE next order 2/2', 'new,cancel,inspect,next,home', 'next', '-#741638a5'],
  ['QUEUE empty', 'new,home', 'new', '-#741638a5'],
  ['PAID 0.5 GRAM @alex', 'done,new', 'done', '-#741638a5'],
  ['PAID 19.999999999 + 32-char handle (more open)', 'done,new', 'done', '-#741638a5'],
  ['HISTORY list', 'filter,order:TILL-7F3K9Q2M6R8X,order:TILL-AB2CD3EF4V8M,older,home', 'order:TILL-7F3K9Q2M6R8X', '-#741638a5'],
  ['HISTORY detail P1', 'page,repeat,list,home', 'page', 'get_order#d4992775'],
  ['HISTORY detail P2', 'page,repeat,list,home', 'page', 'get_order#d4992775'],
  ['TODAY summary', 'orders,new,home', 'orders', '-#741638a5'],
  ['STATUS P1 healthy', 'page,sync,home', 'page', '-#741638a5'],
  ['STATUS P2 gates', 'page,sync,home', 'page', '-#741638a5'],
  ['STATUS P1 watcher error + 1 problem', 'page,sync,home', 'sync', '-#741638a5'],
  ['STATUS P1 testnet + long name', 'page,sync,home', 'page', '-#741638a5'],
  ['STATUS P1 pre-M9 (no merchant, voice off)', 'page,sync,home', 'page', '-#741638a5'],
  ['ASK TILL ready', 'listen,new,home', 'listen', '-#741638a5'],
  ['ASK TILL starting', 'cancel,home', 'cancel', 'listen_start#3d6a1dbb'],
  ['ASK TILL listening (no text yet)', 'stop,cancel', 'stop', 'listen_start#3d6a1dbb'],
  ['ASK TILL listening (live text)', 'stop,cancel', 'stop', 'listen_start#3d6a1dbb'],
  ['ASK TILL thinking (short transcript)', 'cancel,home', 'cancel', 'listen_start#3d6a1dbb'],
  ['ASK TILL answer page 1/4', 'page:0,page:1,page:2,page:3,again,new,home', 'page:0', 'listen_start#3d6a1dbb'],
  ['ASK TILL answer page 2/4', 'page:0,page:1,page:2,page:3,again,new,home', 'page:1', 'listen_start#3d6a1dbb'],
  ['ASK TILL answer page 3/4 (payments)', 'page:0,page:1,page:2,page:3,again,new,home', 'page:2', 'listen_start#3d6a1dbb'],
  ['ASK TILL answer page 4/4 (payments, last)', 'page:0,page:1,page:2,page:3,again,new,home', 'page:3', 'listen_start#3d6a1dbb'],
  ['ASK TILL answer focus Speak Again', 'page:0,page:1,page:2,page:3,again,new,home', 'again', 'listen_start#3d6a1dbb'],
  ['ASK TILL thinking (long transcript)', 'cancel,home', 'cancel', 'listen_start#3d6a1dbb'],
  ['ASK TILL charge proposal', 'use,again,home', 'use', 'listen_start#3d6a1dbb'],
  ['HUB after Use (voice filled)', 'prepare,customer,amount,home', 'prepare', 'listen_start+assistant_reset#2155424d'],
  ['ASK TILL partial proposal (no customer)', 'use,again,home', 'use', 'listen_start#3d6a1dbb'],
  ['ASK TILL ambiguity pick', 'candidate:1003,candidate:1006,candidate:1007,again,home', 'candidate:1003', 'listen_start#3d6a1dbb'],
  ['ASK TILL ambiguity focus Home', 'candidate:1003,candidate:1006,candidate:1007,again,home', 'home', 'listen_start#3d6a1dbb'],
  ['ASK TILL check (pick list)', 'candidate:1002,candidate:1005,again,home', 'candidate:1002', 'listen_start#3d6a1dbb'],
  ['ASK TILL check focus Speak Again', 'candidate:1002,candidate:1005,again,home', 'again', 'listen_start#3d6a1dbb'],
  ['ASK TILL check (question)', 'again,home', 'again', 'listen_start#3d6a1dbb'],
  ['ASK TILL refused (currency)', 'again,new,home', 'again', 'listen_start#3d6a1dbb'],
  ['ASK TILL error (service)', 'again,new,home', 'again', 'listen_start#3d6a1dbb'],
  ['ASK TILL SIM starting', 'cancel,home', 'cancel', 'listen_start#6020d4ae'],
  ['ASK TILL SIM listening', 'stop,cancel', 'stop', 'listen_start#6020d4ae'],
  ['ASK TILL SIM thinking', 'cancel,home', 'cancel', 'listen_start+listen_stop#674bc56e'],
  ['ASK TILL SIM answer (single page)', 'page:0,new,home', 'page:0', 'listen_start+listen_stop#674bc56e'],
  ['ASK TILL ready (pre-assistant backend)', 'listen,new,home', 'listen', '-#741638a5'],
  ['ASK TILL not configured (pre-M8 backend)', 'new,home', 'new', '-#741638a5'],
  ['ASK TILL not configured (no kit flag)', 'new,home', 'new', '-#741638a5'],
]

describe('M10 lens tour (docs/77 §5)', () => {
  const frames = lensTour()

  it('row ids, row order, default focus and sent commands equal pre-M10 for every frame', () => {
    const now = frames.map(f => [f.title, f.view.rowIds.join(','), f.view.focusedRowId, f.sent] as const)
    if (process.env.TILL_DUMP_PARITY === '1') process.stdout.write(`\n${JSON.stringify(now).replace(/\],\[/g, '],\n[')}\n`)
    expect(now).toEqual(PRE_M10_PARITY)
  })

  it('every screen in every state has zero budget violations and the companion mirror is identical', () => {
    for (const f of frames) {
      expect(f.view.budgetViolations, f.title).toEqual([])
      expect(f.mirror, f.title).toEqual([f.view.regions.status, f.view.regions.primary, f.view.regions.footer])
      // Region shape: status 1 line, primary <= 2, footer <= 2; printable ASCII only.
      expect(f.view.lines.status.length, f.title).toBe(1)
      expect(f.view.lines.primary.length, f.title).toBeLessThanOrEqual(2)
      expect(f.view.lines.footer.length, f.title).toBeLessThanOrEqual(2)
      expect(/^[\x20-\x7e\n]*$/.test(f.view.combinedText), f.title).toBe(true)
      expect(f.view.combinedText.includes('(see companion)'), f.title).toBe(false)
    }
  })

  it('prints the docs/79 dump with TILL_DUMP_LENS=1', () => {
    const dump = frames.map(boxFrame).join('\n\n')
    if (process.env.TILL_DUMP_LENS === '1') process.stdout.write(`\n${dump}\n`)
    expect(dump.split('violations: none').length - 1).toBe(frames.length)
  })
})

describe('M10 lens text (docs/77 §5)', () => {
  const frames = lensTour()
  const byTitle = (title: string): MerchantLensViewModel => {
    const f = frames.find(x => x.title === title)
    if (!f) throw new Error(`no frame ${title}`)
    return f.view
  }
  const L = (v: MerchantLensViewModel) => ({
    status: v.regions.status,
    primary: v.regions.primary.split('\n'),
    footer: v.regions.footer.split('\n'),
  })

  it('§5.1 Home: identity + SIM/TESTNET + today on the status line; summary in primary', () => {
    for (const f of frames.filter(x => x.view.merchantScreen === 'HOME_DASHBOARD')) {
      const status = f.view.regions.status
      expect(/(\| |\[TILL\] )(SIM|TESTNET)( |$)/.test(status), `${f.title}: ${status}`).toBe(true)
      expect(status.includes('MOCK'), f.title).toBe(false)
    }
    expect(L(byTitle('HOME merchant, 1 pending, 3 paid'))).toEqual({
      status: 'MERCHANT | SIM | 4.5 GRAM',
      primary: ['TODAY 4.5 GRAM | 3 PAID', '1 PENDING | 0.5 GRAM 9:40'],
      footer: ['2/6 > [+ New Charge]', 'Down: [Active Queue (1)]'],
    })
    expect(L(byTitle('HOME long merchant name')).status).toBe('NOOR BAKERY | SIM | 4.5 GRAM')
    expect(L(byTitle('HOME testnet')).status).toBe('MERCHANT | TESTNET | 4.5G')
    expect(L(byTitle('HOME pre-M9 (no merchant) 1 pending')).status).toBe('[TILL] SIM | TODAY 0.5 GRAM')
    // A total too long for the header still shows in full in the primary summary.
    expect(L(byTitle('HOME long name + large total'))).toMatchObject({
      status: 'NOOR BAKERY | SIM',
      primary: ['TODAY 123456.789012345 GRAM', '1 PENDING | 0.5 GRAM 9:40'],
    })
    expect(L(byTitle('HOME merchant, no sales yet')).primary).toEqual(['NO SALES YET TODAY', '0 PENDING | READY TO CHARGE'])
    expect(L(byTitle('HOME merchant, 3 pending')).primary[1]).toBe('3 PENDING | SEE ACTIVE QUEUE')
    // Alerts and a paused watcher replace the figure (never hidden behind the summary).
    expect(L(byTitle('HOME underpaid order'))).toMatchObject({
      status: 'MERCHANT | SIM | !1 ALERT',
      primary: ['! ...2M6R8X UNDERPAID', 'REMAINING 1 GRAM'],
    })
    expect(L(byTitle('HOME watcher error')).status).toBe('[TILL] SIM | ! WATCHER ERROR')
    // Consistent Home row labels.
    const rows = byTitle('HOME merchant (focus Ask Till)')
    expect(rows.regions.footer).toBe('1/6 > [Ask Till]\nDown: [+ New Charge]')
  })

  it('§5.2 Ask Till states share one header grammar; the mic-closed line follows listening', () => {
    for (const f of frames.filter(x => x.view.merchantScreen === 'VOICE_CHARGE')) {
      expect(/^(\* |! )?ASK TILL \| [A-Z0-9]/.test(f.view.regions.status), `${f.title}: ${f.view.regions.status}`).toBe(true)
    }
    expect(L(byTitle('ASK TILL ready')).status).toBe('ASK TILL | READY')
    expect(L(byTitle('ASK TILL listening (live text)')).status).toBe('* ASK TILL | LISTENING')
    expect(L(byTitle('ASK TILL SIM listening')).status).toBe('* ASK TILL | SIM LISTENING')
    expect(L(byTitle('ASK TILL answer page 1/4')).status).toBe('ASK TILL | TODAY')
    expect(L(byTitle('ASK TILL check (question)')).status).toBe('ASK TILL | CHECK')
    expect(L(byTitle('ASK TILL check (pick list)')).status).toBe('ASK TILL | CHECK (1/4) 2G')
    for (const title of ['ASK TILL thinking (short transcript)', 'ASK TILL thinking (long transcript)', 'ASK TILL SIM thinking']) {
      const v = L(byTitle(title))
      expect(v.status, title).toMatch(/^ASK TILL \| (SIM )?THINKING$/)
      expect(v.primary[1], title).toBe('Mic closed | thinking...')
      expect(v.primary[0], title).toMatch(/^Heard: /)
    }
    // The live marker `*` appears only while listening.
    for (const f of frames) {
      const listening = f.view.screen === 'LISTENING' && f.view.regions.status.includes('LISTENING')
      expect(f.view.regions.status.startsWith('* '), f.title).toBe(listening)
    }
  })

  it('§5.3 answer pages: position + next action, no duplicated "(read only)" label, nothing actionable', () => {
    for (const f of frames) {
      expect(f.view.combinedText.includes('(read only)'), f.title).toBe(false)
      expect(f.view.combinedText.split('read only').length - 1, f.title).toBeLessThanOrEqual(1)
    }
    expect(L(byTitle('ASK TILL answer page 1/4')).footer).toEqual(['Page 1/4 | read only', 'Down: more'])
    expect(L(byTitle('ASK TILL answer page 3/4 (payments)')).footer).toEqual(['Page 3/4 | read only', 'Down: more'])
    expect(L(byTitle('ASK TILL answer page 4/4 (payments, last)'))).toEqual({
      status: 'ASK TILL | TODAY | ORDERS',
      primary: ['@merchant_vip_customer_dubai_2026', '19.999999999 GRAM WAITING'],
      footer: ['Page 4/4 | read only', 'Down: [Speak Again]'],
    })
    expect(L(byTitle('ASK TILL SIM answer (single page)')).footer).toEqual(['Page 1/1 | read only', 'Down: [+ New Charge]'])

    // Click on every page row does nothing and sends nothing.
    const h = createVoiceHarness()
    bootVoice(h, assistantSnapshot())
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('rp', false, ENDPOINT))
    click(h)
    h.app.handleVoiceProcessing(processing('rp'))
    h.app.handleAssistantAnswer(answerFrame('rp', { lines: ['3 sales', '4.5 GRAM', 'Best: 2 GRAM'] }))
    const before = h.sent.length
    for (const rowId of h.app.getState().lensView.rowIds.filter(r => r.startsWith('page:'))) {
      focusRow(h, rowId)
      click(h)
      expect(h.app.getState().merchantScreen).toBe('VOICE_CHARGE')
      expect(h.app.getState().lensView.focusedRowId).toBe(rowId)
    }
    expect(h.sent.length).toBe(before)
  })

  it('§5.4 customers: handle lines, overflow count from rosterOverflow, empty state', () => {
    expect(L(byTitle('CUSTOMERS roster of 6 (first)')).primary).toEqual(['> @alex', '  @bob'])
    expect(L(byTitle('CUSTOMERS 32-char handle focused')).primary).toEqual(['>@merchant_vip_customer_dubai_2026', '  [< Back]'])
    expect(L(byTitle('CUSTOMERS 25 (20 shown, overflow next)')).primary).toEqual(['> @guest_20', '  +5 more on phone'])
    expect(L(byTitle('CUSTOMERS overflow row focused')).footer[0]).toBe('21/22 > [+5 more on phone]')
    expect(L(byTitle('CUSTOMERS empty roster')).primary).toEqual(['NO CUSTOMERS YET', 'Share invite link on phone'])
  })

  it('§5.5 confirm card: amount, customer, asset/network; Discard focused by default; Send is the deliberate action', () => {
    expect(L(byTitle('CONFIRM 0.5 GRAM @alex (Discard focused)'))).toEqual({
      status: 'CONFIRM | GRAM ON SIM',
      primary: ['0.5 GRAM', '@alex'],
      footer: ['1/2 > [Discard]', 'Down: [Send Request]'],
    })
    expect(byTitle('CONFIRM 0.5 GRAM @alex (Discard focused)').focusedRowId).toBe('discard')
    expect(byTitle('CONFIRM 0.5 GRAM @alex (Discard focused)').styles.variant).toBe('confirm-card')
    expect(L(byTitle('CONFIRM focus Send Request')).footer).toEqual(['2/2 > [Send Request]', 'Tap: send | Up: [Discard]'])
    expect(L(byTitle('CONFIRM 10 GRAM + 32-char handle')).primary).toEqual(['10 GRAM', '@merchant_vip_customer_dubai_2026'])
    expect(byTitle('CONFIRM 10 GRAM + 32-char handle').sendAvailable).toBe(true)
    expect(L(byTitle('CONFIRM testnet')).status).toBe('CONFIRM | GRAM ON TESTNET')
    expect(L(byTitle('CONFIRM no reply (retry)')).footer).toEqual(['2/2 > [Retry Send]', 'No reply: retry same draft'])
    for (const f of frames.filter(x => x.view.merchantScreen === 'CONFIRM_CHARGE')) {
      expect(f.view.lines.primary[1].kind, f.title).toBe('handle')
    }
  })

  it('§5.6 waiting and paid: amount, customer, remaining, countdown; unambiguous PAID', () => {
    expect(L(byTitle('QUEUE waiting 1/1'))).toMatchObject({
      status: 'WAITING 1/1 | ...2M6R8X 9:40',
      primary: ['DUE 0.5 GRAM', '@alex'],
    })
    expect(L(byTitle('QUEUE underpaid 19.999999999 + 32-char handle'))).toMatchObject({
      status: '! UNDERPAID 1/2 | ...2M6R8X',
      primary: ['DUE 10 OF 19.999999999 GRAM', '@merchant_vip_customer_dubai_2026'],
    })
    expect(L(byTitle('PAID 0.5 GRAM @alex'))).toEqual({
      status: '[OK] PAID | ...2M6R8X | SIM',
      primary: ['PAID 0.5 GRAM', '@alex'],
      footer: ['1/2 > [< Home]', 'Down: [+ New Charge]'],
    })
    expect(L(byTitle('PAID 19.999999999 + 32-char handle (more open)')).primary).toEqual([
      'PAID 19.999999999 GRAM',
      '@merchant_vip_customer_dubai_2026',
    ])
  })

  it('§5.7 one navigation vocabulary: canonical labels everywhere, near-duplicates gone', () => {
    const text = frames.map(f => f.view.combinedText).join('\n')
    for (const label of ['[< Home]', '[Speak Again]', '[Prepare Draft ->]', '[Send Request]', '[Discard]']) {
      expect(text.includes(label), label).toBe(true)
    }
    for (const gone of [
      '< Back Home',
      'Go to + New Charge',
      'Discard Draft (Safe)',
      'Keep Order (Safe)',
      'Done -> Home',
      'Retry Handshake',
      '< Back to Presets',
      '< Back to List',
      '< Back to Queue',
      'Answer (read only)',
      'Payments (read only)',
    ]) {
      expect(text.includes(gone), gone).toBe(false)
    }
  })

  it('§5.8 System Status: connection, watcher, environment, merchant, voice readiness, problems', () => {
    expect(L(byTitle('STATUS P1 healthy'))).toEqual({
      status: 'SYSTEM STATUS | SIM | P1/2',
      primary: ['MERCHANT ONE (SIMULATION)', 'CONNECTED | WATCHER: HEALTHY'],
      footer: ['1/3 > [Page 2: Gates]', 'VOICE: READY | 0 PROBLEMS'],
    })
    expect(L(byTitle('STATUS P1 watcher error + 1 problem'))).toEqual({
      status: '! SYSTEM STATUS | SIM | P1/2',
      primary: ['MERCHANT ONE (SIMULATION)', 'CONNECTED | WATCHER: ERROR'],
      footer: ['2/3 > [Request Snapshot]', 'VOICE: READY | 1 PROBLEM'],
    })
    expect(L(byTitle('STATUS P1 testnet + long name')).status).toBe('STATUS | TESTNET | P1/2')
    expect(L(byTitle('STATUS P1 pre-M9 (no merchant, voice off)')).footer[1]).toBe('VOICE: OFF | 0 PROBLEMS')
  })

  it('stress: names of every length (ASCII and not), totals, envs and alerts stay within budget', () => {
    const names = ['A', 'Bo', 'Noor', 'Café Noor — Dubai', 'x'.repeat(28), 'Word '.repeat(13).trim(), 'Z'.repeat(64), 'Merchant One (SIMULATION)']
    const totals = ['0', '1', '500000000', '4500000000', '19999999999', '123456789012345', '999999999999999999']
    let checked = 0
    for (const name of names) {
      for (const total of totals) {
        for (const env of [{ mode: 'mock', simulation: true }, { mode: 'testnet-demo', simulation: false }] as const) {
          for (const problems of [[], [{ kind: 'late', code: 'TILL-LATE', amount_nano: '1' }], Array.from({ length: 12 }, (_, i) => ({ kind: 'late', code: `TILL-L${i}`, amount_nano: '1' }))]) {
            const h = createVoiceHarness()
            bootVoice(
              h,
              merchantSnapshot({
                ...env,
                merchant: merchantSummary({ display_name: name }),
                today: { count: 7, total_nano: total },
                problems,
              }),
            )
            for (const screen of ['home', 'status'] as const) {
              if (screen === 'status') open(h, 'status')
              const v = h.app.getState().lensView
              const where = `${name} / ${total} / ${env.mode} / ${problems.length} / ${screen}`
              expect(v.budgetViolations, where).toEqual([])
              expect(v.regions.status.includes(env.mode === 'mock' ? 'SIM' : 'TESTNET'), where).toBe(true)
              checked += 1
            }
          }
        }
      }
    }
    expect(checked).toBe(names.length * totals.length * 2 * 3 * 2)
  })
})
