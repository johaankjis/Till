/**
 * Pure state-to-view-model formatter for the Till Even G2 576x288 three-region lens UI.
 *
 * Shared by:
 * - Native SDK 0.0.16 renderer (`src/sdk-bridge.ts`)
 * - Browser companion mirror and explicitly labelled `?preview=1` mock lens (`src/main.ts`)
 *
 * Design & safety invariants (`docs/23-glasses-design-system.md`, `docs/24-milestone-5a-handoff.md`):
 * - Three non-overlapping static regions inside 576x288:
 *   1. status  (containerID=1): x24 y24  w528 h40, isEventCapture=0
 *   2. primary (containerID=2): x24 y94  w528 h64, isEventCapture=1 (single input capture)
 *   3. footer  (containerID=3): x24 y194 w528 h60, isEventCapture=0
 * - Pure printable ASCII default (`|`, `->`, `...`, `PAID`, `*` only for live capturing mic).
 * - Exact BigInt/decimal-string nano formatting only; never round or ellipsize confirmable amounts.
 * - Explicit multi-line safe layout variants for long exact amounts, long customer handles,
 *   collision-extended/full order codes, and long daily totals.
 * - Never silently shorten or enable confirmation for an ambiguous/unrenderable customer identity.
 * - Never claim a remainder request was sent unless authoritatively confirmed.
 * - Never render pairing codes, session tokens, or wallet addresses on the lens.
 */

import { displayRefForCode, toAsciiSafe } from './codes'
import { formatGram, isPositiveNano, isValidNanoString } from './money'
import type {
  ChargeInputMode,
  ConfirmDraftMessage,
  FrontendScreen,
  OrderSnapshot,
  PaymentModeKind,
  ResolvedProblem,
  SnapshotMessage,
  VoicePhase,
} from './types'

export const LENS_CANVAS = Object.freeze({
  width: 576,
  height: 288,
  insetX: 24,
  contentWidth: 528,
  bottomClearance: 34,
})

/** Firmware & simulator text container payload cap in UTF-8 bytes (`FINDINGS.md`). */
export const LENS_TEXT_MAX_BYTES = 999

/** Normal single-line target width for glanceable G2 text (`docs/07-glasses-ui.md`). */
export const LENS_SINGLE_LINE_BUDGET = 28

/**
 * Maximum unambiguous single-line handle width inside 528px (`@` + 32-char Telegram max = 33 chars).
 * Keeps valid Telegram usernames complete without truncation on stacked layouts.
 */
export const LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS = 34

export type LensRegionRole = 'status' | 'primary' | 'footer'

export interface LensRegionSpec {
  readonly role: LensRegionRole
  readonly containerID: number
  readonly containerName: string
  readonly xPosition: number
  readonly yPosition: number
  readonly width: number
  readonly height: number
  readonly isEventCapture: 0 | 1
  readonly maxLines: number
}

export const LENS_REGIONS: readonly LensRegionSpec[] = Object.freeze([
  Object.freeze({
    role: 'status',
    containerID: 1,
    containerName: 'status',
    xPosition: 24,
    yPosition: 24,
    width: 528,
    height: 40,
    isEventCapture: 0,
    maxLines: 1,
  }),
  Object.freeze({
    role: 'primary',
    containerID: 2,
    containerName: 'primary',
    xPosition: 24,
    yPosition: 94,
    width: 528,
    height: 64,
    isEventCapture: 1,
    maxLines: 2,
  }),
  Object.freeze({
    role: 'footer',
    containerID: 3,
    containerName: 'footer',
    xPosition: 24,
    yPosition: 194,
    width: 528,
    height: 60,
    isEventCapture: 0,
    maxLines: 2,
  }),
])

export const LENS_CAPTURE_REGION: LensRegionSpec = LENS_REGIONS[1]

export interface LensRegionContent {
  readonly status: string
  readonly primary: string
  readonly footer: string
}

export type LensLayoutVariant =
  | 'idle-standard'
  | 'idle-long-total'
  | 'listening-starting'
  | 'listening-active'
  | 'listening-processing'
  | 'confirm-standard'
  | 'confirm-stacked'
  | 'confirm-ambiguous-identity'
  | 'waiting-standard'
  | 'waiting-stacked'
  | 'waiting-underpaid'
  | 'waiting-expired'
  | 'problem-underpaid'
  | 'problem-underpaid-stacked'
  | 'problem-attention'
  | 'problem-watcher'
  | 'problem-error'
  | 'paid-celebration'
  | 'paid-celebration-extra'
  | 'paid-settled'
  | 'paid-settled-extra'
  | 'offline-unpaired'
  | 'offline-reconnecting'
  | 'offline-catching-up'
  | 'offline-error'

export interface LensViewModel {
  readonly screen: FrontendScreen
  readonly layoutVariant: LensLayoutVariant
  readonly glyphMode: 'ascii'
  readonly regions: LensRegionContent
  readonly combinedText: string
  readonly confirmationBlocked: boolean
  readonly confirmationBlockedReason: string | null
  readonly cadenceHint: 'immediate' | 'transcript' | 'countdown'
}

export interface LensVoiceInput {
  readonly phase: VoicePhase
  readonly requestedSimulation: boolean
  readonly simulation: boolean
  readonly transcriptText: string
  readonly isFinalTranscript: boolean
  readonly nativeMicActive: boolean
}

export interface LensPaidViewInput {
  readonly order: OrderSnapshot
  readonly isCelebration: boolean
}

export type LensConnectionKind =
  | 'unpaired'
  | 'connecting'
  | 'authenticating'
  | 'authenticated'
  | 'offline'
  | 'auth_error'
  | 'origin_error'

export interface LensViewStateInput {
  readonly screen: FrontendScreen
  readonly connection: LensConnectionKind
  readonly paymentMode: PaymentModeKind
  readonly snapshot: SnapshotMessage | null
  readonly openOrders: readonly OrderSnapshot[]
  readonly displayRefs: ReadonlyMap<string, string>
  readonly selectedOrderCode: string | null
  readonly draft: ConfirmDraftMessage | null
  readonly prepareInFlight: boolean
  readonly confirmInFlight: boolean
  readonly confirmTimedOut: boolean
  readonly confirmAttempts: number
  readonly inputMode: ChargeInputMode
  readonly voice: LensVoiceInput | null
  readonly paidView: LensPaidViewInput | null
  readonly activeProblems: readonly ResolvedProblem[]
  readonly selectedProblemKey: string | null
}

export interface CustomerIdentityValidation {
  readonly valid: boolean
  readonly handle: string
  readonly reason: string | null
}

export interface CountdownFormatResult {
  readonly text: string
  readonly expired: boolean
  readonly remainingSeconds: number | null
}

const PRINTABLE_ASCII_NO_SPACE_RE = /^[\x21-\x7e]+$/
const DEFAULT_SHORT_REF_LEN = 9 // "...XXXXXX"

export function modeBadgeLabel(paymentMode: PaymentModeKind): string {
  if (paymentMode === 'mock') return 'MOCK'
  if (paymentMode === 'testnet-demo') return 'TESTNET'
  return 'MODE?'
}

export function pluralSales(count: number): string {
  return count === 1 ? '1 sale' : `${count} sales`
}

function safeFormatNano(nano: string | null | undefined, asset = 'GRAM'): string | null {
  if (!nano || !isValidNanoString(nano)) return null
  return formatGram(nano, { includeAsset: true, asset })
}

function safeFormatNanoNumber(nano: string | null | undefined): string | null {
  if (!nano || !isValidNanoString(nano)) return null
  return formatGram(nano)
}

function normalizeAsciiSingleLine(text: string): string {
  return toAsciiSafe(text).replace(/\s+/g, ' ').trim()
}

function truncateAscii(text: string, maxChars: number): string {
  const clean = normalizeAsciiSingleLine(text)
  if (clean.length <= maxChars) return clean
  if (maxChars <= 3) return clean.slice(0, maxChars)
  return `${clean.slice(0, maxChars - 3)}...`
}

function wrapTwoLines(text: string, maxCharsPerLine = LENS_SINGLE_LINE_BUDGET): string {
  const clean = normalizeAsciiSingleLine(text)
  if (clean.length <= maxCharsPerLine) return clean

  // Prefer word boundary near maxCharsPerLine.
  const slice = clean.slice(0, maxCharsPerLine + 1)
  const breakIdx = slice.lastIndexOf(' ')
  let line1: string
  let rest: string
  if (breakIdx > Math.floor(maxCharsPerLine * 0.4)) {
    line1 = clean.slice(0, breakIdx).trim()
    rest = clean.slice(breakIdx + 1).trim()
  } else {
    line1 = clean.slice(0, maxCharsPerLine)
    rest = clean.slice(maxCharsPerLine).trim()
  }
  const line2 = truncateAscii(rest, maxCharsPerLine)
  return line2.length > 0 ? `${line1}\n${line2}` : line1
}

function formatBoundedTranscript(rawTranscript: string): string {
  const clean = normalizeAsciiSingleLine(rawTranscript)
  if (clean.length === 0) return ''
  // Keep latest readable excerpt when transcript grows past two lines (~52 chars).
  const maxExcerpt = 50
  const excerpt =
    clean.length > maxExcerpt ? `...${clean.slice(clean.length - (maxExcerpt - 3)).trimStart()}` : clean
  return wrapTwoLines(`"${excerpt}"`, LENS_SINGLE_LINE_BUDGET)
}

/**
 * Validates whether a confirmable customer identity can be rendered unambiguously in pure ASCII
 * inside the primary confirmation region without silent truncation or lossy glyph replacement.
 */
export function validateConfirmCustomerIdentity(customer: string): CustomerIdentityValidation {
  const trimmed = customer.trim().replace(/^@+/, '')
  if (trimmed.length === 0) {
    return {
      valid: false,
      handle: '',
      reason: 'Customer identity is missing',
    }
  }
  if (!PRINTABLE_ASCII_NO_SPACE_RE.test(trimmed)) {
    return {
      valid: false,
      handle: `@${toAsciiSafe(trimmed)}`,
      reason: 'Customer identity contains characters that cannot render unambiguously in ASCII',
    }
  }
  const handle = `@${trimmed}`
  if (handle.length > LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS) {
    return {
      valid: false,
      handle,
      reason: `Customer identity (${handle.length} chars) exceeds unambiguous lens width`,
    }
  }
  return {
    valid: true,
    handle,
    reason: null,
  }
}

/**
 * Computes backend-authoritative countdown clamped at 0.
 * Zero remaining seconds is marked `expired: true` so expired invoices are never presented as payable.
 */
export function formatCountdownText(
  expiresAtIso: string,
  referenceNowMs: number,
): CountdownFormatResult {
  const expiresMs = Date.parse(expiresAtIso)
  if (!Number.isFinite(expiresMs)) {
    return { text: 'Active', expired: false, remainingSeconds: null }
  }
  const remainingSeconds = Math.max(0, Math.ceil((expiresMs - referenceNowMs) / 1000))
  if (remainingSeconds === 0) {
    return { text: 'Expired', expired: true, remainingSeconds: 0 }
  }
  const mins = Math.floor(remainingSeconds / 60)
  const secs = remainingSeconds % 60
  return {
    text: `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')} left`,
    expired: false,
    remainingSeconds,
  }
}

export function sanitizeLensRegionText(text: string): string {
  const ascii = toAsciiSafe(text)
    .split('\n')
    .map(line => line.replace(/\s+$/g, ''))
    .join('\n')
    .trim()

  const encoder = new TextEncoder()
  if (encoder.encode(ascii).byteLength < LENS_TEXT_MAX_BYTES) {
    return ascii
  }
  // ASCII is 1 byte per char; stay safely under the 999-byte firmware limit.
  return ascii.slice(0, LENS_TEXT_MAX_BYTES - 4) + '...'
}

function buildViewModel(params: {
  screen: FrontendScreen
  layoutVariant: LensLayoutVariant
  status: string
  primary: string
  footer: string
  confirmationBlocked?: boolean
  confirmationBlockedReason?: string | null
  cadenceHint?: 'immediate' | 'transcript' | 'countdown'
}): LensViewModel {
  const status = sanitizeLensRegionText(params.status)
  const primary = sanitizeLensRegionText(params.primary)
  const footer = sanitizeLensRegionText(params.footer)
  const regions: LensRegionContent = Object.freeze({ status, primary, footer })
  const combinedText = [status, primary, footer].filter(part => part.length > 0).join('\n')

  return Object.freeze({
    screen: params.screen,
    layoutVariant: params.layoutVariant,
    glyphMode: 'ascii',
    regions,
    combinedText,
    confirmationBlocked: params.confirmationBlocked === true,
    confirmationBlockedReason: params.confirmationBlockedReason ?? null,
    cadenceHint: params.cadenceHint ?? 'immediate',
  })
}

function formatCustomerDisplayHandle(customer: string | null): string | null {
  if (!customer) return null
  const clean = normalizeAsciiSingleLine(customer.replace(/^@+/, ''))
  if (clean.length === 0) return null
  const handle = `@${clean}`
  return handle.length <= LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS
    ? handle
    : truncateAscii(handle, LENS_SINGLE_LINE_BUDGET)
}

function formatRefFooter(ref: string | null, suffix: string): string {
  const safeRef = ref ? toAsciiSafe(ref).trim() : null
  if (!safeRef) return suffix
  const combined = `${safeRef} | ${suffix}`
  // Never truncate a collision-extended or full order code ambiguously.
  if (combined.length <= LENS_SINGLE_LINE_BUDGET) {
    return combined
  }
  return `${safeRef}\n${suffix}`
}

function buildOfflineView(state: LensViewStateInput): LensViewModel {
  const { connection, snapshot, openOrders } = state
  if (connection === 'unpaired') {
    return buildViewModel({
      screen: 'OFFLINE',
      layoutVariant: 'offline-unpaired',
      status: 'Till | OFFLINE',
      primary: 'Pair in companion',
      footer: 'Waiting for session',
    })
  }
  if (connection === 'auth_error') {
    return buildViewModel({
      screen: 'OFFLINE',
      layoutVariant: 'offline-error',
      status: 'Till | OFFLINE',
      primary: 'Session expired',
      footer: 'Re-pair in companion',
    })
  }
  if (connection === 'origin_error') {
    return buildViewModel({
      screen: 'OFFLINE',
      layoutVariant: 'offline-error',
      status: 'Till | OFFLINE',
      primary: 'Origin blocked (4403)',
      footer: 'Check backend allowlist',
    })
  }
  if (connection === 'connecting') {
    return buildViewModel({
      screen: 'OFFLINE',
      layoutVariant: 'offline-reconnecting',
      status: 'Till | OFFLINE',
      primary: 'Connecting...',
      footer: 'New charges paused',
    })
  }
  if (connection === 'authenticating') {
    return buildViewModel({
      screen: 'OFFLINE',
      layoutVariant: 'offline-reconnecting',
      status: 'Till | OFFLINE',
      primary: 'Authenticating...',
      footer: 'New charges paused',
    })
  }
  if (connection === 'authenticated' && snapshot?.watcher.status === 'catching_up') {
    const totalExact = formatGram(snapshot.today.total_nano, { includeAsset: true })
    const staleSummary = `Stale: ${pluralSales(snapshot.today.count)} | ${totalExact}`
    const footer =
      staleSummary.length <= LENS_SINGLE_LINE_BUDGET
        ? `New charges paused\n${staleSummary}`
        : `New charges paused\nStale: ${totalExact}`
    return buildViewModel({
      screen: 'OFFLINE',
      layoutVariant: 'offline-catching-up',
      status: 'Till | CATCHING UP',
      primary: 'Catching up...',
      footer,
    })
  }

  let footer = 'Reconnecting...'
  if (snapshot) {
    if (openOrders.length > 0) {
      footer = `Reconnecting...\nStale: ${openOrders.length} open`
    } else {
      const totalExact = formatGram(snapshot.today.total_nano, { includeAsset: true })
      const staleLine = `Stale: ${pluralSales(snapshot.today.count)} | ${totalExact}`
      footer =
        staleLine.length <= LENS_SINGLE_LINE_BUDGET
          ? `Reconnecting...\n${staleLine}`
          : `Reconnecting...\nStale: ${totalExact}`
    }
  }
  return buildViewModel({
    screen: 'OFFLINE',
    layoutVariant: 'offline-reconnecting',
    status: 'Till | OFFLINE',
    primary: 'Connection lost',
    footer,
  })
}

function buildListeningView(state: LensViewStateInput, voice: LensVoiceInput): LensViewModel {
  const mode = modeBadgeLabel(state.paymentMode)

  if (voice.phase === 'starting') {
    return buildViewModel({
      screen: 'LISTENING',
      layoutVariant: 'listening-starting',
      status: voice.requestedSimulation ? `Sim voice | ${mode}` : `Starting mic | ${mode}`,
      primary: voice.requestedSimulation ? 'Starting sim voice...' : 'Starting microphone...',
      footer: 'Wait for ready',
      cadenceHint: 'immediate',
    })
  }

  if (voice.phase === 'stopping' || voice.phase === 'processing') {
    const transcript = formatBoundedTranscript(voice.transcriptText)
    return buildViewModel({
      screen: 'LISTENING',
      layoutVariant: 'listening-processing',
      status: voice.simulation ? `Sim voice | ${mode}` : `Processing | ${mode}`,
      primary: transcript || 'Processing...',
      footer: transcript ? 'Processing...' : 'Please wait',
      cadenceHint: 'immediate',
    })
  }

  // Active listening phase. Never display live mic-active indicator `*` when simulated or inactive.
  const status = voice.simulation
    ? `Sim voice | ${mode}`
    : voice.nativeMicActive
      ? `* Listening | ${mode}`
      : `Listening | ${mode}`
  const transcript = formatBoundedTranscript(voice.transcriptText)
  const primary = transcript || (voice.simulation ? 'Sim voice ready' : 'Speak charge...')
  const cadenceHint: 'immediate' | 'transcript' =
    voice.transcriptText.length > 0 && !voice.isFinalTranscript ? 'transcript' : 'immediate'

  return buildViewModel({
    screen: 'LISTENING',
    layoutVariant: 'listening-active',
    status,
    primary,
    footer: 'Tap to stop',
    cadenceHint,
  })
}

function buildConfirmView(state: LensViewStateInput, draft: ConfirmDraftMessage): LensViewModel {
  const mode = modeBadgeLabel(state.paymentMode)
  const amountLabel =
    safeFormatNano(draft.amount_nano, draft.asset) ?? `${draft.amount_nano} ${draft.asset}`
  const identity = validateConfirmCustomerIdentity(draft.customer)

  if (!identity.valid) {
    return buildViewModel({
      screen: 'CONFIRM',
      layoutVariant: 'confirm-ambiguous-identity',
      status: `Check phone | ${mode}`,
      primary: `${amountLabel}\nCheck customer on phone`,
      footer: 'Confirm blocked | Use phone',
      confirmationBlocked: true,
      confirmationBlockedReason: identity.reason,
      cadenceHint: 'immediate',
    })
  }

  const singleLinePrimary = `${amountLabel} -> ${identity.handle}`
  const isStacked = singleLinePrimary.length > LENS_SINGLE_LINE_BUDGET
  let primary: string
  if (!isStacked) {
    primary = singleLinePrimary
  } else {
    const arrowCustomer = `-> ${identity.handle}`
    primary =
      arrowCustomer.length <= LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS
        ? `${amountLabel}\n${arrowCustomer}`
        : `${amountLabel}\n${identity.handle}`
  }

  const actionText = state.confirmInFlight
    ? state.confirmTimedOut
      ? 'Tap to retry send'
      : 'Sending...'
    : state.confirmTimedOut || state.confirmAttempts > 0
      ? 'Tap to retry send'
      : 'Tap to send'

  const voiceTag =
    draft.simulation === true
      ? 'Sim voice'
      : draft.simulation === false
        ? 'Live voice'
        : null

  let footer = actionText
  if (voiceTag) {
    const combinedFooter = `${actionText} | ${voiceTag}`
    footer =
      combinedFooter.length <= LENS_SINGLE_LINE_BUDGET
        ? combinedFooter
        : `${actionText}\n${voiceTag}`
  }

  return buildViewModel({
    screen: 'CONFIRM',
    layoutVariant: isStacked ? 'confirm-stacked' : 'confirm-standard',
    status: `Confirm | ${mode}`,
    primary,
    footer,
    confirmationBlocked: false,
    confirmationBlockedReason: null,
    cadenceHint: 'immediate',
  })
}

function buildPaidView(state: LensViewStateInput, paidView: LensPaidViewInput): LensViewModel {
  const mode = modeBadgeLabel(state.paymentMode)
  const order = paidView.order
  const ref = displayRefForCode(order.code, state.displayRefs, order.display_ref) ?? order.code
  const amountLabel = safeFormatNano(order.amount_nano) ?? `${order.amount_nano} nano`
  const customerHandle = formatCustomerDisplayHandle(order.customer) ?? '@customer'
  const hasExtra = isValidNanoString(order.extra_nano) && isPositiveNano(order.extra_nano)
  const extraLabel = hasExtra
    ? `Extra ${formatGram(order.extra_nano, { includeAsset: true })}`
    : null

  const combinedPrimary = `${amountLabel} | ${customerHandle}`
  const primary =
    combinedPrimary.length <= LENS_SINGLE_LINE_BUDGET
      ? combinedPrimary
      : `${amountLabel}\n${customerHandle}`

  if (paidView.isCelebration) {
    return buildViewModel({
      screen: 'PAID',
      layoutVariant: hasExtra ? 'paid-celebration-extra' : 'paid-celebration',
      status: `PAID | ${mode}`,
      primary,
      footer: extraLabel ?? 'Sale complete',
      cadenceHint: 'immediate',
    })
  }

  // Static settled reconnect view (never replays celebration; clearly actionable to dismiss).
  const footer = extraLabel
    ? `${extraLabel}\nAlready paid | Tap: ok`
    : formatRefFooter(ref, 'Already paid | Tap: ok')

  return buildViewModel({
    screen: 'PAID',
    layoutVariant: hasExtra ? 'paid-settled-extra' : 'paid-settled',
    status: `PAID settled | ${mode}`,
    primary,
    footer,
    cadenceHint: 'immediate',
  })
}

function buildUnderpaidShortageView(params: {
  mode: string
  remainingNano: string | null
  receivedNano: string | null
  amountNano: string | null
  customer: string | null
  displayRef: string | null
  moreCount: number
}): LensViewModel {
  const { mode, remainingNano, receivedNano, amountNano, customer, displayRef, moreCount } = params
  const status =
    moreCount > 0 ? `Short (+${moreCount} more) | ${mode}` : `Payment short | ${mode}`

  const remainingLabel = safeFormatNano(remainingNano)
  let primary: string
  let stacked = false
  if (remainingLabel) {
    const single = `${remainingLabel} remaining`
    if (single.length <= LENS_SINGLE_LINE_BUDGET) {
      primary = single
    } else {
      primary = `${remainingLabel}\nremaining`
      stacked = true
    }
  } else {
    primary = 'Payment short'
  }

  const handle = formatCustomerDisplayHandle(customer)
  const paidNum = safeFormatNanoNumber(receivedNano)
  const totalNum = safeFormatNanoNumber(amountNano)
  const paidRatio =
    paidNum !== null && totalNum !== null ? `${paidNum} / ${totalNum} paid` : null
  const compactPaidRatio =
    paidNum !== null && totalNum !== null ? `${paidNum}/${totalNum} paid` : null

  const refIsCollisionExtended =
    displayRef !== null && toAsciiSafe(displayRef).trim().length > DEFAULT_SHORT_REF_LEN

  let footer: string
  if (handle && paidRatio) {
    const oneLine = `${handle} | ${paidRatio}`
    if (!refIsCollisionExtended && oneLine.length <= LENS_SINGLE_LINE_BUDGET) {
      footer = oneLine
    } else {
      stacked = true
      const line1 =
        refIsCollisionExtended && displayRef
          ? `${handle} | ${toAsciiSafe(displayRef).trim()}`.length <= LENS_SINGLE_LINE_BUDGET
            ? `${handle} | ${toAsciiSafe(displayRef).trim()}`
            : toAsciiSafe(displayRef).trim()
          : handle
      const line2 =
        paidRatio.length <= LENS_SINGLE_LINE_BUDGET
          ? paidRatio
          : (compactPaidRatio ?? paidRatio)
      footer = `${line1}\n${line2}`
    }
  } else if (paidRatio) {
    footer = displayRef ? formatRefFooter(displayRef, paidRatio) : paidRatio
  } else if (handle && displayRef) {
    footer = formatRefFooter(displayRef, handle)
  } else {
    footer = displayRef ? formatRefFooter(displayRef, 'Check phone') : 'Check phone'
  }

  return buildViewModel({
    screen: 'PROBLEM',
    layoutVariant: stacked ? 'problem-underpaid-stacked' : 'problem-underpaid',
    status,
    primary,
    footer,
    cadenceHint: 'immediate',
  })
}

function buildProblemView(state: LensViewStateInput, referenceNowMs: number): LensViewModel {
  const mode = modeBadgeLabel(state.paymentMode)
  const activeProblems = state.activeProblems
  const selected =
    activeProblems.find(p => p.key === state.selectedProblemKey) ?? activeProblems[0]
  const moreCount = Math.max(0, activeProblems.length - 1)
  const attentionStatus =
    moreCount > 0 ? `Attention (+${moreCount} more) | ${mode}` : `Attention | ${mode}`

  if (selected.kind === 'underpaid') {
    const matchingOrder = selected.fullCode
      ? state.openOrders.find(o => o.code === selected.fullCode)
      : undefined
    if (matchingOrder && formatCountdownText(matchingOrder.expires_at, referenceNowMs).expired) {
      return buildViewModel({
        screen: 'PROBLEM',
        layoutVariant: 'problem-attention',
        status: `Attention | ${mode}`,
        primary: 'Order expired',
        footer: formatRefFooter(selected.displayRef, 'Check phone'),
      })
    }
    return buildUnderpaidShortageView({
      mode,
      remainingNano: selected.remainingNano ?? matchingOrder?.remaining_nano ?? null,
      receivedNano: selected.receivedNano ?? matchingOrder?.received_nano ?? null,
      amountNano: selected.amountNano ?? matchingOrder?.amount_nano ?? null,
      customer: selected.customer ?? matchingOrder?.customer ?? null,
      displayRef: selected.displayRef,
      moreCount,
    })
  }

  if (selected.kind === 'watcher_error') {
    return buildViewModel({
      screen: 'PROBLEM',
      layoutVariant: 'problem-watcher',
      status: attentionStatus,
      primary: 'Watcher error',
      footer: 'New charges paused',
      cadenceHint: 'immediate',
    })
  }

  if (selected.kind === 'voice_error') {
    const status =
      moreCount > 0 ? `Voice error (+${moreCount}) | ${mode}` : `Voice error | ${mode}`
    return buildViewModel({
      screen: 'PROBLEM',
      layoutVariant: 'problem-error',
      status,
      primary: wrapTwoLines(selected.message ?? 'Repeat charge', LENS_SINGLE_LINE_BUDGET),
      footer: 'Tap to dismiss',
      cadenceHint: 'immediate',
    })
  }

  if (selected.kind === 'server_error') {
    return buildViewModel({
      screen: 'PROBLEM',
      layoutVariant: 'problem-error',
      status: attentionStatus,
      primary: wrapTwoLines(selected.message ?? 'Request failed', LENS_SINGLE_LINE_BUDGET),
      footer: 'Tap to dismiss',
      cadenceHint: 'immediate',
    })
  }

  if (selected.kind === 'delivery_error') {
    return buildViewModel({
      screen: 'PROBLEM',
      layoutVariant: 'problem-attention',
      status: attentionStatus,
      primary: 'Telegram delivery error',
      footer: formatRefFooter(selected.displayRef, 'Check phone'),
      cadenceHint: 'immediate',
    })
  }

  if (selected.kind === 'partial_closed') {
    const received = safeFormatNano(selected.receivedNano ?? selected.amountNano)
    const primary = received ? `Closed partial\n${received} received` : 'Closed partial'
    return buildViewModel({
      screen: 'PROBLEM',
      layoutVariant: 'problem-attention',
      status: attentionStatus,
      primary,
      footer: formatRefFooter(selected.displayRef, 'Check phone'),
      cadenceHint: 'immediate',
    })
  }

  const amountLabel = safeFormatNano(selected.amountNano)
  let primaryTitle: string
  switch (selected.kind) {
    case 'late':
      primaryTitle = 'Late payment'
      break
    case 'after_paid':
      primaryTitle = 'Payment after paid'
      break
    case 'expired':
      primaryTitle = 'Order expired'
      break
    case 'cancelled':
      primaryTitle = 'Order cancelled'
      break
    case 'unknown_code':
    case 'invalid_comment':
    case 'predates_order':
      primaryTitle = 'Unmatched payment'
      break
    default:
      primaryTitle = truncateAscii(selected.kind.replace(/_/g, ' '), LENS_SINGLE_LINE_BUDGET)
      break
  }

  const primary = amountLabel
    ? `${primaryTitle} | ${amountLabel}`.length <= LENS_SINGLE_LINE_BUDGET
      ? `${primaryTitle} | ${amountLabel}`
      : `${primaryTitle}\n${amountLabel}`
    : primaryTitle

  return buildViewModel({
    screen: 'PROBLEM',
    layoutVariant: 'problem-attention',
    status: attentionStatus,
    primary,
    footer: formatRefFooter(selected.displayRef, 'Check phone'),
    cadenceHint: 'immediate',
  })
}

function buildWaitingView(state: LensViewStateInput, referenceNowMs: number): LensViewModel {
  const mode = modeBadgeLabel(state.paymentMode)
  const selected =
    state.openOrders.find(order => order.code === state.selectedOrderCode) ?? state.openOrders[0]
  const ref =
    displayRefForCode(selected.code, state.displayRefs, selected.display_ref) ?? selected.code
  const moreCount = Math.max(0, state.openOrders.length - 1)
  const countdown = formatCountdownText(selected.expires_at, referenceNowMs)

  // If the selected order is underpaid (e.g. after locally dismissing the PROBLEM overlay),
  // keep remaining & paid amounts clearly visible without claiming a remainder request was sent.
  if (selected.status === 'underpaid' && !countdown.expired) {
    const status =
      moreCount > 0 ? `Short (+${moreCount} more) | ${mode}` : `Payment short | ${mode}`
    const remLabel = safeFormatNano(selected.remaining_nano) ?? '?'
    const singlePrimary = `${remLabel} remaining`
    const primary =
      singlePrimary.length <= LENS_SINGLE_LINE_BUDGET ? singlePrimary : `${remLabel}\nremaining`
    const handle = formatCustomerDisplayHandle(selected.customer) ?? '@customer'
    const paidNum = safeFormatNanoNumber(selected.received_nano) ?? '?'
    const totalNum = safeFormatNanoNumber(selected.amount_nano) ?? '?'
    const paidSummary = `${handle} | ${paidNum}/${totalNum} paid`
    const line1 =
      paidSummary.length <= LENS_SINGLE_LINE_BUDGET
        ? paidSummary
        : `${paidNum}/${totalNum} paid`
    const timingRef = `${countdown.text} | ${ref}`
    const line2 = timingRef.length <= LENS_SINGLE_LINE_BUDGET ? timingRef : ref
    return buildViewModel({
      screen: 'WAITING',
      layoutVariant: countdown.expired ? 'waiting-expired' : 'waiting-underpaid',
      status,
      primary,
      footer: `${line1}\n${line2}`,
      cadenceHint: 'countdown',
    })
  }

  const amountLabel = safeFormatNano(selected.amount_nano) ?? '?'
  const customerHandle = formatCustomerDisplayHandle(selected.customer) ?? '@customer'
  const singlePrimary = `${amountLabel} | ${customerHandle}`
  const isStacked = singlePrimary.length > LENS_SINGLE_LINE_BUDGET
  const primary = isStacked ? `${amountLabel}\n${customerHandle}` : singlePrimary

  const status = countdown.expired
    ? `Order expired | ${mode}`
    : moreCount > 0
      ? `Waiting (+${moreCount} more) | ${mode}`
      : `Waiting | ${mode}`

  let footer: string
  if (countdown.expired) {
    footer = formatRefFooter(ref, 'Expired | Check phone')
  } else {
    const singleFooter = `${countdown.text} | ${ref}`
    if (singleFooter.length <= LENS_SINGLE_LINE_BUDGET) {
      footer = singleFooter
    } else {
      // Preserve full collision-safe ref intact on its own line (never ambiguously truncated).
      footer = `${countdown.text}\n${ref}`
    }
  }

  return buildViewModel({
    screen: 'WAITING',
    layoutVariant: countdown.expired
      ? 'waiting-expired'
      : isStacked
        ? 'waiting-stacked'
        : 'waiting-standard',
    status,
    primary,
    footer,
    cadenceHint: 'countdown',
  })
}

function buildIdleView(state: LensViewStateInput): LensViewModel {
  const mode = modeBadgeLabel(state.paymentMode)
  const status = `Till | ${mode}`

  const primary =
    state.inputMode === 'voice_simulation'
      ? 'Tap to speak (SIM)'
      : state.inputMode === 'voice_native'
        ? 'Tap to speak'
        : state.prepareInFlight
          ? 'Preparing charge...'
          : 'Tap to charge'

  const salesLabel = state.snapshot ? pluralSales(state.snapshot.today.count) : '0 sales'
  const totalLabel = state.snapshot
    ? formatGram(state.snapshot.today.total_nano, { includeAsset: true })
    : '0 GRAM'
  const oneLineFooter = `Today: ${salesLabel} | ${totalLabel}`
  const isLongTotal = oneLineFooter.length > LENS_SINGLE_LINE_BUDGET
  const footer = isLongTotal ? `Today: ${salesLabel}\n${totalLabel}` : oneLineFooter

  return buildViewModel({
    screen: 'IDLE',
    layoutVariant: isLongTotal ? 'idle-long-total' : 'idle-standard',
    status,
    primary,
    footer,
    cadenceHint: 'immediate',
  })
}

/**
 * Pure state -> three-region view model transform.
 */
export function buildLensViewModel(
  state: LensViewStateInput,
  referenceNowMs: number,
): LensViewModel {
  if (state.screen === 'OFFLINE') {
    return buildOfflineView(state)
  }
  if (state.screen === 'LISTENING' && state.voice) {
    return buildListeningView(state, state.voice)
  }
  if (state.screen === 'CONFIRM' && state.draft) {
    return buildConfirmView(state, state.draft)
  }
  if (state.screen === 'PAID' && state.paidView) {
    return buildPaidView(state, state.paidView)
  }
  if (state.screen === 'PROBLEM' && state.activeProblems.length > 0) {
    return buildProblemView(state, referenceNowMs)
  }
  if (state.screen === 'WAITING' && state.openOrders.length > 0) {
    return buildWaitingView(state, referenceNowMs)
  }
  return buildIdleView(state)
}
