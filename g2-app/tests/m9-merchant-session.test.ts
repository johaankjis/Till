/**
 * M9 session tests (docs/72 §5, §8, §10):
 * - snapshot `merchant` parsing (strict; optional for older servers) and the `merchants` capability;
 * - lens identity display: Home header + System Status, within the existing 28-char budgets,
 *   truncated safely, byte-identical to M8C without a merchant;
 * - "Switch merchant" FULL reset (draft, hub form, Ask Till context/answer, history/detail
 *   caches, voice/capture state, selected order — nothing from the old merchant renders);
 * - the defensive merchant-id-change reset, and that same-merchant snapshots never reset.
 */
import { describe, expect, it } from 'vitest'
import { renderCompanionMirror } from '../src/companion-mirror'
import { merchantNameTag } from '../src/merchant-lens'
import { backendCapabilities, EMPTY_HISTORY_PAGING, INITIAL_SELECTION } from '../src/merchant-model'
import { emptyClientCaptureStats } from '../src/voice-audio'
import { parseServerMessage } from '../src/ws-client'
import type { SnapshotMessage } from '../src/types'
import {
  click,
  confirmFrame,
  createHarness,
  focusRow,
  iso,
  open,
  order,
  paidOrder,
  T0,
  type Harness,
} from './m7b-helpers'
import { createVoiceHarness, listening, processing, type VoiceHarness } from './m8-helpers'
import { ENDPOINT, answerFrame, assistantSnapshot, captureStatsFrame } from './m8c-helpers'
import { bootMerchant, merchantSnapshot, merchantSummary } from './m9-helpers'

const MERCHANT_2 = merchantSummary({ id: 2, display_name: 'Noor Bakery (SIMULATION)', wallet_short: '0:eeee...eeee', timezone: 'Europe/London' })

function snapshotWire(overrides: Record<string, unknown>): string {
  return JSON.stringify({
    type: 'snapshot',
    server_time: iso(T0),
    business_date: '2026-11-26',
    timezone: 'Asia/Dubai',
    watcher: { status: 'healthy', last_checked_at: iso(T0) },
    today: { count: 1, total_nano: '500000000' },
    open_orders: [],
    recent_terminal_orders: [],
    problems: [],
    ...overrides,
  })
}

describe('M9 snapshot merchant parsing (docs/72 §5)', () => {
  it('keeps a well-formed merchant and the merchants capability', () => {
    const parsed = parseServerMessage(
      snapshotWire({
        merchant: merchantSummary(),
        capabilities: ['prepare_params', 'merchants'],
      }),
    ) as SnapshotMessage | null
    expect(parsed).not.toBeNull()
    expect(parsed?.merchant).toEqual(merchantSummary())
    expect(parsed?.capabilities).toContain('merchants')
  })

  it('drops a malformed merchant as a field but keeps the snapshot authoritative', () => {
    for (const bad of [{ id: 'one' }, { id: 1 }, 'nope', 7, []]) {
      const parsed = parseServerMessage(snapshotWire({ merchant: bad })) as SnapshotMessage | null
      expect(parsed).not.toBeNull()
      expect(parsed?.merchant).toBeUndefined()
      expect(parsed?.today.count).toBe(1)
    }
  })

  it('keeps older servers (no merchant field) untouched', () => {
    const parsed = parseServerMessage(snapshotWire({})) as SnapshotMessage | null
    expect(parsed).not.toBeNull()
    expect(parsed?.merchant).toBeUndefined()
  })
})

describe('M9 merchant identity state', () => {
  it('derives flow.merchant and the merchants capability flag from the snapshot', () => {
    const h = createHarness()
    bootMerchant(h)
    const state = h.app.getState()
    expect(state.flow.merchant).toEqual(merchantSummary())
    expect(backendCapabilities(state.flow).merchants).toBe(true)

    const legacy = createHarness()
    bootMerchant(legacy, merchantSnapshot({ merchant: undefined, capabilities: undefined }))
    const legacyState = legacy.app.getState()
    expect(legacyState.flow.merchant).toBeNull()
    expect(backendCapabilities(legacyState.flow).merchants).toBe(false)
  })

  it('tracks the merchant the session state was built on', () => {
    const h = createHarness()
    bootMerchant(h)
    expect(h.app.store.getSessionMerchantId()).toBe(1)
    h.app.store.notePairedMerchant(MERCHANT_2)
    expect(h.app.store.getSessionMerchantId()).toBe(2)
  })
})

describe('M9 lens identity display (docs/72 §8)', () => {
  it('leads the Home header with the merchant name within the 28-char budget', () => {
    const h = createHarness()
    bootMerchant(h)
    const view = h.app.getState().lensView
    // M10 (docs/77 §5.1): <NAME> | <ENV> | <today's total>, the name word-snapped to fit.
    expect(view.regions.status).toBe('MERCHANT | SIM | 0.5 GRAM')
    expect(view.regions.status.length).toBeLessThanOrEqual(28)
    expect(view.budgetViolations).toEqual([])
  })

  it('renders the name-less [TILL] header without a merchant', () => {
    const h = createHarness()
    bootMerchant(h, merchantSnapshot({ merchant: undefined }))
    const view = h.app.getState().lensView
    expect(view.regions.status).toBe('[TILL] SIM | TODAY 0.5 GRAM')
    expect(view.regions.primary).toContain('PENDING')
  })

  it('truncates long names safely and keeps alert/watcher states informative', () => {
    const long = createHarness()
    bootMerchant(long, merchantSnapshot({ merchant: merchantSummary({ display_name: 'A'.repeat(64) }) }))
    const longView = long.app.getState().lensView
    expect(longView.regions.status).toBe(`${'A'.repeat(11)} | SIM | 0.5 GRAM`)
    expect(longView.regions.status.length).toBeLessThanOrEqual(28)
    expect(longView.budgetViolations).toEqual([])

    const alert = createHarness()
    bootMerchant(alert, merchantSnapshot({ problems: [{ kind: 'unknown_code', code: 'TILL-NOPE1', amount_nano: '1' }] }))
    const alertView = alert.app.getState().lensView
    expect(alertView.regions.status).toBe('MERCHANT | SIM | !1 ALERT')
    expect(alertView.budgetViolations).toEqual([])
  })

  it('ascii-cleans and word-snaps the name tag', () => {
    // toAsciiSafe maps the em dash and marks unmappable glyphs (docs/48 printable-ASCII rule).
    expect(merchantNameTag('Noor — Café', 28)).toBe('NOOR - CAF?')
    expect(merchantNameTag('Noor Bakery (SIMULATION)', 13)).toBe('NOOR BAKERY')
    expect(merchantNameTag('Noor Bakery', 7)).toBe('NOOR')
    expect(merchantNameTag('NOORBAKERYSIMULATION2026', 13)).toBe('NOORBAKERYSIM')
    expect(merchantNameTag('', 28)).toBeNull()
    expect(merchantNameTag('Noor', 0)).toBeNull()
  })

  it('shows the merchant on System Status within budget', () => {
    const h = createHarness()
    bootMerchant(h)
    open(h, 'status')
    const view = h.app.getState().lensView
    expect(view.regions.primary).toBe('MERCHANT ONE (SIMULATION)\nCONNECTED | WATCHER: HEALTHY')

    const legacy = createHarness()
    bootMerchant(legacy, merchantSnapshot({ merchant: undefined }))
    open(legacy, 'status')
    expect(legacy.app.getState().lensView.regions.primary).toBe('CONNECTED | WATCHER: HEALTHY\nSession active')

    const long = createHarness()
    bootMerchant(long, merchantSnapshot({ merchant: merchantSummary({ display_name: 'B'.repeat(64) }) }))
    open(long, 'status')
    const longView = long.app.getState().lensView
    expect(longView.regions.primary).toBe(`${'B'.repeat(28)}\nCONNECTED | WATCHER: HEALTHY`)
    expect(longView.budgetViolations).toEqual([])
  })
})

/** Boots an assistant-capable merchant snapshot (for Ask Till + reset interplay). */
function bootAssistantMerchant(h: VoiceHarness): void {
  h.connected = true
  h.app.setConnecting()
  h.app.setAuthenticating()
  h.app.applySnapshot(assistantSnapshot({ merchant: merchantSummary() }), true)
}

function buildRichSessionState(h: Harness): void {
  // History cache: load one older page, then open the detail.
  open(h, 'history')
  focusRow(h, 'older')
  click(h)
  h.app.handleOrdersPage({
    type: 'orders_page',
    before: null,
    orders: [paidOrder('TILL-OLD00000001')],
    next_before: 'cursor-1',
  })
  expect(h.app.getState().nav.history.orders.length).toBe(1)
  open(h, 'order:TILL-OLD00000001')
  h.app.handleOrderDetail({
    type: 'order_detail',
    order: paidOrder('TILL-OLD00000001'),
    reconciliation: { kind: 'standard' },
  })
  expect(h.app.getState().nav.detail?.code).toBe('TILL-OLD00000001')
  // Back home, then an Ask Till answer on screen.
  open(h, 'home')
  open(h, 'voice')
  click(h)
  h.app.handleVoiceListening(listening('v1', false, ENDPOINT))
  click(h)
  h.app.handleVoiceProcessing(processing('v1'))
  h.app.handleAssistantAnswer(answerFrame('v1'))
  expect(h.app.getState().nav.voice.phase).toBe('ANSWER')
  h.app.handleCaptureStats(captureStatsFrame('v1'))
}

/** Selects a customer on the hub, taps [Prepare Draft], and shows the confirm card. */
function prepareDraftCard(h: Harness, draftId: string): void {
  open(h, 'new')
  click(h) // default focus is the customer picker while no customer is selected
  click(h) // pick the first customer -> back to the hub
  open(h, 'prepare')
  click(h) // [Prepare Draft ->]
  h.app.handleConfirmDraft(confirmFrame(draftId))
  expect(h.app.getState().merchantScreen).toBe('CONFIRM_CHARGE')
}

describe('M9 switch-merchant full reset (docs/72 §8)', () => {
  it('clears EVERYTHING: snapshot, draft, hub form, Ask Till, history/detail, voice, capture', () => {
    const h = createVoiceHarness()
    bootAssistantMerchant(h)
    buildRichSessionState(h)

    // An unconfirmed draft card on top (the most dangerous stale state).
    open(h, 'home')
    prepareDraftCard(h, 'd-reset-1')
    expect(h.app.getState().merchantScreen).toBe('CONFIRM_CHARGE')

    h.app.resetSessionToUnpaired('Merchant switched')

    const state = h.app.getState()
    expect(state.merchantScreen).toBe('GUARD_UNPAIRED')
    expect(state.flow.connection).toBe('unpaired')
    expect(state.flow.snapshot).toBeNull()
    expect(state.flow.merchant).toBeNull()
    expect(state.flow.openOrders).toEqual([])
    expect(state.flow.recentTerminalOrders).toEqual([])
    expect(state.flow.displayRefs.size).toBe(0)
    expect(state.flow.selectedOrderCode).toBeNull()
    expect(state.flow.draft).toBeNull()
    expect(state.flow.lastCaptureStats).toBeNull()
    expect(state.flow.lastVoiceMetrics).toBeNull()
    expect(state.flow.clientCaptureStats).toEqual(emptyClientCaptureStats())
    expect(state.flow.displayRefs.size).toBe(0)
    expect(h.app.store.getSessionMerchantId()).toBeNull()

    expect(state.nav.route).toBe('HOME_DASHBOARD')
    expect(state.nav.history).toEqual(EMPTY_HISTORY_PAGING)
    expect(state.nav.detail).toBeNull()
    expect(state.nav.voice.phase).toBe('IDLE')
    expect(state.nav.voice.proposal).toBeNull()
    expect(state.nav.voice.answer).toBeNull()
    expect(state.nav.voice.clarify).toBeNull()
    expect(state.nav.selection).toEqual(INITIAL_SELECTION)
    expect(state.nav.voiceEndpoint).toBeNull()
    expect(state.nav.confirm).toBeNull()
    expect(state.nav.block).toBeNull()
    expect(state.nav.queueCode).toBeNull()

    // No stale render: the lens shows the unpaired guard, nothing from the old merchant.
    const combined = state.lensView.combinedText
    expect(combined).toContain('NOT PAIRED')
    expect(combined.includes('MERCHANT ONE')).toBe(false)
    expect(combined.includes('d-reset')).toBe(false)
    expect(combined.includes('alex')).toBe(false)
  })

  it('sends assistant_reset exactly where the M8C protocol expects it', () => {
    const onVoice = createVoiceHarness()
    bootAssistantMerchant(onVoice)
    buildRichSessionState(onVoice)
    expect(onVoice.app.getState().nav.route).toBe('VOICE_CHARGE')
    onVoice.sent.length = 0
    onVoice.app.resetSessionToUnpaired()
    expect(onVoice.sent.filter(cmd => cmd.type === 'assistant_reset').length).toBe(1)

    // Not on Ask Till: nothing extra is sent (the socket is being closed anyway).
    const onHome = createVoiceHarness()
    bootAssistantMerchant(onHome)
    onHome.sent.length = 0
    onHome.app.resetSessionToUnpaired()
    expect(onHome.sent.length).toBe(0)

    // Without the assistant capability the reset sends nothing either.
    const noAssistant = createVoiceHarness()
    bootMerchant(noAssistant)
    noAssistant.sent.length = 0
    noAssistant.app.resetSessionToUnpaired()
    expect(noAssistant.sent.length).toBe(0)
  })

  it('keeps voice safety: the reset sends no order command (no prepare/confirm/cancel/discard)', () => {
    const h = createVoiceHarness()
    bootAssistantMerchant(h)
    buildRichSessionState(h)
    h.sent.length = 0
    h.app.resetSessionToUnpaired()
    const financial = h.sent.filter(cmd =>
      cmd.type === 'prepare_charge' || cmd.type === 'confirm' || cmd.type === 'cancel' || cmd.type === 'discard_draft',
    )
    expect(financial).toEqual([])
  })
})

describe('M9 defensive merchant-id change (docs/72 §8)', () => {
  it('full-resets BEFORE rendering anything when a snapshot names a different merchant', () => {
    const h = createVoiceHarness()
    bootAssistantMerchant(h)
    buildRichSessionState(h)
    open(h, 'home')
    prepareDraftCard(h, 'd-stale-1')
    expect(h.app.getState().flow.draft?.draft_id).toBe('d-stale-1')

    // A snapshot for merchant 2 arrives over the still-open socket.
    h.app.applySnapshot(
      assistantSnapshot({ merchant: MERCHANT_2, customers: [{ customer_id: 2001, username: 'lina_k' }] }),
      false,
    )

    const state = h.app.getState()
    // Reset happened, then the new authoritative snapshot applied cleanly.
    expect(state.merchantScreen).toBe('HOME_DASHBOARD')
    expect(state.flow.connection).toBe('authenticated')
    expect(state.flow.merchant).toEqual(MERCHANT_2)
    expect(h.app.store.getSessionMerchantId()).toBe(2)
    // Nothing from merchant 1 survived.
    expect(state.flow.draft).toBeNull()
    expect(state.nav.confirm).toBeNull()
    expect(state.nav.history).toEqual(EMPTY_HISTORY_PAGING)
    expect(state.nav.detail).toBeNull()
    expect(state.nav.voice.phase).toBe('IDLE')
    expect(state.nav.voice.answer).toBeNull()
    expect(state.lensView.combinedText.includes('d-stale')).toBe(false)
    expect(state.lensView.combinedText.includes('TILL-OLD')).toBe(false)
  })

  it('never resets on same-merchant snapshots (drafts and state are kept)', () => {
    const h = createVoiceHarness()
    bootAssistantMerchant(h)
    prepareDraftCard(h, 'd-keep-1')
    expect(h.app.getState().merchantScreen).toBe('CONFIRM_CHARGE')

    h.app.applySnapshot(assistantSnapshot({ merchant: merchantSummary() }), false)
    const state = h.app.getState()
    expect(state.flow.draft?.draft_id).toBe('d-keep-1')
    expect(state.merchantScreen).toBe('CONFIRM_CHARGE')
  })

  it('adopts a first merchant additively (pre-M9 snapshot state is not destroyed)', () => {
    const h = createVoiceHarness()
    h.connected = true
    h.app.setConnecting()
    h.app.setAuthenticating()
    h.app.applySnapshot(assistantSnapshot(), true) // pre-M9 server: no merchant field
    prepareDraftCard(h, 'd-first-1')
    expect(h.app.getState().flow.draft?.draft_id).toBe('d-first-1')

    // The server upgrades mid-connection: the next snapshot carries merchant 1 for the first time.
    h.app.applySnapshot(assistantSnapshot({ merchant: merchantSummary() }), false)
    const state = h.app.getState()
    expect(state.flow.merchant).toEqual(merchantSummary())
    expect(state.flow.draft?.draft_id).toBe('d-first-1')
    expect(state.merchantScreen).toBe('CONFIRM_CHARGE')
  })

  it('honours the /pair merchant baseline against a mismatching first snapshot', () => {
    const h = createHarness()
    bootMerchant(h)
    open(h, 'history')
    focusRow(h, 'older')
    click(h)
    h.app.handleOrdersPage({
      type: 'orders_page',
      before: null,
      orders: [paidOrder('TILL-OLD00000002')],
      next_before: null,
    })
    expect(h.app.getState().nav.history.orders.length).toBe(1)

    // The seller re-paired to merchant 2 (pair response), but the socket delivers merchant 1.
    h.app.store.notePairedMerchant(MERCHANT_2)
    h.app.applySnapshot(merchantSnapshot(), false)

    const state = h.app.getState()
    expect(state.flow.merchant).toEqual(merchantSummary())
    expect(h.app.store.getSessionMerchantId()).toBe(1)
    expect(state.nav.history).toEqual(EMPTY_HISTORY_PAGING) // the reset wiped merchant-agnostic cache
  })
})

describe('M9 identity renderer dump', () => {
  function frame(title: string, h: Harness): string {
    const view = h.app.getState().lensView
    const box = (text: string): string[] => text.split('\n').map(line => `| ${line.padEnd(34)} | (${line.length})`)
    const out = [
      `=== ${title} [${view.merchantScreen} / focus=${view.focusedRowId}]`,
      '+------------------------------------+',
      ...box(view.regions.status),
      '+------------------------------------+',
      ...box(view.regions.primary),
      '+------------------------------------+',
      ...box(view.regions.footer),
      '+------------------------------------+',
      `violations: ${view.budgetViolations.length === 0 ? 'none' : view.budgetViolations.join('; ')}`,
    ]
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

  it('renders the new identity lines within budget (companion identical)', () => {
    const frames: string[] = []
    const h = createHarness()
    bootMerchant(h)
    frames.push(frame('M9 HOME_DASHBOARD (merchant header)', h))
    open(h, 'status')
    frames.push(frame('M9 SETTINGS_STATUS P1 (identity line)', h))

    const long = createHarness()
    bootMerchant(long, merchantSnapshot({ merchant: merchantSummary({ display_name: 'Noor Bakery (SIMULATION) With A Really Long Display Name 2026' }) }))
    frames.push(frame('M9 HOME_DASHBOARD (long name, truncated safely)', long))

    const alerts = createHarness()
    bootMerchant(alerts, merchantSnapshot({
      problems: [{ kind: 'unknown_code', code: 'TILL-NOPE2', amount_nano: '1' }],
      open_orders: [order('TILL-OPEN000001')],
    }))
    frames.push(frame('M9 HOME_DASHBOARD (alerts + merchant)', alerts))

    const dump = frames.join('\n\n')
    if (process.env.TILL_DUMP_VOICE === '1') {
      console.log(`\n${dump}\n`)
    }
    expect(dump.includes('violations: none')).toBe(true)
  })
})
