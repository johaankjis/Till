/**
 * Shared M7B test helpers (not a test file): manual clock, snapshot/order fixtures,
 * and a harness that drives `MerchantApp` to every docs/48 screen with gestures only.
 */
import { MerchantApp, type MerchantAppOptions } from '../src/merchant-nav'
import type { MerchantScreenId } from '../src/merchant-model'
import type {
  ClientCommandMessage,
  ConfirmDraftMessage,
  OrderSnapshot,
  SnapshotMessage,
} from '../src/types'
import type { TimerScheduler } from '../src/ws-client'

export const T0 = Date.parse('2026-11-26T08:00:00Z')
export const iso = (ms: number): string => new Date(ms).toISOString()

export class ManualClock {
  nowMs = T0
  private seq = 0
  private timers: Array<{ id: number; at: number; fn: () => void }> = []

  readonly now = (): number => this.nowMs

  readonly scheduler: TimerScheduler = {
    setTimeout: (fn, ms) => {
      const id = ++this.seq
      this.timers.push({ id, at: this.nowMs + Math.max(0, ms), fn })
      return id as unknown as ReturnType<typeof setTimeout>
    },
    clearTimeout: handle => {
      const id = handle as unknown as number
      this.timers = this.timers.filter(t => t.id !== id)
    },
  }

  advance(ms: number): void {
    const target = this.nowMs + ms
    for (;;) {
      const due = this.timers
        .filter(t => t.at <= target)
        .sort((a, b) => a.at - b.at || a.id - b.id)[0]
      if (!due) break
      this.timers = this.timers.filter(t => t.id !== due.id)
      this.nowMs = due.at
      due.fn()
    }
    this.nowMs = target
  }
}

export const HANDLE_32 = 'merchant_vip_customer_dubai_2026' // exactly 32 chars

export function order(code: string, overrides: Partial<OrderSnapshot> = {}): OrderSnapshot {
  return {
    code,
    customer_id: 1001,
    customer: 'alex',
    amount_nano: '500000000',
    received_nano: '0',
    remaining_nano: '500000000',
    extra_nano: '0',
    status: 'pending',
    created_at: iso(T0 - 20_000),
    expires_at: iso(T0 + 580_000),
    paid_at: null,
    ...overrides,
  }
}

export function paidOrder(code: string, overrides: Partial<OrderSnapshot> = {}): OrderSnapshot {
  return order(code, {
    status: 'paid',
    received_nano: overrides.amount_nano ?? '500000000',
    remaining_nano: '0',
    created_at: iso(T0 - 3_600_000),
    paid_at: iso(T0 - 3_500_000),
    terminal_at: iso(T0 - 3_500_000),
    ...overrides,
  })
}

export function snapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return {
    type: 'snapshot',
    server_time: iso(T0),
    business_date: '2026-11-26',
    timezone: 'Asia/Dubai',
    watcher: { status: 'healthy', last_checked_at: iso(T0) },
    today: { count: 1, total_nano: '500000000' },
    open_orders: [],
    recent_terminal_orders: [],
    problems: [],
    simulation: true,
    mode: 'mock',
    voice: { live_configured: false },
    ...overrides,
  }
}

/** Standard shift: one pending open order and one paid order today. */
export const OPEN_CODE = 'TILL-7F3K9Q2M6R8X'
export const PAID_CODE = 'TILL-AB2CD3EF4V8M'
export function standardSnapshot(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return snapshot({
    open_orders: [order(OPEN_CODE)],
    recent_terminal_orders: [paidOrder(PAID_CODE)],
    ...overrides,
  })
}

export function confirmFrame(draftId: string, overrides: Partial<ConfirmDraftMessage> = {}): ConfirmDraftMessage {
  return {
    type: 'confirm',
    draft_id: draftId,
    amount_nano: '500000000',
    asset: 'GRAM',
    customer: 'alex',
    alternatives: [],
    ...overrides,
  }
}

export interface Harness {
  readonly clock: ManualClock
  readonly app: MerchantApp
  readonly sent: ClientCommandMessage[]
  retries: number
  connected: boolean
}

export function createHarness(options: Partial<MerchantAppOptions> = {}): Harness {
  const clock = new ManualClock()
  const h = {
    clock,
    sent: [] as ClientCommandMessage[],
    retries: 0,
    connected: true,
  } as Harness & { app: MerchantApp }
  ;(h as { app: MerchantApp }).app = new MerchantApp({
    sendCommand: cmd => {
      if (!h.connected) return false
      h.sent.push(cmd)
      return true
    },
    now: clock.now,
    scheduler: clock.scheduler,
    onRetryConnection: () => {
      h.retries += 1
    },
    ...options,
  })
  return h
}

export function boot(h: Harness, snap: SnapshotMessage = standardSnapshot()): void {
  h.connected = true
  h.app.setConnecting()
  h.app.setAuthenticating()
  h.app.applySnapshot(snap, true)
}

export const up = (h: Harness): void => h.app.handleScroll(-1)
export const down = (h: Harness): void => h.app.handleScroll(1)
export const click = (h: Harness): void => h.app.handleTap()

export const screenOf = (h: Harness): MerchantScreenId => h.app.getState().merchantScreen
export const focusOf = (h: Harness): string | null => h.app.getState().lensView.focusedRowId

/** Presses Down until `rowId` is focused (throws if it is not on the screen). */
export function focusRow(h: Harness, rowId: string): void {
  const rows = h.app.getState().lensView.rowIds
  if (!rows.includes(rowId)) {
    throw new Error(`row ${rowId} not on ${screenOf(h)}: ${rows.join(',')}`)
  }
  for (let i = 0; i <= rows.length && focusOf(h) !== rowId; i += 1) down(h)
  // Confirmation cards clamp focus: walk back up if Down cannot reach the row.
  for (let i = 0; i <= rows.length && focusOf(h) !== rowId; i += 1) up(h)
  if (focusOf(h) !== rowId) throw new Error(`could not focus ${rowId}`)
}

export function open(h: Harness, rowId: string): void {
  focusRow(h, rowId)
  click(h)
}

export const MERCHANT_ROUTE_SCREENS = [
  'HOME_DASHBOARD',
  'NEW_CHARGE_HUB',
  'CUSTOMER_SELECT',
  'AMOUNT_PRESET',
  'AMOUNT_CUSTOM',
  'CONFIRM_CHARGE',
  'CONFIRM_BLOCKED',
  'ACTIVE_ORDER_QUEUE',
  'CANCEL_CONFIRM',
  'PAID_CELEBRATION',
  'HISTORY_LIST',
  'HISTORY_DETAIL',
  'DAILY_SUMMARY',
  'SETTINGS_STATUS',
  'VOICE_SHORTCUT',
] as const satisfies readonly MerchantScreenId[]

export const GUARD_SCREENS = [
  'BOOT_CONNECTING',
  'GUARD_UNPAIRED',
  'GUARD_ORIGIN',
  'GUARD_OFFLINE',
] as const satisfies readonly MerchantScreenId[]

let draftSeq = 0

/** Drives a fresh booted harness to `screen` with gestures + server frames only. */
export function driveTo(h: Harness, screen: MerchantScreenId): void {
  switch (screen) {
    case 'BOOT_CONNECTING':
      h.app.setConnecting()
      return
    case 'GUARD_UNPAIRED':
      h.app.setUnpaired()
      return
    case 'GUARD_ORIGIN':
      h.app.handleOriginRejected('origin rejected')
      return
    case 'GUARD_OFFLINE':
      boot(h)
      h.connected = false
      h.app.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 })
      return
  }
  boot(h)
  switch (screen) {
    case 'HOME_DASHBOARD':
      return
    case 'NEW_CHARGE_HUB':
      return open(h, 'new')
    case 'CUSTOMER_SELECT':
      open(h, 'new')
      return open(h, 'customer')
    case 'AMOUNT_PRESET':
      open(h, 'new')
      return open(h, 'amount')
    case 'AMOUNT_CUSTOM':
      open(h, 'new')
      open(h, 'amount')
      return open(h, 'custom')
    case 'CONFIRM_CHARGE':
      open(h, 'new')
      click(h) // [Prepare Draft ->] (default focus)
      h.app.handleConfirmDraft(confirmFrame(`draft-${++draftSeq}`))
      return
    case 'CONFIRM_BLOCKED':
      open(h, 'new')
      open(h, 'amount')
      open(h, 'preset:1000000000') // 1 GRAM: today's backend only offers 0.5 GRAM
      click(h)
      h.app.handleConfirmDraft(confirmFrame(`draft-${++draftSeq}`))
      return
    case 'ACTIVE_ORDER_QUEUE':
      return open(h, 'queue')
    case 'CANCEL_CONFIRM':
      open(h, 'queue')
      return open(h, 'cancel')
    case 'PAID_CELEBRATION':
      open(h, 'queue')
      h.app.applySnapshot(
        snapshot({
          today: { count: 2, total_nano: '1000000000' },
          open_orders: [],
          recent_terminal_orders: [
            paidOrder(OPEN_CODE, { paid_at: iso(T0), terminal_at: iso(T0), created_at: iso(T0 - 20_000) }),
            paidOrder(PAID_CODE),
          ],
        }),
        false,
      )
      return
    case 'HISTORY_LIST':
      return open(h, 'history')
    case 'HISTORY_DETAIL':
      open(h, 'history')
      return click(h)
    case 'DAILY_SUMMARY':
      return open(h, 'summary')
    case 'SETTINGS_STATUS':
      return open(h, 'status')
    case 'VOICE_SHORTCUT':
      return open(h, 'voice')
  }
}

/**
 * M7D: clicks through the remaining editor stages (COARSE -> WHOLE -> TENTHS -> done) so the
 * custom amount is locked and `[Use X GRAM]` is focused. Returns the number of clicks used.
 */
export function lockEditor(h: Harness): number {
  let clicks = 0
  while (h.app.getState().nav.route === 'AMOUNT_CUSTOM' && h.app.getState().nav.stepper.editing) {
    if (clicks >= 3) throw new Error('editor did not lock within three clicks')
    click(h)
    clicks += 1
  }
  return clicks
}

export const isFinancial = (cmd: ClientCommandMessage): boolean =>
  cmd.type === 'confirm' || cmd.type === 'cancel'
