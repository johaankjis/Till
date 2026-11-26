/**
 * Pure state-to-view-model formatter for the Till Even G2 576x288 three-region lens UI
 * (Milestone 5B: Visual Polish and Bounded Optional Motion).
 *
 * Shared by:
 * - Native SDK 0.0.16 renderer (`src/sdk-bridge.ts`)
 * - Browser companion mirror and explicitly labelled `?preview=1` mock lens (`src/main.ts`)
 *
 * Design & safety invariants (`docs/23-glasses-design-system.md` v1.1, `docs/26-milestone-5b-handoff.md`):
 * - Three non-overlapping compact regions inside 576x288 (12px vertical gaps, effective text x=32, 44px bottom clearance):
 *   1. status  (containerID=1): x32 y20  w512 h36, paddingLength=0, isEventCapture=0, textColor=2
 *   2. primary (containerID=2): x24 y68  w528 h88, paddingLength=8, isEventCapture=1 (single input capture), textColor=4
 *   3. footer  (containerID=3): x32 y168 w512 h76, paddingLength=0, isEventCapture=0, textColor=2
 * - CONFIRM screen uses a subtle outlined primary card (`borderWidth: 1, borderColor: 5, borderRadius: 8, paddingLength: 8`)
 *   via SDK 0.0.16 `RebuildPageContainer`, with plain unstyled fallback (`borderWidth: 0`, default brightness) when unsupported.
 * - Pure printable ASCII default (`|`, `->`, `...`, `[TILL]`, `[OK] PAID`, `[######--]`, `*` only for live capturing mic).
 * - Exact BigInt/decimal-string nano formatting only; never round or ellipsize confirmable amounts.
 * - Efficient 8-cell ASCII progress bars (`[######--]`) for WAITING countdown and UNDERPAID payment progress
 *   rendered only when critical amounts, handles, and full/collision-safe order refs fit within the region line budget.
 * - Optional one-shot 150ms PAID accent reveal (off by default; immediate PAID/amount/customer/icon unconditional;
 *   static under reduced motion or settled reconnect).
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
  effectiveTextX: 32,
  verticalGap: 12,
  bottomClearance: 44,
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

/** 8-cell ASCII progress bar cell count (`docs/23-glasses-design-system.md` §4). */
export const LENS_PROGRESS_CELLS = 8

/** Candidate SDK 0.0.16 text brightness values (`0..4`, device default `4`). */
export const LENS_SECONDARY_TEXT_BRIGHTNESS = 2
export const LENS_PRIMARY_TEXT_BRIGHTNESS = 4

/** Candidate SDK 0.0.16 CONFIRM primary card outline values (`docs/23-glasses-design-system.md` §2.3). */
export const LENS_CONFIRM_BORDER_WIDTH = 1
export const LENS_CONFIRM_BORDER_COLOR = 5
export const LENS_CONFIRM_BORDER_RADIUS = 8
export const LENS_PRIMARY_PADDING_LENGTH = 8

export type LensRegionRole = 'status' | 'primary' | 'footer'

export interface LensRegionSpec {
  readonly role: LensRegionRole
  readonly containerID: number
  readonly containerName: string
  readonly xPosition: number
  readonly yPosition: number
  readonly width: number
  readonly height: number
  readonly paddingLength: number
  readonly effectiveTextX: number
  readonly defaultTextColor: number
  readonly isEventCapture: 0 | 1
  readonly maxLines: number
}

export const LENS_REGIONS: readonly LensRegionSpec[] = Object.freeze([
  Object.freeze({
    role: 'status',
    containerID: 1,
    containerName: 'status',
    xPosition: 32,
    yPosition: 20,
    width: 512,
    height: 36,
    paddingLength: 0,
    effectiveTextX: 32,
    defaultTextColor: LENS_SECONDARY_TEXT_BRIGHTNESS,
    isEventCapture: 0,
    maxLines: 1,
  }),
  Object.freeze({
    role: 'primary',
    containerID: 2,
    containerName: 'primary',
    xPosition: 24,
    yPosition: 68,
    width: 528,
    height: 88,
    paddingLength: LENS_PRIMARY_PADDING_LENGTH,
    effectiveTextX: 32,
    defaultTextColor: LENS_PRIMARY_TEXT_BRIGHTNESS,
    isEventCapture: 1,
    maxLines: 2,
  }),
  Object.freeze({
    role: 'footer',
    containerID: 3,
    containerName: 'footer',
    xPosition: 32,
    yPosition: 168,
    width: 512,
    height: 76,
    paddingLength: 0,
    effectiveTextX: 32,
    defaultTextColor: LENS_SECONDARY_TEXT_BRIGHTNESS,
    isEventCapture: 0,
    maxLines: 2,
  }),
])

export const LENS_CAPTURE_REGION: LensRegionSpec = LENS_REGIONS[1]

/** Per-region UTF-8 byte caps for M7 merchant screens (`docs/48` §1, `docs/50` U-01). */
export const LENS_REGION_MAX_BYTES: Readonly<Record<'status' | 'primary' | 'footer', number>> =
  Object.freeze({ status: 120, primary: 220, footer: 220 })

/**
 * A single lens line. `handle` lines hold only an optional focus prefix (`> ` or two spaces)
 * plus `@` and a 1..32 character Telegram username, and may use the 34-character budget.
 * Every other line is `normal` and must fit the 28-character budget.
 */
export type LensLineKind = 'normal' | 'handle'

export interface LensLine {
  readonly text: string
  readonly kind: LensLineKind
}

const HANDLE_ONLY_LINE_RE = /^(?:> ?| {1,2})?@[\x21-\x7e]{1,32}$/
const PRINTABLE_ASCII_LINE_RE = /^[\x20-\x7e]*$/

export function lensLineBudget(kind: LensLineKind): number {
  return kind === 'handle' ? LENS_MAX_UNAMBIGUOUS_HANDLE_CHARS : LENS_SINGLE_LINE_BUDGET
}

export function normalLine(text: string): LensLine {
  return { text, kind: 'normal' }
}

export function handleLine(text: string): LensLine {
  return { text, kind: 'handle' }
}

/**
 * Returns the first candidate that fits the budget without truncation, or `null`.
 * Never shortens a candidate: callers provide explicit shorter alternatives.
 */
export function fitLensLine(
  candidates: ReadonlyArray<string | null | undefined>,
  budget: number = LENS_SINGLE_LINE_BUDGET,
): string | null {
  for (const candidate of candidates) {
    if (typeof candidate !== 'string' || candidate.length === 0) continue
    if (candidate.includes('\n')) continue
    if (!PRINTABLE_ASCII_LINE_RE.test(candidate)) continue
    if (candidate.length <= budget) return candidate
  }
  return null
}

/**
 * Audits one region against the docs48 region budget: line count (status 1 / primary 2 /
 * footer 2), 28 characters per normal line, 34 for a dedicated handle-only line (primary only),
 * printable ASCII, and the per-region UTF-8 byte cap. Returns human-readable violations.
 */
export function auditLensRegion(
  role: 'status' | 'primary' | 'footer',
  lines: readonly LensLine[],
): string[] {
  const violations: string[] = []
  const spec = LENS_REGIONS.find(r => r.role === role)
  const maxLines = spec?.maxLines ?? 1
  if (lines.length > maxLines) {
    violations.push(`${role}: ${lines.length} lines > ${maxLines}`)
  }
  lines.forEach((line, idx) => {
    if (!PRINTABLE_ASCII_LINE_RE.test(line.text) || line.text.includes('\n')) {
      violations.push(`${role}[${idx}]: non-printable or multi-line text`)
    }
    if (line.kind === 'handle') {
      if (role !== 'primary') {
        violations.push(`${role}[${idx}]: handle-only lines are allowed in primary only`)
      }
      if (!HANDLE_ONLY_LINE_RE.test(line.text)) {
        violations.push(`${role}[${idx}]: handle line holds more than prefix + @handle`)
      }
    }
    const budget = lensLineBudget(line.kind)
    if (line.text.length > budget) {
      violations.push(`${role}[${idx}]: ${line.text.length} chars > ${budget} (${line.text})`)
    }
  })
  const bytes = new TextEncoder().encode(lines.map(l => l.text).join('\n')).byteLength
  if (bytes > LENS_REGION_MAX_BYTES[role]) {
    violations.push(`${role}: ${bytes} bytes > ${LENS_REGION_MAX_BYTES[role]}`)
  }
  return violations
}

export interface LensRegionContent {
  readonly status: string
  readonly primary: string
  readonly footer: string
}

export type LensStyleVariant = 'plain' | 'confirm-card'

export interface LensRegionStyle {
  readonly borderWidth: number
  readonly borderColor: number
  readonly borderRadius: number
  readonly paddingLength: number
  /** Validated SDK 0.0.16 `textColor` (`0..4`), or `null` when plain fallback omits `textColor`. */
  readonly textColor: number | null
}

export interface LensStyleModel {
  readonly variant: LensStyleVariant
  readonly status: LensRegionStyle
  readonly primary: LensRegionStyle
  readonly footer: LensRegionStyle
}

export interface LensProgressIndicator {
  readonly kind: 'countdown' | 'paid' | null
  readonly bucket: number | null
  readonly bar: string | null
  readonly includedInLayout: boolean
}

export type LensPaidAccentPhase = 'static' | 'initial' | 'step1' | 'revealed'

export type LensTransitionKind =
  | 'none'
  | 'idle_to_confirm'
  | 'idle_to_listening'
  | 'confirm_to_waiting'
  | 'waiting_tick'
  | 'underpaid_update'
  | 'waiting_to_paid'
  | 'paid_to_target'

export interface LensMotionState {
  readonly transition: LensTransitionKind
  readonly generation: number
  readonly frameIndex: number
  readonly totalFrames: number
  readonly active: boolean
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
  | 'merchant'

export interface LensViewModel {
  readonly screen: FrontendScreen
  readonly layoutVariant: LensLayoutVariant
  readonly glyphMode: 'ascii'
  readonly regions: LensRegionContent
  readonly styles: LensStyleModel
  readonly progress: LensProgressIndicator
  readonly accentPhase: LensPaidAccentPhase
  readonly motion: LensMotionState
  /**
   * Authoritative financial proposal & action identity for CONFIRM screens,
   * independent of decorative transition frames so a delivered proposal remains
   * immediately confirmable while an accent is pending or in flight, whereas a
   * new/different undelivered proposal remains blocked until delivered.
   */
  readonly confirmDeliveryIdentity: string | null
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
  /** Optional finite PAID sequence phase (`'static'` when disabled or settled; `'initial' -> 'step1' -> 'revealed'` when enabled). */
  readonly accentPhase?: LensPaidAccentPhase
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
  readonly motion?: LensMotionState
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

const NO_PROGRESS: LensProgressIndicator = Object.freeze({
  kind: null,
  bucket: null,
  bar: null,
  includedInLayout: false,
})

export const STATIC_MOTION_STATE: LensMotionState = Object.freeze({
  transition: 'none',
  generation: 0,
  frameIndex: 0,
  totalFrames: 1,
  active: false,
})


const PLAIN_STYLE_MODEL: LensStyleModel = Object.freeze({
  variant: 'plain',
  status: Object.freeze({
    borderWidth: 0,
    borderColor: 0,
    borderRadius: 0,
    paddingLength: 0,
    textColor: LENS_SECONDARY_TEXT_BRIGHTNESS,
  }),
  primary: Object.freeze({
    borderWidth: 0,
    borderColor: 0,
    borderRadius: 0,
    paddingLength: LENS_PRIMARY_PADDING_LENGTH,
    textColor: LENS_PRIMARY_TEXT_BRIGHTNESS,
  }),
  footer: Object.freeze({
    borderWidth: 0,
    borderColor: 0,
    borderRadius: 0,
    paddingLength: 0,
    textColor: LENS_SECONDARY_TEXT_BRIGHTNESS,
  }),
})

const CONFIRM_CARD_STYLE_MODEL: LensStyleModel = Object.freeze({
  variant: 'confirm-card',
  status: Object.freeze({
    borderWidth: 0,
    borderColor: 0,
    borderRadius: 0,
    paddingLength: 0,
    textColor: LENS_SECONDARY_TEXT_BRIGHTNESS,
  }),
  primary: Object.freeze({
    borderWidth: LENS_CONFIRM_BORDER_WIDTH,
    borderColor: LENS_CONFIRM_BORDER_COLOR,
    borderRadius: LENS_CONFIRM_BORDER_RADIUS,
    paddingLength: LENS_PRIMARY_PADDING_LENGTH,
    textColor: LENS_PRIMARY_TEXT_BRIGHTNESS,
  }),
  footer: Object.freeze({
    borderWidth: 0,
    borderColor: 0,
    borderRadius: 0,
    paddingLength: 0,
    textColor: LENS_SECONDARY_TEXT_BRIGHTNESS,
  }),
})

const PLAIN_FALLBACK_STYLE_MODEL: LensStyleModel = Object.freeze({
  variant: 'plain',
  status: Object.freeze({
    borderWidth: 0,
    borderColor: 0,
    borderRadius: 0,
    paddingLength: 0,
    textColor: null,
  }),
  primary: Object.freeze({
    borderWidth: 0,
    borderColor: 0,
    borderRadius: 0,
    paddingLength: LENS_PRIMARY_PADDING_LENGTH,
    textColor: null,
  }),
  footer: Object.freeze({
    borderWidth: 0,
    borderColor: 0,
    borderRadius: 0,
    paddingLength: 0,
    textColor: null,
  }),
})

/**
 * Returns the candidate native style model for a screen (`confirm-card` for CONFIRM, `plain` otherwise).
 */
export function buildScreenStyleModel(screen: FrontendScreen): LensStyleModel {
  return screen === 'CONFIRM' ? CONFIRM_CARD_STYLE_MODEL : PLAIN_STYLE_MODEL
}

/**
 * Returns the plain unstyled fallback style model (zero borders, default device brightness,
 * preserving compact coordinates and primary `paddingLength: 8` for `x = 32` text alignment).
 */
export function buildPlainFallbackStyleModel(): LensStyleModel {
  return PLAIN_FALLBACK_STYLE_MODEL
}

/**
 * Formats an 8-cell ASCII progress bar (`[######--]`, 10 chars total) from a clamped bucket `0..8`.
 */
export function formatEightCellBar(bucket: number): string {
  const clamped = Math.min(LENS_PROGRESS_CELLS, Math.max(0, Math.trunc(bucket)))
  return `[${'#'.repeat(clamped)}${'-'.repeat(LENS_PROGRESS_CELLS - clamped)}]`
}

/**
 * Computes the underpaid payment-progress bucket (`0..8`) using exact `BigInt` integer floor math:
 * `floor((received_nano * 8) / amount_nano)` clamped to `0..8`.
 * Returns `null` if either nano string is invalid or `amount_nano <= 0`.
 */
export function computePaidProgressBucket(
  receivedNano: string | null | undefined,
  requestedNano: string | null | undefined,
): number | null {
  if (!receivedNano || !requestedNano) return null
  if (!isValidNanoString(receivedNano) || !isValidNanoString(requestedNano)) return null
  const requestedBig = BigInt(requestedNano)
  if (requestedBig <= 0n) return null
  const receivedBig = BigInt(receivedNano)
  if (receivedBig <= 0n) return 0
  const rawBucket = (receivedBig * BigInt(LENS_PROGRESS_CELLS)) / requestedBig
  if (rawBucket <= 0n) return 0
  if (rawBucket >= BigInt(LENS_PROGRESS_CELLS)) return LENS_PROGRESS_CELLS
  return Number(rawBucket)
}

/**
 * Computes the WAITING countdown progress bucket (`0..8`) from authoritative backend
 * `created_at` and `expires_at` timestamps against `referenceNowMs`.
 * Returns `null` if timestamps are missing/invalid, `expires_at <= created_at`, or the invoice is expired.
 */
export function computeCountdownProgressBucket(
  createdAtIso: string | null | undefined,
  expiresAtIso: string | null | undefined,
  referenceNowMs: number,
): number | null {
  if (!createdAtIso || !expiresAtIso || !Number.isFinite(referenceNowMs)) return null
  const createdMs = Date.parse(createdAtIso)
  const expiresMs = Date.parse(expiresAtIso)
  if (!Number.isFinite(createdMs) || !Number.isFinite(expiresMs)) return null
  const totalMs = expiresMs - createdMs
  if (totalMs <= 0) return null
  const remainingMs = expiresMs - referenceNowMs
  if (remainingMs <= 0) return null
  const clampedRemainingMs = Math.min(totalMs, Math.max(0, remainingMs))
  const rawBucket = Math.floor((clampedRemainingMs * LENS_PROGRESS_CELLS) / totalMs)
  return Math.min(LENS_PROGRESS_CELLS, Math.max(0, rawBucket))
}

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
  styles?: LensStyleModel
  progress?: LensProgressIndicator
  accentPhase?: LensPaidAccentPhase
  motion?: LensMotionState
  confirmDeliveryIdentity?: string | null
  confirmationBlocked?: boolean
  confirmationBlockedReason?: string | null
  cadenceHint?: 'immediate' | 'transcript' | 'countdown'
}): LensViewModel {
  const status = sanitizeLensRegionText(params.status)
  const primary = sanitizeLensRegionText(params.primary)
  const footer = sanitizeLensRegionText(params.footer)
  const regions: LensRegionContent = Object.freeze({ status, primary, footer })
  const combinedText = [status, primary, footer].filter(part => part.length > 0).join('\n')
  const motion = params.motion ? Object.freeze({ ...params.motion }) : STATIC_MOTION_STATE

  return Object.freeze({
    screen: params.screen,
    layoutVariant: params.layoutVariant,
    glyphMode: 'ascii',
    regions,
    styles: params.styles ?? buildScreenStyleModel(params.screen),
    progress: params.progress ?? NO_PROGRESS,
    accentPhase: params.accentPhase ?? 'static',
    motion,
    confirmDeliveryIdentity: params.confirmDeliveryIdentity ?? null,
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
  const motion =
    state.motion && state.motion.transition === 'idle_to_listening'
      ? state.motion
      : STATIC_MOTION_STATE
  const listeningStep = motion.transition === 'idle_to_listening' ? motion.frameIndex : 0

  if (voice.phase === 'starting') {
    const baseFooter = 'Wait for ready'
    const footer =
      listeningStep === 1
        ? `${baseFooter} [.]`
        : listeningStep >= 2
          ? `${baseFooter} [..]`
          : baseFooter
    return buildViewModel({
      screen: 'LISTENING',
      layoutVariant: 'listening-starting',
      status: voice.requestedSimulation ? `Sim voice | ${mode}` : `Starting mic | ${mode}`,
      primary: voice.requestedSimulation ? 'Starting sim voice...' : 'Starting microphone...',
      footer,
      motion,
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
      motion: STATIC_MOTION_STATE,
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
  const baseFooter = 'Tap to stop'
  const footer =
    listeningStep === 1
      ? `${baseFooter} [.]`
      : listeningStep >= 2
        ? `${baseFooter} [..]`
        : baseFooter
  const cadenceHint: 'immediate' | 'transcript' =
    voice.transcriptText.length > 0 && !voice.isFinalTranscript ? 'transcript' : 'immediate'

  return buildViewModel({
    screen: 'LISTENING',
    layoutVariant: 'listening-active',
    status,
    primary,
    footer,
    motion,
    cadenceHint,
  })
}

function buildConfirmView(state: LensViewStateInput, draft: ConfirmDraftMessage): LensViewModel {
  const mode = modeBadgeLabel(state.paymentMode)
  const amountLabel =
    safeFormatNano(draft.amount_nano, draft.asset) ?? `${draft.amount_nano} ${draft.asset}`
  const identity = validateConfirmCustomerIdentity(draft.customer)

  if (!identity.valid) {
    const blockedPrimary = sanitizeLensRegionText(`${amountLabel}\nCheck customer on phone`)
    const blockedFooter = sanitizeLensRegionText('Confirm blocked | Use phone')
    return buildViewModel({
      screen: 'CONFIRM',
      layoutVariant: 'confirm-ambiguous-identity',
      status: `Check phone | ${mode}`,
      primary: blockedPrimary,
      footer: blockedFooter,
      styles: CONFIRM_CARD_STYLE_MODEL,
      motion: STATIC_MOTION_STATE,
      confirmDeliveryIdentity: `blocked:${draft.draft_id}:${blockedPrimary}:${blockedFooter}`,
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

  let baseFooter = actionText
  if (voiceTag) {
    const combinedFooter = `${actionText} | ${voiceTag}`
    baseFooter =
      combinedFooter.length <= LENS_SINGLE_LINE_BUDGET
        ? combinedFooter
        : `${actionText}\n${voiceTag}`
  }

  const motion =
    state.motion && state.motion.transition === 'idle_to_confirm'
      ? state.motion
      : STATIC_MOTION_STATE
  const showConfirmAccent =
    motion.transition === 'idle_to_confirm' &&
    motion.frameIndex >= 1 &&
    !state.confirmInFlight &&
    !state.confirmTimedOut &&
    state.confirmAttempts === 0

  let footer = baseFooter
  if (showConfirmAccent) {
    const accentedSingle = `> ${baseFooter}`
    if (!baseFooter.includes('\n') && accentedSingle.length <= LENS_SINGLE_LINE_BUDGET) {
      footer = accentedSingle
    } else if (baseFooter.includes('\n')) {
      const [line1, line2] = baseFooter.split('\n')
      const accentedLine1 = `> ${line1}`
      footer =
        accentedLine1.length <= LENS_SINGLE_LINE_BUDGET
          ? `${accentedLine1}\n${line2}`
          : baseFooter
    }
  }

  const sanitizedPrimary = sanitizeLensRegionText(primary)
  const sanitizedAction = sanitizeLensRegionText(actionText)
  const confirmDeliveryIdentity = [
    draft.draft_id,
    draft.amount_nano,
    draft.asset,
    identity.handle,
    sanitizedPrimary,
    sanitizedAction,
    mode,
  ].join('|')

  return buildViewModel({
    screen: 'CONFIRM',
    layoutVariant: isStacked ? 'confirm-stacked' : 'confirm-standard',
    status: `Confirm | ${mode}`,
    primary,
    footer,
    styles: CONFIRM_CARD_STYLE_MODEL,
    motion,
    confirmDeliveryIdentity,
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
    const accentPhase: LensPaidAccentPhase = paidView.accentPhase ?? 'static'
    const baseFooter = extraLabel ?? 'Sale complete'
    const step1Footer = `[+] ${baseFooter}`
    const revealedFooter = `[OK] ${baseFooter}`
    let footer = baseFooter
    if (accentPhase === 'step1') {
      footer =
        step1Footer.length <= LENS_SINGLE_LINE_BUDGET
          ? step1Footer
          : `${baseFooter}\n[+] Settled`
    } else if (accentPhase === 'revealed') {
      footer =
        revealedFooter.length <= LENS_SINGLE_LINE_BUDGET
          ? revealedFooter
          : `${baseFooter}\n[OK] Confirmed`
    }

    const motion =
      state.motion && state.motion.transition === 'waiting_to_paid'
        ? state.motion
        : STATIC_MOTION_STATE

    return buildViewModel({
      screen: 'PAID',
      layoutVariant: hasExtra ? 'paid-celebration-extra' : 'paid-celebration',
      status: `[OK] PAID | ${mode}`,
      primary,
      footer,
      accentPhase,
      motion,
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
    status: `[OK] PAID settled | ${mode}`,
    primary,
    footer,
    accentPhase: 'static',
    motion: STATIC_MOTION_STATE,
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
  motion: LensMotionState
}): LensViewModel {
  const { mode, remainingNano, receivedNano, amountNano, customer, displayRef, moreCount, motion } =
    params
  const baseStatus =
    moreCount > 0 ? `Short (+${moreCount} more) | ${mode}` : `Payment short | ${mode}`
  const showShortageAccent =
    motion.transition === 'underpaid_update' && motion.frameIndex >= 1
  const accentedStatus = `! ${baseStatus}`
  const status =
    showShortageAccent && accentedStatus.length <= LENS_SINGLE_LINE_BUDGET
      ? accentedStatus
      : baseStatus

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

  const paidBucket = computePaidProgressBucket(receivedNano, amountNano)
  const paidBar = paidBucket !== null ? formatEightCellBar(paidBucket) : null
  let progressIncluded = false

  const safeRef = displayRef ? toAsciiSafe(displayRef).trim() : null
  const barLineCandidate =
    paidBar !== null ? (safeRef ? `${paidBar} | ${safeRef}` : paidBar) : null
  const barLineFits =
    barLineCandidate !== null && barLineCandidate.length <= LENS_SINGLE_LINE_BUDGET

  let footer: string
  if (handle && paidRatio) {
    const oneLine = `${handle} | ${paidRatio}`
    if (oneLine.length <= LENS_SINGLE_LINE_BUDGET && barLineFits && barLineCandidate) {
      footer = `${oneLine}\n${barLineCandidate}`
      progressIncluded = true
    } else if (oneLine.length <= LENS_SINGLE_LINE_BUDGET && !paidBar) {
      footer =
        safeRef && safeRef.length <= LENS_SINGLE_LINE_BUDGET
          ? `${oneLine}\n${safeRef}`
          : oneLine
    } else {
      stacked = true
      const line1 =
        safeRef
          ? `${handle} | ${safeRef}`.length <= LENS_SINGLE_LINE_BUDGET
            ? `${handle} | ${safeRef}`
            : safeRef
          : handle
      const line2 =
        paidRatio.length <= LENS_SINGLE_LINE_BUDGET
          ? paidRatio
          : (compactPaidRatio ?? paidRatio)
      footer = `${line1}\n${line2}`
    }
  } else if (paidRatio) {
    if (paidRatio.length <= LENS_SINGLE_LINE_BUDGET && barLineFits && barLineCandidate) {
      footer = `${paidRatio}\n${barLineCandidate}`
      progressIncluded = true
    } else {
      footer = displayRef ? formatRefFooter(displayRef, paidRatio) : paidRatio
    }
  } else if (handle && displayRef) {
    footer = formatRefFooter(displayRef, handle)
  } else {
    footer = displayRef ? formatRefFooter(displayRef, 'Check phone') : 'Check phone'
  }

  const progress: LensProgressIndicator =
    paidBucket !== null && paidBar !== null
      ? Object.freeze({
          kind: 'paid',
          bucket: paidBucket,
          bar: paidBar,
          includedInLayout: progressIncluded,
        })
      : NO_PROGRESS

  return buildViewModel({
    screen: 'PROBLEM',
    layoutVariant: stacked ? 'problem-underpaid-stacked' : 'problem-underpaid',
    status,
    primary,
    footer,
    progress,
    motion,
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
    const motion =
      state.motion &&
      (state.motion.transition === 'underpaid_update' ||
        state.motion.transition === 'paid_to_target')
        ? state.motion
        : STATIC_MOTION_STATE
    return buildUnderpaidShortageView({
      mode,
      remainingNano: selected.remainingNano ?? matchingOrder?.remaining_nano ?? null,
      receivedNano: selected.receivedNano ?? matchingOrder?.received_nano ?? null,
      amountNano: selected.amountNano ?? matchingOrder?.amount_nano ?? null,
      customer: selected.customer ?? matchingOrder?.customer ?? null,
      displayRef: selected.displayRef,
      moreCount,
      motion,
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
  const motion =
    state.motion &&
    (state.motion.transition === 'confirm_to_waiting' ||
      state.motion.transition === 'paid_to_target' ||
      state.motion.transition === 'waiting_tick')
      ? state.motion
      : STATIC_MOTION_STATE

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

    const paidBucket = computePaidProgressBucket(selected.received_nano, selected.amount_nano)
    const paidBar = paidBucket !== null ? formatEightCellBar(paidBucket) : null
    const progress: LensProgressIndicator =
      paidBucket !== null && paidBar !== null
        ? Object.freeze({
            kind: 'paid',
            bucket: paidBucket,
            bar: paidBar,
            // Both footer lines are occupied by critical paid ratio and countdown/ref.
            includedInLayout: false,
          })
        : NO_PROGRESS

    return buildViewModel({
      screen: 'WAITING',
      layoutVariant: countdown.expired ? 'waiting-expired' : 'waiting-underpaid',
      status,
      primary,
      footer: `${line1}\n${line2}`,
      progress,
      motion,
      cadenceHint: 'countdown',
    })
  }

  const amountLabel = safeFormatNano(selected.amount_nano) ?? '?'
  const customerHandle = formatCustomerDisplayHandle(selected.customer) ?? '@customer'
  const singlePrimary = `${amountLabel} | ${customerHandle}`
  const isStacked = singlePrimary.length > LENS_SINGLE_LINE_BUDGET
  const primary = isStacked ? `${amountLabel}\n${customerHandle}` : singlePrimary

  const baseStatus = countdown.expired
    ? `Order expired | ${mode}`
    : moreCount > 0
      ? `Waiting (+${moreCount} more) | ${mode}`
      : `Waiting | ${mode}`

  let status = baseStatus
  if (!countdown.expired && motion.frameIndex >= 1) {
    if (motion.transition === 'confirm_to_waiting') {
      // Honest order-created acknowledgement accent without claiming Telegram delivery.
      const createdAccent =
        moreCount > 0
          ? `Waiting [+] (+${moreCount}) | ${mode}`
          : `Waiting [+] | ${mode}`
      if (createdAccent.length <= LENS_SINGLE_LINE_BUDGET) {
        status = createdAccent
      }
    } else if (motion.transition === 'paid_to_target') {
      const settledAccent = `> ${baseStatus}`
      if (settledAccent.length <= LENS_SINGLE_LINE_BUDGET) {
        status = settledAccent
      }
    }
  }

  const countdownBucket = countdown.expired
    ? null
    : computeCountdownProgressBucket(selected.created_at, selected.expires_at, referenceNowMs)
  const countdownBar = countdownBucket !== null ? formatEightCellBar(countdownBucket) : null
  let progressIncluded = false

  let footer: string
  if (countdown.expired) {
    footer = formatRefFooter(ref, 'Expired | Check phone')
  } else {
    const singleFooter = `${countdown.text} | ${ref}`
    if (singleFooter.length <= LENS_SINGLE_LINE_BUDGET) {
      if (countdownBar) {
        footer = `${singleFooter}\n${countdownBar}`
        progressIncluded = true
      } else {
        footer = singleFooter
      }
    } else {
      // Preserve full collision-safe ref intact on its own line (never ambiguously truncated).
      footer = `${countdown.text}\n${ref}`
    }
  }

  const progress: LensProgressIndicator =
    countdownBucket !== null && countdownBar !== null
      ? Object.freeze({
          kind: 'countdown',
          bucket: countdownBucket,
          bar: countdownBar,
          includedInLayout: progressIncluded,
        })
      : NO_PROGRESS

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
    progress,
    motion,
    cadenceHint:
      motion.transition === 'confirm_to_waiting' || motion.transition === 'paid_to_target'
        ? 'immediate'
        : 'countdown',
  })
}

function buildIdleView(state: LensViewStateInput): LensViewModel {
  const mode = modeBadgeLabel(state.paymentMode)
  const motion =
    state.motion && state.motion.transition === 'paid_to_target'
      ? state.motion
      : STATIC_MOTION_STATE
  const status = `[TILL] | ${mode}`

  const basePrimary =
    state.inputMode === 'voice_simulation'
      ? 'Tap to speak (SIM)'
      : state.inputMode === 'voice_native'
        ? 'Tap to speak'
        : state.prepareInFlight
          ? 'Preparing charge...'
          : 'Tap to charge'

  const accentedPrimary = `> ${basePrimary}`
  const primary =
    motion.transition === 'paid_to_target' &&
    motion.frameIndex >= 1 &&
    !state.prepareInFlight &&
    accentedPrimary.length <= LENS_SINGLE_LINE_BUDGET
      ? accentedPrimary
      : basePrimary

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
    motion,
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
