/**
 * M8B VOICE NAVIGATION & CORRECTIONS (docs/61 §3 C-1..C-8, docs/63):
 * - C-1 / C-2: strict `voice_navigate` frame parsing (`HOME`, `TODAY`, `PENDING`, `HISTORY`,
 *   `CUSTOMERS`, `STATUS`; unknown targets dropped), optional `voice_navigate` capability and
 *   optional `voice.stack` / `voice.endpoint_ms` snapshot metadata;
 * - C-6: numeric `voice_metrics` fields and companion-only `eos->visible` (`eos_to_result_ms` +
 *   client render delta) calculation;
 * - C-7: application rules (only active `voice_id`, `processing` phase, `VOICE_CHARGE` route;
 *   routes via `go()` so guards win; every target maps to the exact screen with `VOICE -> <TARGET>`
 *   / `SIM VOICE -> <TARGET>` footer acknowledgement; preserves `nav.selection` across jumps;
 *   unreachable from `NEW_CHARGE_HUB` while `awaitingPrepare`; zero order-mutating messages);
 * - BUILD 1: voice entry rows across `HOME_DASHBOARD`, `NEW_CHARGE_HUB`, `ACTIVE_ORDER_QUEUE`,
 *   `HISTORY_LIST`, `DAILY_SUMMARY`, `SETTINGS_STATUS` without moving any default focus, and never
 *   on `CONFIRM_CHARGE`, `CANCEL_CONFIRM`, `CONFIRM_BLOCKED`, `PAID_CELEBRATION` or guard screens;
 * - BUILD 4: single-field `voice_proposal` corrections started from `NEW_CHARGE_HUB` with a prior
 *   selection ("Change it to five grams", "Actually, charge Maria") merge onto the hub selection;
 * - BUILD 8: `?preview=1` browser mock transport emits `voice_navigate` for the 6 exact table
 *   phrases without a backend.
 */
import { describe, expect, it } from 'vitest'
import { renderCompanionMirror } from '../src/companion-mirror'
import {
  SIMULATED_VOICE_NAVIGATION_TABLE,
  VOICE_ENTRY_SCREENS,
  VOICE_NAVIGATE_ROUTE_MAP,
  matchSimulatedVoiceNavigation,
  voiceChargeSubstate,
  voiceNavigateAckLabel,
  type MerchantScreenId,
} from '../src/merchant-model'
import type {
  ClientCommandMessage,
  SnapshotMessage,
  VoiceNavigateMessage,
  VoiceNavigateTarget,
} from '../src/types'
import { VOICE_NAVIGATE_TARGETS, parseServerMessage } from '../src/ws-client'
import {
  HANDLE_32,
  ManualClock,
  click,
  confirmFrame,
  down,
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

export function m8bSnapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return voiceSnapshot({
    capabilities: [
      'prepare_params',
      'customers',
      'list_orders',
      'get_order',
      'voice_proposal',
      'voice_navigate',
    ],
    voice: { live_configured: true, stack: 'hybrid', endpoint_ms: 500 },
    ...overrides,
  })
}

export function navigateFrame(
  voiceId: string,
  target: VoiceNavigateTarget,
  fields: Partial<Omit<VoiceNavigateMessage, 'type' | 'voice_id' | 'target'>> = {},
): VoiceNavigateMessage {
  return {
    type: 'voice_navigate',
    voice_id: voiceId,
    transcript: `navigate ${target.toLowerCase()}`,
    target,
    simulation: false,
    ...fields,
  }
}

const lines = (h: VoiceHarness) => {
  const v = h.app.getState().lensView
  return {
    status: v.regions.status,
    primary: v.regions.primary.split('\n'),
    footer: v.regions.footer.split('\n'),
  }
}

const sub = (h: VoiceHarness) => {
  const s = h.app.getState()
  return voiceChargeSubstate({
    nav: s.nav,
    flow: s.flow,
    nativeAudioAttached: h.app.store.hasNativeAudioHooks(),
  })
}

const orderMutating = (cmds: readonly ClientCommandMessage[]) =>
  cmds.filter(c => c.type === 'prepare_charge' || c.type === 'confirm' || c.type === 'cancel')

function m8bHarness(snap: SnapshotMessage = m8bSnapshot()): VoiceHarness {
  const h = createVoiceHarness()
  bootVoice(h, snap)
  return h
}

function startListeningFrom(h: VoiceHarness, id: string): void {
  if (screenOf(h) !== 'VOICE_CHARGE') open(h, 'voice')
  click(h) // [Start Listening]
  h.app.handleVoiceListening(listening(id))
}

function stopToProcessing(h: VoiceHarness, id: string): void {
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

describe('M8B C-1 & C-2: voice_navigate frame parsing and optional capability/snapshot fields', () => {
  it('parses valid voice_navigate frames for every allowed target', () => {
    const targets: VoiceNavigateTarget[] = ['HOME', 'TODAY', 'PENDING', 'HISTORY', 'CUSTOMERS', 'STATUS']
    expect(VOICE_NAVIGATE_TARGETS.size).toBe(targets.length)
    for (const target of targets) {
      expect(VOICE_NAVIGATE_TARGETS.has(target)).toBe(true)
      const parsed = parseServerMessage(
        JSON.stringify({
          type: 'voice_navigate',
          voice_id: 'v-nav-1',
          transcript: 'show pending payments',
          target,
          simulation: false,
        }),
      )
      expect(parsed).toEqual({
        type: 'voice_navigate',
        voice_id: 'v-nav-1',
        transcript: 'show pending payments',
        target,
        simulation: false,
      })
    }
  })

  it('drops voice_navigate frames with unknown targets or malformed fields', () => {
    const invalidTargets = [
      'CONFIRM',
      'CONFIRM_CHARGE',
      'CANCEL',
      'CANCEL_CONFIRM',
      'NEW_CHARGE',
      'NEW_CHARGE_HUB',
      'SEND',
      'DISCARD',
      'VOICE',
      'VOICE_CHARGE',
      'home',
      '',
      null,
      42,
    ]
    for (const badTarget of invalidTargets) {
      const raw = JSON.stringify({
        type: 'voice_navigate',
        voice_id: 'v1',
        transcript: 'go somewhere',
        target: badTarget,
        simulation: false,
      })
      expect(parseServerMessage(raw), `target=${String(badTarget)}`).toBeNull()
    }

    const malformed = [
      { type: 'voice_navigate', voice_id: '', transcript: 'go home', target: 'HOME', simulation: false },
      { type: 'voice_navigate', voice_id: 123, transcript: 'go home', target: 'HOME', simulation: false },
      { type: 'voice_navigate', voice_id: 'v1', transcript: null, target: 'HOME', simulation: false },
      { type: 'voice_navigate', voice_id: 'v1', transcript: 'go home', target: 'HOME', simulation: 'no' },
      { type: 'voice_navigate', voice_id: 'v1', transcript: 'go home', target: 'HOME' },
    ]
    for (const frame of malformed) {
      expect(parseServerMessage(JSON.stringify(frame))).toBeNull()
    }
  })

  it('treats voice.stack, voice.endpoint_ms and voice_navigate capability as optional in snapshot', () => {
    const withM8B = parseServerMessage(
      JSON.stringify(
        m8bSnapshot({
          voice: { live_configured: true, stack: 'openrouter', endpoint_ms: 500 },
        }),
      ),
    )
    expect(withM8B).toMatchObject({
      type: 'snapshot',
      voice: { live_configured: true, stack: 'openrouter', endpoint_ms: 500 },
      capabilities: expect.arrayContaining(['voice_proposal', 'voice_navigate']),
    })

    const withoutM8B = parseServerMessage(JSON.stringify(voiceSnapshot()))
    expect(withoutM8B).toMatchObject({
      type: 'snapshot',
      voice: { live_configured: true },
      capabilities: ['prepare_params', 'customers', 'list_orders', 'get_order', 'voice_proposal'],
    })
  })

  it('accepts numeric C-6 voice_metrics fields and ignores non-numeric metrics', () => {
    const h = m8bHarness()
    startListeningFrom(h, 'v-m1')
    stopToProcessing(h, 'v-m1')
    h.app.handleVoiceNavigate(navigateFrame('v-m1', 'TODAY', { transcript: "show today's sales" }))
    const raw = JSON.stringify({
      type: 'voice_metrics',
      voice_id: 'v-m1',
      simulation: false,
      metrics: {
        total_turn_ms: 1120,
        audio_duration_ms: 1400,
        stt_ms: 340,
        parser_ms: 210,
        utterance_end_to_result_ms: 245,
        eos_to_Intercept_ms: 480,
        eos_to_result_ms: 720,
        endpoint_ms: 500,
        stop_reason: 'auto_silence',
      },
    })
    const parsed = parseServerMessage(raw)
    expect(parsed).toMatchObject({
      type: 'voice_metrics',
      voice_id: 'v-m1',
      simulation: false,
      metrics: {
        total_turn_ms: 1120,
        audio_duration_ms: 1400,
        stt_ms: 340,
        parser_ms: 210,
        utterance_end_to_result_ms: 245,
        eos_to_result_ms: 720,
        endpoint_ms: 500,
      },
    })
    expect((parsed as { metrics: Record<string, number> }).metrics).not.toHaveProperty('stop_reason')
  })
})

describe('M8B BUILD 1: voice entry rows, default focus preservation, and forbidden screens', () => {
  it('offers [Voice Charge] on the 6 main screens without moving any existing default focus', () => {
    const h = m8bHarness(
      m8bSnapshot({
        open_orders: [order('TILL-Q00000000001', { status: 'pending' })],
        recent_terminal_orders: [order('TILL-H00000000002', { status: 'paid' })],
      }),
    )

    // 1. HOME_DASHBOARD: default focus is 'new' (or 'queue' when alertCount > 0), row 6 is 'voice'
    expect(screenOf(h)).toBe('HOME_DASHBOARD')
    expect(focusOf(h)).toBe('new')
    expect(h.app.getState().lensView.rowIds).toEqual(['new', 'queue', 'history', 'summary', 'status', 'voice'])
    assertMirrorAndBudget(h)

    // With underpaid alert: Home default focus is 'queue'
    const hAlert = m8bHarness(
      m8bSnapshot({
        open_orders: [order('TILL-U00000000001', { status: 'underpaid', received_nano: '100000000' })],
      }),
    )
    expect(screenOf(hAlert)).toBe('HOME_DASHBOARD')
    expect(focusOf(hAlert)).toBe('queue')
    expect(hAlert.app.getState().lensView.rowIds).toEqual(['new', 'queue', 'history', 'summary', 'status', 'voice'])

    // 2. NEW_CHARGE_HUB: default focus is 'customer' (when no customer picked) or 'prepare' (when customer picked); 'voice' is row 4 before 'home'
    open(h, 'new')
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(focusOf(h)).toBe('customer')
    expect(h.app.getState().lensView.rowIds).toEqual(['prepare', 'customer', 'amount', 'voice', 'home'])
    assertMirrorAndBudget(h)

    // 3. ACTIVE_ORDER_QUEUE: default focus is 'new' (or 'inspect' when underpaid); 'voice' is before 'home'
    open(h, 'home')
    open(h, 'queue')
    expect(screenOf(h)).toBe('ACTIVE_ORDER_QUEUE')
    expect(focusOf(h)).toBe('new')
    expect(h.app.getState().lensView.rowIds).toEqual(['new', 'cancel', 'inspect', 'voice', 'home'])
    assertMirrorAndBudget(h)

    // 4. HISTORY_LIST: default focus is first order row (or 'new' when empty); 'voice' is before 'home'
    open(h, 'home')
    open(h, 'history')
    expect(screenOf(h)).toBe('HISTORY_LIST')
    expect(focusOf(h)).toBe('order:TILL-H00000000002')
    expect(h.app.getState().lensView.rowIds).toEqual([
      'filter',
      'order:TILL-H00000000002',
      'order:TILL-Q00000000001',
      'older',
      'voice',
      'home',
    ])
    assertMirrorAndBudget(h)

    // 5. DAILY_SUMMARY: default focus is 'orders'; 'voice' is before 'home'
    open(h, 'home')
    open(h, 'summary')
    expect(screenOf(h)).toBe('DAILY_SUMMARY')
    expect(focusOf(h)).toBe('orders')
    expect(h.app.getState().lensView.rowIds).toEqual(['orders', 'new', 'voice', 'home'])
    assertMirrorAndBudget(h)

    // 6. SETTINGS_STATUS: default focus is 'page'; 'voice' is before 'home'
    open(h, 'home')
    open(h, 'status')
    expect(screenOf(h)).toBe('SETTINGS_STATUS')
    expect(focusOf(h)).toBe('page')
    expect(h.app.getState().lensView.rowIds).toEqual(['page', 'sync', 'voice', 'home'])
    assertMirrorAndBudget(h)
  })

  it('reaches VOICE_CHARGE via Up + Click (2 gestures) from Hub, Queue, History, Summary, Status, and Home', () => {
    const entryScreens: Array<[string, (h: VoiceHarness) => void]> = [
      ['HOME_DASHBOARD', () => {}],
      ['NEW_CHARGE_HUB', h => open(h, 'new')],
      ['ACTIVE_ORDER_QUEUE', h => open(h, 'queue')],
      ['HISTORY_LIST', h => open(h, 'history')],
      ['DAILY_SUMMARY', h => open(h, 'summary')],
      ['SETTINGS_STATUS', h => open(h, 'status')],
    ]
    for (const [name, navigateTo] of entryScreens) {
      const h = m8bHarness()
      navigateTo(h)
      expect(screenOf(h), name).toBe(name)
      focusRow(h, 'voice')
      click(h)
      expect(screenOf(h), `${name} -> VOICE_CHARGE`).toBe('VOICE_CHARGE')
      expect(sub(h), `${name} -> READY`).toBe('READY')
      expect(lines(h).primary, `${name} READY prompt`).toEqual([
        'Tap to speak charge or jump',
        'E.g. Alex 2G or show today',
      ])
      assertMirrorAndBudget(h)
    }
  })

  it('NEVER offers a voice row on CONFIRM_CHARGE, CANCEL_CONFIRM, CONFIRM_BLOCKED, PAID_CELEBRATION or guard screens', () => {
    const h = m8bHarness(
      m8bSnapshot({
        open_orders: [order('TILL-Q00000000001', { status: 'pending' })],
      }),
    )

    // CONFIRM_CHARGE
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1001')
    click(h) // [Prepare Draft ->]
    h.app.handleConfirmDraft(confirmFrame('d-confirm-1', { customer: 'alex', amount_nano: '500000000' }))
    expect(screenOf(h)).toBe('CONFIRM_CHARGE')
    expect(focusOf(h)).toBe('discard')
    expect(h.app.getState().lensView.rowIds).toEqual(['discard', 'send'])
    expect(h.app.getState().lensView.rowIds).not.toContain('voice')
    expect(h.app.startSimulatedVoice('go home').started).toBe(false)

    // CANCEL_CONFIRM
    click(h) // Discard draft -> back to hub
    open(h, 'home')
    open(h, 'queue')
    open(h, 'cancel')
    expect(screenOf(h)).toBe('CANCEL_CONFIRM')
    expect(focusOf(h)).toBe('keep')
    expect(h.app.getState().lensView.rowIds).toEqual(['keep', 'cancel'])
    expect(h.app.getState().lensView.rowIds).not.toContain('voice')
    expect(h.app.startSimulatedVoice('go home').started).toBe(false)

    // PAID_CELEBRATION
    click(h) // Keep waiting -> back to queue
    h.app.applySnapshot(
      m8bSnapshot({
        open_orders: [],
        recent_terminal_orders: [order('TILL-Q00000000001', { status: 'paid' })],
      }),
      false,
    )
    expect(screenOf(h)).toBe('PAID_CELEBRATION')
    expect(h.app.getState().lensView.rowIds).not.toContain('voice')
    expect(h.app.startSimulatedVoice('go home').started).toBe(false)

    // CONFIRM_BLOCKED (server draft terms mismatch local selection)
    const hBlocked = m8bHarness()
    open(hBlocked, 'new')
    open(hBlocked, 'customer')
    open(hBlocked, 'customer:1001') // @alex, 0.5 GRAM
    click(hBlocked) // [Prepare Draft ->]
    hBlocked.app.handleConfirmDraft(confirmFrame('d-mismatch', { customer: 'bob', amount_nano: '500000000' }))
    expect(screenOf(hBlocked)).toBe('CONFIRM_BLOCKED')
    expect(hBlocked.app.getState().lensView.rowIds).toEqual(['reprepare', 'home'])
    expect(hBlocked.app.getState().lensView.rowIds).not.toContain('voice')
    expect(hBlocked.app.startSimulatedVoice('go home').started).toBe(false)

    // Guard screens: GUARD_UNPAIRED, BOOT_CONNECTING, GUARD_ORIGIN, GUARD_OFFLINE
    const hGuard = createVoiceHarness()
    expect(screenOf(hGuard)).toBe('GUARD_UNPAIRED')
    expect(hGuard.app.getState().lensView.rowIds).not.toContain('voice')

    hGuard.app.setConnecting()
    expect(screenOf(hGuard)).toBe('BOOT_CONNECTING')
    expect(hGuard.app.getState().lensView.rowIds).not.toContain('voice')

    hGuard.app.handleOriginRejected('origin rejected')
    expect(screenOf(hGuard)).toBe('GUARD_ORIGIN')
    expect(hGuard.app.getState().lensView.rowIds).not.toContain('voice')

    open(h, 'done') // exit PAID_CELEBRATION -> HOME_DASHBOARD
    h.connected = false
    h.app.handleDisconnected('offline', { attempt: 1, retryInMs: 1000 })
    expect(screenOf(h)).toBe('GUARD_OFFLINE')
    expect(h.app.getState().lensView.rowIds).not.toContain('voice')
  })

  it('when voice_navigate capability is absent, behaves identically to M8 (4 rows on Hub, no voice row on Queue/History/Summary/Status)', () => {
    const h = m8bHarness(
      voiceSnapshot({
        open_orders: [order('TILL-Q00000000001', { status: 'pending' })],
        recent_terminal_orders: [order('TILL-H00000000002', { status: 'paid' })],
      }),
    )
    expect(h.app.getState().lensView.rowIds).toEqual(['new', 'queue', 'history', 'summary', 'status', 'voice'])

    open(h, 'new')
    expect(h.app.getState().lensView.rowIds).toEqual(['prepare', 'customer', 'amount', 'home'])

    open(h, 'home')
    open(h, 'queue')
    expect(h.app.getState().lensView.rowIds).toEqual(['new', 'cancel', 'inspect', 'home'])

    open(h, 'home')
    open(h, 'history')
    expect(h.app.getState().lensView.rowIds).toEqual([
      'filter',
      'order:TILL-H00000000002',
      'order:TILL-Q00000000001',
      'older',
      'home',
    ])

    open(h, 'home')
    open(h, 'summary')
    expect(h.app.getState().lensView.rowIds).toEqual(['orders', 'new', 'home'])

    open(h, 'home')
    open(h, 'status')
    expect(h.app.getState().lensView.rowIds).toEqual(['page', 'sync', 'home'])

    // Even if a forged voice_navigate frame arrives while processing on an M8-only backend, it is ignored.
    open(h, 'home')
    startListeningFrom(h, 'v-m8')
    stopToProcessing(h, 'v-m8')
    h.app.handleVoiceNavigate(navigateFrame('v-m8', 'TODAY'))
    expect(screenOf(h)).toBe('VOICE_CHARGE')
    expect(sub(h)).toBe('PROCESSING')
  })
})

describe('M8B C-7: voice_navigate application rules, target mapping, form preservation, and prepare guard', () => {
  it('maps every VoiceNavigateTarget to the exact MerchantScreenId and shows VOICE -> <TARGET> acknowledgement', () => {
    const expectedMap: Record<VoiceNavigateTarget, [MerchantScreenId, string]> = {
      HOME: ['HOME_DASHBOARD', 'VOICE -> HOME'],
      TODAY: ['DAILY_SUMMARY', 'VOICE -> TODAY'],
      PENDING: ['ACTIVE_ORDER_QUEUE', 'VOICE -> PENDING'],
      HISTORY: ['HISTORY_LIST', 'VOICE -> HISTORY'],
      CUSTOMERS: ['CUSTOMER_SELECT', 'VOICE -> CUSTOMERS'],
      STATUS: ['SETTINGS_STATUS', 'VOICE -> STATUS'],
    }
    expect(VOICE_NAVIGATE_ROUTE_MAP).toEqual({
      HOME: 'HOME_DASHBOARD',
      TODAY: 'DAILY_SUMMARY',
      PENDING: 'ACTIVE_ORDER_QUEUE',
      HISTORY: 'HISTORY_LIST',
      CUSTOMERS: 'CUSTOMER_SELECT',
      STATUS: 'SETTINGS_STATUS',
    })

    for (const [target, [expectedScreen, expectedAck]] of Object.entries(expectedMap) as Array<
      [VoiceNavigateTarget, [MerchantScreenId, string]]
    >) {
      const h = m8bHarness()
      startListeningFrom(h, `v-${target}`)
      stopToProcessing(h, `v-${target}`)
      const cmdCountBefore = h.sent.length

      h.app.handleVoiceNavigate(navigateFrame(`v-${target}`, target))

      expect(screenOf(h), target).toBe(expectedScreen)
      expect(h.app.getState().flow.voice, target).toBeNull()
      expect(h.app.getState().nav.voice.phase, target).toBe('IDLE')
      expect(lines(h).footer[1], `${target} footer[1] ack`).toBe(expectedAck)
      expect(h.sent.length, `${target} sends zero outbound commands`).toBe(cmdCountBefore)
      expect(orderMutating(h.sent), target).toEqual([])
      assertMirrorAndBudget(h)

      // Next scroll clears the transient VOICE -> <TARGET> notice.
      down(h)
      expect(lines(h).footer[1], `${target} ack clears on scroll`).not.toBe(expectedAck)
    }
  })

  it('CUSTOMERS target opens CUSTOMER_SELECT in view-only / selection mode (tapping a customer sets the form customer, sends nothing)', () => {
    const h = m8bHarness()
    startListeningFrom(h, 'v-cust')
    stopToProcessing(h, 'v-cust')
    h.app.handleVoiceNavigate(navigateFrame('v-cust', 'CUSTOMERS', { transcript: 'show my customers' }))

    expect(screenOf(h)).toBe('CUSTOMER_SELECT')
    expect(lines(h).footer[1]).toBe('VOICE -> CUSTOMERS')
    assertMirrorAndBudget(h)

    // Tapping a customer sets the form customer and returns to NEW_CHARGE_HUB without sending any message.
    const sentBefore = h.sent.length
    open(h, 'customer:1005') // @johaan_jis
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.app.getState().nav.selection.customer).toEqual({ customerId: 1005, username: 'johaan_jis' })
    expect(h.sent.length).toBe(sentBefore)
    expect(orderMutating(h.sent)).toEqual([])
  })

  it('drops stale voice_navigate frames (wrong voice_id, before processing, after cancel, after leaving VOICE_CHARGE, after new start)', () => {
    // 1. Wrong voice_id during processing
    const h1 = m8bHarness()
    startListeningFrom(h1, 'v-active')
    stopToProcessing(h1, 'v-active')
    h1.app.handleVoiceNavigate(navigateFrame('v-wrong', 'TODAY'))
    expect(screenOf(h1)).toBe('VOICE_CHARGE')
    expect(sub(h1)).toBe('PROCESSING')

    // 2. Before processing (while STARTING or LISTENING)
    const h2 = m8bHarness()
    open(h2, 'voice')
    click(h2) // STARTING
    h2.app.handleVoiceNavigate(navigateFrame('v-start', 'TODAY'))
    expect(screenOf(h2)).toBe('VOICE_CHARGE')
    expect(sub(h2)).toBe('STARTING')
    h2.app.handleVoiceListening(listening('v-listen'))
    h2.app.handleVoiceNavigate(navigateFrame('v-listen', 'TODAY'))
    expect(screenOf(h2)).toBe('VOICE_CHARGE')
    expect(sub(h2)).toBe('LISTENING')

    // 3. After Cancel
    const h3 = m8bHarness()
    startListeningFrom(h3, 'v-cancel')
    stopToProcessing(h3, 'v-cancel')
    focusRow(h3, 'cancel')
    click(h3) // Cancel -> READY
    expect(sub(h3)).toBe('READY')
    h3.app.handleVoiceNavigate(navigateFrame('v-cancel', 'TODAY'))
    expect(screenOf(h3)).toBe('VOICE_CHARGE')
    expect(sub(h3)).toBe('READY')

    // 4. After leaving VOICE_CHARGE (Back Home during processing)
    const h4 = m8bHarness()
    startListeningFrom(h4, 'v-left')
    stopToProcessing(h4, 'v-left')
    focusRow(h4, 'home')
    click(h4) // [< Back Home]
    expect(screenOf(h4)).toBe('HOME_DASHBOARD')
    h4.app.handleVoiceNavigate(navigateFrame('v-left', 'TODAY'))
    expect(screenOf(h4)).toBe('HOME_DASHBOARD')

    // 5. After a new voice run starts (old voice_id arrives late)
    const h5 = m8bHarness()
    startListeningFrom(h5, 'v-old')
    stopToProcessing(h5, 'v-old')
    focusRow(h5, 'cancel')
    click(h5)
    startListeningFrom(h5, 'v-new')
    stopToProcessing(h5, 'v-new')
    h5.app.handleVoiceNavigate(navigateFrame('v-old', 'TODAY'))
    expect(screenOf(h5)).toBe('VOICE_CHARGE')
    expect(sub(h5)).toBe('PROCESSING')
    // The active v-new navigate still succeeds:
    h5.app.handleVoiceNavigate(navigateFrame('v-new', 'TODAY'))
    expect(screenOf(h5)).toBe('DAILY_SUMMARY')
  })

  it('guard screens still win over voice_navigate', () => {
    const h = m8bHarness()
    startListeningFrom(h, 'v-guard')
    stopToProcessing(h, 'v-guard')
    h.connected = false
    h.app.handleDisconnected('socket lost', { attempt: 1, retryInMs: 500 })
    expect(screenOf(h)).toBe('GUARD_OFFLINE')

    h.app.handleVoiceNavigate(navigateFrame('v-guard', 'TODAY'))
    expect(screenOf(h)).toBe('GUARD_OFFLINE')
  })

  it('preserves New Charge form selection (customer and amount) across multiple voice navigations', () => {
    const h = m8bHarness()
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1003') // @maria_coffee_roasters
    open(h, 'amount')
    open(h, 'preset:5000000000') // 5 GRAM
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    const savedSelection = {
      customer: { customerId: 1003, username: 'maria_coffee_roasters' },
      amountNano: '5000000000',
    }
    expect(h.app.getState().nav.selection).toEqual(savedSelection)

    // Start voice from NEW_CHARGE_HUB -> navigate to TODAY -> start voice from TODAY -> navigate to STATUS -> return to NEW_CHARGE_HUB
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v-nav-1'))
    stopToProcessing(h, 'v-nav-1')
    h.app.handleVoiceNavigate(navigateFrame('v-nav-1', 'TODAY', { transcript: "show today's sales" }))
    expect(screenOf(h)).toBe('DAILY_SUMMARY')
    expect(h.app.getState().nav.selection).toEqual(savedSelection)

    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v-nav-2'))
    stopToProcessing(h, 'v-nav-2')
    h.app.handleVoiceNavigate(navigateFrame('v-nav-2', 'STATUS', { transcript: 'show system status' }))
    expect(screenOf(h)).toBe('SETTINGS_STATUS')
    expect(h.app.getState().nav.selection).toEqual(savedSelection)

    open(h, 'home')
    open(h, 'new')
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.app.getState().nav.selection).toEqual(savedSelection)
    expect(lines(h).primary).toEqual(['@maria_coffee_roasters', '5 GRAM'])
    expect(orderMutating(h.sent)).toEqual([])
  })

  it('proves voice is unreachable from NEW_CHARGE_HUB while Prepare is pending (awaitingPrepare)', () => {
    const h = m8bHarness()
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1001') // @alex
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.app.getState().lensView.rowIds).toEqual(['prepare', 'customer', 'amount', 'voice', 'home'])

    // Click [Prepare Draft ->]: prepare_charge is in flight (awaitingPrepare = true)
    click(h)
    expect(h.sent.at(-1)).toEqual({ type: 'prepare_charge', customer_id: 1001, amount_nano: '500000000' })
    expect(h.app.getState().nav.awaitingPrepare).toBe(true)

    // While awaitingPrepare is true, the 'voice' row is omitted from NEW_CHARGE_HUB and simulated voice is refused
    expect(h.app.getState().lensView.rowIds).toEqual(['prepare', 'customer', 'amount', 'home'])
    expect(h.app.getState().lensView.rowIds).not.toContain('voice')
    expect(h.app.startSimulatedVoice('go home')).toEqual({
      started: false,
      reason: 'Preparing draft: wait',
    })
  })
})

describe('M8B BUILD 4: single-field voice_proposal corrections started from NEW_CHARGE_HUB', () => {
  it('"Change it to five grams" started from NEW_CHARGE_HUB overwrites amount and keeps prior customer', () => {
    const h = m8bHarness()
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1005') // @johaan_jis (default amount 0.5 GRAM)
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.app.getState().nav.selection).toEqual({
      customer: { customerId: 1005, username: 'johaan_jis' },
      amountNano: '500000000',
    })

    // Start voice directly from NEW_CHARGE_HUB
    open(h, 'voice')
    expect(screenOf(h)).toBe('VOICE_CHARGE')
    click(h)
    h.app.handleVoiceListening(listening('v-corr-amt'))
    stopToProcessing(h, 'v-corr-amt')
    h.app.handleVoiceProposal(
      proposal('v-corr-amt', {
        transcript: 'change it to five grams',
        customer: null,
        amount_nano: '5000000000',
      }),
    )

    expect(sub(h)).toBe('PROPOSAL_COMPLETE')
    expect(lines(h).status).toBe('VOICE | SET AMOUNT')
    expect(lines(h).primary).toEqual(['@johaan_jis', '5 GRAM'])
    click(h) // [Use in New Charge ->]
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(focusOf(h)).toBe('prepare')
    expect(h.app.getState().nav.selection).toEqual({
      customer: { customerId: 1005, username: 'johaan_jis' },
      amountNano: '5000000000',
    })
    expect(orderMutating(h.sent)).toEqual([])
  })

  it('"Actually, charge Maria" started from NEW_CHARGE_HUB overwrites customer and keeps prior amount', () => {
    const h = m8bHarness()
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1001') // @alex
    open(h, 'amount')
    open(h, 'preset:2000000000') // 2 GRAM
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(h.app.getState().nav.selection).toEqual({
      customer: { customerId: 1001, username: 'alex' },
      amountNano: '2000000000',
    })

    // Start voice directly from NEW_CHARGE_HUB
    open(h, 'voice')
    click(h)
    h.app.handleVoiceListening(listening('v-corr-cust'))
    stopToProcessing(h, 'v-corr-cust')
    h.app.handleVoiceProposal(
      proposal('v-corr-cust', {
        transcript: 'actually charge maria santos',
        customer: CUSTOMER('maria_santos'),
        amount_nano: null,
      }),
    )

    expect(sub(h)).toBe('PROPOSAL_COMPLETE')
    expect(lines(h).status).toBe('VOICE | SET CUSTOMER')
    expect(lines(h).primary).toEqual(['@maria_santos', '2 GRAM (kept)'])
    click(h) // [Use in New Charge ->]
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(focusOf(h)).toBe('prepare')
    expect(h.app.getState().nav.selection).toEqual({
      customer: { customerId: 1006, username: 'maria_santos' },
      amountNano: '2000000000',
    })
    expect(orderMutating(h.sent)).toEqual([])
  })

  it('maps M8B refusal "Only voice charges and navigation commands are supported" to seller-safe COMMAND copy', () => {
    const h = m8bHarness()
    startListeningFrom(h, 'v-ref')
    stopToProcessing(h, 'v-ref')
    h.app.handleVoiceProposal(
      refusal(
        'v-ref',
        'Only voice charges and navigation commands are supported',
        'confirm the charge and cancel order',
      ),
    )
    expect(sub(h)).toBe('REFUSED')
    expect(lines(h).status).toBe('VOICE REFUSED | COMMAND')
    expect(lines(h).primary[0]).toBe('Voice only fills or jumps')
    assertMirrorAndBudget(h)
  })
})

describe('M8B BUILD 5: eos->visible latency calculation (companion only, never on lens)', () => {
  it('computes clientDeltaMs and eosToVisibleMs = eos_to_result_ms + clientDeltaMs regardless of arrival order', () => {
    const clock = new ManualClock()
    const h = createVoiceHarness({ now: clock.now, scheduler: clock.scheduler })
    bootVoice(h, m8bSnapshot())

    // Case A: render commits before voice_metrics arrives
    startListeningFrom(h, 'v-lat-1')
    stopToProcessing(h, 'v-lat-1')
    h.app.handleVoiceNavigate(navigateFrame('v-lat-1', 'TODAY', { transcript: "show today's sales" }))
    clock.advance(14)
    expect(h.app.recordVoiceResultVisible('v-lat-1')).toBe(14)
    h.app.handleVoiceMetrics({
      type: 'voice_metrics',
      voice_id: 'v-lat-1',
      simulation: false,
      metrics: { stt_ms: 220, parser_ms: 190, eos_to_result_ms: 610 },
    })

    const m1 = h.app.getState().flow.lastVoiceMetrics
    expect(m1).toMatchObject({
      voiceId: 'v-lat-1',
      clientDeltaMs: 14,
      eosToVisibleMs: 624,
    })
    // Never rendered on the lens:
    expect(h.app.getState().lensView.combinedText).not.toMatch(/624|eos|stt_ms|parser_ms/i)

    // Case B: voice_metrics arrives before async SDK render commit resolves
    startListeningFrom(h, 'v-lat-2')
    stopToProcessing(h, 'v-lat-2')
    h.app.handleVoiceProposal(
      proposal('v-lat-2', { customer: CUSTOMER('alex'), amount_nano: '1000000000' }),
    )
    h.app.handleVoiceMetrics({
      type: 'voice_metrics',
      voice_id: 'v-lat-2',
      simulation: false,
      metrics: { stt_ms: 180, parser_ms: 205, eos_to_result_ms: 540 },
    })
    clock.advance(9)
    expect(h.app.recordVoiceResultVisible()).toBe(9)

    const m2 = h.app.getState().flow.lastVoiceMetrics
    expect(m2).toMatchObject({
      voiceId: 'v-lat-2',
      clientDeltaMs: 9,
      eosToVisibleMs: 549,
    })
    expect(h.app.getState().lensView.combinedText).not.toMatch(/549|eos|stt_ms|parser_ms/i)
  })
})

describe('M8B BUILD 8: ?preview=1 browser mock-transport simulated navigation table', () => {
  it('matches the 6 exact navigation phrases and ignores arbitrary charge phrases', () => {
    expect(SIMULATED_VOICE_NAVIGATION_TABLE).toEqual({
      'go home': 'HOME',
      "show today's sales": 'TODAY',
      'show pending payments': 'PENDING',
      'show payment history': 'HISTORY',
      'show my customers': 'CUSTOMERS',
      'show system status': 'STATUS',
    })
    expect(matchSimulatedVoiceNavigation('Go Home')).toBe('HOME')
    expect(matchSimulatedVoiceNavigation("  Show today's sales? ")).toBe('TODAY')
    expect(matchSimulatedVoiceNavigation('show pending payments')).toBe('PENDING')
    expect(matchSimulatedVoiceNavigation('show payment history')).toBe('HISTORY')
    expect(matchSimulatedVoiceNavigation('show my customers')).toBe('CUSTOMERS')
    expect(matchSimulatedVoiceNavigation('show system status')).toBe('STATUS')
    expect(matchSimulatedVoiceNavigation('Twelve gram to at Alex')).toBeNull()
    expect(matchSimulatedVoiceNavigation('confirm the charge')).toBeNull()
  })

  it('emits voice_navigate for all 6 simulated phrases in ?preview=1 offline mock mode without a backend', () => {
    const expected: Array<[string, VoiceNavigateTarget, MerchantScreenId, string]> = [
      ['go home', 'HOME', 'HOME_DASHBOARD', 'SIM VOICE -> HOME'],
      ["show today's sales", 'TODAY', 'DAILY_SUMMARY', 'SIM VOICE -> TODAY'],
      ['show pending payments', 'PENDING', 'ACTIVE_ORDER_QUEUE', 'SIM VOICE -> PENDING'],
      ['show payment history', 'HISTORY', 'HISTORY_LIST', 'SIM VOICE -> HISTORY'],
      ['show my customers', 'CUSTOMERS', 'CUSTOMER_SELECT', 'SIM VOICE -> CUSTOMERS'],
      ['show system status', 'STATUS', 'SETTINGS_STATUS', 'SIM VOICE -> STATUS'],
    ]

    // Unconnected harness (simulating `?preview=1` browser mock transport without a live backend)
    const h = createVoiceHarness({ kitFlag: false, attachHooks: false })
    for (const [phrase, target, expectedScreen, expectedAck] of expected) {
      const res = h.app.startSimulatedVoice(phrase, { allowOfflineMockNavigation: true })
      expect(res, phrase).toEqual({ started: true, reason: 'ok' })
      expect(screenOf(h), phrase).toBe(expectedScreen)
      expect(lines(h).footer[1], phrase).toBe(expectedAck)
      expect(voiceNavigateAckLabel(target, true)).toBe(expectedAck)
      expect(orderMutating(h.sent), phrase).toEqual([])
      assertMirrorAndBudget(h)
    }
  })
})

describe('M8B renderer dump for voice entry rows and voice_navigate destinations', () => {
  it('renders every M8B entry screen and destination acknowledgement with zero budget violations', () => {
    const frames: string[] = []
    const dumpFrame = (title: string, h: VoiceHarness) => {
      assertMirrorAndBudget(h)
      const view = h.app.getState().lensView
      const box = (text: string): string[] =>
        text.split('\n').map(line => `| ${line.padEnd(34)} | (${line.length})`)
      frames.push(
        [
          `=== ${title} [${view.merchantScreen} / focus=${view.focusedRowId} / rows=${view.rowIds.join(',')}]`,
          '+------------------------------------+',
          ...box(view.regions.status),
          '+------------------------------------+',
          ...box(view.regions.primary),
          '+------------------------------------+',
          ...box(view.regions.footer),
          '+------------------------------------+',
          `violations: ${view.budgetViolations.length === 0 ? 'none' : view.budgetViolations.join('; ')}`,
        ].join('\n'),
      )
    }

    const h = m8bHarness(
      m8bSnapshot({
        today: { count: 3, total_nano: '4500000000' },
        open_orders: [order('TILL-Q00000000001', { status: 'pending', customer: 'alex', amount_nano: '1500000000' })],
        recent_terminal_orders: [order('TILL-H00000000002', { status: 'paid', customer: 'bob', amount_nano: '2000000000' })],
      }),
    )

    // Entry screens with [Voice Charge] focused
    focusRow(h, 'voice')
    dumpFrame('M8B HOME_DASHBOARD (focus Voice Charge)', h)

    open(h, 'new')
    focusRow(h, 'voice')
    dumpFrame('M8B NEW_CHARGE_HUB (focus Voice Charge)', h)

    open(h, 'home')
    open(h, 'queue')
    focusRow(h, 'voice')
    dumpFrame('M8B ACTIVE_ORDER_QUEUE (focus Voice Charge)', h)

    open(h, 'home')
    open(h, 'history')
    focusRow(h, 'voice')
    dumpFrame('M8B HISTORY_LIST (focus Voice Charge)', h)

    open(h, 'home')
    open(h, 'summary')
    focusRow(h, 'voice')
    dumpFrame('M8B DAILY_SUMMARY (focus Voice Charge)', h)

    open(h, 'home')
    open(h, 'status')
    focusRow(h, 'voice')
    dumpFrame('M8B SETTINGS_STATUS (focus Voice Charge)', h)

    // VOICE_CHARGE READY with M8B voice_navigate capability
    click(h)
    dumpFrame('M8B VOICE_CHARGE READY (charges + navigation)', h)

    // All 6 voice_navigate destination screens showing VOICE -> <TARGET>
    const targets: VoiceNavigateTarget[] = ['HOME', 'TODAY', 'PENDING', 'HISTORY', 'CUSTOMERS', 'STATUS']
    for (const target of targets) {
      startListeningFrom(h, `v-dump-${target}`)
      stopToProcessing(h, `v-dump-${target}`)
      h.app.handleVoiceNavigate(navigateFrame(`v-dump-${target}`, target))
      dumpFrame(`M8B Destination after voice_navigate (${target})`, h)
      if (screenOf(h) === 'CUSTOMER_SELECT') {
        open(h, 'back')
      }
    }

    // M8B command refusal
    startListeningFrom(h, 'v-dump-refuse')
    stopToProcessing(h, 'v-dump-refuse')
    h.app.handleVoiceProposal(
      refusal(
        'v-dump-refuse',
        'Only voice charges and navigation commands are supported',
        'confirm the charge now',
      ),
    )
    dumpFrame('M8B REFUSED (command)', h)

    if (process.env.TILL_DUMP_VOICE === '1') {
      process.stdout.write(`\n${frames.join('\n\n')}\n`)
    }
    expect(frames).toHaveLength(14)
  })
})

void up
void HANDLE_32
void ROSTER
void frame3200
void preM8Snapshot
void transcript
void VOICE_ENTRY_SCREENS
