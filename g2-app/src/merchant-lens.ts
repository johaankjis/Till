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

import type { TillFlowState } from './flow-state'
import {
  auditLensRegion,
  buildScreenStyleModel,
  fitLensLine,
  handleLine,
  normalLine,
  STATIC_MOTION_STATE,
  type LensLine,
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
  evaluateConfirmTerms,
  gramLabel,
  gramNumber,
  historyOrders,
  lensHandle,
  orderRef,
  resolveQueueOrder,
  rosterOverflow,
  type MerchantGateFlags,
  type MerchantNavState,
  type MerchantRow,
  type MerchantScreenId,
} from './merchant-model'
import { formatGram, isValidNanoString } from './money'
import type { FrontendScreen, OrderSnapshot } from './types'

export interface MerchantLensInput {
  readonly screen: MerchantScreenId
  readonly nav: MerchantNavState
  readonly flow: TillFlowState
  readonly rows: readonly MerchantRow[]
  readonly focusIndex: number
  readonly nowMs: number
  readonly gates: MerchantGateFlags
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

function statusWord(order: OrderSnapshot, nowMs: number): string {
  if (order.status === 'pending' || order.status === 'underpaid') {
    const left = secondsLeft(order.expires_at, nowMs)
    if (left === 0) return 'EXPIRED'
  }
  return order.status.toUpperCase()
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

function modeTag(flow: TillFlowState): string {
  if (flow.paymentMode === 'mock') return 'MOCK'
  if (flow.paymentMode === 'testnet-demo') return 'TESTNET'
  return 'MODE?'
}

function legacyScreenFor(screen: MerchantScreenId): FrontendScreen {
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
  const mode = modeTag(flow)
  const watcher = snapshot?.watcher.status ?? 'healthy'

  const statusCandidates =
    alerts > 0
      ? [`[TILL] !${alerts} ALERT | ${open} OPEN`, `[TILL] !${alerts} ALERT`, '[TILL] ! ALERTS']
      : watcher === 'catching_up'
        ? ['[TILL] ! CATCHING UP']
        : watcher === 'error'
          ? ['[TILL] ! WATCHER ERROR']
          : [
              `[TILL] ${mode} | TODAY: ${paidCount} OK`,
              `[TILL] ${mode} | ${paidCount} OK`,
              `[TILL] TODAY: ${paidCount} OK`,
              '[TILL] READY',
            ]

  let primary: LensLine[]
  const underpaid = flow.openOrders.find(o => o.status === 'underpaid')
  if (underpaid) {
    const ref = orderRef(underpaid, flow)
    primary = [
      b.normal('primary[0]', [`! ${ref} UNDERPAID`, '! ORDER UNDERPAID']),
      b.normal('primary[1]', ratioCandidates(underpaid)),
    ]
  } else if (alerts > 0 && snapshot && snapshot.problems.length > 0) {
    const problem = snapshot.problems[0]
    const title = problemTitle(problem.kind)
    primary = [
      b.normal('primary[0]', [`! ${title}`, '! PAYMENT ALERT']),
      b.normal('primary[1]', [
        gramLabel(problem.amount_nano ?? problem.received_nano ?? null),
        `${alerts} alert(s): see companion`,
        'See companion',
      ]),
    ]
  } else if (watcher !== 'healthy') {
    primary = [
      b.normal('primary[0]', ['CHARGES PAUSED']),
      b.normal('primary[1]', [watcher === 'error' ? 'Watcher error' : 'Watcher catching up']),
    ]
  } else if (open > 0) {
    const order = flow.openOrders[0]
    const ref = orderRef(order, flow)
    const left = secondsLeft(order.expires_at, nowMs)
    primary = [
      b.normal('primary[0]', [
        left !== null ? `WAITING ${ref} ${left}s` : null,
        `WAITING ${ref}`,
        `WAITING (${open} OPEN)`,
      ]),
      b.normal('primary[1]', [gramLabel(order.amount_nano), 'Amount: see companion']),
    ]
  } else {
    const lastPaid = flow.recentTerminalOrders.find(o => o.status === 'paid')
    if (lastPaid) {
      const ref = orderRef(lastPaid, flow)
      primary = [
        b.normal('primary[0]', [`READY | LAST ${ref} PAID`, 'READY | LAST SALE PAID']),
        b.normal('primary[1]', [gramLabel(lastPaid.amount_nano), 'Amount: see companion']),
      ]
    } else {
      primary = [b.normal('primary[0]', ['READY']), b.normal('primary[1]', ['No sales yet today'])]
    }
  }
  return { status: [b.normal('status', statusCandidates)], primary, l2Override: null }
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
  let l2: Array<string | null> | null = null
  if (nav.awaitingPrepare || flow.prepareInFlight) {
    l2 = ['Preparing draft...']
  } else if (nav.notice) {
    l2 = [nav.notice, 'Last request refused']
  } else if (flow.connection === 'authenticated' && flow.snapshot?.watcher.status !== 'healthy') {
    l2 = ['Charges paused: watcher']
  } else if (focused === 'prepare' && selectionDiffersFromBackend(input)) {
    l2 = ['Server offers 0.5 GRAM only', capabilityNote(input)]
  }
  return {
    status: [b.normal('status', ['NEW CHARGE | STEP 1 OF 2', 'NEW CHARGE'])],
    primary: [
      selectionHandleOrNote(b, input),
      b.normal('primary[1]', [gramLabel(nav.selection.amountNano), 'Amount: invalid']),
    ],
    l2Override: l2,
  }
}

function buildCustomerSelect(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const roster = customerRoster(input.flow)
  if (roster === null) {
    return {
      status: [b.normal('status', ['SELECT CUSTOMER | SINGLE', 'SELECT CUSTOMER'])],
      primary: [
        b.normal('primary[0]', ['SINGLE CUSTOMER MODE']),
        b.normal('primary[1]', ['Server picks the customer']),
      ],
      l2Override: null,
    }
  }
  if (roster.length === 0) {
    return {
      status: [b.normal('status', ['SELECT CUSTOMER | 0 FOUND', 'SELECT CUSTOMER'])],
      primary: [
        b.normal('primary[0]', ['NO CUSTOMERS JOINED YET']),
        b.normal('primary[1]', ['Join via Till Telegram bot']),
      ],
      l2Override: null,
    }
  }
  const { rows, focusIndex } = input
  const lineFor = (idx: number, prefix: '> ' | '  ', role: string): LensLine => {
    const r = rows[idx]
    if (!r) return normalLine('')
    if (r.id === 'back') return b.normal(role, [`${prefix}[< Back]`])
    if (r.id === 'more') {
      const more = rosterOverflow(input.flow)
      return b.normal(role, [`${prefix}+${more} more: see companion`, `${prefix}More: see companion`])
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
    l2Override: null,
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
  const status = b.normal('status', [tag ? `CONFIRM CHARGE | DFT:${tag}` : null, 'CONFIRM CHARGE'])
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
    l2 = ['No reply: retry same draft', 'Up: [Discard Draft (Safe)]']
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
        b.normal('primary[1]', [alerts > 0 ? `${alerts} alert(s): see companion` : 'All clear', 'Alerts: see companion']),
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
  const secs = left !== null && word !== 'EXPIRED' ? ` ${left}s` : ''
  return {
    status: [
      b.normal('status', [
        `${label} ${idx}/${total} | ${ref}${secs}`,
        `${label} ${idx}/${total} | ${ref}`,
        secs ? `${label} ${idx}/${total} |${secs}` : null,
        `${label} ${idx}/${total}`,
      ]),
    ],
    primary: [b.normal('primary[0]', ratioCandidates(order)), b.handle('primary[1]', order.customer)],
    l2Override: nav.notice ? [nav.notice] : null,
  }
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
  return {
    status: [b.normal('status', [`CANCEL ${ref}?`, 'CANCEL ORDER?'])],
    primary: [
      b.normal('primary[0]', [amount, 'Amount unreadable']),
      handle !== null ? handleLine(handle) : normalLine('Customer unreadable'),
    ],
    l2Override: renderable ? null : ['Cancel via companion only'],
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
  const ref = orderRef(order, input.flow)
  return {
    status: [b.normal('status', [`[OK] PAID | ${ref}`, '[OK] PAID'])],
    primary: [
      b.normal('primary[0]', [gramLabel(order.amount_nano), 'Amount: see companion']),
      b.handle('primary[1]', order.customer),
    ],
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
      primary = [
        b.normal('primary[0]', [
          time ? `${ref} ${word} ${time}` : null,
          `${ref} ${word}`,
          time ? `${word} ${time}` : null,
          word,
        ]),
        b.normal('primary[1]', [gramLabel(order.amount_nano), 'Amount: see companion']),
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
  if (detail.audit === 'unavailable' || detail.reconciliation === null) return ['Audit: see companion']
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
    return {
      status: [
        b.normal('status', [
          `ORDER ${ref} | ${word} P1/2`,
          `${ref} ${word} P1/2`,
          `ORDER ${word} P1/2`,
          'ORDER P1/2',
        ]),
      ],
      primary: [b.normal('primary[0]', ratioCandidates(order)), b.handle('primary[1]', order.customer)],
      l2Override: null,
    }
  }
  const terminalTime = historyWhen(order.terminal_at ?? order.paid_at ?? order.cancelled_at, input.flow)
  const expiresTime = historyWhen(order.expires_at, input.flow)
  const createdTime = historyWhen(order.created_at, input.flow)
  const when =
    word === 'PENDING' || word === 'UNDERPAID'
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
    l2Override: null,
  }
}

function buildSettings(b: LineBuilder, input: MerchantLensInput): ScreenText {
  const { flow, nav, gates } = input
  if (nav.settingsPage === 2) {
    return {
      status: [b.normal('status', ['DEVICE & GATES | P2/2'])],
      primary: [
        b.normal('primary[0]', ['SDK 0.0.16 | 576x288 MONO']),
        b.normal('primary[1]', [
          `LP:${gates.longPress ? 'ON' : 'OFF'} MENU:${gates.menu ? 'ON' : 'OFF'} MIC:GATED`,
        ]),
      ],
      l2Override: null,
    }
  }
  const watcher = flow.snapshot?.watcher.status ?? 'healthy'
  const watcherWord = watcher === 'healthy' ? 'HEALTHY' : watcher === 'catching_up' ? 'LAGGING' : 'ERROR'
  return {
    status: [
      b.normal('status', [
        watcher === 'healthy'
          ? 'SYSTEM STATUS | P1/2'
          : watcher === 'catching_up'
            ? '! WATCHER CATCHING UP | P1/2'
            : '! WATCHER ERROR | P1/2',
        'SYSTEM STATUS',
      ]),
    ],
    primary: [
      b.normal('primary[0]', [`PAIRED | WATCHER: ${watcherWord}`]),
      b.normal('primary[1]', [
        watcher === 'healthy' ? 'Session active' : 'Charges paused until ready',
      ]),
    ],
    l2Override: null,
  }
}

function buildVoice(b: LineBuilder): ScreenText {
  return {
    status: [b.normal('status', ['VOICE SHORTCUT | MIC: GATED'])],
    primary: [
      b.normal('primary[0]', ['LIVE MIC GATED OFF']),
      b.normal('primary[1]', ['Use [+ New Charge] presets']),
    ],
    l2Override: null,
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
    case 'VOICE_SHORTCUT':
      return buildVoice(b)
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

/** Pure merchant state -> three-region view model (shared by native + companion). */
export function buildMerchantLensView(input: MerchantLensInput): MerchantLensViewModel {
  const b = new LineBuilder()
  const text = buildScreenText(b, input)
  const clamp = CLAMPED_FOCUS_SCREENS.has(input.screen)
  const footer =
    customFooter(b, input) ?? footerLines(b, input.rows, input.focusIndex, clamp, text.l2Override)

  const lines = { status: text.status, primary: text.primary, footer }
  const violations = [
    ...b.violations,
    ...auditLensRegion('status', lines.status),
    ...auditLensRegion('primary', lines.primary),
    ...auditLensRegion('footer', lines.footer),
  ]

  const isCard = CARD_SCREENS.has(input.screen)
  // Zero-truncation rule: any budget violation on a confirm card removes the action.
  const cardBlocked = isCard && (text.blocked === true || violations.length > 0)
  const sendAvailable = input.screen === 'CONFIRM_CHARGE' && text.sendAvailable === true && violations.length === 0

  const regions = Object.freeze({
    status: joinLines(lines.status),
    primary: joinLines(lines.primary),
    footer: joinLines(lines.footer),
  })
  const screen = legacyScreenFor(input.screen)
  const styles = buildScreenStyleModel(isCard ? 'CONFIRM' : 'IDLE')
  const focusedRowId = input.rows[input.focusIndex]?.id ?? null
  const confirmDeliveryIdentity = isCard
    ? [
        input.screen,
        text.key ?? 'none',
        focusedRowId ?? 'none',
        regions.status,
        regions.primary,
        regions.footer,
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
    motion: STATIC_MOTION_STATE,
    confirmDeliveryIdentity,
    combinedText: [regions.status, regions.primary, regions.footer].filter(p => p.length > 0).join('\n'),
    confirmationBlocked: isCard ? cardBlocked || (input.screen === 'CONFIRM_CHARGE' && !sendAvailable) : false,
    confirmationBlockedReason: isCard ? (text.blockedReason ?? (violations[0] ?? null)) : null,
    cadenceHint: 'immediate',
    merchantScreen: input.screen,
    lines: Object.freeze(lines),
    rowIds: Object.freeze(input.rows.map(r => r.id)),
    focusIndex: input.focusIndex,
    focusedRowId,
    sendAvailable,
    budgetViolations: Object.freeze(violations),
  }) as MerchantLensViewModel
}
