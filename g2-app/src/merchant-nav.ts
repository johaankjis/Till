/**
 * M7B native merchant navigator (docs/48 §2 state machine, §4 gesture table; docs/49 §3-§4).
 *
 * Wraps the protocol/data store (`TillFlowStore`, constructed in merchant mode so its legacy
 * single-tap paths are inert) and owns screen + focus state. It implements the native
 * controller's `TillG2FlowTarget`, so the SDK bridge drives it exactly like the legacy store.
 *
 * Safety invariants:
 * - Up/Down only move focus (or adjust the custom editor value). Click activates the focused row
 *   (in the custom editor, Click while editing advances COARSE -> WHOLE -> TENTHS -> locked).
 * - `confirm {draft_id}` is sent ONLY by Click on the focused `[Send Request]` row of a
 *   CONFIRM_CHARGE card showing a draft solicited by `prepare_charge` on the current connection.
 *   A freshly shown card always focuses `[Discard Draft (Safe)]`; focus is clamped, so only
 *   `Down` reaches `[Send Request]`.
 * - `cancel {code}` is sent ONLY by Click on the cancel row of the CANCEL_CONFIRM card, whose
 *   default focus is `[Keep Order (Safe)]`.
 * - Double tap is native OS exit everywhere (the bridge calls `shutDownPageContainer(1)`); here it
 *   only discards an unconfirmed draft. It never confirms or cancels anything.
 * - Long press and native menu are accelerators behind off-by-default gates (bridge flags);
 *   they only navigate or discard a draft.
 * - Snapshot updates never move focus (focus is anchored to stable ids) or change the screen,
 *   except the documented safety transitions: disconnect/unhealthy -> 5C block, an order paid
 *   while watching it -> 6D, and a cancel target that is no longer open -> back to the queue.
 * - Disconnect blocks the confirm card; after reconnect a snapshot is re-requested and the old
 *   draft can never be confirmed (a fresh `prepare_charge` -> `confirm` frame is required).
 * - M7C (docs/52): only when the CURRENT snapshot advertises the capability does `[Prepare Draft]`
 *   send the hub selection as `prepare_charge {customer_id?, amount_nano}`, `[Load Older]` send
 *   `list_orders`, and opening detail send `get_order` (read-only). Replies are applied only to
 *   the request still on screen. Without the marker the client behaves exactly as in M7B.
 */

import {
  DEFAULT_CELEBRATION_DURATION_MS,
  TillFlowStore,
  type NativeAudioHooks,
  type SendVoiceAudioResult,
  type TillFlowOptions,
  type TillFlowState,
} from './flow-state'
import {
  MERCHANT_MOTION_SCREEN,
  MERCHANT_MOTION_STEPS_MS,
  buildMerchantLensView,
  type MerchantLensViewModel,
  type MerchantMotionFrame,
  type MerchantMotionKind,
} from './merchant-lens'
import {
  ASSISTANT_LONG_PRESS_BLOCKED_SCREENS,
  CLAMPED_FOCUS_SCREENS,
  DEFAULT_MERCHANT_GATES,
  EMPTY_HISTORY_PAGING,
  HISTORY_FILTERS,
  HISTORY_PAGE_LIMIT,
  INITIAL_SELECTION,
  editorStartNano,
  nextEditorStage,
  stepEditorValue,
  backendCapabilities,
  computeRows,
  customerRoster,
  defaultFocusId,
  evaluateConfirmTerms,
  initialNavState,
  findSnapshotOrder,
  isAnswerPageRowId,
  orderRowId,
  orderRef,
  resolveFocusIndex,
  resolveQueueOrder,
  IDLE_VOICE_CHARGE,
  VOICE_NAVIGATE_ROUTE_MAP,
  applyProposalToSelection,
  fullCustomerRoster,
  mergeVoiceProposal,
  proposalAsBase,
  selectionAsBase,
  voiceChargeSubstate,
  voiceNavigateAckLabel,
  type AssistantAnswerView,
  type AssistantClarifyView,
  type BlockReason,
  type DetailContext,
  type RowContext,
  type VoiceChargeState,
  type VoiceChargeSubstate,
  type VoiceErrorKind,
  type MerchantGateFlags,
  type MerchantNavState,
  type MerchantRoute,
  type MerchantRow,
  type MerchantScreenId,
} from './merchant-model'
import { ASSISTANT_LONG_PRESS_ENABLED } from './assistant-contract'
import { computeDisplayRefs } from './codes'
import {
  createExpiryNoticeTracker,
  detectExpiryNotices,
  expiryNoticeBusy,
  EXPIRY_NOTICE_DURATION_MS,
  type ExpiryNotice,
} from './expiry-notice'
import { isValidNanoString } from './money'
import type {
  AssistantAnswerMessage,
  AssistantClarifyMessage,
  CaptureStatsMessage,
  ClientCommandMessage,
  ConfirmDraftMessage,
  CustomerRosterEntry,
  FrontendScreen,
  ListenStartCommand,
  ListeningMessage,
  OrderDetailMessage,
  OrderSnapshot,
  OrdersPageMessage,
  ProcessingMessage,
  ServerErrorMessage,
  SnapshotMessage,
  TranscriptMessage,
  VoiceMetricsMessage,
  VoiceNavigateMessage,
  VoiceProposalMessage,
} from './types'
import type { TimerScheduler, WsDisconnectMeta } from './ws-client'

export interface MerchantAppState {
  readonly flow: TillFlowState
  readonly nav: MerchantNavState
  readonly merchantScreen: MerchantScreenId
  /** Legacy screen category (CONFIRM for bordered cards) consumed by the native controller. */
  readonly screen: FrontendScreen
  readonly lensView: MerchantLensViewModel
  readonly exited: boolean
}

export interface MerchantAppOptions extends Omit<TillFlowOptions, 'onChange' | 'merchantNavigation'> {
  onChange?: (state: MerchantAppState) => void
  /** Called by `[Retry Connection]` on guard screens (wired to the WS client in `main.ts`). */
  onRetryConnection?: () => void
  /** Display-only mirror of the bridge gates (Settings P2). Defaults to all off. */
  gates?: Partial<MerchantGateFlags>
  /** M12: fixed display period of the lens expiration notice (docs/88 §4.A). */
  expiryNoticeDurationMs?: number
}

/** Native menu item ids (only when the menu gate is enabled; never financial). */
export const MENU_JUMP_TARGETS: Readonly<Record<number, MerchantRoute>> = Object.freeze({
  1: 'HOME_DASHBOARD',
  2: 'NEW_CHARGE_HUB',
  3: 'ACTIVE_ORDER_QUEUE',
  4: 'HISTORY_LIST',
  5: 'DAILY_SUMMARY',
  6: 'SETTINGS_STATUS',
})

const MENU_BLOCKED_SCREENS: ReadonlySet<MerchantScreenId> = new Set<MerchantScreenId>([
  'CONFIRM_CHARGE',
  'CONFIRM_BLOCKED',
  'CANCEL_CONFIRM',
  'CUSTOMER_SELECT',
  'AMOUNT_PRESET',
  'AMOUNT_CUSTOM',
  'BOOT_CONNECTING',
  'GUARD_UNPAIRED',
  'GUARD_ORIGIN',
  'GUARD_OFFLINE',
  'VOICE_CHARGE',
])

/** M8 mic format check (manager decision 6): this many first native frames must be exactly 3200 B. */
export const VOICE_FORMAT_CHECK_FRAMES = 5
/** 100 ms of s16le mono PCM at 16 kHz (evenhub-simulator README). */
export const VOICE_SIM_FRAME_BYTES = 3200
export const MIC_FORMAT_ERROR = 'Mic format error'

/** Hub sub-screens that keep the "voice filled" display while the seller completes the form. */
const HUB_FORM_ROUTES: ReadonlySet<MerchantRoute> = new Set<MerchantRoute>([
  'NEW_CHARGE_HUB',
  'CUSTOMER_SELECT',
  'AMOUNT_PRESET',
  'AMOUNT_CUSTOM',
])

/** Seller-safe classification of a voice failure (drives lens copy and default focus). */
export function classifyVoiceError(message: string): VoiceErrorKind {
  const m = message.toLowerCase()
  if (m.includes('format')) return 'format'
  if (m.includes('spend limit')) return 'limit'
  if (m.includes('no speech')) return 'no_speech'
  if (m.includes('microphone') || m.startsWith('mic ') || m.includes('g2 bridge') || m.includes('audio bridge')) return 'mic'
  if (
    m.includes('parser') ||
    m.includes('speech') ||
    m.includes('unavailable') ||
    m.includes('timed out') ||
    m.includes('transcri') ||
    m.includes('interrupted')
  ) {
    return 'service'
  }
  return 'other'
}

export class MerchantApp {
  readonly store: TillFlowStore
  private nav: MerchantNavState
  private readonly onChange?: (state: MerchantAppState) => void
  private readonly onRetryConnection?: () => void
  private readonly gates: MerchantGateFlags
  private readonly scheduler: TimerScheduler
  private readonly celebrationDurationMs: number
  /** The caller's command sink; `forwardStoreCommand` wraps it for the M8C assistant fields. */
  private readonly sendRawCommand: (command: ClientCommandMessage) => boolean
  private batchDepth = 0
  private exited = false
  private hydrated = false
  private resyncAfterReconnect = false
  private lastSeenCelebrationCode: string | null = null
  private celebrationTimer: ReturnType<typeof setTimeout> | null = null
  private lastTimedText: string | null = null
  private lastVoiceSubstate: VoiceChargeSubstate | null = null
  private formatCheck: { voiceId: string; frames: number } | null = null
  /**
   * M10 phase 2 (docs/77 §5.9.3): the running decorative sequence, if any. Display only: it
   * never touches route, focus, rows, commands or timers other than its own two finite steps.
   */
  private motion: (MerchantMotionFrame & { readonly key: string }) | null = null
  private motionGeneration = 0
  private motionTimers: Array<ReturnType<typeof setTimeout>> = []
  /**
   * M12 (docs/88 §4.A): the lens expiration notice. Session-scoped detection/queue state
   * plus the notice currently on screen and its fixed timer. Display only: it never changes
   * route, rows, focus or commands, and adds no command.
   */
  private expiryTracker = createExpiryNoticeTracker()
  private expiryShowing: ExpiryNotice | null = null
  private expiryTimer: ReturnType<typeof setTimeout> | null = null
  private readonly expiryNoticeDurationMs: number

  constructor(options: MerchantAppOptions) {
    const { onChange, onRetryConnection, gates, expiryNoticeDurationMs, ...storeOptions } = options
    this.onChange = onChange
    this.onRetryConnection = onRetryConnection
    this.sendRawCommand = storeOptions.sendCommand
    this.gates = { ...DEFAULT_MERCHANT_GATES, ...(gates ?? {}) }
    this.scheduler = options.scheduler ?? {
      setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
      clearTimeout: handle => globalThis.clearTimeout(handle),
    }
    this.celebrationDurationMs = options.celebrationDurationMs ?? DEFAULT_CELEBRATION_DURATION_MS
    this.expiryNoticeDurationMs = expiryNoticeDurationMs ?? EXPIRY_NOTICE_DURATION_MS
    this.nav = initialNavState()
    this.store = new TillFlowStore({
      ...storeOptions,
      merchantNavigation: true,
      // M8C (docs/67 §3.1): the ONLY place `listen_start` gains `assistant: true` + the
      // context Ask Till currently shows, and only while the snapshot advertises `assistant`.
      sendCommand: command => this.forwardStoreCommand(command),
      onChange: () => {
        if (this.batchDepth === 0) {
          this.reconcile()
          this.emit()
        }
      },
    })
  }

  /**
   * M8C (docs/67 §3.1): `listen_start` is sent with `assistant: true` and the Ask Till
   * `context` (shown customer and amount) ONLY when the CURRENT snapshot advertises the
   * `assistant` capability; every other command, and every `listen_start` without the
   * capability, is forwarded byte-for-byte (M8B behaviour unchanged).
   */
  private forwardStoreCommand(command: ClientCommandMessage): boolean {
    if (command.type === 'listen_start' && backendCapabilities(this.store.getState()).assistant) {
      const context = this.askTillContext()
      const assistantStart: ListenStartCommand = { ...command, assistant: true, context }
      return this.sendRawCommand(assistantStart)
    }
    return this.sendRawCommand(command)
  }

  /** The customer and amount the Ask Till screen currently shows (docs/67 §3.1 context). */
  private askTillContext(): { customer_id: number | null; amount_nano: string | null } {
    const v = this.nav.voice
    const isClarify = v.phase === 'CLARIFY' && v.clarify !== null
    const customer = isClarify
      ? null // docs/67 §3.4 rule 2: an unknown customer is cleared, never kept.
      : v.proposal?.customer ?? this.nav.selection.customer
    const amountRaw = isClarify
      ? v.clarify?.amountNano ?? null
      : v.proposal?.amountNano ?? this.nav.selection.amountNano
    return {
      customer_id: customer?.customerId ?? null,
      amount_nano: amountRaw !== null && isValidNanoString(amountRaw) ? amountRaw : null,
    }
  }

  // -------------------------------------------------------------------------
  // State / view
  // -------------------------------------------------------------------------

  getState(): MerchantAppState {
    return this.buildState(this.store.getState())
  }

  /** The screen the seller currently sees: guard override or the navigation route. */
  effectiveScreen(flow: TillFlowState = this.store.getState()): MerchantScreenId {
    if (this.nav.route === 'CONFIRM_BLOCKED') return 'CONFIRM_BLOCKED'
    if (flow.connection === 'authenticated' && flow.snapshot !== null) return this.nav.route
    switch (flow.connection) {
      case 'unpaired':
      case 'auth_error':
        return 'GUARD_UNPAIRED'
      case 'origin_error':
        return 'GUARD_ORIGIN'
      case 'offline':
        return 'GUARD_OFFLINE'
      default:
        return flow.snapshot ? 'GUARD_OFFLINE' : 'BOOT_CONNECTING'
    }
  }

  private ctx(flow: TillFlowState): RowContext {
    return { nav: this.nav, flow, nativeAudioAttached: this.store.hasNativeAudioHooks() }
  }

  private rowsFor(screen: MerchantScreenId, flow: TillFlowState): MerchantRow[] {
    return computeRows(screen, this.ctx(flow))
  }

  private focusIndexFor(screen: MerchantScreenId, rows: readonly MerchantRow[]): number {
    if (screen !== this.nav.route) return 0 // guard screens have one row
    return resolveFocusIndex(rows, this.nav.focusId, this.nav.focusIndexHint)
  }

  private buildState(storeFlow: TillFlowState): MerchantAppState {
    const flow = this.withHistoryRefs(storeFlow)
    const screen = this.effectiveScreen(flow)
    const rows = this.rowsFor(screen, flow)
    const focusIndex = this.focusIndexFor(screen, rows)
    const lensView = buildMerchantLensView({
      screen,
      nav: this.nav,
      flow,
      rows,
      focusIndex,
      nowMs: this.store.getServerNowMs(),
      gates: this.gates,
      nativeAudioAttached: this.store.hasNativeAudioHooks(),
      motion:
        this.motion !== null && MERCHANT_MOTION_SCREEN[this.motion.kind] === screen
          ? { kind: this.motion.kind, frame: this.motion.frame, generation: this.motion.generation }
          : null,
      expiryNotice: this.expiryShowing,
    })
    return {
      flow,
      nav: this.nav,
      merchantScreen: screen,
      screen: lensView.screen,
      lensView,
      exited: this.exited,
    }
  }

  /**
   * Display refs must be collision-free across everything the seller can see: today's snapshot
   * plus every loaded `orders_page` (two pages may hold codes sharing the last 6 characters).
   */
  private historyRefsKey: readonly OrderSnapshot[] | null = null
  private historyRefsBase: ReadonlyMap<string, string> | null = null
  private historyRefs: ReadonlyMap<string, string> | null = null

  private withHistoryRefs(flow: TillFlowState): TillFlowState {
    const loaded = this.nav.history.orders
    if (loaded.length === 0) return flow
    if (this.historyRefsKey !== loaded || this.historyRefsBase !== flow.displayRefs) {
      this.historyRefsKey = loaded
      this.historyRefsBase = flow.displayRefs
      this.historyRefs = computeDisplayRefs([...flow.displayRefs.keys(), ...loaded.map(o => o.code)])
    }
    return { ...flow, displayRefs: this.historyRefs! }
  }

  private emit(): void {
    const state = this.getState()
    this.lastTimedText = state.lensView.combinedText
    this.onChange?.(state)
  }

  /** Runs a store mutation, then reconciles navigation exactly once and emits once. */
  private batch<T>(fn: () => T): T {
    this.batchDepth += 1
    try {
      return fn()
    } finally {
      this.batchDepth -= 1
      if (this.batchDepth === 0) {
        this.reconcile()
        this.emit()
      }
    }
  }

  private setNav(patch: Partial<MerchantNavState>): void {
    this.nav = { ...this.nav, ...patch }
  }

  /** Navigates to `route` and applies its docs48 default focus (or an explicit focus id). */
  private go(route: MerchantRoute, focusId?: string, patch: Partial<MerchantNavState> = {}): void {
    // M10 phase 2: navigation ends any decorative sequence (the next frame is static).
    this.cancelMotion()
    const leavingHub = this.nav.route === 'NEW_CHARGE_HUB' && route !== 'NEW_CHARGE_HUB'
    if (this.nav.route === 'VOICE_CHARGE' && route !== 'VOICE_CHARGE') {
      // Leaving voice: close the mic and drop any running session first (discard_draft).
      if (this.store.getState().voice !== null) {
        this.batchDepth += 1
        try {
          this.store.cancelMerchantVoice()
        } finally {
          this.batchDepth -= 1
        }
      }
      if (patch.voice === undefined) this.setNav({ voice: IDLE_VOICE_CHARGE })
      // M8C (docs/67 §3.3): leaving Ask Till clears the server-side assistant context.
      if (backendCapabilities(this.store.getState()).assistant) {
        this.sendRawCommand({ type: 'assistant_reset' })
      }
    }
    if (!HUB_FORM_ROUTES.has(route) && patch.voiceFilled === undefined && this.nav.voiceFilled !== null) {
      this.setNav({ voiceFilled: null })
    }
    if (route !== 'HISTORY_LIST' && route !== 'HISTORY_DETAIL' && this.nav.history !== EMPTY_HISTORY_PAGING) {
      // Leaving history drops loaded pages and any outstanding request: a late reply is ignored.
      this.setNav({ history: EMPTY_HISTORY_PAGING })
    }
    this.setNav({
      ...patch,
      route,
      notice: patch.notice ?? null,
      awaitingPrepare: leavingHub ? false : (patch.awaitingPrepare ?? this.nav.awaitingPrepare),
    })
    const flow = this.store.getState()
    if (route === 'ACTIVE_ORDER_QUEUE') {
      // Anchor the queue to a concrete order code so newer orders never move it.
      this.setNav({ queueCode: resolveQueueOrder(this.nav, flow)?.code ?? null })
    }
    const target = focusId ?? defaultFocusId(route, this.ctx(flow))
    const rows = this.rowsFor(route, flow)
    const idx = resolveFocusIndex(rows, target, 0)
    this.setNav({ focusId: rows[idx]?.id ?? null, focusIndexHint: idx })
    // The voice sub-state just received its default focus; later re-focus only on a change.
    this.lastVoiceSubstate = route === 'VOICE_CHARGE' ? voiceChargeSubstate(this.ctx(flow)) : null
    if (route !== 'PAID_CELEBRATION') this.clearCelebrationTimer()
  }

  // -------------------------------------------------------------------------
  // Reconciliation (snapshot / connection driven; never moves focus)
  // -------------------------------------------------------------------------

  private block(reason: BlockReason, terms: ConfirmDraftMessage | null, draftId: string | null): void {
    const evaluation = terms ? evaluateConfirmTerms(terms, this.nav.selection) : null
    this.go('CONFIRM_BLOCKED', undefined, {
      block: {
        reason,
        draftId,
        terms,
        mismatch: evaluation?.mismatch ?? null,
        selection: this.nav.selection,
      },
      confirm: null,
    })
  }

  /**
   * M8: keeps VOICE_CHARGE consistent with the store's voice session. A session that ended
   * without a proposal (server/mic/format error, watcher, disconnect) becomes VOICE_ERROR, or
   * READY/the retained proposal after a disconnect. A new sub-state gets its default focus.
   */
  private syncVoice(flow: TillFlowState, connected: boolean, healthy: boolean): void {
    const v = this.nav.voice
    if (v.phase === 'ACTIVE' && flow.voice === null) {
      if (!connected) {
        this.setNav({ voice: this.restoredVoice(v), notice: 'Disconnected: speak again' })
      } else {
        const message = !healthy
          ? 'Charges paused: watcher'
          : (this.store.getVoiceErrorMessage() ?? 'Voice interrupted; speak again')
        const kind: VoiceErrorKind = !healthy ? 'watcher' : classifyVoiceError(message)
        this.setNav({ voice: { ...v, phase: 'ERROR', refusal: null, error: { kind, message } } })
      }
    }
    if (this.nav.route !== 'VOICE_CHARGE') {
      this.lastVoiceSubstate = null
      return
    }
    const sub = voiceChargeSubstate(this.ctx(flow))
    if (sub !== this.lastVoiceSubstate) {
      this.lastVoiceSubstate = sub
      const rows = this.rowsFor('VOICE_CHARGE', flow)
      const idx = resolveFocusIndex(rows, defaultFocusId('VOICE_CHARGE', this.ctx(flow)), 0)
      this.setNav({ focusId: rows[idx]?.id ?? null, focusIndexHint: idx })
    }
  }

  /** The screen to return to when a run ends without a result: the retained proposal, else READY. */
  private restoredVoice(v: VoiceChargeState): VoiceChargeState {
    // M8C: an accepted answer or clarification is local read-only state; keep it inspectable.
    if (v.answer !== null) return { ...v, phase: 'ANSWER', base: null, refusal: null, error: null }
    if (v.clarify !== null) return { ...v, phase: 'CLARIFY', base: null, refusal: null, error: null }
    if (v.proposal === null) return IDLE_VOICE_CHARGE
    return {
      ...v,
      phase: v.proposal.candidates.length > 0 ? 'AMBIGUITY' : 'PROPOSAL',
      base: null,
      answer: null,
      clarify: null,
      simulation: v.proposal.simulation,
      refusal: null,
      error: null,
    }
  }

  private reconcile(): void {
    if (this.exited) return
    // M10 phase 2: disconnect, Animations off / reduced motion, a replaced draft or order, or a
    // screen change ends the sequence before anything else is reconciled.
    if (this.motion !== null && !this.motionStillValid()) this.cancelMotion()
    const flow = this.store.getState()
    const connected = flow.connection === 'authenticated' && flow.snapshot !== null
    const healthy = connected && flow.snapshot?.watcher.status === 'healthy'
    this.syncVoice(flow, connected, healthy)

    if (!connected) {
      if (this.hydrated) this.resyncAfterReconnect = true
      if (this.nav.awaitingPrepare) this.setNav({ awaitingPrepare: false })
      // M7C read-only requests cannot be answered on a closed socket.
      if (this.nav.history.pending) this.setNav({ history: { ...this.nav.history, pending: null } })
      if (this.nav.detail?.audit === 'loading') this.setNav({ detail: { ...this.nav.detail, audit: 'unavailable' } })
      if (this.nav.route === 'CONFIRM_CHARGE' && this.nav.confirm) {
        const c = this.nav.confirm
        this.block(c.sent ? 'confirm_outcome_unknown' : 'connection_lost', c.terms, c.draftId)
      } else if (this.nav.route === 'CANCEL_CONFIRM') {
        this.go('ACTIVE_ORDER_QUEUE', undefined, { cancel: null })
      } else if (this.nav.route === 'PAID_CELEBRATION') {
        this.go(flow.openOrders.length > 0 ? 'ACTIVE_ORDER_QUEUE' : 'HOME_DASHBOARD', undefined, {
          celebration: null,
        })
      }
      this.reconcileExpiry(flow)
      this.reanchorFocus(flow)
      return
    }

    if (!this.hydrated) {
      this.hydrated = true
      // Boot -> Home: apply Home's default focus now that alerts are known. Earlier
      // disconnected reconciles may already have anchored focus to row 0 before any snapshot.
      if (this.nav.route === 'HOME_DASHBOARD') {
        this.go('HOME_DASHBOARD')
      }
    }

    // Confirm card: the server draft must still be the one on screen.
    if (this.nav.route === 'CONFIRM_CHARGE' && this.nav.confirm) {
      const c = this.nav.confirm
      const draft = flow.draft
      if (!draft || draft.draft_id !== c.draftId) {
        const created = c.sent
          ? flow.openOrders.find(o => !c.knownCodes.includes(o.code)) ?? null
          : null
        if (created) {
          this.go('ACTIVE_ORDER_QUEUE', undefined, {
            confirm: null,
            queueCode: created.code,
          })
          this.startMotion('request_sent', created.code)
        } else {
          this.block(healthy ? 'draft_invalid' : 'watcher_unhealthy', c.terms, c.draftId)
        }
      } else if (!healthy) {
        this.block('watcher_unhealthy', c.terms, c.draftId)
      }
    }

    // Paid detection (store detects newly observed live transitions only).
    const paid = flow.paidView?.isCelebration ? flow.paidView.order : null
    if (paid && paid.code !== this.lastSeenCelebrationCode) {
      this.lastSeenCelebrationCode = paid.code
      const watching =
        this.nav.route === 'ACTIVE_ORDER_QUEUE' ||
        (this.nav.route === 'CANCEL_CONFIRM' && this.nav.cancel?.code === paid.code)
      if (watching) {
        this.go('PAID_CELEBRATION', undefined, { celebration: paid, cancel: null })
        this.startCelebrationTimer(paid.code)
        this.startMotion('paid', paid.code)
      }
    }

    // Cancel target must still be open; otherwise return to the queue (no cancel possible).
    if (this.nav.route === 'CANCEL_CONFIRM') {
      const code = this.nav.cancel?.code
      const stillOpen = code ? flow.openOrders.find(o => o.code === code) : undefined
      if (!stillOpen) {
        this.go('ACTIVE_ORDER_QUEUE', undefined, { cancel: null, notice: 'Order no longer open' })
      } else {
        this.setNav({ cancel: { code: stillOpen.code, order: stillOpen } })
      }
    }

    // Queue anchor: only re-pin when the anchored order is no longer open.
    if (this.nav.route === 'ACTIVE_ORDER_QUEUE') {
      const anchored = this.nav.queueCode
        ? flow.openOrders.some(o => o.code === this.nav.queueCode)
        : false
      if (!anchored) this.setNav({ queueCode: resolveQueueOrder(this.nav, flow)?.code ?? null })
    }

    // Keep detail readable with the freshest snapshot copy (same code).
    if (this.nav.detail) {
      const fresh = findSnapshotOrder(flow, this.nav.detail.code)
      if (fresh) this.setNav({ detail: { ...this.nav.detail, order: fresh } })
    }

    this.reconcileExpiry(flow)
    this.reanchorFocus(flow)
  }

  /** If the anchored row vanished (e.g. order removed), settle on the nearest row by index. */
  private reanchorFocus(flow: TillFlowState): void {
    const rows = this.rowsFor(this.nav.route, flow)
    if (rows.length === 0) return
    const idx = resolveFocusIndex(rows, this.nav.focusId, this.nav.focusIndexHint)
    const id = rows[idx].id
    if (id !== this.nav.focusId || idx !== this.nav.focusIndexHint) {
      this.setNav({ focusId: id, focusIndexHint: idx })
    }
  }

  // -------------------------------------------------------------------------
  // M12 glasses expiration notice (docs/88 §4.A)
  // -------------------------------------------------------------------------

  /** True while an Ask Till voice phase or result view is on screen. */
  private expiryVoiceActive(flow: TillFlowState): boolean {
    return this.nav.voice.phase !== 'IDLE' || flow.voice !== null
  }

  /** True while the notice must wait: guard, card/celebration, voice phase, charge editing. */
  private expiryBusy(flow: TillFlowState): boolean {
    return expiryNoticeBusy({
      route: this.nav.route,
      guardActive: this.effectiveScreen(flow) !== this.nav.route,
      voiceActive: this.expiryVoiceActive(flow),
    })
  }

  private clearExpiryTimer(): void {
    if (this.expiryTimer !== null) {
      this.scheduler.clearTimeout(this.expiryTimer)
      this.expiryTimer = null
    }
  }

  /** Stops the showing notice (it has been seen; its code stays deduplicated this session). */
  private dismissExpiryNotice(): void {
    this.clearExpiryTimer()
    this.expiryShowing = null
  }

  /** True when a notice was showing (the caller then re-renders; the gesture is consumed). */
  private dismissExpiryNoticeIfShowing(): boolean {
    if (this.expiryShowing === null) return false
    this.dismissExpiryNotice()
    return true
  }

  /** Shows the next queued notice when the seller is idle; starts its fixed timer. */
  private pumpExpiryNotice(): void {
    if (this.exited || this.expiryShowing !== null) return
    const flow = this.store.getState()
    if (this.expiryBusy(flow)) return
    const next = this.expiryTracker.queue.shift()
    if (next === undefined) return
    this.expiryShowing = next
    this.clearExpiryTimer()
    this.expiryTimer = this.scheduler.setTimeout(() => {
      this.expiryTimer = null
      this.expiryShowing = null
      // Fixed period elapsed: return to the screen beneath (it never moved), then show
      // the next queued notice when the seller is idle.
      this.pumpExpiryNotice()
      this.emit()
    }, this.expiryNoticeDurationMs)
  }

  /** One reconciliation pass: yield to busy screens, detect new expiries, pump the queue. */
  private reconcileExpiry(flow: TillFlowState): void {
    if (this.expiryShowing !== null && this.expiryBusy(flow)) {
      // A card / voice phase / edit screen arrived: the notice never interrupts it.
      this.dismissExpiryNotice()
    }
    detectExpiryNotices(this.expiryTracker, flow.openOrders, flow.recentTerminalOrders)
    this.pumpExpiryNotice()
  }

  /** Drops every queued notice (kept for explicit exits; `expired` is never factually stale). */
  private dropExpiryNotices(): void {
    this.expiryTracker.queue.length = 0
    this.dismissExpiryNotice()
  }

  // -------------------------------------------------------------------------
  // WebSocket inputs (main.ts wires TillWsClient callbacks here)
  // -------------------------------------------------------------------------

  setUnpaired(message?: string): void {
    this.batch(() => this.store.setUnpaired(message))
  }

  /**
   * M9 (docs/72 §8): the FULL session reset for "Switch merchant" and the defensive
   * merchant-change rule. Beyond `setUnpaired` (store transient state) this also returns the
   * navigator to its initial state: route/focus, hub selection, history paging and detail
   * caches, Ask Till context/answer/clarification state, the pending cancel/confirm/block
   * contexts and every internal reconciliation cache. Nothing from the previous merchant can
   * render afterwards.
   */
  resetSessionToUnpaired(message?: string): void {
    this.batch(() => {
      // M8C (docs/67 §3.3): the reset navigates away from every screen; when it leaves an
      // Ask Till run the server context is cleared exactly when `go()` would have.
      if (this.nav.route === 'VOICE_CHARGE' && backendCapabilities(this.store.getState()).assistant) {
        this.sendRawCommand({ type: 'assistant_reset' })
      }
      this.nav = initialNavState()
      this.hydrated = false
      this.resyncAfterReconnect = false
      this.lastSeenCelebrationCode = null
      this.lastVoiceSubstate = null
      this.lastTimedText = null
      this.formatCheck = null
      this.cancelMotion()
      this.historyRefsKey = null
      this.historyRefsBase = null
      this.historyRefs = null
      this.clearCelebrationTimer()
      // M12: a fresh session re-arms the expiration notice per docs/88 §4.A ("per session").
      this.expiryTracker = createExpiryNoticeTracker()
      this.dismissExpiryNotice()
      this.store.resetAllSessionState(message)
    })
  }

  setConnecting(): void {
    this.batch(() => this.store.setConnecting())
  }

  setAuthenticating(): void {
    this.batch(() => this.store.setAuthenticating())
  }

  handleDisconnected(reason: string, meta?: WsDisconnectMeta): void {
    this.batch(() => this.store.handleDisconnected(reason, meta))
  }

  handleAuthRejected(reason: string): void {
    this.batch(() => this.store.handleAuthRejected(reason))
  }

  handleOriginRejected(reason: string): void {
    this.batch(() => this.store.handleOriginRejected(reason))
  }

  applySnapshot(snapshot: SnapshotMessage, isFirstOnConnection: boolean): void {
    // M9 defensive rule (docs/72 §8): a snapshot whose merchant.id differs from the one the
    // current client state was built on triggers the SAME full reset as switching merchants,
    // BEFORE anything from it renders. A first merchant (baseline null) is adopted additively.
    const incomingMerchantId = snapshot.merchant?.id ?? null
    const baselineMerchantId = this.store.getSessionMerchantId()
    if (incomingMerchantId !== null && baselineMerchantId !== null && incomingMerchantId !== baselineMerchantId) {
      this.resetSessionToUnpaired('Merchant changed; session state cleared')
    }
    const resync = isFirstOnConnection && this.resyncAfterReconnect
    this.batch(() => {
      this.store.applySnapshot(snapshot, isFirstOnConnection)
      if (resync) {
        this.resyncAfterReconnect = false
        // Reconnect recovery: re-request an authoritative snapshot before any further action.
        this.store.requestSnapshot()
      }
    })
  }

  /**
   * Server `confirm` frame. Shown only when it answers this connection's `prepare_charge`
   * while the seller is still on the hub; anything else is discarded server-side and ignored.
   */
  handleConfirmDraft(draft: ConfirmDraftMessage): void {
    if (this.exited) return
    const flow = this.store.getState()
    const solicited =
      this.nav.awaitingPrepare &&
      this.nav.route === 'NEW_CHARGE_HUB' &&
      flow.connection === 'authenticated' &&
      draft.voice_id === undefined
    if (!solicited) {
      this.batch(() => this.store.discardUnsolicitedDraft())
      return
    }
    this.batch(() => {
      this.store.handleConfirmDraft(draft)
      const state = this.store.getState()
      const terms: ConfirmDraftMessage = { ...draft, alternatives: [...(draft.alternatives ?? [])] }
      const evaluation = evaluateConfirmTerms(terms, this.nav.selection)
      if (evaluation.blockReason !== null) {
        this.setNav({ awaitingPrepare: false })
        this.block(evaluation.blockReason, terms, draft.draft_id)
        return
      }
      this.go('CONFIRM_CHARGE', 'discard', {
        awaitingPrepare: false,
        block: null,
        confirm: {
          draftId: draft.draft_id,
          terms,
          sent: false,
          knownCodes: [
            ...state.openOrders.map(o => o.code),
            ...state.recentTerminalOrders.map(o => o.code),
          ],
        },
      })
      // M10 phase 2: the card is complete in this first frame; the accent follows (if enabled).
      if (!this.buildState(this.store.getState()).lensView.confirmationBlocked) {
        this.startMotion('confirm_card', draft.draft_id)
      }
    })
  }

  handleServerError(error: ServerErrorMessage): void {
    const activeVoiceId = this.store.getState().voice?.voiceId ?? null
    this.batch(() => {
      const wasAwaiting = this.nav.awaitingPrepare
      this.store.handleServerError(error)
      // M7C read-only refusals (fixed server texts). Errors are uncorrelated, so only these exact
      // messages end an outstanding request; anything else leaves it to be retried.
      // Any refusal while the seller waits on detail provenance ends the wait (the detail
      // screen issues no other command), so the audit line never stays "loading".
      if (this.nav.route === 'HISTORY_DETAIL' && this.nav.detail?.audit === 'loading') {
        this.setNav({ detail: { ...this.nav.detail, audit: 'unavailable' } })
      }
      if ((error.message === 'Invalid cursor' || error.message === 'Invalid page request') && this.nav.history.pending) {
        this.setNav({ history: { ...this.nav.history, pending: null }, notice: 'Older orders unavailable' })
      }
      if (wasAwaiting) {
        this.setNav({ awaitingPrepare: false, notice: error.message || 'Prepare refused' })
      } else if (this.nav.route === 'ACTIVE_ORDER_QUEUE') {
        this.setNav({ notice: error.message || 'Request refused' })
      }
    })
    if (error.voice_id !== undefined || error.stage === 'voice') {
      this.store.recordVoiceResultVisible(error.voice_id ?? activeVoiceId ?? undefined)
    }
  }

  /**
   * M7C (c) `orders_page`. Accepted only as the reply to the outstanding `list_orders` request
   * (same `before` cursor) while history paging is active; stale or unsolicited pages are ignored.
   * Never moves focus, except from `[Load Older]` to the first newly loaded order row.
   */
  handleOrdersPage(message: OrdersPageMessage): void {
    if (this.exited) return
    const paging = this.nav.history
    const onHistory = this.nav.route === 'HISTORY_LIST' || this.nav.route === 'HISTORY_DETAIL'
    if (!onHistory || paging.pending === null || paging.pending.before !== message.before) return
    if (!backendCapabilities(this.store.getState()).listOrders) return
    this.batch(() => {
      const known = new Set(paging.orders.map(o => o.code))
      const added = message.orders.filter(o => !known.has(o.code))
      const flow = this.store.getState()
      const visibleBefore = new Set(this.rowsFor('HISTORY_LIST', flow).map(r => r.id))
      this.setNav({
        history: {
          orders: [...paging.orders, ...added.map(o => ({ ...o }))],
          nextBefore: message.next_before,
          loaded: true,
          pending: null,
        },
      })
      if (this.nav.route === 'HISTORY_LIST' && this.nav.focusId === 'older') {
        const rows = this.rowsFor('HISTORY_LIST', flow)
        const firstNew = rows.findIndex(r => r.id.startsWith('order:') && !visibleBefore.has(r.id))
        if (firstNew >= 0) this.setNav({ focusId: rows[firstNew].id, focusIndexHint: firstNew })
      }
    })
  }

  /**
   * M7C (d) `order_detail`. Applied only to the detail currently on screen for the same code;
   * anything else (a detail the seller already left) is ignored. Display only.
   */
  handleOrderDetail(message: OrderDetailMessage): void {
    if (this.exited) return
    const detail = this.nav.detail
    if (this.nav.route !== 'HISTORY_DETAIL' || !detail || detail.code !== message.order.code) return
    if (detail.audit !== 'loading' && detail.audit !== 'loaded') return
    this.batch(() => {
      const fresh = findSnapshotOrder(this.store.getState(), detail.code)
      this.setNav({
        detail: {
          ...detail,
          order: fresh ?? { ...message.order },
          audit: 'loaded',
          reconciliation: message.reconciliation,
          // M12 (docs/88 §2.1): optional; `null` on an older server keeps the M11 detail.
          exceptions: message.exceptions ?? null,
        },
      })
    })
  }

  // Voice frames: the live mic stays gated; simulated voice is not routed through M7B screens.
  handleVoiceListening(message: ListeningMessage): void {
    // M8C (docs/67 §3.1): the ACK's `endpoint` overrides the snapshot for the silence hint.
    if (message.endpoint !== undefined) this.setNav({ voiceEndpoint: message.endpoint })
    this.batch(() => this.store.handleVoiceListening(message))
  }

  handleVoiceTranscript(message: TranscriptMessage): void {
    this.batch(() => this.store.handleVoiceTranscript(message))
  }

  handleVoiceProcessing(message: ProcessingMessage): void {
    this.batch(() => this.store.handleVoiceProcessing(message))
  }

  handleVoiceMetrics(message: VoiceMetricsMessage): void {
    this.batch(() => this.store.handleVoiceMetrics(message))
  }

  /**
   * M8 `voice_proposal`: applied only to the run on screen (same voice_id, store-verified).
   * It never prepares, confirms or changes the hub: it only becomes a proposal screen. Late,
   * stale or unsolicited frames are ignored.
   */
  handleVoiceProposal(message: VoiceProposalMessage): void {
    if (this.exited) return
    const v = this.nav.voice
    if (this.nav.route !== 'VOICE_CHARGE' || v.phase !== 'ACTIVE') return
    let accepted = false
    this.batch(() => {
      if (!this.store.handleVoiceProposal(message)) return
      accepted = true
      const flow = this.store.getState()
      const base = v.base ?? selectionAsBase(this.nav.selection)
      const prior = v.base !== null && v.proposal !== null ? v.proposal : null
      const outcome = mergeVoiceProposal(message, base, prior, fullCustomerRoster(flow))
      const simulation = message.simulation || v.simulation
      if (outcome.kind === 'refused') {
        this.setNav({
          voice: {
            ...v,
            phase: 'REFUSED',
            base: null,
            // M8C: a refusal replaces an old ANSWER/CLARIFY view; the M8 rule that a prior
            // (non-ambiguous) proposal is RETAINED for [Back to Proposal] is unchanged.
            answer: null,
            clarify: null,
            simulation,
            refusal: { transcript: message.transcript, message: outcome.message },
            error: null,
          },
        })
        return
      }
      this.setNav({
        voice: {
          phase: outcome.proposal.candidates.length > 0 ? 'AMBIGUITY' : 'PROPOSAL',
          base: null,
          proposal: { ...outcome.proposal, simulation },
          answer: null,
          clarify: null,
          simulation,
          refusal: null,
          error: null,
        },
      })
    })
    if (accepted) {
      this.store.recordVoiceResultVisible(message.voice_id)
    }
  }

  /**
   * M8B `voice_navigate` (docs/61 §3 C-7, docs/63):
   * - Applied ONLY when the backend advertises `voice_navigate`, the route is still `VOICE_CHARGE`,
   *   `voice_id` matches the active run, and the store phase is `processing`.
   * - Navigates via `this.go()` so guard screens win if disconnected.
   * - Preserves `nav.selection` (customer and amount) across navigation.
   * - Never emits `prepare_charge`, `confirm`, `cancel`, or `discard_draft`.
   */
  handleVoiceNavigate(message: VoiceNavigateMessage): void {
    if (this.exited) return
    const flow = this.store.getState()
    if (!backendCapabilities(flow).voiceNavigate) return
    const v = this.nav.voice
    if (this.nav.route !== 'VOICE_CHARGE' || v.phase !== 'ACTIVE') return
    const targetRoute = VOICE_NAVIGATE_ROUTE_MAP[message.target]
    if (!targetRoute) return
    let accepted = false
    this.batch(() => {
      if (!this.store.handleVoiceNavigate(message)) return
      accepted = true
      const simulation = message.simulation || v.simulation
      const notice = voiceNavigateAckLabel(message.target, simulation)
      this.go(targetRoute, undefined, {
        voice: IDLE_VOICE_CHARGE,
        notice,
      })
    })
    if (accepted) {
      this.store.recordVoiceResultVisible(message.voice_id)
    }
  }

  /**
   * M8C `assistant_answer` (docs/67 §3.2, §5):
   * - Applied ONLY when the backend advertises `assistant`, the route is still the Ask Till
   *   screen (VOICE_CHARGE), the run is the one on screen (`phase === 'ACTIVE'`), and the
   *   store accepts its `voice_id` for the active session; anything else is stale and dropped.
   * - Becomes the read-only ANSWER state (title + lines exactly as sent; Down pages items).
   * - Never emits `prepare_charge`, `confirm`, `cancel`, or `discard_draft`.
   */
  handleAssistantAnswer(message: AssistantAnswerMessage): void {
    if (this.exited) return
    const flow = this.store.getState()
    if (!backendCapabilities(flow).assistant) return
    const v = this.nav.voice
    if (this.nav.route !== 'VOICE_CHARGE' || v.phase !== 'ACTIVE') return
    let accepted = false
    this.batch(() => {
      if (!this.store.handleAssistantAnswer(message)) return
      accepted = true
      const answer: AssistantAnswerView = {
        voiceId: message.voice_id,
        query: message.query,
        title: message.title,
        // M12 (docs/87 observation 4): an EMPTY sent line carries nothing to read; it is
        // dropped here so it can never produce a blank answer page. Non-empty lines stay
        // exactly as sent (their text is unchanged, so no pinned expectation moves).
        lines: message.lines.filter(line => line.length > 0),
        items: message.items.map(item => ({ ...item })),
        transcript: message.transcript,
        simulation: message.simulation || v.simulation,
      }
      this.setNav({
        voice: {
          phase: 'ANSWER',
          base: null,
          proposal: null,
          answer,
          clarify: null,
          simulation: answer.simulation,
          refusal: null,
          error: null,
        },
      })
    })
    if (accepted) {
      this.store.recordVoiceResultVisible(message.voice_id)
    }
  }

  /**
   * M8C `assistant_clarify` (docs/67 §3.2, §3.4 rule 2, §5):
   * - Same acceptance rules as `handleAssistantAnswer` (capability, route, active run, voice_id).
   * - Replaces the screen with a clarification: the candidates as a pick list plus Speak Again
   *   and Back. Any customer previously shown for that proposal is CLEARED, never kept; a
   *   stated amount may be kept (the amount Ask Till showed when the run started), but the
   *   proposal stays incomplete until a roster customer is picked.
   * - Candidates are re-validated against the CURRENT roster; unknown ones are dropped.
   * - Never emits `prepare_charge`, `confirm`, `cancel`, or `discard_draft`.
   */
  handleAssistantClarify(message: AssistantClarifyMessage): void {
    if (this.exited) return
    const flow = this.store.getState()
    if (!backendCapabilities(flow).assistant) return
    const v = this.nav.voice
    if (this.nav.route !== 'VOICE_CHARGE' || v.phase !== 'ACTIVE') return
    let accepted = false
    this.batch(() => {
      if (!this.store.handleAssistantClarify(message)) return
      accepted = true
      const roster = fullCustomerRoster(flow)
      const candidates = roster === null
        ? []
        : message.candidates.filter(
            c => roster.some(r => r.customer_id === c.customer_id && r.username === c.username),
          )
      // docs/70: the amount stated with this clarification wins; otherwise the shown amount is kept.
      // The customer is never kept (docs/67 §3.4 rule 2).
      const keptAmount = message.amount_nano !== null && isValidNanoString(message.amount_nano)
        ? message.amount_nano
        : v.base !== null && isValidNanoString(v.base.amountNano) ? v.base.amountNano : null
      const clarify: AssistantClarifyView = {
        voiceId: message.voice_id,
        reason: message.reason,
        question: message.question,
        heard: message.heard,
        candidates,
        amountNano: keptAmount,
        transcript: message.transcript,
        simulation: message.simulation || v.simulation,
      }
      this.setNav({
        voice: {
          phase: 'CLARIFY',
          base: null,
          proposal: null, // the previously shown customer is cleared, never kept
          answer: null,
          clarify,
          simulation: clarify.simulation,
          refusal: null,
          error: null,
        },
      })
    })
    if (accepted) {
      this.store.recordVoiceResultVisible(message.voice_id)
    }
  }

  /**
   * M8C `capture_stats` (docs/67 §3.6): per-run diagnostics for the companion only.
   * The store accepts it for the active or last accepted run; everything else is stale.
   */
  handleCaptureStats(message: CaptureStatsMessage): void {
    if (this.exited) return
    this.batch(() => this.store.handleCaptureStats(message))
  }

  /**
   * M8B latency helper: records when the host/controller committed the rendered voice result to
   * the display (updates `flow.lastVoiceMetrics.clientDeltaMs` and `eosToVisibleMs`).
   */
  recordVoiceResultVisible(voiceId?: string, visibleAtMs?: number): number | null {
    return this.store.recordVoiceResultVisible(voiceId, visibleAtMs)
  }

  /**
   * Companion `?preview=1` panel only (manager decision 7): runs the offline simulated voice
   * path (`listen_start {simulation:true, simulation_text}`) on the Ask Till screen. No mic
   * opens; the result is labelled simulated and only fills the form, answers, clarifies, or
   * (backend `voice_navigate` capability) jumps to one of the six top-level screens. The
   * result always comes from the connected backend; the client never fabricates a snapshot,
   * a capability, or a result. M8C: reachable from Home and Ask Till only (the M8B voice
   * rows on other screens are gone).
   */
  startSimulatedVoice(text?: string): { started: boolean; reason: string } {
    if (this.exited) return { started: false, reason: 'Exited' }
    const flow = this.store.getState()
    const screen = this.effectiveScreen(flow)
    const allowedFromScreen = screen === 'HOME_DASHBOARD' || screen === 'VOICE_CHARGE'
    if (!allowedFromScreen) return { started: false, reason: 'Open Home or Ask Till first' }
    if (flow.voice !== null) return { started: false, reason: 'Voice already active' }
    let result = { started: false, reason: 'Voice start not sent' }
    this.batch(() => {
      if (this.nav.route !== 'VOICE_CHARGE') this.go('VOICE_CHARGE', undefined, { voice: IDLE_VOICE_CHARGE })
      result = this.startVoiceRun(true, text)
    })
    return result
  }

  // -------------------------------------------------------------------------
  // TillG2FlowTarget (native gestures)
  // -------------------------------------------------------------------------

  /** Up (`direction = -1`) / Down (`+1`): focus only (or stepper value while editing). */
  handleScroll(direction: -1 | 1): void {
    if (this.exited) return
    // M10 phase 2: input always wins over decoration: the gesture is handled exactly as with
    // Animations off (the frame it produces is static), never delayed.
    const settled = this.cancelMotion()
    // M12: a scroll while the expiration notice is on the lens only dismisses it (docs/88
    // §4.A "all gestures outside the notice" stay untouched; the notice adds no command).
    if (this.dismissExpiryNoticeIfShowing()) {
      this.emit()
      return
    }
    this.scrollInner(direction)
    if (settled) this.emitIfChanged()
    // M12: a scroll cannot leave a busy screen, but a deferred notice may be waiting.
    this.pumpExpiryNotice()
    this.emitIfChanged()
  }

  private scrollInner(direction: -1 | 1): void {
    const flow = this.store.getState()
    const screen = this.effectiveScreen(flow)
    if (screen !== this.nav.route) return // guard screens: single row

    if (screen === 'AMOUNT_CUSTOM' && this.nav.stepper.editing) {
      // Up increments, Down decrements (docs48 4B): snap to the stage grid, clamp, never wrap.
      // At a limit the value stays put and the lens shows `Max 20 GRAM` / `Min 0.1 GRAM`.
      const { valueNano, stage } = this.nav.stepper
      this.setNav({ stepper: { ...this.nav.stepper, valueNano: stepEditorValue(valueNano, stage, direction) } })
      this.emit()
      return
    }

    const rows = this.rowsFor(screen, flow)
    if (rows.length === 0) return
    const idx = resolveFocusIndex(rows, this.nav.focusId, this.nav.focusIndexHint)
    const next = CLAMPED_FOCUS_SCREENS.has(screen)
      ? Math.min(rows.length - 1, Math.max(0, idx + direction))
      : (idx + direction + rows.length) % rows.length
    this.setNav({ focusId: rows[next].id, focusIndexHint: next, notice: null })
    this.emit()
  }

  /** Click: activates the focused row of the visible screen. */
  handleTap(): void {
    if (this.exited) return
    const settled = this.cancelMotion()
    // M12 (docs/88 §4.A): a Tap while the expiration notice is on the lens dismisses it
    // early and is CONSUMED - the row beneath is never activated under the notice.
    if (this.dismissExpiryNoticeIfShowing()) {
      this.emit()
      return
    }
    this.tapInner()
    if (settled) this.emitIfChanged()
    // M12: the tap may have LEFT a busy screen (a card, voice or the charge editor); a
    // deferred expiration notice is shown the moment the seller is idle again.
    this.pumpExpiryNotice()
    this.emitIfChanged()
  }

  private tapInner(): void {
    if (this.exited) return
    const flow = this.store.getState()
    const screen = this.effectiveScreen(flow)
    const rows = this.rowsFor(screen, flow)
    const idx = this.focusIndexFor(screen, rows)
    const rowId = rows[idx]?.id
    if (!rowId) return
    this.activate(screen, rowId, flow)
  }

  private activate(screen: MerchantScreenId, rowId: string, flow: TillFlowState): void {
    switch (screen) {
      case 'BOOT_CONNECTING':
      case 'GUARD_UNPAIRED':
      case 'GUARD_ORIGIN':
      case 'GUARD_OFFLINE':
        this.onRetryConnection?.()
        this.emit()
        return
      case 'HOME_DASHBOARD':
        return this.navigate(
          ({
            new: 'NEW_CHARGE_HUB',
            queue: 'ACTIVE_ORDER_QUEUE',
            history: 'HISTORY_LIST',
            summary: 'DAILY_SUMMARY',
            status: 'SETTINGS_STATUS',
            voice: 'VOICE_CHARGE',
          } as Record<string, MerchantRoute>)[rowId],
          undefined,
          rowId === 'voice' ? { voice: IDLE_VOICE_CHARGE } : {},
        )
      case 'NEW_CHARGE_HUB':
        if (rowId === 'prepare') return this.prepareDraft(flow)
        if (rowId === 'customer') return this.navigate('CUSTOMER_SELECT')
        if (rowId === 'amount') return this.navigate('AMOUNT_PRESET')
        return this.navigate('HOME_DASHBOARD')
      case 'CUSTOMER_SELECT':
        return this.activateCustomer(rowId, flow)
      case 'AMOUNT_PRESET':
        if (rowId.startsWith('preset:')) {
          this.setNav({
            selection: { ...this.nav.selection, amountNano: rowId.slice('preset:'.length) },
            voiceFilled: this.manualFill('amount'),
          })
          return this.navigate('NEW_CHARGE_HUB', 'prepare')
        }
        if (rowId === 'custom') return this.openStepper()
        return this.navigate('NEW_CHARGE_HUB', 'amount')
      case 'AMOUNT_CUSTOM':
        return this.activateStepper(rowId)
      case 'CONFIRM_CHARGE':
        if (rowId === 'send') return this.sendConfirm(flow)
        return this.discardAndReturnToHub()
      case 'CONFIRM_BLOCKED':
        if (rowId === 'reprepare') return this.discardAndReturnToHub()
        this.batch(() => {
          this.store.discardDraft()
          this.go('HOME_DASHBOARD', undefined, { block: null, confirm: null })
        })
        return
      case 'ACTIVE_ORDER_QUEUE':
        return this.activateQueue(rowId, flow)
      case 'CANCEL_CONFIRM':
        if (rowId === 'cancel') return this.sendCancel(flow)
        return this.navigate('ACTIVE_ORDER_QUEUE', undefined, { cancel: null })
      case 'PAID_CELEBRATION':
        if (rowId === 'new') return this.navigate('NEW_CHARGE_HUB', undefined, { celebration: null })
        return this.navigate(
          flow.openOrders.length > 0 ? 'ACTIVE_ORDER_QUEUE' : 'HOME_DASHBOARD',
          undefined,
          { celebration: null },
        )
      case 'HISTORY_LIST':
        return this.activateHistory(rowId, flow)
      case 'HISTORY_DETAIL':
        return this.activateDetail(rowId)
      case 'DAILY_SUMMARY':
        if (rowId === 'orders') return this.navigate('HISTORY_LIST', undefined, { historyFilter: 'ALL' })
        if (rowId === 'new') return this.navigate('NEW_CHARGE_HUB')
        return this.navigate('HOME_DASHBOARD')
      case 'SETTINGS_STATUS':
        if (rowId === 'page') {
          this.setNav({ settingsPage: this.nav.settingsPage === 1 ? 2 : 1 })
          this.emit()
          return
        }
        if (rowId === 'sync') {
          this.batch(() => this.store.requestSnapshot())
          return
        }
        return this.navigate('HOME_DASHBOARD')
      case 'VOICE_CHARGE':
        return this.activateVoice(rowId, flow)
    }
  }

  // -------------------------------------------------------------------------
  // M8 VOICE_CHARGE (docs/58, docs/59). Voice NEVER sends prepare_charge or confirm.
  // -------------------------------------------------------------------------

  private activateVoice(rowId: string, flow: TillFlowState): void {
    const v = this.nav.voice
    // M8C ANSWER: every `page:N` row is read-only; Click never acts (docs/67 §5).
    if (isAnswerPageRowId(rowId) && v.phase === 'ANSWER') {
      this.setNav({ notice: null })
      this.emit()
      return
    }
    switch (rowId) {
      case 'listen':
      case 'again':
        this.batch(() => {
          this.startVoiceRun(false)
        })
        return
      case 'stop':
        this.batch(() => this.store.stopMerchantVoice())
        return
      case 'cancel':
        this.batch(() => {
          this.setNav({ voice: this.restoredVoice(v) })
          this.store.cancelMerchantVoice()
        })
        return
      case 'previous':
        if (!v.proposal) return
        this.batch(() => this.setNav({ voice: this.restoredVoice(v) }))
        return
      case 'use':
        if (!v.proposal || v.phase !== 'PROPOSAL') return
        return this.useVoiceSelection(applyProposalToSelection(v.proposal, this.nav.selection), v.proposal.customerSet, v.proposal.amountSet, v.simulation)
      case 'new':
        return this.batch(() => this.go('NEW_CHARGE_HUB', undefined, { voice: IDLE_VOICE_CHARGE }))
      case 'home':
        return this.batch(() => this.go('HOME_DASHBOARD', undefined, { voice: IDLE_VOICE_CHARGE }))
    }
    if (rowId.startsWith('candidate:') && v.phase === 'AMBIGUITY' && v.proposal) {
      const id = Number(rowId.slice('candidate:'.length))
      const entry = v.proposal.candidates.find(c => c.customer_id === id)
      // The pick must still be one of this seller's customers in the CURRENT snapshot.
      const current = fullCustomerRoster(flow)?.find(c => c.customer_id === id && c.username === entry?.username)
      if (!entry || !current) {
        this.setNav({ notice: 'Customer no longer listed' })
        this.emit()
        return
      }
      const picked = { ...v.proposal, customer: { customerId: entry.customer_id, username: entry.username }, customerSet: true }
      this.useVoiceSelection(applyProposalToSelection(picked, this.nav.selection), true, picked.amountSet, v.simulation)
      return
    }
    if (rowId.startsWith('candidate:') && v.phase === 'CLARIFY' && v.clarify) {
      const id = Number(rowId.slice('candidate:'.length))
      const entry = v.clarify.candidates.find(c => c.customer_id === id)
      // The pick must still be one of this seller's customers in the CURRENT snapshot.
      const current = fullCustomerRoster(flow)?.find(c => c.customer_id === id && c.username === entry?.username)
      if (!entry || !current) {
        this.setNav({ notice: 'Customer no longer listed' })
        this.emit()
        return
      }
      // docs/67 §3.4 rule 2: the pick completes the customer; a kept amount may ride along,
      // and nothing is "complete" (or sent) until the seller picks a roster customer.
      const amount = v.clarify.amountNano
      const pickedProposal = {
        voiceId: v.clarify.voiceId,
        transcript: v.clarify.transcript,
        customer: { customerId: entry.customer_id, username: entry.username },
        amountNano: amount,
        customerSet: true,
        amountSet: amount !== null,
        customerStated: true,
        amountStated: false,
        previous: null,
        candidates: [] as CustomerRosterEntry[],
        message: null,
        simulation: v.clarify.simulation,
      }
      this.useVoiceSelection(applyProposalToSelection(pickedProposal, this.nav.selection), true, amount !== null, v.clarify.simulation)
    }
  }

  /**
   * `[Use in New Charge ->]` / candidate pick: writes ONLY `nav.selection` and lands on the hub
   * (Prepare when both fields are present, else the missing field). Sends nothing.
   */
  private useVoiceSelection(selection: MerchantNavState['selection'], customer: boolean, amount: boolean, simulation: boolean): void {
    this.batch(() => {
      this.setNav({ selection })
      const flow = this.store.getState()
      const roster = customerRoster(flow)
      const needsCustomer = selection.customer === null && roster !== null && roster.length > 1
      const focus = needsCustomer ? 'customer' : !isValidNanoString(selection.amountNano) ? 'amount' : 'prepare'
      this.go('NEW_CHARGE_HUB', focus, {
        voice: IDLE_VOICE_CHARGE,
        voiceFilled: { customer, amount, simulation },
      })
    })
  }

  /** Starts a native (or companion-simulated) run, merging onto the retained proposal or the hub. */
  private startVoiceRun(simulation: boolean, text?: string): { started: boolean; reason: string } {
    const v = this.nav.voice
    const prior = v.proposal
    const base = prior
      ? proposalAsBase(prior)
      : v.clarify !== null && v.clarify.amountNano !== null
        // M8C: a kept clarify amount survives Speak Again as the merge base.
        ? { customer: null, amountNano: v.clarify.amountNano }
        : selectionAsBase(this.nav.selection)
    this.formatCheck = null
    const result = this.store.startMerchantVoice({ simulation, simulationText: text })
    if (!result.started) {
      this.setNav({ notice: result.reason })
      return result
    }
    this.setNav({
      voice: {
        ...v,
        phase: 'ACTIVE',
        base,
        // M8C: a new run replaces any old ANSWER/CLARIFY view on the Ask Till screen.
        answer: null,
        clarify: null,
        simulation,
        refusal: null,
        error: null,
      },
      notice: null,
    })
    return result
  }

  private navigate(route: MerchantRoute | undefined, focusId?: string, patch: Partial<MerchantNavState> = {}): void {
    if (!route) return
    this.go(route, focusId, patch)
    this.emit()
  }

  private prepareDraft(flow: TillFlowState): void {
    if (flow.connection !== 'authenticated' || flow.snapshot?.watcher.status !== 'healthy') {
      this.setNav({ notice: 'Charges paused: not ready' })
      this.emit()
      return
    }
    if (this.nav.awaitingPrepare || flow.prepareInFlight) return
    // M7C (a): with the server capability, send the hub selection (an unset customer is omitted
    // so the server applies its default). Without it: exactly the M7B parameterless command.
    const selection = this.nav.selection
    const params = backendCapabilities(flow).prepareParams
      ? {
          ...(selection.customer?.customerId != null ? { customer_id: selection.customer.customerId } : {}),
          ...(isValidNanoString(selection.amountNano) ? { amount_nano: selection.amountNano } : {}),
        }
      : undefined
    this.batch(() => {
      // Never reuse an older server draft: discard first if one is somehow still held.
      if (flow.draft !== null) this.store.discardDraft()
      const sent = this.store.requestPrepareCharge(params)
      this.setNav({ awaitingPrepare: sent, notice: sent ? null : 'Prepare not sent' })
    })
  }

  private discardAndReturnToHub(): void {
    this.batch(() => {
      this.store.discardDraft()
      this.go('NEW_CHARGE_HUB', 'prepare', { confirm: null, block: null })
    })
  }

  /** The ONLY path that emits `confirm {draft_id}`. */
  private sendConfirm(flow: TillFlowState): void {
    const confirm = this.nav.confirm
    if (!confirm) return
    const view = this.buildState(flow).lensView
    if (view.merchantScreen !== 'CONFIRM_CHARGE' || view.focusedRowId !== 'send' || !view.sendAvailable) return
    if (!flow.draft || flow.draft.draft_id !== confirm.draftId) return
    if (flow.confirmInFlight && !flow.confirmTimedOut) return
    this.batch(() => {
      const sent = this.store.confirmDraft(confirm.draftId)
      if (sent) this.setNav({ confirm: { ...confirm, sent: true } })
    })
  }

  /** The ONLY path that emits `cancel {code}`. */
  private sendCancel(flow: TillFlowState): void {
    const cancel = this.nav.cancel
    if (!cancel) return
    const view = this.buildState(flow).lensView
    if (view.merchantScreen !== 'CANCEL_CONFIRM' || view.focusedRowId !== 'cancel' || view.confirmationBlocked) return
    this.batch(() => {
      const sent = this.store.cancelOpenOrder(cancel.code)
      const ref = orderRef(cancel.order, flow)
      this.go('ACTIVE_ORDER_QUEUE', undefined, {
        cancel: null,
        queueCode: cancel.code,
        notice: sent ? `Cancel sent: ${ref}` : 'Cancel not sent',
      })
    })
  }

  private activateCustomer(rowId: string, flow: TillFlowState): void {
    if (rowId === 'back') return this.navigate('NEW_CHARGE_HUB', 'customer')
    if (rowId === 'refresh') {
      this.batch(() => this.store.requestSnapshot())
      return
    }
    if (rowId === 'server') {
      this.setNav({ selection: { ...this.nav.selection, customer: null }, voiceFilled: this.manualFill('customer') })
      return this.navigate('NEW_CHARGE_HUB', 'prepare')
    }
    if (rowId === 'more') return // informational: customers beyond 20 are in the companion
    const id = Number(rowId.slice('customer:'.length))
    const entry = customerRoster(flow)?.find(c => c.customer_id === id)
    if (!entry) return
    this.setNav({
      selection: { ...this.nav.selection, customer: { customerId: entry.customer_id, username: entry.username } },
      voiceFilled: this.manualFill('customer'),
    })
    this.navigate('NEW_CHARGE_HUB', 'prepare')
  }

  /** A manual pick replaces that voice-filled field (display only); `null` once nothing is voice. */
  private manualFill(field: 'customer' | 'amount'): MerchantNavState['voiceFilled'] {
    const filled = this.nav.voiceFilled
    if (!filled) return null
    const next = { ...filled, [field]: false }
    return next.customer || next.amount ? next : null
  }

  /** Opens the custom editor in edit mode, ALWAYS at the coarse stage (no persisted step). */
  private openStepper(): void {
    this.navigate('AMOUNT_CUSTOM', 'adjust', {
      stepper: { valueNano: editorStartNano(this.nav.selection.amountNano), stage: 'COARSE', editing: true },
    })
  }

  private activateStepper(rowId: string): void {
    const stepper = this.nav.stepper
    if (stepper.editing) {
      // Click while editing: COARSE -> WHOLE -> TENTHS -> done (lock, focus [Use X GRAM]).
      const next = nextEditorStage(stepper.stage)
      if (next !== null) {
        this.setNav({ stepper: { ...stepper, stage: next } })
        this.emit()
        return
      }
      this.setNav({ stepper: { ...stepper, editing: false } })
      return this.navigate('AMOUNT_CUSTOM', 'use')
    }
    if (rowId === 'edit') {
      // Edit Again: restart at the coarse stage from the current (locked) value.
      this.setNav({ stepper: { ...stepper, stage: 'COARSE', editing: true } })
      return this.navigate('AMOUNT_CUSTOM', 'adjust')
    }
    if (rowId === 'use') {
      this.setNav({ selection: { ...this.nav.selection, amountNano: stepper.valueNano }, voiceFilled: this.manualFill('amount') })
      return this.navigate('NEW_CHARGE_HUB', 'prepare')
    }
    this.navigate('AMOUNT_PRESET')
  }

  private activateQueue(rowId: string, flow: TillFlowState): void {
    const order = resolveQueueOrder(this.nav, flow)
    switch (rowId) {
      case 'new':
        return this.navigate('NEW_CHARGE_HUB')
      case 'home':
        return this.navigate('HOME_DASHBOARD')
      case 'cancel':
        if (!order) return
        return this.navigate('CANCEL_CONFIRM', 'keep', { cancel: { code: order.code, order } })
      case 'inspect':
        if (!order) return
        return this.openDetail(order, 'ACTIVE_ORDER_QUEUE')
      case 'next': {
        if (!order || flow.openOrders.length < 2) return
        const idx = flow.openOrders.findIndex(o => o.code === order.code)
        const nextOrder = flow.openOrders[(idx + 1) % flow.openOrders.length]
        this.setNav({ queueCode: nextOrder.code, notice: null })
        this.reanchorFocus(flow)
        this.emit()
        return
      }
    }
  }

  private activateHistory(rowId: string, flow: TillFlowState): void {
    if (rowId === 'filter') {
      const i = HISTORY_FILTERS.indexOf(this.nav.historyFilter)
      this.setNav({ historyFilter: HISTORY_FILTERS[(i + 1) % HISTORY_FILTERS.length] })
      this.emit()
      return
    }
    if (rowId === 'new') return this.navigate('NEW_CHARGE_HUB')
    if (rowId === 'home') return this.navigate('HOME_DASHBOARD')
    if (rowId === 'older') return this.loadOlder(flow)
    if (rowId.startsWith('order:')) {
      const code = rowId.slice('order:'.length)
      const order = findSnapshotOrder(flow, code) ?? this.nav.history.orders.find(o => o.code === code)
      if (!order) return
      this.openDetail(order, 'HISTORY_LIST')
    }
  }

  /** M7C (c): `[Load Older]` sends one read-only `list_orders` (re-sent if still unanswered). */
  private loadOlder(flow: TillFlowState): void {
    if (!backendCapabilities(flow).listOrders) return
    const paging = this.nav.history
    const before = paging.pending ? paging.pending.before : paging.loaded ? paging.nextBefore : null
    if (paging.loaded && !paging.pending && paging.nextBefore === null) return
    this.batch(() => {
      const sent = this.store.requestOrdersPage(before, HISTORY_PAGE_LIMIT)
      this.setNav({
        history: { ...paging, pending: sent ? { before } : paging.pending },
        notice: sent ? null : 'Older orders: not sent',
      })
    })
  }

  /** Opens detail; with the M7C capability it also requests `get_order` (read-only). */
  private openDetail(order: OrderSnapshot, returnTo: DetailContext['returnTo']): void {
    this.batch(() => {
      const requested = backendCapabilities(this.store.getState()).getOrder
        ? this.store.requestOrderDetail(order.code)
        : null
      this.go('HISTORY_DETAIL', 'page', {
        detail: {
          code: order.code,
          page: 1,
          returnTo,
          order,
          audit: requested === null ? 'snapshot' : requested ? 'loading' : 'unavailable',
          reconciliation: null,
          exceptions: null,
        },
      })
    })
  }

  private activateDetail(rowId: string): void {
    const detail = this.nav.detail
    if (!detail) return this.navigate('HISTORY_LIST')
    if (rowId === 'page') {
      this.setNav({ detail: { ...detail, page: detail.page === 1 ? 2 : 1 } })
      this.emit()
      return
    }
    if (rowId === 'repeat') {
      // Pre-fills the hub only; never prepares or confirms anything.
      const customer = detail.order.customer
        ? { customerId: detail.order.customer_id ?? null, username: detail.order.customer }
        : null
      this.setNav({ selection: { customer, amountNano: detail.order.amount_nano } })
      return this.navigate('NEW_CHARGE_HUB', 'prepare')
    }
    if (rowId === 'list') {
      return detail.returnTo === 'ACTIVE_ORDER_QUEUE'
        ? this.navigate('ACTIVE_ORDER_QUEUE', undefined, { queueCode: detail.code })
        : this.navigate('HISTORY_LIST', orderRowId(detail.code))
    }
    this.navigate('HOME_DASHBOARD')
  }

  /**
   * Double tap: native OS exit (the bridge calls `shutDownPageContainer(1)` right after this).
   * Discards an unconfirmed draft only; never confirms, never cancels a persisted order.
   */
  handleDoubleTapExit(): void {
    this.clearCelebrationTimer()
    this.cancelMotion()
    // M12: the seller explicitly exited; queued expiration notices are dropped (the codes
    // stay deduplicated for the rest of the session).
    this.dropExpiryNotices()
    this.batch(() => {
      // Closes the mic first and discards transient voice state (never navigation).
      this.store.handleDoubleTapExit()
      this.formatCheck = null
      this.setNav({ awaitingPrepare: false, voice: IDLE_VOICE_CHARGE })
    })
  }

  markSystemExit(label: string): void {
    this.clearCelebrationTimer()
    this.cancelMotion()
    this.dropExpiryNotices()
    this.store.markSystemExit(label)
    this.exited = true
    this.emit()
  }

  /** Gated accelerator (off by default): the same non-destructive Back as the `[< Back]` row. */
  handleLongPress(): void {
    if (this.exited) return
    const flow = this.store.getState()
    const screen = this.effectiveScreen(flow)
    switch (screen) {
      case 'NEW_CHARGE_HUB':
        return this.navigate('HOME_DASHBOARD', undefined, { selection: INITIAL_SELECTION })
      case 'CUSTOMER_SELECT':
        return this.navigate('NEW_CHARGE_HUB', 'customer')
      case 'AMOUNT_PRESET':
        return this.navigate('NEW_CHARGE_HUB', 'amount')
      case 'AMOUNT_CUSTOM':
        if (this.nav.stepper.editing) {
          // Back while editing: leave edit mode keeping the value; focus [Edit Again]
          // (the old behaviour left focus on [Adjust]; Click there re-enters editing).
          this.setNav({ stepper: { ...this.nav.stepper, editing: false } })
          return this.navigate('AMOUNT_CUSTOM', 'edit')
        }
        return this.navigate('AMOUNT_PRESET')
      case 'CONFIRM_CHARGE':
      case 'CONFIRM_BLOCKED':
        return this.discardAndReturnToHub()
      case 'CANCEL_CONFIRM':
        return this.navigate('ACTIVE_ORDER_QUEUE', undefined, { cancel: null })
      case 'HISTORY_DETAIL':
        return this.activateDetail('list')
      case 'ACTIVE_ORDER_QUEUE':
      case 'PAID_CELEBRATION':
      case 'HISTORY_LIST':
      case 'DAILY_SUMMARY':
      case 'SETTINGS_STATUS':
      case 'VOICE_CHARGE':
        return this.navigate('HOME_DASHBOARD', undefined, { celebration: null })
      default:
        return // Home and guard screens: no-op
    }
  }

  /**
   * M8C (docs/67 §5): designed but DISABLED Ask Till long press. When the long-press input
   * event has been verified on the simulator and `ASSISTANT_LONG_PRESS_ENABLED` becomes true,
   * a long press on any MAIN screen opens Ask Till. It is inert while the flag stays false,
   * and it never fires on the confirm, cancel, blocked or celebration screens, or on guard
   * screens (`ASSISTANT_LONG_PRESS_BLOCKED_SCREENS`). Double-tap stays native exit (the
   * bridge closes the mic first); this handler never sends anything.
   */
  handleAssistantLongPress(): void {
    if (!ASSISTANT_LONG_PRESS_ENABLED || this.exited) return
    const flow = this.store.getState()
    const screen = this.effectiveScreen(flow)
    if (screen !== this.nav.route) return // guard screens win
    if (ASSISTANT_LONG_PRESS_BLOCKED_SCREENS.has(screen)) return
    if (screen === 'VOICE_CHARGE') return // already on Ask Till
    this.navigate('VOICE_CHARGE', undefined, { voice: IDLE_VOICE_CHARGE })
  }

  /** Gated accelerator (off by default): top-level jumps only; never financial. */
  handleMenuItem(itemId: number): void {
    if (this.exited) return
    const screen = this.effectiveScreen()
    if (MENU_BLOCKED_SCREENS.has(screen)) return
    const target = MENU_JUMP_TARGETS[itemId]
    if (!target) return
    this.navigate(target, undefined, { celebration: null })
  }

  /** The bridge could not deliver the confirm card after bounded retries: block it. */
  handleConfirmDeliveryFailure(): void {
    if (this.nav.route !== 'CONFIRM_CHARGE' || !this.nav.confirm) return
    const c = this.nav.confirm
    this.block('delivery_failed', c.terms, c.draftId)
    this.emit()
  }

  // Voice/audio passthrough required by the native controller (mic stays gated off).
  sendVoiceAudioFrame(pcm: Uint8Array, options?: { source?: 'simulated' | 'native' }): SendVoiceAudioResult {
    const voice = this.store.getState().voice
    if (options?.source === 'native' && voice && !voice.requestedSimulation && voice.phase === 'listening' && voice.voiceId) {
      // Manager decision 6: frames must be even-length s16le and the first frames exactly
      // 3200 B (100 ms at 16 kHz mono); anything else stops capture ("Mic format error").
      if (this.formatCheck?.voiceId !== voice.voiceId) this.formatCheck = { voiceId: voice.voiceId, frames: 0 }
      const check = this.formatCheck
      const bad =
        !(pcm instanceof Uint8Array) ||
        pcm.byteLength === 0 ||
        pcm.byteLength % 2 !== 0 ||
        (check.frames < VOICE_FORMAT_CHECK_FRAMES && pcm.byteLength !== VOICE_SIM_FRAME_BYTES)
      if (bad) {
        this.batch(() => this.store.handleNativeAudioFailure(MIC_FORMAT_ERROR))
        return { sentBytes: 0, framesSent: 0, stopped: true, rejectedReason: MIC_FORMAT_ERROR }
      }
      check.frames += 1
    }
    let result: SendVoiceAudioResult = { sentBytes: 0, framesSent: 0, stopped: false }
    this.batch(() => {
      result = this.store.sendVoiceAudioFrame(pcm, options)
    })
    return result
  }

  attachNativeAudioHooks(hooks: NativeAudioHooks | null): void {
    this.store.attachNativeAudioHooks(hooks)
  }

  handleNativeAudioFailure(message: string): void {
    this.batch(() => this.store.handleNativeAudioFailure(message))
  }

  // -------------------------------------------------------------------------
  // Companion helpers
  // -------------------------------------------------------------------------

  /** Companion "Discard draft" button: the same safe path as `[Discard Draft (Safe)]`. */
  discardDraft(): void {
    if (this.nav.route === 'CONFIRM_CHARGE' || this.nav.route === 'CONFIRM_BLOCKED') {
      this.discardAndReturnToHub()
      return
    }
    this.batch(() => {
      this.store.discardDraft()
      this.setNav({ awaitingPrepare: false })
    })
  }

  /** 1 s countdown refresh: re-emits only when the rendered text changed. */
  refreshCountdown(): void {
    this.emitIfChanged()
  }

  /** Re-emits only when the rendered lens text changed (countdown ticks, motion frames). */
  private emitIfChanged(): void {
    if (this.exited) return
    const state = this.getState()
    if (state.lensView.combinedText === this.lastTimedText) return
    this.lastTimedText = state.lensView.combinedText
    this.onChange?.(state)
  }

  dispose(): void {
    this.clearCelebrationTimer()
    this.cancelMotion()
    this.dropExpiryNotices()
    this.store.dispose()
  }

  // -------------------------------------------------------------------------
  // M10 phase 2 decorative motion (docs/77 §5.9.3; M5C rules, docs/29)
  // -------------------------------------------------------------------------

  /** Effective motion: the Animations preference is on AND OS reduced motion is off. */
  private motionEnabled(): boolean {
    return this.store.getState().effectiveAnimationsEnabled === true
  }

  /** True while the sequence still belongs to what is on screen. */
  private motionStillValid(): boolean {
    const m = this.motion
    if (m === null || this.exited || !this.motionEnabled()) return false
    const flow = this.store.getState()
    if (flow.connection !== 'authenticated' || flow.snapshot === null) return false
    if (this.effectiveScreen(flow) !== MERCHANT_MOTION_SCREEN[m.kind]) return false
    switch (m.kind) {
      case 'confirm_card':
        return this.nav.confirm?.draftId === m.key && !this.nav.confirm.sent
      case 'request_sent':
        return resolveQueueOrder(this.nav, flow)?.code === m.key
      case 'paid':
        return this.nav.celebration?.code === m.key
    }
  }

  /**
   * Starts a finite sequence: frame 0 is the static frame already being emitted (complete
   * financial data), frame 1 accents the hero line at 150 ms, frame 2 restores the static frame
   * at 300 ms. Exactly 2 extra decorative updates (fewer when the accent does not fit), then
   * nothing. Never started with Animations off or reduced motion on.
   */
  private startMotion(kind: MerchantMotionKind, key: string): void {
    this.cancelMotion()
    if (this.exited || !this.motionEnabled()) return
    const generation = this.motionGeneration
    this.motion = { kind, key, frame: 0, generation }
    MERCHANT_MOTION_STEPS_MS.forEach((delayMs, idx) => {
      const frame = idx + 1
      const last = frame === MERCHANT_MOTION_STEPS_MS.length
      const handle = this.scheduler.setTimeout(() => {
        if (this.exited || this.motion === null || this.motion.generation !== generation) return
        if (!this.motionStillValid()) {
          this.cancelMotion()
          this.emitIfChanged()
          return
        }
        if (last) {
          this.cancelMotion()
        } else {
          this.motion = { ...this.motion, frame }
        }
        this.emitIfChanged()
      }, delayMs)
      this.motionTimers.push(handle)
    })
  }

  /** Ends the sequence (static from now on). Returns true when an accent frame was showing. */
  private cancelMotion(): boolean {
    const wasDecorated = this.motion !== null && this.motion.frame === 1
    this.motionGeneration += 1
    for (const handle of this.motionTimers) this.scheduler.clearTimeout(handle)
    this.motionTimers = []
    this.motion = null
    return wasDecorated
  }

  private startCelebrationTimer(code: string): void {
    this.clearCelebrationTimer()
    this.celebrationTimer = this.scheduler.setTimeout(() => {
      this.celebrationTimer = null
      if (this.nav.route !== 'PAID_CELEBRATION' || this.nav.celebration?.code !== code) return
      // docs48 6D: auto-advance after 4 s only when the queue is empty.
      if (this.store.getState().openOrders.length === 0) {
        this.go('HOME_DASHBOARD', undefined, { celebration: null })
        this.emit()
      }
    }, this.celebrationDurationMs)
  }

  private clearCelebrationTimer(): void {
    if (this.celebrationTimer !== null) {
      this.scheduler.clearTimeout(this.celebrationTimer)
      this.celebrationTimer = null
    }
  }
}

