/**
 * M7B pure lens formatter for the docs/48 merchant screens (0A-0D, 1-11).
 *
 * One view model feeds BOTH the native 3-region text containers (`sdk-bridge.ts`) and the
 * companion mirror (`companion-mirror.ts`), so they are identical by construction.
 *
 * Text rules (docs/48 §1, §5; budgets pending Mac simulator glyph calibration, docs/50):
 * - status 1 line, primary 2 lines, footer 2 lines;
 * - 28 characters per normal line, 34 for a dedicated handle-only line (primary only);
 * - nothing is ever truncated: each line is chosen from explicit candidates, longest first.
 *   If no candidate fits, the line is replaced by a neutral placeholder and recorded in
 *   `budgetViolations`; on a confirm card any violation removes the action row (blocked).
 */

import { toAsciiSafe } from './codes'
import type { TillFlowState } from './flow-state'
import {
  auditLensRegion,
  buildScreenStyleModel,
  fitLensLine,
  handleLine,
  LENS_SINGLE_LINE_BUDGET,
  normalLine,
  STATIC_MOTION_STATE,
  type LensLine,
  type LensMotionState,
  type LensTransitionKind,
  type LensViewModel,
} from './lens-view-model'
import {
  CARD_SCREENS,
  CLAMPED_FOCUS_SCREENS,
  BACKEND_DEFAULT_AMOUNT_NANO,
  atStepperMax,
  atStepperMin,
  nextEditorStage,
  stageStepLabel,
  stepEditorValue,
  alertCount,
  backendCapabilities,
  cancelCardRenderable,
  customerRoster,
  draftTag,
  endpointSilenceMs,
  evaluateConfirmTerms,
  gramLabel,
  gramNumber,
  findSnapshotOrder,
  historyOrders,
  lensHandle,
  orderRef,
  resolveQueueOrder,
  rosterOverflow,
  silenceLine,
  voiceChargeSubstate,
  voiceGate,
  wrappedAnswerLines,
  type AssistantAnswerView,
  type MerchantGateFlags,
  type VoiceChargeSubstate,
  type VoiceProposalView,
  type MerchantNavState,
  type MerchantRow,
  type MerchantScreenId,
} from './merchant-model'
import { formatGram, isValidNanoString } from './money'
import type { MerchantSummary } from './merchant-contract'
import type { FrontendScreen, OrderExceptions, OrderSnapshot } from './types'

export interface MerchantLensInput {
  readonly screen: MerchantScreenId
  readonly nav: MerchantNavState
  readonly flow: TillFlowState
  readonly rows: readonly MerchantRow[]
  readonly focusIndex: number
  readonly nowMs: number
  readonly gates: MerchantGateFlags
  /** M8: a native audio bridge is attached (mic gate input). */
  readonly nativeAudioAttached?: boolean
  /**
   * M10 phase 2: the decorative frame of a running sequence (`null`/absent = static). Set only by
   * `MerchantApp` while the Animations preference is on and OS reduced motion is off.
   */
  readonly motion?: MerchantMotionFrame | null
  /**
   * M12 (docs/88 §4.A): the expiration notice currently on the lens (`null`/absent = none).
   * While set, the three regions show ONLY the notice text; rows, focus and commands of the
   * screen beneath stay exactly as they are (the notice adds no command).
   */
  readonly expiryNotice?: ExpiryNoticeView | null
}

/** M12: the notice payload the lens needs (the expired order's amount and customer). */
export interface ExpiryNoticeView {
  readonly code: string
  readonly amountNano: string
  readonly customer: string
}

export interface MerchantLensViewModel extends LensViewModel {
  readonly merchantScreen: MerchantScreenId
  readonly lines: {
    readonly status: readonly LensLine[]
    readonly primary: readonly LensLine[]
    readonly footer: readonly LensLine[]
  }
  readonly rowIds: readonly string[]
  readonly focusIndex: number
  readonly focusedRowId: string | null
  /** True only on CONFIRM_CHARGE when `[Send Request]` is present and confirmable. */
  readonly sendAvailable: boolean
  readonly budgetViolations: readonly string[]
}

const PLACEHOLDER = '(see companion)'

class LineBuilder {
  readonly violations: string[] = []

  normal(role: string, candidates: ReadonlyArray<string | null | undefined>): LensLine {
    const text = fitLensLine(candidates, 28)
    if (text === null) {
      this.violations.push(`${role}: no candidate fits 28 chars (${candidates.filter(Boolean).join(' / ')})`)
      return normalLine(PLACEHOLDER)
    }
    return normalLine(text)
  }

  /** A handle-only line (`@user`, optional `> ` / two-space prefix), <= 34 chars. */
  handle(role: string, rawUsername: string | null | undefined, prefix: '' | '> ' | '  ' = ''): LensLine {
    const handle = lensHandle(rawUsername)
    if (handle === null) {
      return normalLine('Customer: see companion')
    }
    const withPrefix = `${prefix}${handle}`
    if (prefix !== '' && withPrefix.length <= 34) return handleLine(withPrefix)
    // A 32-char username leaves room for a one-character marker only: keep the focus cue.
    const shortPrefix = prefix === '> ' ? '>' : prefix === '  ' ? ' ' : ''
    if (shortPrefix !== '' && `${shortPrefix}${handle}`.length <= 34) return handleLine(`${shortPrefix}${handle}`)
    if (handle.length <= 34) return handleLine(handle)
    this.violations.push(`${role}: handle exceeds 34 chars`)
    return normalLine('Customer: see companion')
  }
}

function secondsLeft(expiresAtIso: string, nowMs: number): number | null {
  const expires = Date.parse(expiresAtIso)
  if (!Number.isFinite(expires)) return null
  return Math.max(0, Math.ceil((expires - nowMs) / 1000))
}

/** `YYYY-MM-DD` business date of `iso` in the snapshot timezone (UTC fallback), or `null`. */
function businessDate(iso: string | null | undefined, timeZone: string | undefined): string | null {
  if (!iso) return null
  const ms = Date.parse(iso)
  if (!Number.isFinite(ms)) return null
  const format = (tz: string): string =>
    new Intl.DateTimeFormat('en-CA', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit' }).format(
      new Date(ms),
    )
  try {
    return format(timeZone ?? 'UTC')
  } catch {
    return format('UTC')
  }
}

/**
 * History time label: `HH:MM` for today's business day; `MM-DD` for another day (M7C cross-day
 * pages), so an older order never shows an ambiguous clock time.
 */
function historyWhen(iso: string | null | undefined, flow: TillFlowState): string | null {
  const tz = flow.snapshot?.timezone
  const day = businessDate(iso, tz)
  if (day !== null && flow.snapshot && day !== flow.snapshot.business_date) return day.slice(5)
  return hhmm(iso, tz)
}

function hhmm(iso: string | null | undefined, timeZone: string | undefined): string | null {
  if (!iso) return null
  const ms = Date.parse(iso)
  if (!Number.isFinite(ms)) return null
  const format = (tz: string): string =>
    new Intl.DateTimeFormat('en-GB', {
      timeZone: tz,
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    }).format(new Date(ms))
  try {
    return format(timeZone ?? 'UTC')
  } catch {
    return `${format('UTC')}Z`
  }
}

function ratioCandidates(order: OrderSnapshot): string[] {
  const rec = gramNumber(order.received_nano)
  const amt = gramNumber(order.amount_nano)
  const out: string[] = []
  if (rec !== null && amt !== null) out.push(`${rec} / ${amt} GRAM`)
  if (order.status === 'underpaid') {
    const rem = gramLabel(order.remaining_nano)
    if (rem) out.push(`Due ${rem}`)
  }
  const amount = gramLabel(order.amount_nano)
  if (amount) out.push(amount)
  out.push('Amount: see companion')
  return out
}

/**
 * M10 phase 2 (docs/77 §5.9.1): one per-order state vocabulary on the lens: WAITING (pending),
 * UNDERPAID, PAID, EXPIRED (also an open order whose expiry passed on the local clock) and
 * CANCELLED. Counts on Home keep the noun "PENDING" (`1 PENDING`).
 */
export function orderWord(order: OrderSnapshot, nowMs: number): string {
  if (order.status === 'pending' || order.status === 'underpaid') {
    const left = secondsLeft(order.expires_at, nowMs)
    if (left === 0) return 'EXPIRED'
  }
  if (order.status === 'pending') return 'WAITING'
  return order.status.toUpperCase()
}

const statusWord = orderWord

/**
 * M10 phase 2: the glanceable hero line of an order, state and amount first, longest first.
 * WAITING `DUE 0.5 GRAM`; UNDERPAID `DUE 1 OF 1.5 GRAM`; PAID `PAID 0.5 GRAM` (an overpayment
 * keeps its exact `+x EXTRA`); EXPIRED `UNPAID 0.5 GRAM` or `GOT 0.5 OF 1.5 GRAM`; CANCELLED
 * `CANCELLED 0.5 GRAM`. Falls back to the received/amount ratio.
 */
function orderHeroCandidates(order: OrderSnapshot, word: string): Array<string | null> {
  const amount = gramLabel(order.amount_nano)
  const amountNum = gramNumber(order.amount_nano)
  const recNum = gramNumber(order.received_nano)
  const remNum = gramNumber(order.remaining_nano)
  const rem = gramLabel(order.remaining_nano)
  const received = isValidNanoString(order.received_nano) ? BigInt(order.received_nano) : null
  const out: Array<string | null> = []
  switch (word) {
    case 'WAITING':
      out.push(amount ? `DUE ${amount}` : null)
      break
    case 'UNDERPAID':
      out.push(remNum && amountNum ? `DUE ${remNum} OF ${amountNum} GRAM` : null, rem ? `DUE ${rem}` : null)
      break
    case 'PAID': {
      const extra = gramNumber(order.extra_nano)
      const hasExtra = isValidNanoString(order.extra_nano) && BigInt(order.extra_nano) > 0n
      if (hasExtra) {
        out.push(
          amount && extra ? `PAID ${amount} +${extra} EXTRA` : null,
          amountNum && extra ? `PAID ${amountNum} +${extra} EXTRA` : null,
          amountNum && extra ? `PAID ${amountNum} +${extra}` : null,
        )
      }
      out.push(amount ? `PAID ${amount}` : null)
      break
    }
    case 'EXPIRED':
    case 'CANCELLED':
      if (received !== null && received > 0n) {
        out.push(recNum && amountNum ? `GOT ${recNum} OF ${amountNum} GRAM` : null)
      } else {
        out.push(word === 'EXPIRED' && amount ? `UNPAID ${amount}` : null, amount ? `${word} ${amount}` : null)
      }
      break
  }
  return [...out, ...ratioCandidates(order)]
}

/** True when a PAID order received more than its amount (the exact extra must stay visible). */
function hasExtra(order: OrderSnapshot): boolean {
  return isValidNanoString(order.extra_nano) && BigInt(order.extra_nano) > 0n
}

/**
 * M10 phase 2 (docs/77 §5.9.2): the Telegram state of an order's payment request, read ONLY from
 * the order fields the backend serialises (`backend/app/orders.py` `_serialize_order`):
 * - `sent`: `telegram_message_id` present, nothing pending, no error (the current state is on
 *   Telegram: the request, a remainder update or the Paid receipt; the bot edits ONE message);
 * - `updating`: a message exists but a newer state is still pending (`telegram_sync_pending`);
 * - `pending`: no message yet and no error (queued for the bot);
 * - `failed`: an error and no message (the request never reached Telegram);
 * - `update_failed`: an error after a message exists (an edit failed);
 * - `error`: an error on an order WITHOUT the message-id field (history pages omit it);
 * - `null`: the backend sent no Telegram fields, or no error on a history copy: nothing claimed.
 * Delivery is NEVER claimed without a numeric `telegram_message_id`.
 */
export type TelegramRequestState = 'sent' | 'updating' | 'pending' | 'failed' | 'update_failed' | 'error'

export function telegramRequestState(order: OrderSnapshot): TelegramRequestState | null {
  const hasIdField = Object.prototype.hasOwnProperty.call(order, 'telegram_message_id')
  const error = typeof order.telegram_error === 'string' && order.telegram_error.length > 0
  if (!hasIdField) return error ? 'error' : null
  const id = order.telegram_message_id
  const delivered = typeof id === 'number' && Number.isFinite(id) && id > 0
  const pending = order.telegram_sync_pending === true || order.telegram_sync_pending === 1
  if (delivered) {
    if (error) return 'update_failed'
    return pending ? 'updating' : 'sent'
  }
  if (error) return 'failed'
  // No message and no error: with the pending flag the bot has it queued. Without it (an
  // order the backend never queued, e.g. no chat identity) nothing is claimed either way.
  return pending ? 'pending' : null
}

/**
 * The customer line with the Telegram request state (primary line 2), longest first, plus a
 * short status-row tag for when only a handle-only line fits (32-character handles).
 * `paid`: the bot edits the same message into the Paid receipt, so the words say RECEIPT.
 */
function telegramCustomerCandidates(
  state: TelegramRequestState | null,
  handle: string,
  paid: boolean,
): { lines: string[]; tag: string | null } {
  switch (state) {
    case 'sent':
      return paid
        ? { lines: [`RECEIPT SENT TO ${handle}`, `TG RECEIPT SENT | ${handle}`, `TG SENT | ${handle}`], tag: 'TG SENT' }
        : { lines: [`SENT TO ${handle} ON TELEGRAM`, `TG SENT | ${handle}`], tag: 'TG SENT' }
    case 'updating':
      return paid
        ? { lines: [`RECEIPT PENDING | ${handle}`, `TG UPDATING | ${handle}`], tag: 'TG UPDATING' }
        : { lines: [`TELEGRAM UPDATING | ${handle}`, `TG UPDATING | ${handle}`], tag: 'TG UPDATING' }
    case 'pending':
      return { lines: [`TELEGRAM PENDING | ${handle}`, `TG PENDING | ${handle}`], tag: 'TG PENDING' }
    case 'failed':
      return { lines: [`TELEGRAM FAILED | ${handle}`, `TG FAILED | ${handle}`], tag: 'TG FAILED' }
    case 'update_failed':
      return paid
        ? { lines: [`RECEIPT FAILED | ${handle}`, `TG UPDATE FAILED | ${handle}`], tag: 'TG UPD FAILED' }
        : { lines: [`TG UPDATE FAILED | ${handle}`], tag: 'TG UPD FAILED' }
    case 'error':
      return { lines: [`TELEGRAM ERROR | ${handle}`, `TG ERROR | ${handle}`], tag: 'TG ERROR' }
    default:
      return { lines: [], tag: null }
  }
}

/**
 * Primary line 2 of an order screen: the Telegram state with the customer when it fits on one
 * normal line; otherwise the handle-only line (and `tag` for the caller's status row).
 */
function orderCustomerLine(
  b: LineBuilder,
  order: OrderSnapshot,
  paid: boolean,
): { line: LensLine; tgTag: string | null } {
  const handle = lensHandle(order.customer)
  const state = telegramRequestState(order)
  if (handle !== null && state !== null) {
    const { lines, tag } = telegramCustomerCandidates(state, handle, paid)
    const fit = fitLensLine(lines, LENS_SINGLE_LINE_BUDGET)
    if (fit !== null) return { line: normalLine(fit), tgTag: null }
    return { line: b.handle('primary[1]', order.customer), tgTag: tag }
  }
  if (handle === null && state !== null) {
    // No renderable handle: the Telegram state alone, never a claim about who received it.
    const { tag } = telegramCustomerCandidates(state, '', paid)
    return { line: b.handle('primary[1]', order.customer), tgTag: tag }
  }
  return { line: b.handle('primary[1]', order.customer), tgTag: null }
}

// ---------------------------------------------------------------------------
// M10 phase 2 motion (docs/77 §5.9.3; M5C rules, docs/29)
// ---------------------------------------------------------------------------

/** The three finite lens sequences; each decorates ONLY the hero line (primary line 1). */
export type MerchantMotionKind = 'confirm_card' | 'request_sent' | 'paid'

export interface MerchantMotionFrame {
  readonly kind: MerchantMotionKind
  /** 0 = static first frame (complete), 1 = accent (t=150 ms), 2 = static again (t=300 ms). */
  readonly frame: number
  readonly generation: number
}

/** Nominal step offsets after the first frame: exactly 2 extra decorative updates, <= 300 ms. */
export const MERCHANT_MOTION_STEPS_MS: readonly number[] = Object.freeze([150, 300])

/** The screen each sequence belongs to; on any other screen the frame is ignored (static). */
export const MERCHANT_MOTION_SCREEN: Readonly<Record<MerchantMotionKind, MerchantScreenId>> = Object.freeze({
  confirm_card: 'CONFIRM_CHARGE',
  request_sent: 'ACTIVE_ORDER_QUEUE',
  paid: 'PAID_CELEBRATION',
})

const MOTION_TRANSITION: Readonly<Record<MerchantMotionKind, LensTransitionKind>> = Object.freeze({
  confirm_card: 'idle_to_confirm',
  request_sent: 'confirm_to_waiting',
  paid: 'waiting_to_paid',
})

/**
 * The accented hero line, or `null` when the accent does not fit 28 characters (the frame is
 * then identical to static: no update is sent). Text is only wrapped, never changed: every
 * figure of the static line is still on screen, unmoved relative to its words.
 */
export function accentHeroLine(kind: MerchantMotionKind, hero: string): string | null {
  if (hero.length === 0) return null
  const accented = kind === 'paid' ? `* ${hero} *` : `> ${hero} <`
  return accented.length <= LENS_SINGLE_LINE_BUDGET ? accented : null
}

// ---------------------------------------------------------------------------
// M12 glasses expiration notice (docs/88 §4.A)
// ---------------------------------------------------------------------------

/**
 * The middle notice line `<amount> | <customer>`, longest first, never truncated: the real
 * amount and handle must both fit the 28-character line, or the line degrades to the amount
 * alone (the full detail stays on the queue/history screens). A compact `1G` keeps more
 * handles on the line; an unrenderable handle never blocks the amount.
 */
export function expiryNoticeMidCandidates(notice: ExpiryNoticeView): Array<string | null> {
  const amount = gramLabel(notice.amountNano)
  const amountNum = gramNumber(notice.amountNano)
  const handle = lensHandle(notice.customer)
  if (handle === null) {
    return [amount, amountNum ? `${amountNum} GRAM` : null, 'Amount: see companion']
  }
  return [
    amount ? `${amount} | ${handle}` : null,
    amountNum ? `${amountNum}G | ${handle}` : null,
    amountNum ? `${amountNum} | ${handle}` : null,
    amount,
    amountNum ? `${amountNum} GRAM` : null,
    'Amount: see companion',
  ]
}

/**
 * The complete notice regions (docs/88 §4.A, printable ASCII, within the lens budgets):
 * status `ORDER EXPIRED`, primary `<amount> | <@customer>` / `Payment not received`, and a
 * blank footer (the notice adds no command; the row footer of the screen beneath is
 * replaced, never shown under the notice). The lens text the companion mirror shows is
 * the same by construction.
 */
export function expiryNoticeScreenText(b: LineBuilder, notice: ExpiryNoticeView): ScreenText {
  return {
    status: [b.normal('status', ['ORDER EXPIRED'])],
    primary: [
      b.normal('primary[0]', expiryNoticeMidCandidates(notice)),
      b.normal('primary[1]', ['Payment not received']),
    ],
    l2Override: null,
    footer: [normalLine(''), normalLine('')],
  }
}

// ---------------------------------------------------------------------------
// M12 transaction exceptions on the lens detail page (docs/88 §4.B)
// ---------------------------------------------------------------------------

/**
 * A short late/after-paid/extra line for the lens order detail page, longest first, within
 * the 28-character budget; `null` when there is nothing exceptional to say (and for a PAID
 * order whose extra the hero line already shows). The full breakdown stays on the companion.
 */
export function exceptionShortLine(ex: OrderExceptions | null, orderWord: string): Array<string | null> | null {
  if (ex === null) return null
  const late = ex.late_count
  const after = ex.after_paid_count
  const lateGram = gramNumber(ex.late_nano)
  const afterGram = gramNumber(ex.after_paid_nano)
  const extraGram = gramNumber(ex.extra_nano)
  if (late > 0 && after > 0) {
    return [
      `${late} LATE +${after} AFTER PAID`,
      `${late} LATE | ${after} AFTER`,
      `${late + after} PAYMENTS: SEE PHONE`,
    ]
  }
  if (late > 0) {
    return [
      lateGram ? `${late} LATE ${lateGram} GRAM` : null,
      `${late} LATE | STAYS EXPIRED`,
      `${late} LATE PAYMENT${late === 1 ? '' : 'S'}`,
      `${late} LATE`,
    ]
  }
  if (after > 0) {
    return [
      afterGram ? `${after} AFTER PAID ${afterGram} GRAM` : null,
      afterGram ? `${after} AFTER PAID ${afterGram}G` : null,
      `${after} AFTER PAID`,
    ]
  }
  const hasExtra =
    isValidNanoString(ex.extra_nano) && BigInt(ex.extra_nano) > 0n && extraGram !== null && orderWord !== 'PAID'
  if (hasExtra) {
    return [`+${extraGram} EXTRA RECEIVED`, `+${extraGram} EXTRA`, 'EXTRA RECEIVED']
  }
  return null
}

function problemTitle(kind: string): string {
  switch (kind) {
    case 'late':
      return 'LATE PAYMENT'
    case 'after_paid':
      return 'PAYMENT AFTER PAID'
    case 'unknown_code':
    case 'invalid_comment':
    case 'predates_order':
      return 'UNMATCHED PAYMENT'
    case 'partial_closed':
      return 'CLOSED PARTIAL'
    case 'delivery_error':
      return 'TELEGRAM DELIVERY ERROR'
    default:
      return 'PAYMENT ALERT'
  }
}

/**
 * M10 (docs/77 §5.1): the environment tag shown on Home, the confirm card and System Status.
 * `SIM` = mock payments (simulation), `TESTNET` = testnet demo; never implies mainnet.
 */
export function envTag(flow: Pick<TillFlowState, 'paymentMode'>): string {
  if (flow.paymentMode === 'mock') return 'SIM'
  if (flow.paymentMode === 'testnet-demo') return 'TESTNET'
  return 'ENV?'
}

/** `m:ss` countdown (`9:40`), `0:00` once expired, or `null` for an unreadable expiry. */
export function countdownLabel(expiresAtIso: string, nowMs: number): string | null {
  const left = secondsLeft(expiresAtIso, nowMs)
  if (left === null) return null
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`
}

/**
 * M10 Home header (docs/77 §5.1): `<NAME> | <ENV> | <tail>`, the name truncated (word-snapped,
 * never ellipsised) to what fits and kept only when at least 8 characters of it (or the whole
 * name) survive. Callers append their own name-less fallbacks.
 */
function namedHeader(merchant: MerchantSummary | null, env: string, tail: string | null): string[] {
  if (merchant === null || tail === '') return []
  const rest = tail === null ? ` | ${env}` : ` | ${env} | ${tail}`
  const tag = merchantNameTag(merchant.display_name, LENS_SINGLE_LINE_BUDGET - rest.length)
  const full = merchantNameTag(merchant.display_name, 200)
  if (tag === null || full === null) return []
  if (tag.length < Math.min(8, full.length) && tail !== null) return []
  return [`${tag}${rest}`]
}

/**
 * M9 (docs/72 §8): the merchant display name as a printable single-spaced lens tag that
 * fits `budget` characters. Truncation is safe by construction: the cut is snapped to a word
 * boundary when one fits (a single long word is hard-cut; M10: a cut that ends exactly at a
 * word boundary keeps the last word), the tag is always printable
 * ASCII, and no ellipsis is spent — real name characters win. `null` without room or name.
 */
export function merchantNameTag(name: string, budget: number): string | null {
  if (budget < 1) return null
  const clean = toAsciiSafe(name).replace(/\s+/g, ' ').trim().toUpperCase()
  if (clean.length === 0) return null
  if (clean.length <= budget) return clean
  const cut = clean.slice(0, budget)
  // M10: a cut that already ends on a word boundary keeps that whole last word.
  if (clean[budget] === ' ') return cut
  const space = cut.lastIndexOf(' ')
  if (space >= 1) return cut.slice(0, space)
  return cut
}

function legacyScreenFor(screen: MerchantScreenId, voiceSub: VoiceChargeSubstate | null = null): FrontendScreen {
  // M8: live voice capture uses the bridge's <= 2 Hz partial-transcript cadence.
  if (screen === 'VOICE_CHARGE' && (voiceSub === 'LISTENING' || voiceSub === 'PROCESSING')) return 'LISTENING'
  if (CARD_SCREENS.has(screen)) return 'CONFIRM'
  if (
    screen === 'BOOT_CONNECTING' ||
    screen === 'GUARD_UNPAIRED' ||
    screen === 'GUARD_ORIGIN' ||
    screen === 'GUARD_OFFLINE'
  ) {
    return 'OFFLINE'
  }
  if (screen === 'PAID_CELEBRATION') return 'PAID'
  return 'IDLE'
}

function footerLines(
  b: LineBuilder,
  rows: readonly MerchantRow[],
  idx: number,
  clamp: boolean,
  l2Override: ReadonlyArray<string | null | undefined> | null,
): LensLine[] {
  const n = rows.length
  if (n === 0) return []
  const current = rows[idx]
  const l1Candidates = current.labels.flatMap(label =>
    n > 1 ? [`${idx + 1}/${n} > [${label}]`, `> [${label}]`] : [`> [${label}]`],
  )
  const l1 = b.normal('footer[0]', l1Candidates)
  let l2Candidates: ReadonlyArray<string | null | undefined>
  if (l2Override && l2Override.some(c => typeof c === 'string' && c.length > 0)) {
    l2Candidates = l2Override
  } else if (n === 1) {
    l2Candidates = ['2xTap Temple: Exit to OS', '2xTap: Exit to OS']
  } else if (clamp && idx === n - 1) {
    l2Candidates = [...rows[idx - 1].labels.map(l => `Up: [${l}]`), 'Up: previous']
  } else {
    const next = rows[(idx + 1) % n]
    l2Candidates = [...next.labels.map(l => `Down: [${l}]`), 'Down: next']
  }
  return [l1, b.normal('footer[1]', l2Candidates)]
}

interface ScreenText {
  status: LensLine[]
  primary: LensLine[]
  l2Override: ReadonlyArray<string | null | undefined> | null
  /** M10: a complete footer (both lines) replacing the row footer (Ask Till answer pages). */
  footer?: LensLine[]
  /** Card identity key (draft id / order code). */
  key?: string
  sendAvailable?: boolean
  blocked?: boolean
  blockedReason?: string | null
}

function buildGuard(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { screen, flow } = input
  if (screen === 'BOOT_CONNECTING') {
    return {
      status: [b.normal('status', ['[TILL] CONNECTING...'])],
      primary: [
        b.normal('primary[0]', ['CONNECTING TO TILL BACKEND']),
        b.normal('primary[1]', [
          flow.connection === 'authenticating' ? 'Authenticating session...' : 'Opening connection...',
        ]),
      ],
      l2Override: null,
    }
  }
  if (screen === 'GUARD_UNPAIRED') {
    const expired = flow.connection === 'auth_error'
    return {
      status: [b.normal('status', [expired ? '! UNPAIRED | CODE 4401' : '! UNPAIRED'])],
      primary: [
        b.normal('primary[0]', [expired ? 'NOT PAIRED OR AUTH EXPIRED' : 'NOT PAIRED']),
        b.normal('primary[1]', [expired ? 'Re-pair in companion app' : 'Pair in companion app']),
      ],
      l2Override: null,
    }
  }
  if (screen === 'GUARD_ORIGIN') {
    return {
      status: [b.normal('status', ['! ORIGIN BLOCKED | CODE 4403', '! ORIGIN BLOCKED'])],
      primary: [
        b.normal('primary[0]', ['WEBVIEW ORIGIN NOT ALLOWED']),
        b.normal('primary[1]', ['Check allowed origins cfg']),
      ],
      l2Override: null,
    }
  }
  const openCount = flow.openOrders.length
  return {
    status: [b.normal('status', ['! OFFLINE | RECONNECTING', '! OFFLINE'])],
    primary: [
      b.normal('primary[0]', ['CONNECTION LOST']),
      b.normal('primary[1]', [
        flow.snapshot ? `Stale: ${openCount} open | try ${flow.reconnectAttempt}` : null,
        flow.snapshot ? `Stale: ${openCount} open` : null,
        'Reconnecting...',
      ]),
    ],
    l2Override: null,
  }
}

function buildHome(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { flow, nowMs } = input
  const snapshot = flow.snapshot
  const alerts = alertCount(flow)
  const open = flow.openOrders.length
  const paidCount = snapshot?.today.count ?? 0
  const env = envTag(flow)
  const watcher = snapshot?.watcher.status ?? 'healthy'
  const total = gramLabel(snapshot?.today.total_nano ?? '0')
  const totalNum = gramNumber(snapshot?.today.total_nano ?? '0')
  const compactTotal = totalNum !== null ? `${totalNum}G` : null

  // M10 (docs/77 §5.1): identity + environment + today's figure. An alert or a paused watcher
  // takes the figure's place (the figure stays in the primary summary otherwise).
  const urgent =
    alerts > 0
      ? `!${alerts} ALERT${alerts === 1 ? '' : 'S'}`
      : watcher === 'catching_up'
        ? '! CATCHING UP'
        : watcher === 'error'
          ? '! WATCHER ERROR'
          : null
  const homeStatus =
    urgent !== null
      ? [...namedHeader(flow.merchant, env, urgent), `[TILL] ${env} | ${urgent}`, '[TILL] ! ALERTS']
      : [
          ...namedHeader(flow.merchant, env, total),
          ...namedHeader(flow.merchant, env, compactTotal),
          ...namedHeader(flow.merchant, env, null),
          total ? `[TILL] ${env} | TODAY ${total}` : null,
          total ? `[TILL] ${env} | ${total}` : null,
          `[TILL] ${env}`,
        ]

  let primary: LensLine[]
  const underpaid = flow.openOrders.find(o => o.status === 'underpaid')
  if (underpaid) {
    const ref = orderRef(underpaid, flow)
    const rem = gramLabel(underpaid.remaining_nano)
    primary = [
      b.normal('primary[0]', [`! ${ref} UNDERPAID`, '! ORDER UNDERPAID']),
      b.normal('primary[1]', [rem ? `REMAINING ${rem}` : null, rem ? `DUE ${rem}` : null, ...ratioCandidates(underpaid)]),
    ]
  } else if (alerts > 0 && snapshot && snapshot.problems.length > 0) {
    const problem = snapshot.problems[0]
    const title = problemTitle(problem.kind)
    primary = [
      b.normal('primary[0]', [`! ${title}`, '! PAYMENT ALERT']),
      b.normal('primary[1]', [
        gramLabel(problem.amount_nano ?? problem.received_nano ?? null),
        `${alerts} ALERT${alerts === 1 ? '' : 'S'} OPEN`,
      ]),
    ]
  } else if (watcher !== 'healthy') {
    primary = [
      b.normal('primary[0]', ['CHARGES PAUSED']),
      b.normal('primary[1]', [watcher === 'error' ? 'Watcher error' : 'Watcher catching up']),
    ]
  } else {
    // M10 summary: today's total + paid count, then the pending count.
    const line0 =
      paidCount === 0 && (total === null || total === '0 GRAM')
        ? ['NO SALES YET TODAY']
        : [
            total ? `TODAY ${total} | ${paidCount} PAID` : null,
            total ? `TODAY ${total}` : null,
            total,
            `TODAY: ${paidCount} PAID`,
          ]
    let line1: Array<string | null>
    if (open === 0) {
      line1 = ['0 PENDING | READY TO CHARGE', '0 PENDING']
    } else if (open === 1) {
      const order = flow.openOrders[0]
      const amount = gramLabel(order.amount_nano)
      const left = secondsLeft(order.expires_at, nowMs)
      const clock = countdownLabel(order.expires_at, nowMs)
      const when = left === 0 ? 'EXPIRED' : clock !== null ? `${clock} LEFT` : null
      const whenShort = left === 0 ? 'EXPIRED' : clock
      line1 = [
        amount && when ? `1 PENDING | ${amount} ${when}` : null,
        amount && whenShort ? `1 PENDING | ${amount} ${whenShort}` : null,
        amount ? `1 PENDING | ${amount}` : null,
        `1 PENDING | ${orderRef(order, flow)}`,
        '1 PENDING',
      ]
    } else {
      line1 = [`${open} PENDING | SEE ACTIVE QUEUE`, `${open} PENDING | SEE QUEUE`, `${open} PENDING`]
    }
    primary = [b.normal('primary[0]', line0), b.normal('primary[1]', line1)]
  }
  return { status: [b.normal('status', homeStatus)], primary, l2Override: input.nav.notice ? [input.nav.notice] : null }
}

function selectionHandleOrNote(b: LineBuilder, input: MerchantLensInput): LensLine {
  const customer = input.nav.selection.customer
  if (customer === null) return b.normal('primary[0]', ['Customer: server default'])
  return b.handle('primary[0]', customer.username)
}

/** M7B-only honesty note; absent once the server advertises `prepare_params` (M7C). */
function capabilityNote(input: MerchantLensInput): string | null {
  if (backendCapabilities(input.flow).prepareParams) return null
  return 'Server: 0.5 GRAM only'
}

function selectionDiffersFromBackend(input: MerchantLensInput): boolean {
  if (backendCapabilities(input.flow).prepareParams) return false
  const amount = input.nav.selection.amountNano
  if (!isValidNanoString(amount)) return true
  return BigInt(amount) !== BigInt(BACKEND_DEFAULT_AMOUNT_NANO) || input.nav.selection.customer !== null
}

function buildHub(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { flow, nav } = input
  const focused = input.rows[input.focusIndex]?.id
  const filled = nav.voiceFilled
  let l2: Array<string | null> | null = null
  if (nav.awaitingPrepare || flow.prepareInFlight) {
    l2 = ['Preparing draft...']
  } else if (nav.notice) {
    l2 = [nav.notice, 'Last request refused']
  } else if (flow.connection === 'authenticated' && flow.snapshot?.watcher.status !== 'healthy') {
    l2 = ['Charges paused: watcher']
  } else if (focused === 'prepare' && selectionDiffersFromBackend(input)) {
    l2 = ['Server offers 0.5 GRAM only', capabilityNote(input)]
  } else if (focused === 'prepare' && filled) {
    // M8: voice only filled the form; Prepare and the confirm card are still required.
    l2 = ['Voice: tap Prepare to check']
  }
  const roster = customerRoster(flow)
  const missingCustomer = nav.selection.customer === null && roster !== null && roster.length > 1
  const missingAmount = !isValidNanoString(nav.selection.amountNano)
  const voiceTag = filled ? (filled.simulation ? 'SIM VOICE' : 'VOICE') : null
  const status = filled
    ? missingCustomer
      ? ['NEW CHARGE | PICK CUSTOMER']
      : missingAmount
        ? ['NEW CHARGE | PICK AMOUNT']
        : [`NEW CHARGE | ${voiceTag} FILLED`, `NEW CHARGE | ${voiceTag}`, 'NEW CHARGE']
    : ['NEW CHARGE | STEP 1 OF 2', 'NEW CHARGE']
  return {
    status: [b.normal('status', status)],
    primary: [
      filled && missingCustomer ? b.normal('primary[0]', ['Customer: not heard']) : selectionHandleOrNote(b, input),
      b.normal('primary[1]', [
        gramLabel(nav.selection.amountNano),
        filled ? 'Amount: not heard' : null,
        'Amount: invalid',
      ]),
    ],
    l2Override: l2,
  }
}

function buildCustomerSelect(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const roster = customerRoster(input.flow)
  const notice = input.nav.notice ? [input.nav.notice] : null
  if (roster === null) {
    return {
      status: [b.normal('status', ['SELECT CUSTOMER | SINGLE', 'SELECT CUSTOMER'])],
      primary: [
        b.normal('primary[0]', ['SINGLE CUSTOMER MODE']),
        b.normal('primary[1]', ['Server picks the customer']),
      ],
      l2Override: notice,
    }
  }
  if (roster.length === 0) {
    return {
      status: [b.normal('status', ['SELECT CUSTOMER | 0 FOUND', 'SELECT CUSTOMER'])],
      primary: [
        b.normal('primary[0]', ['NO CUSTOMERS YET']),
        b.normal('primary[1]', ['Share invite link on phone']),
      ],
      l2Override: notice,
    }
  }
  const { rows, focusIndex } = input
  const lineFor = (idx: number, prefix: '> ' | '  ', role: string): LensLine => {
    const r = rows[idx]
    if (!r) return normalLine('')
    if (r.id === 'back') return b.normal(role, [`${prefix}[< Back]`])
    if (r.id === 'more') {
      const more = rosterOverflow(input.flow)
      return b.normal(role, [`${prefix}+${more} more on phone`, `${prefix}More on phone`])
    }
    const id = Number(r.id.slice('customer:'.length))
    const entry = roster.find(c => c.customer_id === id)
    return b.handle(role, entry?.username ?? null, prefix)
  }
  const nextIdx = (focusIndex + 1) % rows.length
  const primary = [lineFor(focusIndex, '> ', 'primary[0]')]
  if (rows.length > 1) primary.push(lineFor(nextIdx, '  ', 'primary[1]'))
  return {
    status: [
      b.normal('status', [
        `SELECT CUSTOMER (${focusIndex + 1}/${rows.length})`,
        `CUSTOMER (${focusIndex + 1}/${rows.length})`,
      ]),
    ],
    primary,
    l2Override: notice,
  }
}

function presetText(rowId: string | undefined): string {
  if (!rowId) return ''
  if (rowId === 'custom') return 'Custom stepper...'
  if (rowId === 'back') return '[< Back]'
  return `${formatGram(rowId.slice('preset:'.length))} GRAM`
}

function buildAmountPreset(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { rows, focusIndex } = input
  const focused = rows[focusIndex]?.id
  const next = rows[(focusIndex + 1) % rows.length]?.id
  const offersOther =
    !backendCapabilities(input.flow).prepareParams &&
    focused !== undefined &&
    focused !== 'back' &&
    focused !== `preset:${BACKEND_DEFAULT_AMOUNT_NANO}`
  return {
    status: [b.normal('status', [`SELECT AMOUNT (${focusIndex + 1}/${rows.length})`])],
    primary: [
      b.normal('primary[0]', [`> ${presetText(focused)}`]),
      b.normal('primary[1]', [`  ${presetText(next)}`]),
    ],
    l2Override: offersOther ? [capabilityNote(input)] : null,
  }
}

function buildAmountCustom(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { nav } = input
  const { valueNano, editing, stage } = nav.stepper
  const value = gramNumber(valueNano) ?? '?'
  if (editing) {
    // M7D (docs/53 §2.2): the status names the active step; a limit is stated, never silent.
    const limit = atStepperMax(valueNano) ? 'Max 20 GRAM' : atStepperMin(valueNano) ? 'Min 0.1 GRAM' : null
    return {
      status: [b.normal('status', [`CUSTOM | STEP ${stageStepLabel(stage)}`])],
      primary: [
        b.normal('primary[0]', [`${value} GRAM`]),
        b.normal('primary[1]', [limit, 'Range: 0.1 to 20 GRAM']),
      ],
      l2Override: null,
    }
  }
  return {
    status: [b.normal('status', ['CUSTOM AMOUNT | LOCKED', 'CUSTOM | LOCKED'])],
    primary: [
      b.normal('primary[0]', [`${value} GRAM`]),
      // Locked: the footer keeps its `Down: [...]` hint; the capability note moves here.
      b.normal('primary[1]', [capabilityNote(input), 'Range: 0.1 to 20 GRAM']),
    ],
    l2Override: null,
  }
}

function buildConfirm(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { nav, flow } = input
  const confirm = nav.confirm
  const terms = confirm?.terms ?? flow.draft
  const tag = draftTag(confirm?.draftId ?? terms?.draft_id)
  const evaluation = terms ? evaluateConfirmTerms(terms, nav.selection) : null
  const draftMatches =
    confirm !== null && flow.draft !== null && flow.draft.draft_id === confirm.draftId
  // M10 (docs/77 §5.5): amount, then customer (the bordered card), then the asset/network
  // line on the status row (the card has two lines; the footer keeps Discard / Send).
  const asset = terms && /^[A-Z0-9]{1,8}$/.test(terms.asset) ? terms.asset : null
  const env = envTag(flow)
  const status = b.normal('status', [
    asset ? `CONFIRM | ${asset} ON ${env}` : null,
    `CONFIRM | ${env}`,
    tag ? `CONFIRM CHARGE | DFT:${tag}` : null,
    'CONFIRM CHARGE',
  ])
  const amount = evaluation?.amountLine ?? null
  const handle = evaluation?.handle ?? null
  const primary: LensLine[] = [
    b.normal('primary[0]', [amount, 'Amount unreadable']),
    handle !== null ? handleLine(handle) : normalLine('Customer unreadable'),
  ]
  const blockedReason =
    evaluation?.blockReason ?? (draftMatches ? null : 'draft_invalid')
  const focused = input.rows[input.focusIndex]?.id
  let l2: string[] | null = null
  if (focused === 'send' && flow.confirmInFlight && !flow.confirmTimedOut) {
    l2 = ['Waiting for server...']
  } else if (focused === 'send' && flow.confirmTimedOut) {
    l2 = ['No reply: retry same draft', 'Up: [Discard]']
  } else if (focused === 'send' && !flow.confirmInFlight && flow.confirmAttempts === 0) {
    // M10: Send Request is the deliberate action: say what the tap does.
    l2 = ['Tap: send | Up: [Discard]', 'Up: [Discard]']
  }
  return {
    status: [status],
    primary,
    l2Override: l2,
    key: confirm?.draftId ?? terms?.draft_id ?? 'none',
    sendAvailable: blockedReason === null && input.rows.some(r => r.id === 'send'),
    blocked: blockedReason !== null,
    blockedReason,
  }
}

function blockReasonLines(input: MerchantLensInput): { title: string[]; l2: Array<string | null> | null } {
  const block = input.nav.block
  switch (block?.reason) {
    case 'connection_lost':
      return { title: ['CONNECTION LOST', 'CANNOT CONFIRM DRAFT'], l2: null }
    case 'confirm_outcome_unknown':
      return {
        title: ['SENT - CHECK ACTIVE QUEUE', 'CHECK ACTIVE QUEUE'],
        l2: ['Order may exist: see queue'],
      }
    case 'watcher_unhealthy':
      return { title: ['WATCHER NOT READY', 'CANNOT CONFIRM DRAFT'], l2: null }
    case 'identity_unrenderable':
      return { title: ['TERMS UNREADABLE ON LENS'], l2: ['Check terms in companion'] }
    case 'over_limit':
      return { title: ['AMOUNT OVER 20 GRAM'], l2: null }
    case 'delivery_failed':
      return { title: ['DISPLAY NOT CONFIRMED', 'CANNOT CONFIRM DRAFT'], l2: null }
    case 'terms_mismatch': {
      const sel = block.selection
      const mismatch = block.mismatch
      const picked = sel ? gramLabel(sel.amountNano) : null
      const l2: Array<string | null> =
        mismatch?.amount && mismatch.customer
          ? ['Picked other amount+customer', 'Server terms differ']
          : mismatch?.amount
            ? [picked ? `Picked ${picked}: not offered` : null, 'Picked amount not offered']
            : ['Picked other customer']
      return { title: ['SERVER TERMS DIFFER'], l2 }
    }
    case 'draft_invalid':
    default:
      return { title: ['DRAFT NO LONGER VALID', 'CANNOT CONFIRM DRAFT'], l2: null }
  }
}

function buildConfirmBlocked(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const block = input.nav.block
  const tag = draftTag(block?.draftId ?? null)
  const { title, l2 } = blockReasonLines(input)
  const terms = block?.terms ?? null
  const evaluation = terms ? evaluateConfirmTerms(terms, null) : null
  let second: LensLine
  if (block?.reason === 'terms_mismatch' && block.mismatch && !block.mismatch.amount && evaluation?.handle) {
    second = handleLine(evaluation.handle)
  } else {
    second = b.normal('primary[1]', [evaluation?.amountLine ?? null, 'No draft is active'])
  }
  const focused = input.rows[input.focusIndex]?.id
  return {
    status: [
      b.normal('status', [tag ? `! CONFIRM BLOCKED | DFT:${tag}` : null, '! CONFIRM BLOCKED']),
    ],
    primary: [b.normal('primary[0]', title), second],
    l2Override: focused === 'reprepare' ? l2 : null,
    key: `${block?.reason ?? 'none'}:${block?.draftId ?? 'none'}`,
    blocked: true,
    blockedReason: block?.reason ?? 'draft_invalid',
  }
}

function buildQueue(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { flow, nav, nowMs } = input
  const order = resolveQueueOrder(nav, flow)
  if (!order) {
    const alerts = alertCount(flow)
    return {
      status: [b.normal('status', ['ACTIVE QUEUE | 0 OPEN'])],
      primary: [
        b.normal('primary[0]', ['NO OPEN ORDERS']),
        // M10 phase 2: point to the glasses screen that shows the top alert (not the phone).
        b.normal('primary[1]', [alerts > 0 ? alertsPointer(alerts) : 'All clear', 'Alerts: see Home']),
      ],
      l2Override: nav.notice ? [nav.notice] : null,
    }
  }
  const total = flow.openOrders.length
  const idx = Math.max(0, flow.openOrders.findIndex(o => o.code === order.code)) + 1
  const ref = orderRef(order, flow)
  const left = secondsLeft(order.expires_at, nowMs)
  const word = statusWord(order, nowMs)
  const label = word === 'UNDERPAID' ? '! UNDERPAID' : word === 'EXPIRED' ? 'EXPIRED' : 'WAITING'
  const clock = left !== null && word !== 'EXPIRED' ? countdownLabel(order.expires_at, nowMs) : null
  const secs = clock !== null ? ` ${clock}` : ''
  // M10 (docs/77 §5.6, §5.9): state + what is still due first (the full amount while waiting,
  // the remainder of the total when underpaid), then the customer with the honest Telegram
  // request state; the countdown is m:ss on the status row.
  const customer = orderCustomerLine(b, order, false)
  const head = `${label} ${idx}/${total}`
  // A Telegram tag that could not share the customer line (32-character handle) takes the
  // ref's place on the status row (the ref stays on the Cancel / Inspect rows).
  const tgStatus = customer.tgTag
    ? [`${head} | ${customer.tgTag}${secs}`, `${head} | ${customer.tgTag}`]
    : []
  return {
    status: [
      b.normal('status', [
        ...tgStatus,
        `${head} | ${ref}${secs}`,
        `${head} | ${ref}`,
        secs ? `${head} |${secs}` : null,
        head,
      ]),
    ],
    primary: [b.normal('primary[0]', orderHeroCandidates(order, word)), customer.line],
    l2Override: nav.notice ? [nav.notice] : null,
  }
}

/** M10 phase 2: where alerts live on the glasses (Home shows the top alert and the count). */
function alertsPointer(alerts: number): string {
  return `${alerts} ALERT${alerts === 1 ? '' : 'S'}: SEE HOME`
}

function buildCancelConfirm(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const cancel = input.nav.cancel
  if (!cancel) {
    return {
      status: [b.normal('status', ['CANCEL ORDER?'])],
      primary: [b.normal('primary[0]', ['ORDER NOT AVAILABLE']), b.normal('primary[1]', ['Keep order: tap'])],
      l2Override: null,
      key: 'none',
      blocked: true,
      blockedReason: 'order_unavailable',
    }
  }
  const ref = orderRef(cancel.order, input.flow)
  const renderable = cancelCardRenderable(cancel.order)
  const amount = gramLabel(cancel.order.amount_nano)
  const handle = lensHandle(cancel.order.customer)
  const focused = input.rows[input.focusIndex]?.id
  // M10 phase 2: the companion has no cancel control (docs/77 §2.2), so an order this card
  // cannot render honestly says it will simply expire. With the cancel row focused the footer
  // says what the tap does, like `Tap: send` on the confirm card.
  const l2 = !renderable
    ? ['Cannot cancel: let it expire', 'Order expires on its own']
    : focused === 'cancel'
      ? ['Tap: cancel | Up: [Keep Order]', 'Tap: cancel order', 'Up: [Keep Order]']
      : null
  return {
    status: [b.normal('status', [`CANCEL ${ref}?`, 'CANCEL ORDER?'])],
    primary: [
      b.normal('primary[0]', [amount, 'Amount unreadable']),
      handle !== null ? handleLine(handle) : normalLine('Customer unreadable'),
    ],
    l2Override: l2,
    key: cancel.code,
    blocked: !renderable,
    blockedReason: renderable ? null : 'identity_unrenderable',
  }
}

function buildCelebration(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const order = input.nav.celebration
  if (!order) {
    return {
      status: [b.normal('status', ['[OK] PAID'])],
      primary: [b.normal('primary[0]', ['PAYMENT CONFIRMED'])],
      l2Override: null,
    }
  }
  // Display only: the freshest snapshot copy of the same order (its Telegram receipt state
  // can change while the celebration is on screen). Amounts are the settled order's.
  const fresh = findSnapshotOrder(input.flow, order.code)
  const shown = fresh !== null && fresh.status === 'paid' ? fresh : order
  const ref = orderRef(shown, input.flow)
  const env = envTag(input.flow)
  // M10 (docs/77 §5.6, §5.9): unambiguous PAID with the amount; an overpayment keeps its exact
  // extra on the hero line, or on the status row when the hero has no room for it.
  const hero = b.normal('primary[0]', [...orderHeroCandidates(shown, 'PAID'), gramLabel(shown.amount_nano)])
  const extra = gramNumber(shown.extra_nano)
  const extraOnStatus = hasExtra(shown) && extra !== null && !hero.text.includes(`+${extra}`)
  const customer = orderCustomerLine(b, shown, true)
  const tail = customer.tgTag ? ` | ${customer.tgTag}` : ''
  return {
    status: [
      b.normal(
        'status',
        extraOnStatus
          ? [`[OK] PAID +${extra} GRAM EXTRA`, `[OK] +${extra} GRAM EXTRA`, `[OK] +${extra} EXTRA`]
          : [
              tail ? `[OK] PAID | ${ref}${tail}` : null,
              tail ? `[OK] PAID${tail}` : null,
              `[OK] PAID | ${ref} | ${env}`,
              `[OK] PAID | ${ref}`,
              '[OK] PAID',
            ],
      ),
    ],
    primary: [hero, customer.line],
    l2Override: null,
  }
}

function olderPrimary(b: LineBuilder, input: MerchantLensInput): LensLine[] {
  const paging = input.nav.history
  return [
    b.normal('primary[0]', [paging.pending ? 'LOADING OLDER ORDERS' : 'OLDER ORDERS']),
    b.normal('primary[1]', [
      paging.pending ? 'Waiting for server...' : paging.loaded ? 'Tap: load the next page' : 'Tap: load all days',
    ]),
  ]
}

function buildHistory(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { flow, nav, rows, focusIndex } = input
  const caps = backendCapabilities(flow)
  const paged = caps.listOrders ? nav.history.orders : []
  const all = historyOrders(flow, 'ALL', paged)
  const focusedId = rows[focusIndex]?.id ?? ''
  if (all.length === 0) {
    return {
      status: [b.normal('status', ['HISTORY (ALL: 0) | EMPTY', 'HISTORY | EMPTY'])],
      primary:
        focusedId === 'older'
          ? olderPrimary(b, input)
          : [
              b.normal('primary[0]', [caps.listOrders && nav.history.loaded ? 'NO TRANSACTIONS' : 'NO TRANSACTIONS YET']),
              b.normal('primary[1]', ['Create your first charge']),
            ],
      l2Override: nav.notice ? [nav.notice] : null,
    }
  }
  const filtered = historyOrders(flow, nav.historyFilter, paged)
  const f = nav.historyFilter
  const pos = `(${focusIndex + 1}/${rows.length})`
  const status = b.normal('status', [
    `HISTORY (${f}: ${filtered.length}) ${pos}`,
    `HISTORY ${f} ${pos}`,
    `HISTORY ${pos}`,
    'HISTORY',
  ])
  const focused = rows[focusIndex]?.id ?? ''
  let primary: LensLine[]
  if (focused.startsWith('order:')) {
    const code = focused.slice('order:'.length)
    const order = filtered.find(o => o.code === code)
    if (order) {
      const ref = orderRef(order, flow)
      const word = statusWord(order, input.nowMs)
      const time = historyWhen(order.terminal_at ?? order.paid_at ?? order.created_at, flow)
      const amount = gramLabel(order.amount_nano)
      const handle = lensHandle(order.customer)
      // M10 phase 2: state + amount first (`PAID 0.5 GRAM`), then which order and who.
      primary = [
        b.normal('primary[0]', [
          amount ? `${word} ${amount}` : null,
          amount,
          word,
        ]),
        b.normal('primary[1]', [
          time && handle ? `${ref} ${time} ${handle}` : null,
          handle ? `${ref} ${handle}` : null,
          time ? `${ref} ${time}` : null,
          ref,
        ]),
      ]
    } else {
      primary = [b.normal('primary[0]', ['ORDER NOT IN TODAY VIEW'])]
    }
  } else if (focused === 'filter') {
    primary = [
      b.normal('primary[0]', [`Filter: ${f} (tap: cycle)`, `Filter: ${f}`]),
      b.normal('primary[1]', [
        caps.listOrders ? `${filtered.length} of ${all.length} loaded` : `${filtered.length} of ${all.length} today`,
        `${filtered.length} orders`,
      ]),
    ]
  } else if (focused === 'older') {
    primary = olderPrimary(b, input)
  } else if (caps.listOrders) {
    primary = [
      b.normal('primary[0]', [nav.history.loaded ? 'ALL BUSINESS DAYS' : 'TODAY + OLDER PAGES']),
      b.normal('primary[1]', [`${all.length} orders loaded`, `${all.length} orders`]),
    ]
  } else {
    primary = [
      b.normal('primary[0]', ['TODAY ONLY']),
      b.normal('primary[1]', [
        flow.snapshot ? `${flow.snapshot.business_date} ${flow.snapshot.timezone}` : null,
        flow.snapshot?.business_date,
        'Business day',
      ]),
    ]
  }
  return { status: [status], primary, l2Override: nav.notice ? [nav.notice] : null }
}

/** docs/48 8B/8C wording: read-only reconciliation provenance on detail page 2 (M7C (d)). */
function provenanceLine(input: MerchantLensInput): Array<string | null> | null {
  const detail = input.nav.detail
  if (!detail || detail.audit === 'snapshot') return null
  if (detail.audit === 'loading') return ['Audit: loading...']
  if (detail.audit === 'unavailable' || detail.reconciliation === null) return ['Audit: not available']
  switch (detail.reconciliation.kind) {
    case 'allocation_correction':
      return ['allocation_correction (v5)', 'allocation correction']
    case 'delayed_confirmation':
      return ['delayed_confirmation (24h)', 'delayed confirmation']
    case 'standard':
      return null
  }
}

function buildDetail(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const detail = input.nav.detail
  if (!detail) {
    return {
      status: [b.normal('status', ['ORDER DETAIL'])],
      primary: [b.normal('primary[0]', ['ORDER NOT AVAILABLE'])],
      l2Override: null,
    }
  }
  const order = detail.order
  const ref = orderRef(order, input.flow)
  const word = statusWord(order, input.nowMs)
  if (detail.page === 1) {
    const customer = orderCustomerLine(b, order, word === 'PAID')
    // M12 (docs/88 §4.B): a short late/after-paid/extra line where it fits - footer line 2
    // (a navigation notice still wins, like every other footer override).
    const exceptionLine = exceptionShortLine(detail.exceptions, word)
    return {
      status: [
        b.normal('status', [
          customer.tgTag ? `${ref} ${word} | ${customer.tgTag}` : null,
          `ORDER ${ref} | ${word} P1/2`,
          `${ref} ${word} P1/2`,
          `ORDER ${word} P1/2`,
          'ORDER P1/2',
        ]),
      ],
      primary: [b.normal('primary[0]', orderHeroCandidates(order, word)), customer.line],
      l2Override: input.nav.notice ? [input.nav.notice] : exceptionLine,
    }
  }
  const terminalTime = historyWhen(order.terminal_at ?? order.paid_at ?? order.cancelled_at, input.flow)
  const expiresTime = historyWhen(order.expires_at, input.flow)
  const createdTime = historyWhen(order.created_at, input.flow)
  const when =
    word === 'WAITING' || word === 'UNDERPAID'
      ? [expiresTime ? `${word} until ${expiresTime}` : null]
      : [terminalTime ? `${word} at ${terminalTime}` : null]
  const provenance = provenanceLine(input)
  const corrected = detail.audit === 'loaded' && detail.reconciliation?.kind === 'allocation_correction'
  return {
    status: [
      b.normal(
        'status',
        corrected
          ? [`ORDER ${ref} | CORR P2/2`, `${ref} CORR P2/2`, 'ORDER CORR P2/2']
          : [`${order.code} P2/2`, 'ORDER DETAIL P2/2'],
      ),
    ],
    primary: [
      b.normal('primary[0]', [gramLabel(order.amount_nano), 'Amount: see companion']),
      b.normal('primary[1]', provenance ?? [...when, createdTime ? `Created ${createdTime}` : null, word]),
    ],
    l2Override: null,
  }
}

function buildSummary(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const snapshot = input.flow.snapshot
  const tz = (snapshot?.timezone ?? '').toUpperCase()
  const date = snapshot?.business_date ?? ''
  const count = snapshot?.today.count ?? 0
  const problems = snapshot?.problems.length ?? 0
  return {
    status: [b.normal('status', [`TODAY ${tz} ${date}`, `TODAY ${date}`, 'TODAY'])],
    primary: [
      b.normal('primary[0]', [gramLabel(snapshot?.today.total_nano ?? '0'), 'Total: see companion']),
      b.normal('primary[1]', [`${count} PAID | ${problems} PROBLEMS`, `${count} PAID | ${problems} ALERTS`, `${count} PAID`]),
    ],
    l2Override: input.nav.notice ? [input.nav.notice] : null,
  }
}

function buildSettings(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { flow, nav, gates } = input
  const notice = nav.notice ? [nav.notice] : null
  if (nav.settingsPage === 2) {
    return {
      status: [b.normal('status', ['DEVICE & GATES | P2/2'])],
      primary: [
        b.normal('primary[0]', ['SDK 0.0.16 | 576x288 MONO']),
        b.normal('primary[1]', [
          `LP:${gates.longPress ? 'ON' : 'OFF'} MENU:${gates.menu ? 'ON' : 'OFF'} MIC:GATED`,
        ]),
      ],
      l2Override: notice,
    }
  }
  const watcher = flow.snapshot?.watcher.status ?? 'healthy'
  const watcherWord = watcher === 'healthy' ? 'HEALTHY' : watcher === 'catching_up' ? 'LAGGING' : 'ERROR'
  const env = envTag(flow)
  const healthy = watcher === 'healthy'
  // M10 (docs/77 §5.8): environment on the title row; merchant name; connection + watcher;
  // voice readiness + problems count on footer[1] (a notice, e.g. a voice ack, still wins).
  // The screen only renders while authenticated (guards replace it otherwise).
  const merchant = flow.merchant
  const problems = flow.snapshot?.problems.length ?? 0
  const gate = voiceGate(flow, input.nativeAudioAttached === true)
  const backendVoice =
    backendCapabilities(flow).assistant || (flow.snapshot?.capabilities ?? []).includes('voice_proposal')
  const voiceWord = gate.configured ? 'READY' : backendVoice && flow.snapshot?.voice?.live_configured === true ? 'GATED' : 'OFF'
  const link = `CONNECTED | WATCHER: ${watcherWord}`
  return {
    status: [
      b.normal('status', [
        `${healthy ? '' : '! '}SYSTEM STATUS | ${env} | P1/2`,
        `${healthy ? '' : '! '}STATUS | ${env} | P1/2`,
        healthy ? 'SYSTEM STATUS | P1/2' : `! WATCHER ${watcherWord} | P1/2`,
        'SYSTEM STATUS',
      ]),
    ],
    primary: [
      b.normal('primary[0]', [merchant !== null ? merchantNameTag(merchant.display_name, LENS_SINGLE_LINE_BUDGET) : null, link]),
      b.normal('primary[1]', [
        merchant !== null ? link : null,
        healthy ? 'Session active' : 'Charges paused until ready',
      ]),
    ],
    l2Override: notice ?? [
      `VOICE: ${voiceWord} | ${problems} PROBLEM${problems === 1 ? '' : 'S'}`,
      `VOICE: ${voiceWord} | ${problems} PROB`,
      `${problems} PROBLEMS`,
    ],
  }
}

// ---------------------------------------------------------------------------
// M8 VOICE_CHARGE (docs/58 §3; manager decisions in docs/59)
// ---------------------------------------------------------------------------

const LENS_LINE = 28

/** Printable-ASCII, single-spaced transcript text. */
function cleanTranscript(raw: string): string {
  return toAsciiSafe(raw).replace(/\s+/g, ' ').trim()
}

/** Splits `text` at the last space at or before `max` (hard split when no usable space). */
function splitAt(text: string, max: number): [string, string] {
  if (text.length <= max) return [text, '']
  const space = text.lastIndexOf(' ', max)
  if (space >= Math.floor(max / 2)) return [text.slice(0, space), text.slice(space + 1)]
  return [text.slice(0, max), text.slice(max)]
}

/**
 * docs/58 §3.1 two-line transcript window. Short text shows as is; longer text keeps the TAIL
 * (`...` + the most recent words) so a spoken self-correction stays visible. Both lines are
 * <= 28 printable ASCII characters and the last character of the transcript is always shown.
 */
export function formatTranscriptLines(raw: string, emptyLines: readonly [string, string], oneLineHint: string): [string, string] {
  const clean = cleanTranscript(raw)
  if (clean.length === 0) return [emptyLines[0], emptyLines[1]]
  if (clean.length <= LENS_LINE) return [clean, oneLineHint]
  const [a, rest] = splitAt(clean, LENS_LINE)
  if (rest.length <= LENS_LINE) return [a, rest]
  // Tail window: line 2 is the last <= 28 chars (word-snapped), line 1 is `...` + up to 25.
  let line2 = clean.slice(-LENS_LINE)
  const firstSpace = line2.indexOf(' ')
  if (clean.length > LENS_LINE && clean[clean.length - LENS_LINE - 1] !== ' ' && firstSpace > 0 && firstSpace < LENS_LINE - 1) {
    line2 = line2.slice(firstSpace + 1)
  }
  const before = clean.slice(0, clean.length - line2.length).trimEnd()
  let line1 = before.slice(-(LENS_LINE - 3))
  const s1 = line1.indexOf(' ')
  if (before.length > line1.length && before[before.length - line1.length - 1] !== ' ' && s1 > 0 && s1 < line1.length - 1) {
    line1 = line1.slice(s1 + 1)
  }
  return [`...${line1.trimStart()}`, line2]
}

/** `Heard: <transcript>` in one line (tail with `...` when long), or `null` when empty. */
export function heardLine(raw: string): string | null {
  const clean = cleanTranscript(raw)
  if (clean.length === 0) return null
  const prefix = 'Heard: '
  if (prefix.length + clean.length <= LENS_LINE) return `${prefix}${clean}`
  let tail = clean.slice(-(LENS_LINE - prefix.length - 3))
  const sp = tail.indexOf(' ')
  if (sp > 0 && sp < tail.length - 1 && clean[clean.length - tail.length - 1] !== ' ') tail = tail.slice(sp + 1)
  return `${prefix}...${tail.trimStart()}`
}

interface VoiceCopy {
  readonly tag: string
  readonly line1: string
  readonly line2: string
}

/** Seller-safe lens copy for backend refusal messages (docs/57 §1, docs/58 §6, docs/63). */
export function refusalCopy(message: string): VoiceCopy {
  const m = message.toLowerCase()
  if (m.includes('only gram')) return { tag: 'CURRENCY', line1: 'Only GRAM charges supported', line2: 'Say the amount in GRAM' }
  if (m.includes('navigation commands')) {
    return { tag: 'COMMAND', line1: 'Voice only fills or jumps', line2: 'Use buttons to confirm/cancel' }
  }
  if (m.includes('only voice charges')) {
    return { tag: 'COMMAND', line1: 'Voice only fills charges', line2: 'Use buttons to confirm/cancel' }
  }
  if (m.includes('not one of this seller') || m.includes('not in roster')) {
    return { tag: 'CUSTOMER', line1: 'Customer not in roster', line2: 'Say a listed customer' }
  }
  if (m.includes('exceeds')) return { tag: 'OVER LIMIT', line1: 'Amount over 20 GRAM limit', line2: 'Max charge is 20 GRAM' }
  if (m.includes('greater than zero')) return { tag: 'AMOUNT', line1: 'Amount must be over 0 GRAM', line2: 'Range: 0.1 to 20 GRAM' }
  if (m.includes('amount')) return { tag: 'AMOUNT', line1: 'Could not read the amount', line2: 'Say one GRAM amount' }
  if (m.includes('say the amount in gram and the customer')) {
    return { tag: 'NOTHING HEARD', line1: 'No charge details heard', line2: 'Say customer and GRAM amt' }
  }
  return { tag: 'UNCLEAR', line1: 'Could not resolve charge', line2: 'Say customer and GRAM amt' }
}

/** Seller-safe lens copy for voice failures (no provider names, codes or keys). */
export function voiceErrorCopy(kind: string, message: string): VoiceCopy {
  switch (kind) {
    case 'format':
      return { tag: '! MIC FORMAT', line1: 'Mic format error', line2: 'Use [+ New Charge] presets' }
    case 'mic':
      return { tag: '! MIC FAILED', line1: 'Microphone failed to open', line2: 'Check simulator mic device' }
    case 'limit':
      return { tag: '! VOICE LIMIT', line1: 'Voice spend limit reached', line2: 'Use [+ New Charge] presets' }
    case 'no_speech':
      return { tag: '! NO SPEECH', line1: 'No speech recognized', line2: 'Speak customer and amount' }
    case 'watcher':
      return { tag: '! CHARGES PAUSED', line1: 'Charges paused: watcher', line2: 'Wait until watcher healthy' }
    case 'service':
      return { tag: '! UNAVAILABLE', line1: 'Speech service unavailable', line2: 'Speak again or use the hub' }
    default:
      return {
        tag: '! VOICE ERROR',
        line1: message.length <= LENS_LINE && /^[\x20-\x7e]+$/.test(message) ? message : 'Voice error: try again',
        line2: 'Details on the companion',
      }
  }
}

/** Footer summary of a Speak Again change (`Changed: 0.3 -> 1 GRAM`), longest first. */
function changeLine(p: VoiceProposalView): string[] | null {
  const prev = p.previous
  if (prev === null) return null
  const amountChanged =
    p.amountStated && p.amountNano !== null && (prev.amountNano === null || BigInt(prev.amountNano) !== BigInt(p.amountNano))
  const customerChanged =
    p.customerStated && p.customer !== null && prev.customer?.username !== p.customer.username
  if (amountChanged && customerChanged) return ['Changed customer + amount']
  if (amountChanged) {
    const now = gramNumber(p.amountNano)
    const was = gramNumber(prev.amountNano)
    return [was !== null ? `Changed: ${was} -> ${now} GRAM` : `Added: ${now} GRAM`, 'Changed: amount']
  }
  if (customerChanged) {
    const was = prev.customer ? lensHandle(prev.customer.username) : null
    return [was !== null ? `Changed from ${was}` : 'Added: customer', 'Changed: customer']
  }
  return ['Same values as before']
}

/**
 * M10 (docs/77 §5.2): every Ask Till state shares one header grammar, `ASK TILL | <STATE>`
 * (READY, STARTING, LISTENING with the `*` live marker, THINKING, the answer title, CHECK for
 * a clarification/pick, SET/NEW for a charge proposal, REFUSED, and `! ASK TILL | <error>`).
 * A simulated run says `SIM` inside the state.
 */
const ASK = 'ASK TILL |'

function simWord(simulation: boolean): string {
  return simulation ? 'SIM ' : ''
}

function buildVoice(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { nav, flow, rows, focusIndex } = input
  const v = nav.voice
  const sub: VoiceChargeSubstate = voiceChargeSubstate({ nav, flow, nativeAudioAttached: input.nativeAudioAttached === true })
  const focused = rows[focusIndex]?.id
  const notice = nav.notice ? [nav.notice] : null
  const sim = v.simulation || flow.voice?.requestedSimulation === true
  switch (sub) {
    case 'NOT_CONFIGURED': {
      const gate = voiceGate(flow, input.nativeAudioAttached === true)
      return {
        status: [b.normal('status', [`${ASK} VOICE OFF`])],
        primary: [
          b.normal('primary[0]', ['Voice not configured']),
          b.normal('primary[1]', [gate.reason, 'Use [+ New Charge] presets']),
        ],
        l2Override: notice,
      }
    }
    case 'READY': {
      const customer = nav.selection.customer
      const amount = gramLabel(nav.selection.amountNano)
      const hasVoiceNav = backendCapabilities(flow).voiceNavigate
      // M8C (docs/67 §3.7): with the assistant capability, Ready shows the configured
      // silence, e.g. `Stops after 0.7s quiet`, while focus sits on [Start Listening].
      const hasAssistant = backendCapabilities(flow).assistant
      const silence = silenceLine(endpointSilenceMs(flow, nav.voiceEndpoint))
      return {
        status: [b.normal('status', [`${ASK} READY`])],
        primary:
          hasAssistant
            ? customer !== null
              ? [
                  b.handle('primary[0]', customer.username),
                  b.normal('primary[1]', [
                    amount ? `Hub: ${amount} | tap: ask` : null,
                    amount ? `Hub: ${amount}` : null,
                    'Ask a charge or today info',
                  ]),
                ]
              : [
                  b.normal('primary[0]', ['Ask a charge or today info', 'Tap to ask Till a question']),
                  b.normal('primary[1]', ['E.g. how much did I make?']),
                ]
            : customer !== null
              ? [
                  b.handle('primary[0]', customer.username),
                  b.normal('primary[1]', [
                    amount ? `Hub: ${amount} | tap: speak` : null,
                    amount ? `Hub: ${amount}` : null,
                    hasVoiceNav ? 'Tap to speak charge or jump' : 'Tap to speak a charge',
                  ]),
                ]
              : hasVoiceNav
                ? [
                    b.normal('primary[0]', ['Tap to speak charge or jump']),
                    b.normal('primary[1]', ['E.g. Alex 2G or show today']),
                  ]
                : [
                    b.normal('primary[0]', ['Tap to speak a charge']),
                    b.normal('primary[1]', ['Say customer and GRAM amt']),
                  ],
        l2Override: notice ?? (hasAssistant && focused === 'listen' ? [silence] : null),
      }
    }
    case 'STARTING':
      return {
        status: [b.normal('status', [`${ASK} ${simWord(sim)}STARTING`])],
        primary: [
          b.normal('primary[0]', [sim ? 'Simulated run (no mic)' : 'Opening microphone...']),
          b.normal('primary[1]', ['Wait for LISTENING prompt']),
        ],
        l2Override: notice,
      }
    case 'LISTENING': {
      const text = flow.voice?.transcriptText ?? ''
      const [p0, p1] = formatTranscriptLines(
        text,
        ['Speak customer and amount', 'Example: Johaan 0.3 grams'],
        'Listening... tap to stop',
      )
      // M8C (docs/67 §3.5/§3.7): the backend is the ONLY automatic stop; with the assistant
      // capability the lens states the configured silence instead of the M8 frontend value.
      // The client silence detector was removed (docs/68): every backend stops on its own endpoint.
      const stopHint = [silenceLine(endpointSilenceMs(flow, nav.voiceEndpoint))]
      return {
        status: [
          b.normal('status', [
            `* ${ASK} ${simWord(sim)}LISTENING`,
          ]),
        ],
        primary: [b.normal('primary[0]', [p0]), b.normal('primary[1]', [p1])],
        l2Override: notice ?? (focused === 'stop' ? stopHint : null),
      }
    }
    case 'PROCESSING': {
      // M10: the mic-closed line is always on the lens while Till thinks; what was heard
      // (tail window) sits above it.
      const heard = heardLine(flow.voice?.transcriptText ?? '')
      return {
        status: [b.normal('status', [`${ASK} ${simWord(sim)}THINKING`])],
        primary: [
          b.normal('primary[0]', [heard, 'Mic closed']),
          b.normal('primary[1]', [heard !== null ? 'Mic closed | thinking...' : 'Thinking...']),
        ],
        l2Override: notice,
      }
    }
    case 'PROPOSAL_COMPLETE':
    case 'PROPOSAL_PARTIAL': {
      const p = v.proposal!
      // What THIS utterance stated: `VOICE | SET ...` first time, `VOICE UPDATED | ...` after
      // Speak Again (manager decision 4: show clearly which fields voice changed).
      const what =
        p.customerStated && p.amountStated ? 'BOTH' : p.customerStated ? 'CUSTOMER' : 'AMOUNT'
      const updated = p.previous !== null
      const sw = simWord(sim)
      const status =
        p.customer === null
          ? [`${ASK} ${sw}NO CUSTOMER`, `${ASK} NO CUSTOMER`]
          : p.amountNano === null
            ? [`${ASK} ${sw}NO AMOUNT`, `${ASK} NO AMOUNT`]
            : updated
              ? [`${ASK} ${sw}NEW ${what}`, `${ASK} NEW ${what}`]
              : [`${ASK} ${sw}SET ${what}`, `${ASK} SET ${what}`]
      const amount = gramLabel(p.amountNano)
      const heard = heardLine(p.transcript)
      const change = updated ? changeLine(p) : null
      return {
        status: [b.normal('status', status)],
        primary: [
          p.customer !== null ? b.handle('primary[0]', p.customer.username) : b.normal('primary[0]', ['Customer: not heard']),
          b.normal('primary[1]', amount === null ? ['Amount: not heard'] : p.amountSet ? [amount] : [`${amount} (kept)`, amount]),
        ],
        l2Override:
          notice ??
          (focused === 'use'
            ? [
                ...(change ?? []),
                heard,
                !p.customerSet && p.customer !== null ? 'Customer kept from hub' : null,
              ]
            : null),
      }
    }
    case 'AMBIGUITY': {
      const p = v.proposal!
      const amount = gramNumber(p.amountNano)
      const n = rows.length
      const pos = `(${focusIndex + 1}/${n})`
      const lineFor = (idx: number, prefix: '> ' | '  ', role: string): LensLine => {
        const r = rows[idx]
        if (!r) return normalLine('')
        if (r.id === 'again') return b.normal(role, [`${prefix}[Speak Again]`])
        if (r.id === 'home') return b.normal(role, [`${prefix}[< Home]`])
        const id = Number(r.id.slice('candidate:'.length))
        const entry = p.candidates.find(c => c.customer_id === id)
        return b.handle(role, entry?.username ?? null, prefix)
      }
      const head = `${ASK} ${simWord(sim)}CHECK`
      return {
        status: [
          b.normal('status', [
            amount !== null ? `${head} ${pos} ${amount}G` : null,
            `${head} ${pos}`,
            `${ASK} CHECK ${pos}`,
            `${ASK} CHECK`,
          ]),
        ],
        primary: [lineFor(focusIndex, '> ', 'primary[0]'), lineFor((focusIndex + 1) % n, '  ', 'primary[1]')],
        l2Override:
          notice ??
          (focused?.startsWith('candidate:')
            ? [amount !== null ? `Amount: ${amount} GRAM` : 'Amount: not heard', 'Tap: use this customer']
            : null),
      }
    }
    case 'REFUSED': {
      const r = v.refusal
      const copy = refusalCopy(r?.message ?? '')
      const heard = heardLine(r?.transcript ?? '')
      return {
        status: [
          b.normal('status', [`${ASK} ${simWord(sim)}REFUSED ${copy.tag}`, `${ASK} ${simWord(sim)}REFUSED`, `${ASK} REFUSED`]),
        ],
        primary: [b.normal('primary[0]', [copy.line1]), b.normal('primary[1]', [heard, copy.line2])],
        l2Override: notice ?? (focused === 'again' || focused === 'new' ? ['Hub unchanged'] : null),
      }
    }
    case 'ANSWER': {
      // M8C (docs/67 §5): the title and up to 4 lines render EXACTLY as sent (page 0..1 of
      // the row ring hold two lines each), then one row per 2-item read-only page follows;
      // Down pages, Click on a page does nothing, and nothing here is ever actionable.
      // M12 (docs/88 §4.C): a 29..44-char line (legal on the wire, MAX_LINE_CHARS) is
      // WRAPPED at the 28-char lens line budget (word boundary; a single over-long token
      // hard-split), so no answer line ever degrades to the '(see companion)' placeholder.
      const a = v.answer
      if (a === null) {
        return {
          status: [b.normal('status', [`${ASK} ANSWER`])],
          primary: [b.normal('primary[0]', ['Answer unavailable'])],
          l2Override: notice,
        }
      }
      // M11 (docs/84): no blank first page - line pages only for actual lines.
      if (a.lines.length === 0 && a.items.length === 0) {
        return {
          status: [b.normal('status', [`${ASK} ${a.title}`, `${ASK} ANSWER`])],
          primary: [
            b.normal('primary[0]', ['No answer lines sent']),
            b.normal('primary[1]', ['Check the companion']),
          ],
          l2Override: notice,
        }
      }
      const wrapped = wrappedAnswerLines(a)
      const linesPages = wrapped.length > 0 ? Math.ceil(wrapped.length / 2) : 0
      const itemPages = Math.ceil(a.items.length / 2)
      const onPage = focused !== null && focused.startsWith('page:')
      const page = onPage ? Number(focused.slice('page:'.length)) : 0
      const heard = heardLine(a.transcript)
      // M10 (docs/77 §5.3): a page footer says where the seller is and what Down does next;
      // the page rows stay read-only (Click does nothing). Other rows keep the row footer.
      const pages = linesPages + itemPages
      let pageFooter: LensLine[] | undefined
      if (onPage) {
        const nextRow = rows[(focusIndex + 1) % rows.length]
        const nextLabels = nextRow?.labels ?? []
        pageFooter = [
          b.normal('footer[0]', [`Page ${page + 1}/${pages} | read only`, `Page ${page + 1}/${pages}`]),
          b.normal(
            'footer[1]',
            notice ?? (page + 1 < pages ? ['Down: more'] : [...nextLabels.map(l => `Down: [${l}]`), 'Down: next']),
          ),
        ]
      }
      const itemLine = (item: AssistantAnswerView['items'][number] | undefined, role: string): LensLine => {
        if (item === undefined) return normalLine('')
        const handle = lensHandle(item.customer)
        const gram = gramNumber(item.amount_nano)
        const rawStatus = toAsciiSafe(item.status).trim().toUpperCase()
        // M10 phase 2: the lens order vocabulary (pending orders read WAITING everywhere).
        const status = rawStatus === 'PENDING' ? 'WAITING' : rawStatus
        // M10: a long (up to 32-char) handle that only fits as a handle-only line renders as
        // one, like every other customer list, instead of the companion placeholder.
        if (handle !== null && handle.length > LENS_SINGLE_LINE_BUDGET) return b.handle(role, item.customer)
        return b.normal(role, [
          handle !== null && gram !== null && status.length > 0 ? `${handle} ${gram} GRAM ${status}` : null,
          handle !== null && gram !== null && status.length > 0 ? `${handle} ${gram} ${status}` : null,
          handle !== null && gram !== null ? `${handle} ${gram}` : null,
          handle !== null ? handle : null,
          'Item: see companion',
        ])
      }
      // M10 phase 2: a lone item whose long handle needs the whole first line keeps its amount
      // and state on the free second line (they were dropped before).
      const itemDetail = (item: AssistantAnswerView['items'][number] | undefined): LensLine => {
        const handle = item ? lensHandle(item.customer) : null
        if (item === undefined || handle === null || handle.length <= LENS_SINGLE_LINE_BUDGET) return normalLine('')
        const gram = gramNumber(item.amount_nano)
        const raw = toAsciiSafe(item.status).trim().toUpperCase()
        const status = raw === 'PENDING' ? 'WAITING' : raw
        const text = fitLensLine([gram !== null ? `${gram} GRAM ${status}`.trim() : null, gram !== null ? `${gram} GRAM` : null], LENS_SINGLE_LINE_BUDGET)
        return normalLine(text ?? '')
      }
      if (page < linesPages) {
        // M12: the WRAPPED lens lines render exactly as wrapped (each is <= 28 chars, so
        // the fit can never fail); a missing (or empty) second line renders as a blank
        // lens line instead of a placeholder, so answers never record spurious violations.
        const l0 = wrapped[page * 2]
        const l1 = wrapped[page * 2 + 1]
        const lineOr = (value: string | undefined): LensLine =>
          value !== undefined && value.length > 0 ? b.normal('primary', [value]) : normalLine('')
        return {
          status: [b.normal('status', [`${ASK} ${a.title}`, a.title, `${ASK} ANSWER`])],
          primary: [lineOr(l0), lineOr(l1)],
          l2Override: notice ?? (focused === 'again' ? [heard] : null),
          footer: pageFooter,
        }
      }
      const itemPage = Math.min(itemPages - 1, Math.max(0, page - linesPages))
      const i0 = a.items[itemPage * 2]
      const i1 = a.items[itemPage * 2 + 1]
      // M10 phase 2: one page counter (the footer's `Page n/N`); the status row names the list.
      return {
        status: [b.normal('status', [`${ASK} ${a.title} | ORDERS`, `${ASK} ORDERS`])],
        primary: [itemLine(i0, 'primary[0]'), i1 === undefined ? itemDetail(i0) : itemLine(i1, 'primary[1]')],
        l2Override: notice ?? (focused === 'again' ? [heard] : null),
        footer: pageFooter,
      }
    }
    case 'CLARIFY': {
      // M8C (docs/67 §3.4 rule 2, §5): the candidates as a pick list (reusing the two-line
      // handle window), or the question with Speak Again when there is nothing to pick.
      const c = v.clarify
      if (c === null) {
        return {
          status: [b.normal('status', [`${ASK} CHECK`])],
          primary: [b.normal('primary[0]', ['Say a customer name'])],
          l2Override: notice,
        }
      }
      const amount = gramNumber(c.amountNano)
      const heard = heardLine(c.transcript)
      if (c.candidates.length === 0) {
        const [q0, q1] = splitAt(toAsciiSafe(c.question).replace(/\s+/g, ' ').trim(), LENS_LINE)
        return {
          status: [b.normal('status', [`${ASK} CHECK`])],
          primary: [
            b.normal('primary[0]', [q0.length > 0 ? q0 : 'Say a customer name']),
            b.normal('primary[1]', [q1.length > 0 ? q1 : heard, heard, 'Tap [Speak Again]']),
          ],
          l2Override: notice ?? (focused === 'again' ? [heard, 'Tap: speak again'] : null),
        }
      }
      const n = rows.length
      const pos = `(${focusIndex + 1}/${n})`
      const lineFor = (idx: number, prefix: '> ' | '  ', role: string): LensLine => {
        const r = rows[idx]
        if (!r) return normalLine('')
        if (r.id === 'again') return b.normal(role, [`${prefix}[Speak Again]`])
        if (r.id === 'home') return b.normal(role, [`${prefix}[< Home]`])
        const id = Number(r.id.slice('candidate:'.length))
        const entry = c.candidates.find(x => x.customer_id === id)
        return b.handle(role, entry?.username ?? null, prefix)
      }
      const head = `${ASK} ${simWord(sim)}CHECK`
      return {
        status: [
          b.normal('status', [
            amount !== null ? `${head} ${pos} ${amount}G` : null,
            `${head} ${pos}`,
            `${ASK} CHECK ${pos}`,
            `${ASK} CHECK`,
          ]),
        ],
        primary: [lineFor(focusIndex, '> ', 'primary[0]'), lineFor((focusIndex + 1) % n, '  ', 'primary[1]')],
        l2Override:
          notice ??
          (focused?.startsWith('candidate:')
            ? [amount !== null ? `Amount: ${amount} GRAM` : 'Tap: use this customer', 'Tap: use this customer']
            : focused === 'again'
              ? [heard, 'Tap: speak again']
              : null),
      }
    }
    case 'VOICE_ERROR': {
      const e = v.error
      const copy = voiceErrorCopy(e?.kind ?? 'other', e?.message ?? '')
      return {
        status: [
          b.normal('status', [
            `! ${ASK} ${simWord(sim)}${copy.tag.replace(/^! /, '')}`,
            `! ${ASK} ${copy.tag.replace(/^! /, '')}`,
            `! ${ASK} ERROR`,
          ]),
        ],
        primary: [b.normal('primary[0]', [copy.line1]), b.normal('primary[1]', [copy.line2])],
        l2Override: notice ?? (focused === 'again' || focused === 'new' ? ['Hub unchanged'] : null),
      }
    }
  }
}

function buildScreenText(b: LineBuilder, input: MerchantLensInput): ScreenText {
  switch (input.screen) {
    case 'BOOT_CONNECTING':
    case 'GUARD_UNPAIRED':
    case 'GUARD_ORIGIN':
    case 'GUARD_OFFLINE':
      return buildGuard(b, input)
    case 'HOME_DASHBOARD':
      return buildHome(b, input)
    case 'NEW_CHARGE_HUB':
      return buildHub(b, input)
    case 'CUSTOMER_SELECT':
      return buildCustomerSelect(b, input)
    case 'AMOUNT_PRESET':
      return buildAmountPreset(b, input)
    case 'AMOUNT_CUSTOM':
      return buildAmountCustom(b, input)
    case 'CONFIRM_CHARGE':
      return buildConfirm(b, input)
    case 'CONFIRM_BLOCKED':
      return buildConfirmBlocked(b, input)
    case 'ACTIVE_ORDER_QUEUE':
      return buildQueue(b, input)
    case 'CANCEL_CONFIRM':
      return buildCancelConfirm(b, input)
    case 'PAID_CELEBRATION':
      return buildCelebration(b, input)
    case 'HISTORY_LIST':
      return buildHistory(b, input)
    case 'HISTORY_DETAIL':
      return buildDetail(b, input)
    case 'DAILY_SUMMARY':
      return buildSummary(b, input)
    case 'SETTINGS_STATUS':
      return buildSettings(b, input)
    case 'VOICE_CHARGE':
      return buildVoice(b, input)
  }
}

/**
 * Editing footer: line 1 previews exactly where Up / Down go (`max` / `min` at a limit);
 * line 2 says what the next Click does (`Click: finer (1 GRAM)` ... `Click: done`).
 */
function customFooter(b: LineBuilder, input: MerchantLensInput): LensLine[] | null {
  if (input.screen !== 'AMOUNT_CUSTOM' || !input.nav.stepper.editing) return null
  const { valueNano, stage } = input.nav.stepper
  if (!isValidNanoString(valueNano)) return null
  const target = (direction: -1 | 1, word: string): string => {
    const next = stepEditorValue(valueNano, stage, direction)
    return next === valueNano ? word : (gramNumber(next) ?? '?')
  }
  const up = target(-1, 'max')
  const down = target(1, 'min')
  const next = nextEditorStage(stage)
  // The unit follows the last number shown: `Up: 10 | Down: 5 GRAM`, `Up: 5 GRAM | Down: min`.
  const preview = down === 'min' ? `Up: ${up} GRAM | Down: min` : `Up: ${up} | Down: ${down} GRAM`
  return [
    b.normal('footer[0]', [preview, `Up: ${up} | Down: ${down}`]),
    b.normal('footer[1]', [next !== null ? `Click: finer (${stageStepLabel(next)})` : 'Click: done']),
  ]
}

const joinLines = (lines: readonly LensLine[]): string => lines.map(l => l.text).join('\n')

interface RegionLines {
  readonly status: readonly LensLine[]
  readonly primary: readonly LensLine[]
  readonly footer: readonly LensLine[]
}

/**
 * M10 phase 2: the decorative frame of a running sequence, or `null` for the static frame.
 * Only frame 1 differs from static, only the hero line (primary line 1) changes, only by a
 * wrap that fits 28 characters, and only on the sequence's own screen with a clean static
 * frame (zero violations). Frames 0 and 2 are the static frame itself.
 */
function decorateMotion(
  input: MerchantLensInput,
  staticLines: RegionLines,
  clean: boolean,
): { lines: RegionLines; motion: LensMotionState } | null {
  const m = input.motion
  if (!m || !clean || m.frame !== 1 || MERCHANT_MOTION_SCREEN[m.kind] !== input.screen) return null
  const hero = staticLines.primary[0]
  if (!hero || hero.kind !== 'normal') return null
  const accented = accentHeroLine(m.kind, hero.text)
  if (accented === null) return null
  const primary = [normalLine(accented), ...staticLines.primary.slice(1)]
  if (auditLensRegion('primary', primary).length > 0) return null
  return {
    lines: Object.freeze({ status: staticLines.status, primary: Object.freeze(primary), footer: staticLines.footer }),
    motion: Object.freeze({
      transition: MOTION_TRANSITION[m.kind],
      generation: m.generation,
      frameIndex: 1,
      totalFrames: MERCHANT_MOTION_STEPS_MS.length + 1,
      active: true,
    }),
  }
}

/** Pure merchant state -> three-region view model (shared by native + companion). */
export function buildMerchantLensView(input: MerchantLensInput): MerchantLensViewModel {
  const b = new LineBuilder()
  // M12 (docs/88 §4.A): while the expiration notice is on the lens its text REPLACES the
  // screen text; rows, focus and commands beneath stay untouched (the notice adds none).
  const text = input.expiryNotice
    ? expiryNoticeScreenText(b, input.expiryNotice)
    : buildScreenText(b, input)
  const clamp = CLAMPED_FOCUS_SCREENS.has(input.screen)
  const footer =
    customFooter(b, input) ?? text.footer ?? footerLines(b, input.rows, input.focusIndex, clamp, text.l2Override)

  const staticLines = { status: text.status, primary: text.primary, footer }
  const violations = [
    ...b.violations,
    ...auditLensRegion('status', staticLines.status),
    ...auditLensRegion('primary', staticLines.primary),
    ...auditLensRegion('footer', staticLines.footer),
  ]

  const isCard = CARD_SCREENS.has(input.screen)
  // Zero-truncation rule: any budget violation on a confirm card removes the action.
  const cardBlocked = isCard && (text.blocked === true || violations.length > 0)
  const sendAvailable = input.screen === 'CONFIRM_CHARGE' && text.sendAvailable === true && violations.length === 0

  // Delivery identity, confirmability and budgets come from the STATIC frame only: a
  // decorative frame never changes what a Tap on [Send Request] confirms (docs/29 M5C).
  // The M12 notice replaces the text and is never decorated (no animation, docs/88 §4.A).
  const staticRegions = Object.freeze({
    status: joinLines(staticLines.status),
    primary: joinLines(staticLines.primary),
    footer: joinLines(staticLines.footer),
  })
  const decorated = input.expiryNotice ? null : decorateMotion(input, staticLines, violations.length === 0)
  const lines = decorated?.lines ?? staticLines
  const regions = decorated
    ? Object.freeze({
        status: joinLines(lines.status),
        primary: joinLines(lines.primary),
        footer: joinLines(lines.footer),
      })
    : staticRegions
  const voiceSub =
    input.screen === 'VOICE_CHARGE'
      ? voiceChargeSubstate({ nav: input.nav, flow: input.flow, nativeAudioAttached: input.nativeAudioAttached === true })
      : null
  const screen = legacyScreenFor(input.screen, voiceSub)
  const styles = buildScreenStyleModel(isCard ? 'CONFIRM' : 'IDLE')
  const focusedRowId = input.rows[input.focusIndex]?.id ?? null
  const confirmDeliveryIdentity = isCard
    ? [
        input.screen,
        text.key ?? 'none',
        focusedRowId ?? 'none',
        staticRegions.status,
        staticRegions.primary,
        staticRegions.footer,
        styles.variant,
      ].join('|')
    : null

  return Object.freeze({
    screen,
    layoutVariant: 'merchant',
    glyphMode: 'ascii',
    regions,
    styles,
    progress: Object.freeze({ kind: null, bucket: null, bar: null, includedInLayout: false }),
    accentPhase: 'static',
    motion: decorated?.motion ?? STATIC_MOTION_STATE,
    confirmDeliveryIdentity,
    combinedText: [regions.status, regions.primary, regions.footer].filter(p => p.length > 0).join('\n'),
    confirmationBlocked: isCard ? cardBlocked || (input.screen === 'CONFIRM_CHARGE' && !sendAvailable) : false,
    confirmationBlockedReason: isCard ? (text.blockedReason ?? (violations[0] ?? null)) : null,
    cadenceHint: voiceSub === 'LISTENING' ? 'transcript' : 'immediate',
    merchantScreen: input.screen,
    lines: Object.freeze(lines),
    rowIds: Object.freeze(input.rows.map(r => r.id)),
    focusIndex: input.focusIndex,
    focusedRowId,
    sendAvailable,
    budgetViolations: Object.freeze(violations),
  }) as MerchantLensViewModel
}
