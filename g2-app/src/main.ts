/**
 * Till G2 entrypoint.
 *
 * M7B: glasses gestures drive the native merchant navigator (`MerchantApp`, docs/48 screens).
 * Only Click on the focused `[Send Request]` row of the confirm card sends `confirm`; only Click
 * on the cancel row of the cancel-confirm card sends `cancel`. The companion mirror renders the
 * same shared lens view model as the native containers. Long press / native menu stay gated off.
 *
 * Modes:
 * - Default charge input mode is M2 hardcoded `prepare_charge` for regression/demo safety.
 * - Default runtime (no `?preview=1`): waits for the real Even Hub native bridge only. If unavailable,
 *   reports unavailability honestly without installing any mock transport or claiming hardware.
 *   M8 (docs/59): the glasses VOICE_CHARGE mic opens only with the explicit `?voice=sim` simulator
 *   kit flag AND a backend advertising `voice_proposal` with `voice.live_configured === true`.
 *   Voice only fills the New Charge form; no physical-G2 or Phone mic path is enabled.
 * - Explicit `?preview=1`: installs the clearly labelled mock native transport so the real
 *   `@evenrealities/even_hub_sdk@0.0.16` runs in a desktop browser with simulated tap/scroll/exit
 *   controls, a companion-only simulated voice run (`listen_start {simulation:true}`) shown on the
 *   glasses VOICE_CHARGE screen labelled SIM, optional labelled simulated PCM frames,
 *   and authenticated `/demo/*` mock controls (zero hidden auto-payment timers).
 */

import { StartUpPageCreateResult, waitForEvenAppBridge } from '@evenrealities/even_hub_sdk'
import { ApiError, fetchDemoMessages, pairWithBackend, submitDemoTransaction } from './api'
import {
  canOfferMockActions,
  canOfferRegistration,
  fetchBackendHealth,
  fetchSellerReadiness,
  mockActionGateReason,
  modeStatusCopy,
  shouldRetryHealthVerification,
  TESTNET_PROVISIONING_NOTICE,
  verifyBackendMode,
  verifyUnpairedBackendMode,
  type BackendHealthFields,
  type SellerReadinessFields,
  type VerifiedBackendMode,
} from './backend-mode'
import { CLIENT_CAPTURE_STAT_NAMES } from './assistant-contract'
import { renderCompanionMirror } from './companion-mirror'
import { resolveRuntimeConfig } from './config'
import { MerchantConsole } from './merchant-console'
import { KEY_MATERIAL_MESSAGE, type MerchantProfile } from './merchant-contract'
import { logoutSession } from './merchant-api'
import type { TillFlowState } from './flow-state'
import { MerchantApp, type MerchantAppState } from './merchant-nav'
import {
  DEFAULT_MERCHANT_GATES,
  backendCapabilities,
  endpointSilenceMs,
  fullCustomerRoster,
  HISTORY_PAGE_LIMIT,
  silenceLine,
  voiceGate,
} from './merchant-model'
import { installMockNativeTransport, MOCK_TRANSPORT_LABEL, type MockNativeTransport } from './mock-transport'
import { formatGram, isPositiveNano, isValidNanoString } from './money'
import {
  excessPaymentTarget,
  invalidateSettledSelection,
  latePaymentTarget,
  type DemoSelectionMirror,
  type PaymentScenario,
} from './ui/developer-controls'
import {
  acceptDashboardOrderDetail,
  acceptDashboardOrdersPage,
  buildExceptionDetail,
  buildOverview,
  canLoadEarlierHistory,
  canSimulateCustomerPayment,
  connectionHealth,
  DASHBOARD_FILTERS,
  displayConnectionText,
  emptyDashboardCache,
  envPill,
  filterCustomers,
  formatTimeInZone,
  isAwaitingStatus,
  mergeOrders,
  mockPaymentGateReason,
  openDashboardDetail,
  paidTodayGramByCustomer,
  recentActivity,
  rebindDashboardCache,
  requestDashboardHistory,
  settlementCaption,
  statusPill,
  transactionRows,
  transactionsEmptyText,
  voiceReadiness,
  withCustomerQuery,
  withDashboardDetail,
  withDashboardFilter,
  withDashboardHistory,
  type DashboardCache,
} from './ui/dashboard-model'
import {
  initialOnboarding,
  onboardingReduce,
  supportedTimeZones,
  timeZoneChoices,
  type OnboardingScreen,
  type OnboardingState,
} from './ui/onboarding'
import { renderIcon, type IconName } from './ui/icons'
import {
  createTillG2Controller,
  DEFAULT_COUNTDOWN_MIN_INTERVAL_MS,
  DEFAULT_TRANSCRIPT_MIN_INTERVAL_MS,
  TILL_PRIMARY_CONTAINER_ID,
  waitForRealEvenBridge,
  type TillG2Controller,
} from './sdk-bridge'
import {
  clearSession,
  loadAnimationsPreference,
  loadSession,
  saveAnimationsPreference,
  saveSession,
} from './storage'
import type { DemoMessageEntry, OrderSnapshot, ResolvedProblem, StoredSession } from './types'
import { createSimulatedPcmFrame, SIMULATED_PCM_LABEL } from './voice-audio'
import { TillWsClient } from './ws-client'

function byId<T extends HTMLElement>(id: string): T {
  const el = document.getElementById(id)
  if (!el) {
    throw new Error(`Missing required DOM element #${id}`)
  }
  return el as T
}

function setVisible(el: HTMLElement, visible: boolean): void {
  el.classList.toggle('hidden', !visible)
}

function clearElement(el: HTMLElement): void {
  while (el.firstChild) {
    el.removeChild(el.firstChild)
  }
}

function createTextLine(tag: 'div' | 'strong' | 'span', text: string, className?: string): HTMLElement {
  const node = document.createElement(tag)
  node.textContent = text
  if (className) node.className = className
  return node
}

/**
 * M8C (docs/67 §3.6): the client capture counters live in `CLIENT_CAPTURE_STAT_NAMES`
 * (assistant-contract.ts) and are exposed on the store state by the capture-path worker.
 * This build reads them DEFENSIVELY (the parallel worker may not have landed the field yet):
 * any plain object of finite numbers found under the plausible state fields is rendered;
 * otherwise the companion honestly says the counters are not exposed by this build.
 */
function readClientCaptureCounters(state: TillFlowState): Record<string, number> | null {
  const candidates: unknown[] = [
    (state as TillFlowState & { clientCaptureStats?: unknown }).clientCaptureStats,
    (state as TillFlowState & { captureStats?: unknown }).captureStats,
    (state as TillFlowState & { voice?: { captureStats?: unknown } | null }).voice?.captureStats,
  ]
  for (const raw of candidates) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) continue
    const entries = Object.entries(raw as Record<string, unknown>).filter(
      ([, v]) => typeof v === 'number' && Number.isFinite(v),
    )
    if (entries.length > 0) return Object.fromEntries(entries) as Record<string, number>
  }
  return null
}

async function bootstrap(): Promise<void> {
  const modeBanner = byId<HTMLDivElement>('mode-banner')
  const connectionBanner = byId<HTMLDivElement>('connection-banner')
  const transportWarning = byId<HTMLDivElement>('transport-warning')
  const exitDialogBanner = byId<HTMLDivElement>('exit-dialog-banner')

  const badgeSdkMode = byId<HTMLDivElement>('badge-sdk-mode')
  const detailSdkMode = byId<HTMLDivElement>('detail-sdk-mode')
  const badgePaymentMode = byId<HTMLDivElement>('badge-payment-mode')
  const detailPaymentMode = byId<HTMLDivElement>('detail-payment-mode')
  const badgeVoiceMode = byId<HTMLDivElement>('badge-voice-mode')
  const detailVoiceMode = byId<HTMLDivElement>('detail-voice-mode')
  // M11 (docs/84): the verified backend mode badge + detail in the developer provenance grid.
  const badgeVerifiedMode = byId<HTMLDivElement>('badge-verified-mode')
  const detailVerifiedMode = byId<HTMLDivElement>('detail-verified-mode')

  const previewLensCard = byId<HTMLElement>('preview-lens-card')
  const simLensStatus = byId<HTMLPreElement>('sim-lens-status')
  const simLensPrimary = byId<HTMLPreElement>('sim-lens-primary')
  const simLensFooter = byId<HTMLPreElement>('sim-lens-footer')
  const simMeta = byId<HTMLDivElement>('sim-meta')
  const btnTap = byId<HTMLButtonElement>('btn-tap')
  const btnScrollUp = byId<HTMLButtonElement>('btn-scroll-up')
  const btnScrollDown = byId<HTMLButtonElement>('btn-scroll-down')
  const btnDoubleTap = byId<HTMLButtonElement>('btn-double-tap')

  const voicePreviewPanel = byId<HTMLElement>('voice-preview-panel')
  const btnRunSimVoice = byId<HTMLButtonElement>('btn-run-sim-voice')
  const voiceSimControls = byId<HTMLDivElement>('voice-sim-controls')
  const simVoiceTextInput = byId<HTMLInputElement>('sim-voice-text')
  const btnSendSimPcm = byId<HTMLButtonElement>('btn-send-sim-pcm')
  const chkAutoSimPcm = byId<HTMLInputElement>('chk-auto-sim-pcm')
  const voiceStatusBox = byId<HTMLDivElement>('voice-status-box')

  const endpointInfo = byId<HTMLDivElement>('endpoint-info')
  const sessionStatus = byId<HTMLDivElement>('session-status')
  const pairForm = byId<HTMLFormElement>('pair-form')
  const pairCodeInput = byId<HTMLInputElement>('pair-code-input')
  const btnPair = byId<HTMLButtonElement>('btn-pair')
  const btnReconnectNow = byId<HTMLButtonElement>('btn-reconnect-now')
  const btnUnpair = byId<HTMLButtonElement>('btn-unpair')
  const btnRefreshSnapshot = byId<HTMLButtonElement>('btn-refresh-snapshot')
  const pairFeedback = byId<HTMLDivElement>('pair-feedback')

  // M9 merchant console elements (docs/72 §10)
  const merchantWarning = byId<HTMLDivElement>('merchant-warning')
  const merchantRegisterForm = byId<HTMLFormElement>('merchant-register-form')
  const merchantNameInput = byId<HTMLInputElement>('merchant-name-input')
  const merchantWalletInput = byId<HTMLInputElement>('merchant-wallet-input')
  const merchantTzInput = byId<HTMLInputElement>('merchant-tz-input')
  const btnMerchantRegister = byId<HTMLButtonElement>('btn-merchant-register')
  const merchantRegisterFeedback = byId<HTMLDivElement>('merchant-register-feedback')
  const merchantKeyBox = byId<HTMLDivElement>('merchant-key-box')
  const merchantKeyText = byId<HTMLElement>('merchant-key-text')
  const btnCopyMerchantKey = byId<HTMLButtonElement>('btn-copy-merchant-key')
  const btnMerchantKeySaved = byId<HTMLButtonElement>('btn-merchant-key-saved')
  const merchantUseKeyForm = byId<HTMLFormElement>('merchant-use-key-form')
  const merchantKeyInput = byId<HTMLInputElement>('merchant-key-input')
  const btnMerchantUseKey = byId<HTMLButtonElement>('btn-merchant-use-key')
  const btnMerchantLock = byId<HTMLButtonElement>('btn-merchant-lock')
  const merchantConsoleFeedback = byId<HTMLDivElement>('merchant-console-feedback')
  const merchantProfileBox = byId<HTMLDivElement>('merchant-profile-box')
  const merchantProfileText = byId<HTMLDivElement>('merchant-profile-text')
  const merchantOnboardingLink = byId<HTMLAnchorElement>('merchant-onboarding-link')
  const merchantEditForm = byId<HTMLFormElement>('merchant-edit-form')
  const merchantEditNameInput = byId<HTMLInputElement>('merchant-edit-name-input')
  const merchantEditTzInput = byId<HTMLInputElement>('merchant-edit-tz-input')
  const merchantCodeBox = byId<HTMLDivElement>('merchant-code-box')
  const merchantCodeText = byId<HTMLDivElement>('merchant-code-text')
  const btnMerchantIssueCode = byId<HTMLButtonElement>('btn-merchant-issue-code')
  const btnMerchantPairHere = byId<HTMLButtonElement>('btn-merchant-pair-here')
  const btnSwitchMerchant = byId<HTMLButtonElement>('btn-switch-merchant')

  const stateSummary = byId<HTMLDivElement>('state-summary')
  const nativeVoiceStatus = byId<HTMLDivElement>('native-voice-status')
  const voiceMetricsBox = byId<HTMLDivElement>('voice-metrics-box')
  const captureStatsBox = byId<HTMLDivElement>('capture-stats-box')
  const chkAnimationsEnabled = byId<HTMLInputElement>('chk-animations-enabled')
  const animationsStatusText = byId<HTMLDivElement>('animations-status-text')
  const companionLensMeta = byId<HTMLDivElement>('companion-lens-meta')
  const companionLensStatus = byId<HTMLPreElement>('companion-lens-status')
  const companionLensPrimary = byId<HTMLPreElement>('companion-lens-primary')
  const companionLensFooter = byId<HTMLPreElement>('companion-lens-footer')
  const btnDiscardDraft = byId<HTMLButtonElement>('btn-discard-draft')
  const btnRetryConfirm = byId<HTMLButtonElement>('btn-retry-confirm')
  const btnRestoreProblems = byId<HTMLButtonElement>('btn-restore-problems')
  const ordersContainer = byId<HTMLDivElement>('orders-container')
  const terminalContainer = byId<HTMLDivElement>('terminal-container')
  const problemsContainer = byId<HTMLDivElement>('problems-container')

  // M11 developer-only payment scenario controls (docs/84): explicitly labelled, separate
  // from the default outstanding-order selection (`demo-tx-form` + [Use Selected Order Code]).
  const btnDemoLate = byId<HTMLButtonElement>('btn-demo-late')
  const btnDemoExcess = byId<HTMLButtonElement>('btn-demo-excess')
  const demoScenarioStatus = byId<HTMLDivElement>('demo-scenario-status')
  const demoPanel = byId<HTMLElement>('demo-panel')
  const demoModeNotice = byId<HTMLDivElement>('demo-mode-notice')
  const demoTxForm = byId<HTMLFormElement>('demo-tx-form')
  const demoCodeInput = byId<HTMLInputElement>('demo-code-input')
  const demoAmountInput = byId<HTMLInputElement>('demo-amount-input')
  const btnDemoPay = byId<HTMLButtonElement>('btn-demo-pay')
  const btnUseSelectedCode = byId<HTMLButtonElement>('btn-use-selected-code')
  const demoTxResult = byId<HTMLDivElement>('demo-tx-result')
  const btnDemoMessages = byId<HTMLButtonElement>('btn-demo-messages')
  const demoMessagesList = byId<HTMLDivElement>('demo-messages-list')

  // -------------------------------------------------------------------------
  // M10 companion UI element refs (docs/77 §4). The app bar, navigation, the
  // onboarding view, the dashboard panels, the developer view container, the
  // simulated-glasses dock and the transaction detail panel. Every legacy
  // diagnostic section above stays bound by id exactly as before.
  // -------------------------------------------------------------------------
  const htmlRoot = document.documentElement
  const appBarMerchant = byId<HTMLElement>('app-bar-merchant')
  const envPillEl = byId<HTMLElement>('env-pill')
  const connDot = byId<HTMLElement>('conn-dot')
  const devPill = byId<HTMLElement>('dev-pill')
  const mainNav = byId<HTMLElement>('main-nav')
  const navTabs = byId<HTMLElement>('nav-tabs')
  const navButtons = {
    overview: byId<HTMLButtonElement>('nav-overview'),
    transactions: byId<HTMLButtonElement>('nav-transactions'),
    customers: byId<HTMLButtonElement>('nav-customers'),
    glasses: byId<HTMLButtonElement>('nav-glasses'),
    settings: byId<HTMLButtonElement>('nav-settings'),
    developer: byId<HTMLButtonElement>('nav-developer'),
  } as const
  type DashboardTab = keyof typeof navButtons
  const viewOnboarding = byId<HTMLElement>('view-onboarding')
  const viewDashboard = byId<HTMLElement>('view-dashboard')
  const viewDeveloper = byId<HTMLElement>('view-developer')
  const developerDock = byId<HTMLElement>('developer-dock')
  const dockBody = byId<HTMLElement>('dock-body')
  const dockSlotNarrow = byId<HTMLElement>('dock-slot-narrow')
  const dockToggle = byId<HTMLButtonElement>('dock-toggle')

  const obNotice = byId<HTMLElement>('ob-notice')
  const obWelcome = byId<HTMLElement>('ob-welcome')
  const obSteps = byId<HTMLOListElement>('ob-steps')
  const btnObCreate = byId<HTMLButtonElement>('btn-ob-create')
  const btnObKey = byId<HTMLButtonElement>('btn-ob-key')
  const btnObPair = byId<HTMLButtonElement>('btn-ob-pair')
  const obCreateLabel = byId<HTMLElement>('ob-create-label')
  const obEnvNote = byId<HTMLElement>('ob-env-note')
  // M11 (docs/84): the TESTNET operator provisioning instructions replace the create flow
  // on a verified testnet backend (there is no HTTP testnet registration path).
  const obProvisioningNote = byId<HTMLElement>('ob-provisioning-note')
  const obBusiness = byId<HTMLElement>('ob-business')
  const obBusinessForm = byId<HTMLFormElement>('ob-business-form')
  const obName = byId<HTMLInputElement>('ob-name')
  const obBusinessError = byId<HTMLElement>('ob-business-error')
  const obWallet = byId<HTMLElement>('ob-wallet')
  const obWalletForm = byId<HTMLFormElement>('ob-wallet-form')
  const obWalletInput = byId<HTMLInputElement>('ob-wallet-input')
  const obTzInput = byId<HTMLInputElement>('ob-tz-input')
  const obTzList = byId<HTMLDataListElement>('ob-tz-list')
  const obWalletError = byId<HTMLElement>('ob-wallet-error')
  const obKey = byId<HTMLElement>('ob-key')
  const obKeyText = byId<HTMLElement>('ob-key-text')
  const btnObCopyKey = byId<HTMLButtonElement>('btn-ob-copy-key')
  const obKeyStored = byId<HTMLInputElement>('ob-key-stored')
  const btnObKeyContinue = byId<HTMLButtonElement>('btn-ob-key-continue')
  const obTelegram = byId<HTMLElement>('ob-telegram')
  const obTelegramBody = byId<HTMLElement>('ob-telegram-body')
  const btnObTgSkip = byId<HTMLButtonElement>('btn-ob-tg-skip')
  const btnObTgContinue = byId<HTMLButtonElement>('btn-ob-tg-continue')
  const obPair = byId<HTMLElement>('ob-pair')
  const obPairStatus = byId<HTMLElement>('ob-pair-status')
  const obPairError = byId<HTMLElement>('ob-pair-error')
  const btnObIssueCode = byId<HTMLButtonElement>('btn-ob-issue-code')
  const btnObPairHere = byId<HTMLButtonElement>('btn-ob-pair-here')
  const obDone = byId<HTMLElement>('ob-done')
  const btnObFinish = byId<HTMLButtonElement>('btn-ob-finish')
  const obReturnKey = byId<HTMLElement>('ob-return-key')
  const obReturnForm = byId<HTMLFormElement>('ob-return-form')
  const obReturnKeyInput = byId<HTMLInputElement>('ob-return-key-input')
  const obReturnError = byId<HTMLElement>('ob-return-error')
  const obReturnReady = byId<HTMLElement>('ob-return-ready')
  const obReturnProfile = byId<HTMLElement>('ob-return-profile')
  const btnObReturnPair = byId<HTMLButtonElement>('btn-ob-return-pair')
  const btnObReturnDashboard = byId<HTMLButtonElement>('btn-ob-return-dashboard')
  const obReturnReadyError = byId<HTMLElement>('ob-return-ready-error')
  const obPairCode = byId<HTMLElement>('ob-pair-code')
  const obPairCodeForm = byId<HTMLFormElement>('ob-pair-code-form')
  const obPairCodeInput = byId<HTMLInputElement>('ob-pair-code-input')
  const obPairCodeError = byId<HTMLElement>('ob-pair-code-error')

  const panelOverview = byId<HTMLElement>('panel-overview')
  const panelTransactions = byId<HTMLElement>('panel-transactions')
  const panelCustomers = byId<HTMLElement>('panel-customers')
  const panelGlasses = byId<HTMLElement>('panel-glasses')
  const panelSettings = byId<HTMLElement>('panel-settings')
  const panels = {
    overview: panelOverview,
    transactions: panelTransactions,
    customers: panelCustomers,
    glasses: panelGlasses,
    settings: panelSettings,
  } as const
  const overviewIdentity = byId<HTMLElement>('overview-identity')
  const overviewToday = byId<HTMLElement>('overview-today')
  const overviewTodayCaption = byId<HTMLElement>('overview-today-caption')
  const overviewPaidCount = byId<HTMLElement>('overview-paid-count')
  const overviewAwaiting = byId<HTMLElement>('overview-awaiting')
  const overviewAwaitingCaption = byId<HTMLElement>('overview-awaiting-caption')
  const statPaid = byId<HTMLButtonElement>('stat-paid')
  const statAwaiting = byId<HTMLButtonElement>('stat-awaiting')
  const statAttention = byId<HTMLButtonElement>('stat-attention')
  const overviewAttention = byId<HTMLElement>('overview-attention')
  const overviewRecent = byId<HTMLElement>('overview-recent')
  const overviewEmpty = byId<HTMLElement>('overview-empty')
  const overviewHealth = byId<HTMLElement>('overview-health')
  const txFilters = byId<HTMLElement>('tx-filters')
  const txList = byId<HTMLElement>('tx-list')
  const txEmpty = byId<HTMLElement>('tx-empty')
  const btnLoadEarlier = byId<HTMLButtonElement>('btn-load-earlier')
  const txStatus = byId<HTMLElement>('tx-status')
  const customerSearch = byId<HTMLInputElement>('customer-search')
  const customersList = byId<HTMLElement>('customers-list')
  const customersEmpty = byId<HTMLElement>('customers-empty')
  const inviteBody = byId<HTMLElement>('invite-body')
  const btnInviteCopy = byId<HTMLButtonElement>('btn-invite-copy')
  const glassesPairing = byId<HTMLElement>('glasses-pairing')
  const glassesConnection = byId<HTMLElement>('glasses-connection')
  const glassesVoice = byId<HTMLElement>('glasses-voice')
  const settingsLocked = byId<HTMLElement>('settings-locked')
  const settingsKeyInput = byId<HTMLInputElement>('settings-key-input')
  const btnSettingsUnlock = byId<HTMLButtonElement>('btn-settings-unlock')
  const settingsUnlockError = byId<HTMLElement>('settings-unlock-error')
  const settingsProfileForm = byId<HTMLFormElement>('settings-profile-form')
  const settingsName = byId<HTMLInputElement>('settings-name')
  const settingsTz = byId<HTMLInputElement>('settings-tz')
  const settingsSaveStatus = byId<HTMLElement>('settings-save-status')
  const settingsWallet = byId<HTMLElement>('settings-wallet')
  const btnSettingsSwitch = byId<HTMLButtonElement>('btn-settings-switch')
  const btnSettingsForget = byId<HTMLButtonElement>('btn-settings-forget')
  const settingsVersion = byId<HTMLElement>('settings-version')

  const detailOverlay = byId<HTMLElement>('detail-overlay')
  const orderDetailPanel = byId<HTMLElement>('order-detail')
  const btnDetailClose = byId<HTMLButtonElement>('btn-detail-close')
  const detailTitle = byId<HTMLElement>('detail-title')
  const detailPill = byId<HTMLElement>('detail-pill')
  const detailGrid = byId<HTMLElement>('detail-grid')
  const detailReconciliation = byId<HTMLElement>('detail-reconciliation')
  const detailExceptions = byId<HTMLElement>('detail-exceptions')
  const detailProblem = byId<HTMLElement>('detail-problem')
  const btnDetailMockPay = byId<HTMLButtonElement>('btn-detail-mock-pay')
  const detailMockStatus = byId<HTMLElement>('detail-mock-status')

  function setPairFeedback(tone: 'neutral' | 'ok' | 'warn' | 'err', message: string): void {
    pairFeedback.className = tone === 'neutral' ? 'feedback' : `feedback ${tone}`
    pairFeedback.textContent = message
  }

  let config: ReturnType<typeof resolveRuntimeConfig>
  try {
    config = resolveRuntimeConfig(import.meta.env, window.location.search)
  } catch (err) {
    modeBanner.className = 'banner err'
    modeBanner.textContent = err instanceof Error ? err.message : 'Invalid API configuration'
    connectionBanner.className = 'banner err'
    connectionBanner.textContent = 'Cannot connect because VITE_API_BASE_URL configuration is invalid.'
    return
  }

  endpointInfo.textContent = `API: ${config.apiBaseUrl} | WS: ${config.wsUrl} | Frontend Transport: ${
    config.previewMode ? 'BROWSER SDK SIMULATION (?preview=1)' : 'Even Hub Native Bridge Only'
  }`

  if (config.isInsecureRemote) {
    transportWarning.textContent =
      'Warning: non-loopback HTTP/WS origin configured. Production/remote companion connections require HTTPS/WSS.'
    setVisible(transportWarning, true)
  }

  let activeSession: StoredSession | null = loadSession(config.apiBaseUrl)
  const initialAnimationsEnabled = loadAnimationsPreference(config.apiBaseUrl)
  const reducedMotionQuery =
    typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)')
      : null
  const initialReducedMotion = reducedMotionQuery?.matches === true
  chkAnimationsEnabled.checked = initialAnimationsEnabled

  let g2Controller: TillG2Controller | null = null
  let mockTransport: MockNativeTransport | null = null
  let latestDemoMessages: DemoMessageEntry[] = []
  let sdkTransportKind: 'preview_sim' | 'native_connected' | 'native_unavailable' = config.previewMode
    ? 'preview_sim'
    : 'native_unavailable'
  let sdkTransportDetail = config.previewMode
    ? 'In-memory mock flutter_inappwebview bridge driving real @evenrealities/even_hub_sdk@0.0.16. NOT desktop simulator (evenhub-simulator) and NOT physical G2 hardware.'
    : 'Checking for real Even Hub native bridge (window.flutter_inappwebview)...'

  const wsClient = new TillWsClient({
    wsUrl: config.wsUrl,
    callbacks: {
      onConnecting: () => app.setConnecting(),
      onAuthenticating: () => app.setAuthenticating(),
      onAuthenticatedSnapshot: (snapshot, isFirst) => {
        app.applySnapshot(snapshot, isFirst)
        // M11: the first authenticated snapshot of each connection (re)fetches the
        // verification sources; later snapshots re-verify against the cached values, so
        // a backend mode switch fails closed on the next snapshot at the latest.
        if (isFirst) void refreshBackendVerify()
      },
      onVoiceListening: msg => {
        app.handleVoiceListening(msg)
        if (config.previewMode && msg.simulation && chkAutoSimPcm.checked) {
          const simFrame = createSimulatedPcmFrame()
          app.sendVoiceAudioFrame(simFrame.pcm, { source: 'simulated' })
        }
      },
      onVoiceTranscript: msg => app.handleVoiceTranscript(msg),
      onVoiceProcessing: msg => app.handleVoiceProcessing(msg),
      onVoiceMetrics: msg => app.handleVoiceMetrics(msg),
      onVoiceProposal: msg => app.handleVoiceProposal(msg),
      onVoiceNavigate: msg => app.handleVoiceNavigate(msg),
      onAssistantAnswer: msg => app.handleAssistantAnswer(msg),
      onAssistantClarify: msg => app.handleAssistantClarify(msg),
      onCaptureStats: msg => app.handleCaptureStats(msg),
      onConfirmDraft: draft => app.handleConfirmDraft(draft),
      onServerError: err => app.handleServerError(err),
      onOrdersPage: page => {
        app.handleOrdersPage(page)
        // M10 dashboard: accept only a reply matching a request THIS dashboard made
        // (echoed `before` cursor); a stale or cross-session page is ignored.
        const applied = acceptDashboardOrdersPage(dashboardCache.history, page)
        if (applied.accepted) {
          dashboardCache = withDashboardHistory(dashboardCache, applied.history)
          renderCompanion(app.getState())
        }
      },
      onOrderDetail: detail => {
        app.handleOrderDetail(detail)
        // M10 dashboard detail panel: only the code this dashboard has open, while
        // its own `get_order` request is outstanding.
        const open = dashboardCache.detail
        if (open !== null) {
          const freshState = flow.getState()
          const fresh =
            freshState.openOrders.find(o => o.code === detail.order.code) ??
            freshState.recentTerminalOrders.find(o => o.code === detail.order.code) ??
            null
          const applied = acceptDashboardOrderDetail(open, detail, fresh)
          if (applied.accepted) {
            dashboardCache = withDashboardDetail(dashboardCache, applied.detail)
            renderDetailPanel(flow.getState())
          }
        }
      },
      onDisconnected: (reason, meta) => app.handleDisconnected(reason, meta),
      onOriginRejected: reason => {
        app.handleOriginRejected(reason)
        setPairFeedback('err', reason)
      },
      onAuthRejected: reason => {
        clearSession(config.apiBaseUrl)
        activeSession = null
        app.handleAuthRejected(reason)
        setPairFeedback('err', `${reason} Enter a fresh 6-digit pairing code to reconnect.`)
        renderSessionMeta(flow.getState())
        exitToOnboarding('Session ended, pair again.')
      },
    },
  })

  const gates = DEFAULT_MERCHANT_GATES
  const app = new MerchantApp({
    sendCommand: cmd => wsClient.sendCommand(cmd),
    sendBinaryAudio: pcm => wsClient.sendBinaryAudio(pcm),
    initialInputMode: 'hardcoded_m2',
    // M8 kit flag: only an explicit `?voice=sim` sets the native gate for this session. The mic
    // also needs the backend `voice_proposal` capability and `voice.live_configured === true`.
    nativeVoiceGate: { verifiedFormatGate: config.voiceSimMode, liveBackendConfigured: config.voiceSimMode },
    animationsEnabled: initialAnimationsEnabled,
    reducedMotion: initialReducedMotion,
    gates,
    onRetryConnection: () => {
      if (!activeSession) return
      if (!wsClient.reconnectNow()) {
        wsClient.connect(activeSession)
      }
    },
    onChange: state => {
      const renderPromise = g2Controller?.render(state.lensView)
      renderUi(state)
      if (renderPromise) {
        void renderPromise.then(() => {
          app.recordVoiceResultVisible()
          renderUi(app.getState())
        })
      } else {
        app.recordVoiceResultVisible()
      }
    },
  })
  // Read-only access to protocol/companion state; all lens gestures go through `app`.
  const flow = app.store

  // -------------------------------------------------------------------------
  // M11 backend mode verification state (docs/84 § "Client and wire interface").
  //
  // `backendHealth` / `backendReadiness` cache the verified `/health` and authenticated
  // `/seller/readiness` fields for the CURRENT session (or, pre-pair, health only - the
  // first-merchant bootstrap registers before any glasses session exists). They are
  // dropped on every session end (unpair, auth rejection, merchant switch) and re-fetched
  // on the first authenticated snapshot of each connection, so a backend mode switch or a
  // source disagreement fails closed immediately (no registration, no mock actions).
  // `demoCodeSelectionMirror` tracks that the demo transfer form mirrors the default
  // outstanding-order selection; settlement invalidates it (docs/84).
  // -------------------------------------------------------------------------
  let backendHealth: BackendHealthFields | null = null
  let backendReadiness: SellerReadinessFields | null = null
  let backendVerifyGeneration = 0
  let backendVerifyInFlight = false
  let backendVerifyLastAttemptMs: number | null = null
  let demoCodeSelectionMirror: DemoSelectionMirror | null = null

  /** The paired-session verified mode: snapshot + /health + /seller/readiness must agree. */
  function m11VerifiedMode(state: TillFlowState): VerifiedBackendMode {
    return verifyBackendMode({
      connection: state.connection,
      snapshot: state.snapshot,
      health: backendHealth,
      readiness: backendReadiness,
    })
  }

  /**
   * The mode that gates REGISTRATION (docs/84: only positively verified simulation may
   * offer it). Pre-pair (first-merchant bootstrap) the public `/health` fields are the
   * only source; a paired session additionally requires the authenticated readiness
   * report and the authoritative snapshot to agree.
   */
  function m11RegistrationMode(state: TillFlowState): VerifiedBackendMode {
    return activeSession === null ? verifyUnpairedBackendMode(backendHealth) : m11VerifiedMode(state)
  }

  /**
   * (Re)fetches the mode verification sources and re-renders. Pre-pair: health only.
   * Paired: health + the authenticated readiness report (the token is sent only as a
   * bearer header and never surfaces in any message). Concurrent calls never clobber:
   * the latest request wins and a result from another session is discarded, so evidence
   * cached for one session can never verify a different one.
   */
  async function refreshBackendVerify(): Promise<void> {
    const generation = ++backendVerifyGeneration
    const session = activeSession
    // Every attempt marks itself synchronously (before the first await) so the
    // F-2 retry hook can see it in flight and never stacks a second fetch.
    backendVerifyInFlight = true
    backendVerifyLastAttemptMs = Date.now()
    let health: BackendHealthFields | null = null
    let readiness: SellerReadinessFields | null = null
    try {
      if (session === null) {
        const res = await fetchBackendHealth(config.apiBaseUrl)
        health = res.ok ? res.fields : null
      } else {
        const [healthRes, readinessRes] = await Promise.allSettled([
          fetchBackendHealth(config.apiBaseUrl),
          fetchSellerReadiness(config.apiBaseUrl, session.token),
        ])
        health = healthRes.status === 'fulfilled' && healthRes.value.ok ? healthRes.value.fields : null
        readiness =
          readinessRes.status === 'fulfilled' && readinessRes.value.ok ? readinessRes.value.fields : null
      }
    } catch {
      // A failing fetch leaves both sources unverified: fail closed.
      return
    } finally {
      backendVerifyInFlight = false
    }
    // A newer request superseded this one, or the session changed mid-flight (its own
    // first-snapshot refresh owns the state): never cache stale evidence.
    if (generation !== backendVerifyGeneration || activeSession !== session) return
    backendHealth = health
    backendReadiness = readiness
    renderUi(app.getState())
  }

  /**
   * F-2 (Argon review of 55be3ed): while UNPAIRED and still unverified (e.g. the backend
   * was unreachable at first load), retry the public `/health` verification from the gated
   * onboarding entries - the Welcome screen render and the blocked Create / register
   * clicks. `shouldRetryHealthVerification` is the whole tight-loop guard: never while
   * paired (a paired session verifies on its first snapshot), never once verified, never
   * while an attempt is in flight, and at most once per
   * HEALTH_VERIFY_RETRY_MIN_INTERVAL_MS. A successful retry re-renders through
   * `refreshBackendVerify`, which re-runs the onboarding gate.
   *
   * Fail closed by construction: this path only refetches the PUBLIC mode evidence;
   * registration stays gated on a positive verification and `/merchants/register` is
   * never reachable from it.
   */
  function retryBackendVerifyIfUnverified(): void {
    const allowed = shouldRetryHealthVerification({
      paired: activeSession !== null,
      healthVerified: backendHealth !== null,
      inFlight: backendVerifyInFlight,
      sinceLastAttemptMs:
        backendVerifyLastAttemptMs === null ? null : Date.now() - backendVerifyLastAttemptMs,
    })
    if (!allowed) return
    void refreshBackendVerify()
  }

  // -------------------------------------------------------------------------
  // M10 companion state (docs/77 §4). Declared before any code path that can
  // emit a store change: `renderCompanion` (hoisted below) reads these and the
  // preview branch calls `flow.setSimulationText` early, which emits renderUi.
  //
  // Session isolation (§2.6): `dashboardCache` holds every new companion cache
  // (loaded history pages, open detail, transactions filter, customer search);
  // `enterDashboard`/`exitToOnboarding` drop it on every pair/reset, and
  // `rebindDashboardCache` (inside renderCompanion) drops it whenever the
  // session merchant id changes (switch merchant / logout / auth rejection /
  // defensive merchant-id reset).
  // -------------------------------------------------------------------------
  let companionReady = false
  let companionView: 'onboarding' | 'dashboard' = 'onboarding'
  // docs/77 §0 (glasses-first): the companion lands on Glasses; Overview is a secondary view.
  let activeTab: DashboardTab = 'glasses'
  let onboarding: OnboardingState = initialOnboarding()
  let dashboardCache: DashboardCache = emptyDashboardCache(null)
  let detailTrigger: HTMLElement | null = null
  let obBusinessName = ''
  let inviteCopyText: string | null = null

  function renderProvenance(state: TillFlowState): void {
    // 1. SDK / Display Transport (completely independent of backend payment & voice modes)
    if (sdkTransportKind === 'preview_sim') {
      badgeSdkMode.className = 'badge warn'
      badgeSdkMode.textContent = 'Browser SDK Simulation (?preview=1)'
    } else if (sdkTransportKind === 'native_connected') {
      badgeSdkMode.className = 'badge ok'
      badgeSdkMode.textContent = 'Even Hub Native Bridge (SDK 0.0.16)'
    } else {
      badgeSdkMode.className = 'badge err'
      badgeSdkMode.textContent = 'Native Bridge Unavailable'
    }
    detailSdkMode.textContent = sdkTransportDetail

    // 2. Backend Payment Mode (derived from authoritative snapshot)
    if (state.paymentMode === 'mock') {
      badgePaymentMode.className = 'badge warn'
      badgePaymentMode.textContent = 'Mock Payments (simulation=true)'
      detailPaymentMode.textContent =
        'Backend reports simulated/mock chain & mock Telegram. No real TON/GRAM transfers occur.'
    } else if (state.paymentMode === 'testnet-demo') {
      const net = state.snapshot?.network ? ` / ${state.snapshot.network}` : ''
      badgePaymentMode.className = 'badge info'
      badgePaymentMode.textContent = `Testnet Demo (testnet-demo${net})`
      detailPaymentMode.textContent =
        'Backend reports non-simulated testnet payment mode (simulation=false). Mock /demo/* routes are disabled.'
    } else {
      badgePaymentMode.className = 'badge'
      badgePaymentMode.textContent = 'Unconnected / Unknown'
      detailPaymentMode.textContent =
        'No authoritative backend snapshot yet. Pair & connect to verify mock vs. testnet-demo payment mode.'
    }

    // 3. Charge Input Mode & Independent Backend Voice Capability
    const backendVoiceText =
      state.backendVoiceCapability === 'live_configured'
        ? 'Backend voice: live STT/LLM configured (snapshot.voice.live_configured=true)'
        : state.backendVoiceCapability === 'offline_only'
          ? 'Backend voice: offline/simulated only (snapshot.voice.live_configured=false)'
          : 'Backend voice: unknown (not connected)'

    if (state.inputMode === 'hardcoded_m2') {
      badgeVoiceMode.className = 'badge info'
      badgeVoiceMode.textContent = 'M2 Hardcoded Fallback (Default)'
      const prepareMode = backendCapabilities(state).prepareParams
        ? 'server-validated prepare_charge with the chosen customer and amount'
        : 'parameterless prepare_charge; server terms'
      detailVoiceMode.textContent = `Glasses: New Charge -> Prepare Draft (${prepareMode}) -> explicit confirm card (Discard default; Down + Click sends). ${backendVoiceText}.`
    } else if (state.inputMode === 'voice_simulation') {
      badgeVoiceMode.className = 'badge warn'
      badgeVoiceMode.textContent = 'M3 Voice Simulation (simulation:true)'
      detailVoiceMode.textContent = `Explicit text/simulated-PCM preview (NOT live mic or vendor STT). ${backendVoiceText}.`
    } else {
      badgeVoiceMode.className = 'badge ok'
      badgeVoiceMode.textContent = 'M3 Native G2 Mic (Gated)'
      detailVoiceMode.textContent = `Physical G2 microphone path. ${backendVoiceText}.`
    }

    // 4. M11 (docs/84) verified backend mode: the snapshot, /health and the authenticated
    // /seller/readiness report must agree. Unverified never offers registration or mock actions.
    const verified = m11VerifiedMode(state)
    if (verified.kind === 'mock') {
      badgeVerifiedMode.className = 'badge warn'
      badgeVerifiedMode.textContent = 'SIMULATION (verified)'
    } else if (verified.kind === 'testnet-demo') {
      badgeVerifiedMode.className = 'badge info'
      badgeVerifiedMode.textContent = 'TESTNET (verified)'
    } else {
      badgeVerifiedMode.className = 'badge err'
      badgeVerifiedMode.textContent = 'Unverified (fail closed)'
    }
    const healthText = backendHealth
      ? ` | /health ${backendHealth.mode}, ${backendHealth.network}, simulation=${backendHealth.simulation}`
      : ' | /health not verified'
    const readinessText = backendReadiness
      ? ` | /seller/readiness ready=${backendReadiness.ready}, watcher=${backendReadiness.watcherStatus}`
      : ' | /seller/readiness not verified'
    detailVerifiedMode.textContent = `${modeStatusCopy(verified)}${healthText}${readinessText}`
  }

  function renderConnectionBanner(state: TillFlowState): void {
    switch (state.connection) {
      case 'unpaired':
        connectionBanner.className = 'banner warn'
        connectionBanner.textContent =
          'Unpaired: enter a 6-digit pairing code from the backend to establish a session.'
        break
      case 'connecting':
        connectionBanner.className = 'banner info'
        connectionBanner.textContent = `Connecting WebSocket to ${config.wsUrl}...`
        break
      case 'authenticating':
        connectionBanner.className = 'banner info'
        connectionBanner.textContent = 'WebSocket open — authenticating origin-scoped session token...'
        break
      case 'authenticated': {
        const watcher = state.snapshot?.watcher
        if (watcher?.status === 'catching_up') {
          connectionBanner.className = 'banner warn'
          connectionBanner.textContent =
            'Connected & authenticated, but backend watcher is catching up (stale-safe; new charges paused until ready).'
        } else if (watcher?.status === 'error') {
          connectionBanner.className = 'banner err'
          connectionBanner.textContent =
            'Connected & authenticated, but backend watcher reports an error. Check backend watcher logs before taking charges.'
        } else {
          const modeNote =
            state.paymentMode === 'testnet-demo'
              ? 'testnet-demo payments'
              : state.paymentMode === 'mock'
                ? 'mock simulated payments'
                : 'payment mode pending'
          connectionBanner.className = 'banner ok'
          connectionBanner.textContent = `Connected & authenticated (${modeNote}; watcher ${watcher?.status ?? 'ready'}).`
        }
        break
      }
      case 'offline': {
        const retryText =
          state.reconnectDelayMs !== null
            ? ` Retry #${state.reconnectAttempt} in ${(state.reconnectDelayMs / 1000).toFixed(1)}s.`
            : ''
        const staleNote = state.stale ? ' Displayed snapshot is STALE.' : ''
        connectionBanner.className = 'banner warn'
        connectionBanner.textContent = `Offline / Reconnecting: ${
          state.connectionMessage ?? 'Backend connection lost.'
        }${retryText}${staleNote}`
        break
      }
      case 'origin_error':
        connectionBanner.className = 'banner err'
        connectionBanner.textContent = `Origin Rejected (4403): ${
          state.connectionMessage ??
          'Backend rejected this browser origin. Add this frontend origin to ALLOWED_ORIGINS.'
        }`
        break
      case 'auth_error':
        connectionBanner.className = 'banner err'
        connectionBanner.textContent = `Session Rejected: ${
          state.connectionMessage ?? 'Session expired or invalid.'
        } Enter a new 6-digit pairing code.`
        break
    }
  }

  function renderSessionMeta(state: TillFlowState): void {
    if (activeSession) {
      sessionStatus.textContent = `Session: paired (origin-scoped, token hidden) | expires ${activeSession.expires_at}`
      btnUnpair.disabled = false
    } else {
      sessionStatus.textContent = 'Session: unpaired (no active token for this API origin)'
      btnUnpair.disabled = true
    }

    const canReconnectNow =
      activeSession !== null &&
      (state.connection === 'offline' || state.connection === 'origin_error')
    setVisible(btnReconnectNow, canReconnectNow)

    const isMockPaymentBackend = state.paymentMode === 'mock'
    const isTestnetBackend = state.paymentMode === 'testnet-demo'
    // M11 (docs/84): mock actions require the VERIFIED simulation mode (snapshot + /health +
    // authenticated /seller/readiness agreeing on mock + simulation), not just a snapshot claim.
    const m11Gate = {
      previewMode: config.previewMode,
      hasSession: activeSession !== null,
      verified: m11VerifiedMode(state),
    }
    const demoEnabled = config.previewMode && activeSession !== null && isMockPaymentBackend && canOfferMockActions(m11Gate)
    btnDemoPay.disabled = !demoEnabled
    btnDemoMessages.disabled = !demoEnabled

    if (isTestnetBackend) {
      demoModeNotice.textContent =
        'Disabled in testnet-demo mode (simulation=false): backend mock /demo/transactions and /demo/messages routes are off. Observe real testnet transfers via the watcher.'
    } else if (!activeSession) {
      demoModeNotice.textContent =
        'Pair with a mock backend (simulation=true) to trigger user-initiated POST /demo/transactions and GET /demo/messages calls. Zero automatic payment timers exist.'
    } else if (!isMockPaymentBackend) {
      demoModeNotice.textContent =
        'Waiting for authenticated snapshot confirming mock payment mode (simulation=true) before enabling mock demo buttons.'
    } else if (!canOfferMockActions(m11Gate)) {
      demoModeNotice.textContent = `Mock demo buttons are disabled (fail closed): ${mockActionGateReason(m11Gate)}.`
    } else {
      demoModeNotice.textContent =
        'Mock payment mode active (simulation=true, M11-verified): calls authenticated POST /demo/transactions and GET /demo/messages only when clicked. No real transfers and no automatic payment timers.'
    }
  }

  function renderDemoMessages(entries: readonly DemoMessageEntry[]): void {
    clearElement(demoMessagesList)
    if (entries.length === 0) {
      demoMessagesList.appendChild(
        createTextLine('div', 'No mock Telegram messages loaded yet.', 'muted'),
      )
      return
    }
    for (const entry of entries) {
      const card = document.createElement('div')
      card.className = 'list-item'
      const meta = [
        '[MOCK TELEGRAM]',
        entry.action ? entry.action : 'message',
        entry.message_id !== null && entry.message_id !== undefined ? `#${entry.message_id}` : null,
        entry.chat_id !== null && entry.chat_id !== undefined ? `chat ${entry.chat_id}` : null,
        entry.timestamp ?? null,
      ]
        .filter(Boolean)
        .join(' | ')
      card.appendChild(createTextLine('div', meta, 'mono muted'))
      card.appendChild(createTextLine('div', entry.text, 'mono'))
      demoMessagesList.appendChild(card)
    }
  }

  /** Fetches the mock Telegram message log (`GET /demo/messages`, authenticated; preview only). */
  const loadMessages = async (): Promise<void> => {
    if (!activeSession) return
    btnDemoMessages.disabled = true
    try {
      const res = await fetchDemoMessages(config.apiBaseUrl, activeSession.token)
      latestDemoMessages = res.messages
      renderDemoMessages(latestDemoMessages)
    } catch (err) {
      if (err instanceof ApiError && err.unauthorized) {
        clearSession(config.apiBaseUrl)
        activeSession = null
        wsClient.disconnect()
        app.handleAuthRejected(err.message)
        exitToOnboarding('Session ended, pair again.')
      }
      clearElement(demoMessagesList)
      demoMessagesList.appendChild(
        createTextLine(
          'div',
          err instanceof Error ? err.message : 'Failed to load mock Telegram messages',
          'muted',
        ),
      )
    } finally {
      renderSessionMeta(flow.getState())
    }
  }

  // -------------------------------------------------------------------------
  // M11 developer-only LATE / EXCESS payment scenarios (docs/84). Explicitly labelled
  // [SIMULATION], gated on the VERIFIED mock mode + an active session, and SEPARATE from
  // the default outstanding-order selection: they pick their own targets (the newest
  // expired order for LATE; the selected outstanding order overpaid +25% for EXCESS).
  // Strictly user-initiated single requests; zero automatic payment timers.
  // -------------------------------------------------------------------------
  function renderDemoScenarios(state: TillFlowState): void {
    const gate = {
      previewMode: config.previewMode,
      hasSession: activeSession !== null,
      verified: m11VerifiedMode(state),
    }
    const allowed = canOfferMockActions(gate)
    const merged = mergeOrders(state.openOrders, state.recentTerminalOrders, dashboardCache.history.orders)
    const late = allowed ? latePaymentTarget(merged) : null
    const excess = allowed ? excessPaymentTarget(state.selectedOrderCode, state.openOrders) : null
    btnDemoLate.disabled = late === null
    btnDemoExcess.disabled = excess === null
    const lateTitle =
      late === null
        ? 'No expired order in view (LATE enqueues a payment to the newest expired order)'
        : `LATE: enqueue ${formatGram(late.amountNano, { includeAsset: true })} to expired order ${late.code}`
    const excessTitle =
      excess === null
        ? 'No outstanding order to overpay'
        : `EXCESS: enqueue ${formatGram(excess.amountNano, { includeAsset: true })} (+25% over due) to ${excess.code}`
    btnDemoLate.title = allowed ? lateTitle : mockActionGateReason(gate)
    btnDemoExcess.title = allowed ? excessTitle : mockActionGateReason(gate)
    if (!allowed) {
      demoScenarioStatus.textContent = `Scenarios disabled (fail closed): ${mockActionGateReason(gate)}`
    } else if ((demoScenarioStatus.textContent ?? '').startsWith('Scenarios disabled')) {
      demoScenarioStatus.textContent = ''
    }
  }

  async function runDemoScenario(scenario: PaymentScenario): Promise<void> {
    const session = activeSession
    const state = flow.getState()
    // Authoritative gate in the handler itself (the buttons are also disabled while
    // gated): only the positively VERIFIED simulation mode may enqueue anything.
    const gate = {
      previewMode: config.previewMode,
      hasSession: session !== null,
      verified: m11VerifiedMode(state),
    }
    if (!canOfferMockActions(gate) || session === null) {
      demoScenarioStatus.textContent = `[SIMULATION] ${scenario.toUpperCase()} unavailable (fail closed): ${mockActionGateReason(gate)}`
      return
    }
    const merged = mergeOrders(state.openOrders, state.recentTerminalOrders, dashboardCache.history.orders)
    const target =
      scenario === 'late'
        ? latePaymentTarget(merged)
        : excessPaymentTarget(state.selectedOrderCode, state.openOrders)
    if (target === null) {
      demoScenarioStatus.textContent =
        scenario === 'late'
          ? 'No expired order is in view. Create an order and let it expire first.'
          : 'No outstanding order is in view to overpay.'
      return
    }
    btnDemoLate.disabled = true
    btnDemoExcess.disabled = true
    demoScenarioStatus.textContent = `[SIMULATION] Enqueuing ${target.scenario.toUpperCase()} payment ${formatGram(
      target.amountNano,
      { includeAsset: true },
    )} for ${target.code}...`
    try {
      const result = await submitDemoTransaction(config.apiBaseUrl, session.token, {
        code: target.code,
        amount_nano: target.amountNano,
      })
      demoScenarioStatus.textContent = `[SIMULATION] Enqueued ${target.scenario.toUpperCase()} ${formatGram(
        target.amountNano,
        { includeAsset: true },
      )} for ${target.code}${result.tx_hash ? ` (mock tx ${result.tx_hash})` : ''}. Waiting for the backend watcher snapshot.`
      void loadMessages()
    } catch (err) {
      if (err instanceof ApiError && err.unauthorized) {
        clearSession(config.apiBaseUrl)
        activeSession = null
        wsClient.disconnect()
        app.handleAuthRejected(err.message)
        exitToOnboarding('Session ended, pair again.')
        return
      }
      demoScenarioStatus.textContent =
        err instanceof Error ? err.message : 'Simulated scenario payment failed'
    } finally {
      renderUi(app.getState())
    }
  }

  function formatMetricMs(value: number): string {
    if (!Number.isFinite(value)) return 'n/a'
    return Number.isInteger(value) ? `${value}ms` : `${value.toFixed(1)}ms`
  }

  /** Full (non-lens) voice details for the companion: transcript, raw message, candidates. */
  function voiceCompanionLines(appState: MerchantAppState): string {
    const v = appState.nav.voice
    const lines: string[] = []
    if (v.proposal) {
      const p = v.proposal
      lines.push(
        `Voice proposal${p.simulation ? ' [SIMULATED]' : ''}: customer=${p.customer ? `@${p.customer.username}` : 'none'}` +
          `${p.customerSet ? ' (voice)' : ' (kept)'} amount=${p.amountNano ? formatGram(p.amountNano, { includeAsset: true }) : 'none'}` +
          `${p.amountSet ? ' (voice)' : ' (kept)'}` +
          (p.candidates.length > 0 ? ` candidates=${p.candidates.map(c => `@${c.username}`).join(', ')}` : ''),
        `Heard: ${p.transcript}`,
      )
    }
    if (v.refusal) lines.push(`Voice refused: ${v.refusal.message} | Heard: ${v.refusal.transcript}`)
    if (v.error) lines.push(`Voice error (${v.error.kind}): ${v.error.message}`)
    return lines.length > 0 ? `\n${lines.join('\n')}` : ''
  }

  function capabilityText(appState: MerchantAppState): string {
    const caps = backendCapabilities(appState.flow)
    const on = Object.entries(caps)
      .filter(([, value]) => value)
      .map(([key]) => key)
    return on.length > 0 ? on.join(', ') : 'none (pre-M7C server: parameterless prepare, today-only history)'
  }

  /** The full roster (the lens shows at most 20 and points here beyond that). Usernames only. */
  function companionRosterLines(appState: MerchantAppState): string[] {
    const roster = fullCustomerRoster(appState.flow)
    if (roster === null) return []
    return [`Customers (${roster.length}): ${roster.map(c => `@${c.username}`).join(', ') || 'none'}`]
  }

  /** Read-only provenance for the detail on screen (M7C (d)); display only, never actionable. */
  function companionAuditLines(appState: MerchantAppState): string[] {
    const detail = appState.nav.detail
    if (appState.merchantScreen !== 'HISTORY_DETAIL' || !detail) return []
    const r = detail.reconciliation
    if (detail.audit !== 'loaded' || r === null) return [`Audit ${detail.code}: ${detail.audit}`]
    if (r.kind === 'delayed_confirmation') {
      return [`Audit ${detail.code}: delayed confirmation (chain ${r.chain_time}, processed ${r.processed_at})`]
    }
    if (r.kind === 'allocation_correction') {
      return [
        `Audit ${detail.code}: offline allocation correction (chain ${r.chain_time}, observed ${r.observed_at}, corrected ${r.corrected_at})`,
      ]
    }
    return [`Audit ${detail.code}: standard settlement`]
  }

  function renderUi(appState: MerchantAppState): void {
    const state: TillFlowState = appState.flow
    const lensView = appState.lensView
    renderProvenance(state)
    renderConnectionBanner(state)
    renderSessionMeta(state)

    const paymentModeLabel =
      state.paymentMode === 'mock'
        ? 'mock (simulation=true)'
        : state.paymentMode === 'testnet-demo'
          ? `testnet-demo (simulation=false${state.snapshot?.network ? `, ${state.snapshot.network}` : ''})`
          : 'unknown'
    const watcherText = state.snapshot
      ? `${state.snapshot.watcher.status} (checked: ${state.snapshot.watcher.last_checked_at ?? 'never'})`
      : 'n/a'
    const todayText = state.snapshot
      ? `${state.snapshot.business_date} (${state.snapshot.timezone}): ${state.snapshot.today.count} sales, ${formatGram(state.snapshot.today.total_nano, { includeAsset: true })}`
      : 'no snapshot yet'
    const merchantLine = state.merchant
      ? `Paired to ${state.merchant.display_name} · ${state.merchant.wallet_short} · ${state.merchant.timezone}`
      : 'Merchant: none reported by this backend (pre-M9 server or unpaired)'

    stateSummary.textContent = [
      `Screen: ${appState.merchantScreen} (focus: ${lensView.focusedRowId ?? 'none'})${state.stale ? ' (STALE)' : ''}`,
      `Payment mode: ${paymentModeLabel} | Backend voice: ${state.backendVoiceCapability}`,
      `Charge input mode: ${state.inputMode}`,
      `Connection: ${state.connection}${state.connectionMessage ? ` — ${state.connectionMessage}` : ''}`,
      `Watcher: ${watcherText}`,
      `Today: ${todayText}`,
      merchantLine,
      `Backend capabilities (M7C): ${capabilityText(appState)}`,
      ...companionRosterLines(appState),
      ...companionAuditLines(appState),
      `Last event: ${state.lastEventLabel}`,
    ].join('\n')

    const gate = voiceGate(state, flow.hasNativeAudioHooks())
    nativeVoiceStatus.textContent =
      `Voice mic gate (M8): ${gate.configured ? 'OPEN' : `closed (${gate.reason})`} | ` +
      `kit flag ?voice=sim=${config.voiceSimMode}, ` +
      `voice_proposal capability=${state.snapshot?.capabilities?.includes('voice_proposal') === true}, ` +
      `backendVoiceLive=${state.backendVoiceCapability === 'live_configured'}, ` +
      `nativeBridge=${sdkTransportKind === 'native_connected'} ` +
      `(simulator only; physical G2 mic is not enabled in M8)` +
      voiceCompanionLines(appState)

    if (state.lastVoiceMetrics) {
      const m = state.lastVoiceMetrics
      const label = m.simulation
        ? '[OFFLINE INSTRUMENTATION — NOT vendor STT/LLM latency]'
        : '[LIVE PROVIDER TIMINGS]'
      const eosVisibleText =
        typeof m.eosToVisibleMs === 'number' &&
        typeof m.clientDeltaMs === 'number' &&
        typeof m.metrics.eos_to_result_ms === 'number'
          ? ` | eos→visible=${formatMetricMs(m.eosToVisibleMs)} (eos_to_result=${formatMetricMs(m.metrics.eos_to_result_ms)} + client=${formatMetricMs(m.clientDeltaMs)})`
          : typeof m.clientDeltaMs === 'number'
            ? ` | client_render_delta=${formatMetricMs(m.clientDeltaMs)}`
            : ''
      const pairs = Object.entries(m.metrics)
        .map(([k, v]) => `${k}=${formatMetricMs(v)}`)
        .join(', ')
      voiceMetricsBox.textContent = `${label} voice_id=${m.voiceId}: ${pairs || 'no timings'}${eosVisibleText}`
      setVisible(voiceMetricsBox, true)
    } else {
      setVisible(voiceMetricsBox, false)
    }

    // M8C (docs/67 §3.6/§3.7): capture diagnostics on the companion ONLY (never on the lens).
    // - the configured silence (backend `endpoint.silence_ms`, listening-ACK override first,
    //   then the snapshot value, then the contract default);
    // - the server `capture_stats` frame;
    // - the client capture counters, read defensively: the capture-path worker exposes them on
    //   the store state; when this build does not expose them yet, that is stated honestly.
    const assistantCaps = backendCapabilities(state)
    const silenceMs = endpointSilenceMs(state, appState.nav.voiceEndpoint)
    const serverStats = state.lastCaptureStats
    const serverStatsText = serverStats
      ? `capture_stats voice_id=${serverStats.voiceId}: ${
          Object.entries(serverStats.stats)
            .map(([k, v]) => `${k}=${Number.isInteger(v) ? v : v.toFixed(2)}`)
            .join(', ') || 'empty'
        }`
      : 'capture_stats: none received yet'
    const clientCounters = readClientCaptureCounters(state)
    const clientCountersText = clientCounters
      ? `client capture: ${Object.entries(clientCounters)
          .map(([k, v]) => `${k}=${v}`)
          .join(', ')}`
      : `client capture counters: not exposed by this build (expected: ${CLIENT_CAPTURE_STAT_NAMES.join(', ')})`
    captureStatsBox.textContent = [
      `assistant capability=${assistantCaps.assistant} | configured silence: ${silenceLine(silenceMs)} (silence_ms=${silenceMs})`,
      serverStatsText,
      clientCountersText,
    ].join('\n')
    setVisible(captureStatsBox, true)

    const blockedSuffix = lensView.confirmationBlocked
      ? ` | CONFIRM BLOCKED: ${lensView.confirmationBlockedReason ?? 'identity unreadable'}`
      : ''
    const fallbackActive = g2Controller?.styleFallbackActive === true
    const deliveredStyle = g2Controller?.lastRenderedStyleVariant ?? (fallbackActive ? 'plain' : 'pending')
    // G2-11: report the motion the merchant lens actually renders (its view model), not the
    // legacy flow-state sequence the M7B navigator no longer uses.
    const lensMotion = lensView.motion
    const motionDesc =
      lensMotion.transition !== 'none'
        ? `${lensMotion.transition} (frame ${lensMotion.frameIndex + 1}/${lensMotion.totalFrames}, gen ${lensMotion.generation}, ${lensMotion.active ? 'in-progress' : 'settled'})`
        : 'static'

    chkAnimationsEnabled.checked = state.animationsEnabled
    animationsStatusText.textContent =
      `Animations preference: ${state.animationsEnabled ? 'ON' : 'OFF (default)'} | ` +
      `OS prefers-reduced-motion: ${state.reducedMotion ? 'reduce (overrides to OFF)' : 'no-preference'} | ` +
      `Effective motion: ${state.effectiveAnimationsEnabled ? 'ENABLED' : 'STATIC FALLBACK'} | ` +
      `Transition phase: ${motionDesc}`

    companionLensMeta.textContent =
      `Companion Lens Mirror (576x288 Shared Model | screen: ${appState.merchantScreen} | ` +
      `requested style: ${lensView.styles.variant} | delivered style: ${deliveredStyle} | ` +
      `fallback: ${fallbackActive ? 'plain-content-only' : 'off'} | phase: ${motionDesc}${blockedSuffix} — ` +
      `Font/Brightness Metrics Uncalibrated Until Mac Native Simulator)`
    renderCompanionMirror(
      { status: companionLensStatus, primary: companionLensPrimary, footer: companionLensFooter },
      lensView,
      { fallbackActive },
    )
    btnRefreshSnapshot.disabled = state.connection !== 'authenticated'

    setVisible(
      btnDiscardDraft,
      state.voice !== null || state.draft !== null || state.prepareInFlight,
    )
    // M7B: no companion path may send `confirm`; retry is `[Retry Send]` on the glasses card.
    setVisible(btnRetryConfirm, false)
    setVisible(btnRestoreProblems, state.dismissedProblemKeys.size > 0)

    if (config.previewMode && mockTransport) {
      const renderStats = g2Controller?.getRenderStats()
      const statsNote = renderStats
        ? ` | rebuilds: ${renderStats.rebuildCalls} (ok ${renderStats.successfulRebuilds}, fail ${renderStats.failedRebuilds}, fallback ${renderStats.styleFallbacks}) | upgrades: ${renderStats.upgradeCalls} (ok ${renderStats.successfulUpgrades}, fail ${renderStats.failedUpgrades}, skip ${renderStats.skippedNoOpRenders}, throttled ${renderStats.throttledRenders}, maxPayload ${renderStats.maxUpgradePayloadBytes}B)`
        : ''
      simMeta.textContent =
        `SDK calls: ${mockTransport.calls.length}${statsNote} | screen: ${appState.merchantScreen} | requested style: ${lensView.styles.variant} | last delivered style: ${g2Controller?.lastRenderedStyleVariant ?? 'unknown'} | style fallback: ${g2Controller?.styleFallbackActive ? 'content-only' : 'off'} | motion: ${motionDesc} | selected full code: ${state.selectedOrderCode ?? 'none'} | exited: ${state.exited}`
      simLensStatus.classList.toggle('plain-fallback', fallbackActive)
      simLensPrimary.classList.toggle('plain-fallback', fallbackActive)
      simLensFooter.classList.toggle('plain-fallback', fallbackActive)
      const controlsDisabled = state.exited
      btnTap.disabled = controlsDisabled
      btnScrollUp.disabled = controlsDisabled
      btnScrollDown.disabled = controlsDisabled
      btnDoubleTap.disabled = controlsDisabled
      // M11 (docs/84): settlement invalidates a stale selection mirror. The demo transfer
      // form mirrors the default outstanding-order selection (auto-filled below or copied
      // by [Use Selected Order Code]); the moment the mirrored code is no longer an
      // awaiting open order the mirror is dropped and the mirrored field cleared. A code
      // typed by hand is not the selection and is never touched here.
      const invalidation = invalidateSettledSelection(demoCodeSelectionMirror, state.openOrders)
      demoCodeSelectionMirror = invalidation.mirror
      if (invalidation.invalidated && demoCodeInput.value === invalidation.settledCode) {
        demoCodeInput.value = ''
        demoTxResult.textContent = `[SELECTION INVALIDATED] Order ${invalidation.settledCode} settled; the mock transfer code was cleared.`
      }
      if (!demoCodeInput.value && state.selectedOrderCode) {
        demoCodeInput.value = state.selectedOrderCode
        demoCodeSelectionMirror = { code: state.selectedOrderCode, source: 'selection' }
      }

      // M11: the developer-only LATE / EXCESS scenario buttons render with their own gate
      // and their own targets, separate from the default outstanding-order selection above.
      renderDemoScenarios(state)

      setVisible(voiceSimControls, true)
      btnRunSimVoice.disabled = controlsDisabled || state.voice !== null || state.connection !== 'authenticated'
      btnSendSimPcm.disabled =
        controlsDisabled || state.voice?.phase !== 'listening' || state.voice.requestedSimulation !== true

      if (state.voice) {
        voiceStatusBox.textContent = [
          `Voice phase: ${state.voice.phase} | voice_id: ${state.voice.voiceId ?? 'waiting ACK'} | simulation: ${state.voice.simulation}`,
          `Transcript (${state.voice.isFinalTranscript ? 'final' : 'partial'}): ${state.voice.transcriptText || '(none yet)'}`,
          `Simulated PCM sent: ${state.voice.audioFramesSent} frames / ${state.voice.audioBytesSent} bytes (${SIMULATED_PCM_LABEL})`,
        ].join('\n')
      } else {
        voiceStatusBox.textContent =
          `Simulated run: [Run Simulated Voice on Glasses] sends listen_start (simulation:true, simulation_text="${state.simulationText}") and opens VOICE_CHARGE; Click [Stop Listening] on the glasses to finish. The result only fills the New Charge form.`
      }
    }

    // Open orders list
    clearElement(ordersContainer)
    if (state.openOrders.length > 0) {
      ordersContainer.appendChild(createTextLine('strong', `Open Orders (${state.openOrders.length})`))
      for (const order of state.openOrders) {
        const ref = state.displayRefs.get(order.code) ?? order.code
        const selectedMark = order.code === state.selectedOrderCode ? '[SELECTED] ' : ''
        const item = createTextLine(
          'div',
          `${selectedMark}${order.code} (lens: ${ref}) | @${order.customer} | ${order.status} | req ${formatGram(order.amount_nano, { includeAsset: true })} | rec ${formatGram(order.received_nano)} | rem ${formatGram(order.remaining_nano)}`,
          'list-item mono',
        )
        ordersContainer.appendChild(item)
      }
    }

    // Recent terminal orders list (includes already-paid settled orders recognizable after reconnect)
    clearElement(terminalContainer)
    if (state.recentTerminalOrders.length > 0) {
      terminalContainer.appendChild(
        createTextLine('strong', `Recent Settled / Terminal Orders (${state.recentTerminalOrders.length})`),
      )
      for (const order of state.recentTerminalOrders) {
        const ref = state.displayRefs.get(order.code) ?? order.code
        const extraNote =
          isValidNanoString(order.extra_nano) && isPositiveNano(order.extra_nano)
            ? ` | extra +${formatGram(order.extra_nano)} GRAM`
            : ''
        const item = createTextLine(
          'div',
          `${order.status.toUpperCase()} | ${order.code} (lens: ${ref}) | @${order.customer} | ${formatGram(order.amount_nano, { includeAsset: true })}${extraNote}`,
          'list-item mono',
        )
        terminalContainer.appendChild(item)
      }
    }

    // Problems list (shows both active and locally dismissed problems so evidence stays visible)
    clearElement(problemsContainer)
    if (state.allProblems.length > 0) {
      problemsContainer.appendChild(
        createTextLine(
          'strong',
          `Problems (${state.activeProblems.length} active / ${state.allProblems.length} total)`,
        ),
      )
      for (const problem of state.allProblems) {
        const dismissedTag =
          problem.dismissible && state.dismissedProblemKeys.has(problem.key)
            ? '[DISMISSED LOCALLY] '
            : ''
        const codeText = problem.fullCode
          ? `${problem.fullCode} (lens: ${problem.displayRef ?? problem.fullCode})`
          : 'no-code'
        const amountText = problem.amountNano ? ` | ${formatGram(problem.amountNano, { includeAsset: true })}` : ''
        const msgText = problem.message ? ` | ${problem.message}` : ''
        problemsContainer.appendChild(
          createTextLine(
            'div',
            `${dismissedTag}${problem.kind} | ${codeText}${amountText}${msgText}`,
            'list-item mono',
          ),
        )
      }
    }

    // M10: the companion chrome (app bar, environment pill) and the active dashboard
    // panel re-render on every authoritative state change.
    renderCompanion(appState)
  }

  function showSimulatedExitBanner(exitMode: number): void {
    clearElement(exitDialogBanner)
    exitDialogBanner.appendChild(
      createTextLine(
        'div',
        `SIMULATED OS EXIT DIALOG: SDK called shutDownPageContainer(${exitMode}). Persisted backend orders remain pending.`,
      ),
    )
    const actions = document.createElement('div')
    actions.className = 'row'
    actions.style.marginTop = '8px'

    const stayBtn = document.createElement('button')
    stayBtn.type = 'button'
    stayBtn.textContent = 'Cancel (Return to App)'
    stayBtn.addEventListener('click', () => {
      setVisible(exitDialogBanner, false)
    })

    const confirmExitBtn = document.createElement('button')
    confirmExitBtn.type = 'button'
    confirmExitBtn.className = 'danger'
    confirmExitBtn.textContent = 'Confirm Simulated Exit (SYSTEM_EXIT_EVENT)'
    confirmExitBtn.addEventListener('click', () => {
      setVisible(exitDialogBanner, false)
      mockTransport?.emitSystemExit()
    })

    actions.appendChild(stayBtn)
    actions.appendChild(confirmExitBtn)
    exitDialogBanner.appendChild(actions)
    setVisible(exitDialogBanner, true)
  }

  // Initialize either explicit `?preview=1` browser SDK simulation OR real native Even bridge.
  if (config.previewMode) {
    sdkTransportKind = 'preview_sim'
    sdkTransportDetail =
      'In-memory mock flutter_inappwebview bridge running real @evenrealities/even_hub_sdk@0.0.16. NOT desktop simulator (evenhub-simulator) and NOT physical G2 hardware.'
    modeBanner.className = 'banner warn'
    modeBanner.textContent = MOCK_TRANSPORT_LABEL
    setVisible(previewLensCard, true)
    // M8: the offline simulated voice run is reachable from this companion panel only.
    setVisible(voicePreviewPanel, true)
    setVisible(demoPanel, true)

    mockTransport = installMockNativeTransport(window as unknown as Record<string, unknown>, {
      onRenderRegions: regions => {
        simLensStatus.textContent = regions.status
        simLensPrimary.textContent = regions.primary
        simLensFooter.textContent = regions.footer
        // This preview represents delivered SDK payloads, not the desired state
        // or bookkeeping that completes after the mock host callback returns.
        simLensPrimary.classList.toggle(
          'confirm-card',
          (mockTransport?.containers.get(TILL_PRIMARY_CONTAINER_ID)?.borderWidth ?? 0) > 0,
        )
      },
      onShutDownRequested: exitMode => {
        showSimulatedExitBanner(exitMode)
      },
    })

    const bridge = await waitForEvenAppBridge()
    g2Controller = createTillG2Controller(bridge, app, {
      renderDebounceMs: 0,
      transcriptMinIntervalMs: DEFAULT_TRANSCRIPT_MIN_INTERVAL_MS,
      countdownMinIntervalMs: DEFAULT_COUNTDOWN_MIN_INTERVAL_MS,
      enableLongPress: gates.longPress,
      enableMenuEvents: gates.menu,
      allowNativeAudioHooks: false,
      onExit: () => {
        wsClient.disconnect()
      },
    })
    await g2Controller.start()

    btnTap.addEventListener('click', () => mockTransport?.emitTap())
    btnScrollUp.addEventListener('click', () => mockTransport?.emitScrollUp())
    btnScrollDown.addEventListener('click', () => mockTransport?.emitScrollDown())
    btnDoubleTap.addEventListener('click', () => mockTransport?.emitDoubleTap())
  } else {
    // Non-preview mode: wait ONLY for the real Even Hub bridge; NEVER install mock transport.
    const acquisition = await waitForRealEvenBridge()
    if (!acquisition.available || !acquisition.bridge) {
      sdkTransportKind = 'native_unavailable'
      sdkTransportDetail =
        'No Even Hub native bridge detected in this browser. No mock transport was installed; use ?preview=1 for explicit browser SDK simulation.'
      modeBanner.className = 'banner err'
      clearElement(modeBanner)
      modeBanner.appendChild(
        createTextLine(
          'div',
          `Even Hub Native Bridge Unavailable: ${acquisition.reason}`,
        ),
      )
      const previewLink = document.createElement('a')
      previewLink.href = '?preview=1'
      previewLink.textContent = 'Open explicitly labelled Browser SDK Simulation (?preview=1)'
      const linkWrap = document.createElement('div')
      linkWrap.style.marginTop = '6px'
      linkWrap.appendChild(previewLink)
      modeBanner.appendChild(linkWrap)
    } else {
      g2Controller = createTillG2Controller(acquisition.bridge, app, {
        renderDebounceMs: 0,
        enableLongPress: gates.longPress,
        enableMenuEvents: gates.menu,
        transcriptMinIntervalMs: DEFAULT_TRANSCRIPT_MIN_INTERVAL_MS,
        countdownMinIntervalMs: DEFAULT_COUNTDOWN_MIN_INTERVAL_MS,
        onExit: () => {
          wsClient.disconnect()
        },
      })
      const startResult = await g2Controller.start()
      if (startResult === StartUpPageCreateResult.success) {
        sdkTransportKind = 'native_connected'
        sdkTransportDetail =
          'Connected to real Even Hub Companion WebView bridge (SDK 0.0.16). Native G2 microphone remains gated until hardware format & live voice backend are verified.'
        modeBanner.className = 'banner ok'
        modeBanner.textContent = 'Even Hub Companion WebView connected (SDK 0.0.16).'
      } else {
        sdkTransportKind = 'native_unavailable'
        sdkTransportDetail = `Even Hub bridge startup container failed (code ${startResult}). Native glasses display unavailable.`
        modeBanner.className = 'banner err'
        modeBanner.textContent = `Even Hub bridge startup container failed (code ${startResult}). Native glasses display unavailable.`
      }
    }
  }

  // Companion Animations on/off preference (usable in both native companion and ?preview=1; local-only, never sent to backend).
  chkAnimationsEnabled.addEventListener('change', () => {
    const enabled = chkAnimationsEnabled.checked
    saveAnimationsPreference(config.apiBaseUrl, enabled)
    flow.setAnimationsEnabled(enabled)
  })

  if (reducedMotionQuery) {
    const onReducedMotionChange = (ev: MediaQueryListEvent): void => {
      flow.setReducedMotion(ev.matches)
    }
    if (typeof reducedMotionQuery.addEventListener === 'function') {
      reducedMotionQuery.addEventListener('change', onReducedMotionChange)
    } else if (typeof reducedMotionQuery.addListener === 'function') {
      reducedMotionQuery.addListener(onReducedMotionChange)
    }
  }

  // Pairing UI wiring (supported in both companion WebView and ?preview=1 preview).
  //
  // M9 (docs/72 §8): every successful pair starts a brand-new session, so the full session
  // reset runs first — nothing built on a previous merchant can survive into the new one —
  // and the /pair response's optional `merchant` summary becomes the defensive baseline.
  async function pairWithCode(code: string): Promise<void> {
    const session = await pairWithBackend(config.apiBaseUrl, code)
    // M11: a fresh paired session starts with no mode evidence; the first authenticated
    // snapshot of the new connection (re)fetches /health + /seller/readiness. Cleared only
    // on success, so a failed pairing attempt leaves the previous verification untouched.
    backendHealth = null
    backendReadiness = null
    app.resetSessionToUnpaired()
    flow.notePairedMerchant(session.merchant ?? null)
    saveSession(config.apiBaseUrl, session)
    activeSession = session
    const pairedTo = session.merchant
      ? `Paired to ${session.merchant.display_name} · ${session.merchant.wallet_short} · ${session.merchant.timezone}. `
      : ''
    setPairFeedback(
      'ok',
      `${pairedTo}Paired successfully (origin-scoped session saved, expires ${session.expires_at}). Opening WebSocket...`,
    )
    renderSessionMeta(flow.getState())
    wsClient.connect(session)
    // M10: a fresh paired session is a dashboard session with fresh caches (docs/77 §2.6).
    enterDashboard()
  }

  pairForm.addEventListener('submit', async ev => {
    ev.preventDefault()
    const code = pairCodeInput.value.trim()
    // Clear masked input immediately so pairing codes never linger in DOM or screenshots.
    pairCodeInput.value = ''
    btnPair.disabled = true
    setPairFeedback('warn', 'Exchanging 6-digit pairing code with backend...')
    try {
      await pairWithCode(code)
    } catch (err) {
      setPairFeedback('err', err instanceof Error ? err.message : 'Pairing failed')
    } finally {
      btnPair.disabled = false
    }
  })

  btnReconnectNow.addEventListener('click', () => {
    if (!activeSession) return
    setPairFeedback('warn', 'Retrying WebSocket connection now...')
    if (!wsClient.reconnectNow()) {
      wsClient.connect(activeSession)
    }
  })

  btnUnpair.addEventListener('click', () => {
    wsClient.disconnect()
    clearSession(config.apiBaseUrl)
    activeSession = null
    // M9: the same full reset as switching merchants — nav/history/Ask Till state must not
    // survive a local unpair into whatever the seller pairs next (docs/72 §8).
    app.resetSessionToUnpaired('Unpaired locally')
    setPairFeedback('neutral', 'Local session cleared for this API origin.')
    renderSessionMeta(flow.getState())
    // M10: no stored session -> back to Welcome with a calm notice (docs/77 §4.1).
    exitToOnboarding('Session ended, pair again.')
  })

  // -------------------------------------------------------------------------
  // M9 merchant console wiring (docs/72 §10). The merchant key is held by the
  // MerchantConsole IN MEMORY ONLY; every key input is cleared on submit exactly
  // like the pairing code above, and the one-time registration key is removed
  // from the DOM on "I have saved it".
  // -------------------------------------------------------------------------
  merchantWarning.textContent = KEY_MATERIAL_MESSAGE
  try {
    const localTz = Intl.DateTimeFormat().resolvedOptions().timeZone
    if (typeof localTz === 'string' && localTz.length > 0) {
      merchantTzInput.value = localTz
    }
  } catch {
    // Leave the timezone field empty; the seller can type one.
  }

  function setRegisterFeedback(tone: 'neutral' | 'ok' | 'warn' | 'err', message: string): void {
    merchantRegisterFeedback.className = tone === 'neutral' ? 'feedback' : `feedback ${tone}`
    merchantRegisterFeedback.textContent = message
  }

  function setConsoleFeedback(tone: 'neutral' | 'ok' | 'warn' | 'err', message: string): void {
    merchantConsoleFeedback.className = tone === 'neutral' ? 'feedback' : `feedback ${tone}`
    merchantConsoleFeedback.textContent = message
  }

  function renderMerchantProfile(profile: MerchantProfile): void {
    merchantProfileText.textContent = [
      `Merchant #${profile.id}: ${profile.display_name}`,
      `Wallet: ${profile.wallet_short} (${profile.wallet_address})`,
      `Timezone: ${profile.timezone} | Status: ${profile.status}`,
      `Onboarding payload: ${profile.onboarding_payload}`,
      profile.onboarding_link !== null
        ? `Onboarding link: ${profile.onboarding_link}`
        : 'Onboarding link: no bot username configured (payload only)',
      `Created: ${profile.created_at}`,
    ].join('\n')
    if (profile.onboarding_link !== null) {
      merchantOnboardingLink.href = profile.onboarding_link
      setVisible(merchantOnboardingLink, true)
    } else {
      merchantOnboardingLink.removeAttribute('href')
      setVisible(merchantOnboardingLink, false)
    }
    setVisible(merchantProfileBox, true)
    setVisible(merchantEditForm, true)
    setVisible(merchantCodeBox, true)
    setVisible(btnMerchantLock, true)
  }

  function renderMerchantConsole(): void {
    const consoleState = merchantConsole.getState()
    if (!consoleState.hasKey) {
      merchantProfileText.textContent = ''
      merchantCodeText.textContent = ''
      merchantOnboardingLink.removeAttribute('href')
      setVisible(merchantProfileBox, false)
      setVisible(merchantEditForm, false)
      setVisible(merchantCodeBox, false)
      setVisible(merchantOnboardingLink, false)
      setVisible(btnMerchantLock, false)
      btnMerchantPairHere.disabled = true
    } else if (consoleState.profile !== null) {
      renderMerchantProfile(consoleState.profile)
    }
    if (consoleState.lastIssuedCode !== null) {
      merchantCodeText.textContent = `Glasses pairing code: ${consoleState.lastIssuedCode.pairingCode} (expires ${consoleState.lastIssuedCode.expiresAt})`
      btnMerchantPairHere.disabled = false
    } else {
      merchantCodeText.textContent = ''
      btnMerchantPairHere.disabled = true
    }
    // M10: console changes (key unlocked/forgotten, profile edits) refresh the
    // companion views built on them (Settings, Customers invite, onboarding).
    if (companionReady) {
      renderCompanion(app.getState())
    }
  }

  const merchantConsole = new MerchantConsole({
    apiBaseUrl: config.apiBaseUrl,
    onChange: () => renderMerchantConsole(),
  })

  merchantRegisterForm.addEventListener('submit', async ev => {
    ev.preventDefault()
    const name = merchantNameInput.value
    const wallet = merchantWalletInput.value
    const timezone = merchantTzInput.value
    // Cleared immediately: a refused seed phrase never lingers in the DOM, and a registered
    // wallet is no longer needed on screen (docs/72 §4/§10 key-material hygiene).
    merchantNameInput.value = ''
    merchantWalletInput.value = ''
    btnMerchantRegister.disabled = true
    // M11 (docs/84): authoritative gate in the handler - only positively verified
    // simulation may register a merchant (fail closed otherwise, testnet included).
    if (!canOfferRegistration(m11RegistrationMode(flow.getState()))) {
      btnMerchantRegister.disabled = false
      setRegisterFeedback(
        'err',
        'Registration unavailable (fail closed): the backend mode is not a verified simulation.',
      )
      // F-2: retry the still-unverified public /health source from the blocked submit
      // (rate-limited; never registration).
      retryBackendVerifyIfUnverified()
      return
    }
    setRegisterFeedback('warn', 'Registering merchant with the backend...')
    const result = await merchantConsole.register({ display_name: name, wallet_address: wallet, timezone })
    btnMerchantRegister.disabled = false
    if (!result.ok) {
      setRegisterFeedback('err', result.message)
      return
    }
    setRegisterFeedback(
      'ok',
      `Merchant "${result.value.profile.display_name}" registered. The merchant key below is shown ONCE.`,
    )
    merchantKeyText.textContent = result.value.merchantKey
    setVisible(merchantKeyBox, true)
    renderMerchantConsole()
  })

  btnCopyMerchantKey.addEventListener('click', () => {
    const key = merchantKeyText.textContent ?? ''
    if (key.length === 0) return
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard
        .writeText(key)
        .then(() => setRegisterFeedback('ok', 'Merchant key copied to the clipboard.'))
        .catch(() => setRegisterFeedback('warn', 'Clipboard unavailable; select and copy the key manually.'))
    } else {
      setRegisterFeedback('warn', 'Clipboard unavailable; select and copy the key manually.')
    }
  })

  btnMerchantKeySaved.addEventListener('click', () => {
    // The one-time key is gone from the DOM and from memory; there is no way back (docs/72 §2).
    merchantKeyText.textContent = ''
    setVisible(merchantKeyBox, false)
    setRegisterFeedback(
      'neutral',
      'Key dismissed — it is now gone from this page. Paste it under "Use merchant key" to issue pairing codes.',
    )
  })

  merchantUseKeyForm.addEventListener('submit', async ev => {
    ev.preventDefault()
    const key = merchantKeyInput.value
    // Cleared immediately so the key never lingers in the DOM (same pattern as the pairing code).
    merchantKeyInput.value = ''
    btnMerchantUseKey.disabled = true
    setConsoleFeedback('warn', 'Unlocking the merchant console (GET /merchant/me)...')
    const result = await merchantConsole.useMerchantKey(key)
    btnMerchantUseKey.disabled = false
    if (!result.ok) {
      setConsoleFeedback('err', result.message)
      renderMerchantConsole()
      return
    }
    setConsoleFeedback('ok', `Merchant console unlocked for "${result.value.display_name}".`)
    renderMerchantConsole()
  })

  btnMerchantLock.addEventListener('click', () => {
    merchantConsole.clearKey()
    setConsoleFeedback('neutral', 'Merchant key forgotten (removed from memory).')
    renderMerchantConsole()
  })

  merchantEditForm.addEventListener('submit', async ev => {
    ev.preventDefault()
    const name = merchantEditNameInput.value
    const tz = merchantEditTzInput.value
    merchantEditNameInput.value = ''
    merchantEditTzInput.value = ''
    if (name.length === 0 && tz.length === 0) {
      setConsoleFeedback('warn', 'Enter a new display name or timezone to save.')
      return
    }
    setConsoleFeedback('warn', 'Saving profile (POST /merchant/profile)...')
    const result = await merchantConsole.saveProfile({
      ...(name.length > 0 ? { display_name: name } : {}),
      ...(tz.length > 0 ? { timezone: tz } : {}),
    })
    if (!result.ok) {
      setConsoleFeedback('err', result.message)
      return
    }
    setConsoleFeedback('ok', `Profile saved: "${result.value.display_name}" (${result.value.timezone}).`)
    renderMerchantConsole()
  })

  btnMerchantIssueCode.addEventListener('click', () => {
    void (async () => {
      btnMerchantIssueCode.disabled = true
      setConsoleFeedback('warn', 'Issuing a glasses pairing code (POST /merchant/pairing-code)...')
      const result = await merchantConsole.issuePairingCode()
      btnMerchantIssueCode.disabled = false
      if (!result.ok) {
        setConsoleFeedback('err', result.message)
        return
      }
      setConsoleFeedback(
        'ok',
        `Pairing code issued (expires ${result.value.expiresAt}). Enter it on the other device, or pair this companion now.`,
      )
    })()
  })

  btnMerchantPairHere.addEventListener('click', () => {
    void (async () => {
      btnMerchantPairHere.disabled = true
      setConsoleFeedback('warn', 'Pairing this companion with the issued code (POST /pair)...')
      const result = await merchantConsole.pairThisCompanion(code => pairWithCode(code))
      if (!result.ok) {
        setConsoleFeedback('err', result.message)
      } else {
        setConsoleFeedback('ok', 'This companion is now paired to the merchant.')
      }
      renderMerchantConsole()
    })()
  })

  async function doSwitchMerchant(): Promise<void> {
    const session = activeSession
    btnSwitchMerchant.disabled = true
    btnSettingsSwitch.disabled = true
    try {
      if (session !== null) {
        await logoutSession(config.apiBaseUrl, session.token)
      }
    } catch {
      // Fail-safe: the reset continues even if the logout call could not be delivered.
    }
    wsClient.disconnect()
    clearSession(config.apiBaseUrl)
    activeSession = null
    merchantConsole.clearKey()
    app.resetSessionToUnpaired('Merchant switched; session state cleared')
    btnSwitchMerchant.disabled = false
    btnSettingsSwitch.disabled = false
    setPairFeedback(
      'neutral',
      'Merchant switched: session logged out, token deleted, socket closed, all state cleared.',
    )
    setConsoleFeedback('neutral', 'Merchant console locked (key cleared).')
    renderSessionMeta(flow.getState())
    // M10: full reset -> Welcome with a calm notice; every dashboard cache is dropped.
    exitToOnboarding('Signed out. Pair again, use a merchant key, or create a merchant.')
  }

  btnSwitchMerchant.addEventListener('click', () => {
    void doSwitchMerchant()
  })

  btnRefreshSnapshot.addEventListener('click', () => {
    flow.requestSnapshot()
  })

  btnDiscardDraft.addEventListener('click', () => {
    app.discardDraft()
  })

  btnRestoreProblems.addEventListener('click', () => {
    flow.restoreDismissedProblems()
  })

  // Preview-only mock demo & voice simulation controls (strictly user-initiated; zero auto-payment timers).
  if (config.previewMode) {
    simVoiceTextInput.value = flow.getState().simulationText

    btnRunSimVoice.addEventListener('click', () => {
      flow.setSimulationText(simVoiceTextInput.value)
      const result = app.startSimulatedVoice(simVoiceTextInput.value)
      if (!result.started) voiceStatusBox.textContent = `Simulated run not started: ${result.reason}`
    })

    simVoiceTextInput.addEventListener('input', () => {
      flow.setSimulationText(simVoiceTextInput.value)
    })

    for (const voicePresetBtn of document.querySelectorAll<HTMLButtonElement>('.voice-preset')) {
      voicePresetBtn.addEventListener('click', () => {
        const text = voicePresetBtn.dataset.text ?? voicePresetBtn.dataset.voiceText
        if (text) {
          simVoiceTextInput.value = text
          flow.setSimulationText(text)
        }
      })
    }

    btnSendSimPcm.addEventListener('click', () => {
      const simFrame = createSimulatedPcmFrame()
      app.sendVoiceAudioFrame(simFrame.pcm, { source: 'simulated' })
    })

    for (const presetBtn of document.querySelectorAll<HTMLButtonElement>('.demo-preset')) {
      presetBtn.addEventListener('click', () => {
        const nano = presetBtn.dataset.nano
        if (nano) {
          demoAmountInput.value = nano
        }
      })
    }

    btnUseSelectedCode.addEventListener('click', () => {
      const selected = flow.getState().selectedOrderCode
      if (selected) {
        demoCodeInput.value = selected
        // M11: the copied code is the mirrored default outstanding-order selection.
        demoCodeSelectionMirror = { code: selected, source: 'selection' }
      }
    })

    demoCodeInput.addEventListener('input', () => {
      // M11: a hand-typed code is NOT the outstanding-order selection; stop mirroring so
      // settlement invalidation never clears the seller's own input.
      const mirror = demoCodeSelectionMirror
      if (mirror !== null && demoCodeInput.value !== mirror.code) {
        demoCodeSelectionMirror = null
      }
    })

    btnDemoLate.addEventListener('click', () => {
      void runDemoScenario('late')
    })
    btnDemoExcess.addEventListener('click', () => {
      void runDemoScenario('excess')
    })

    btnDemoMessages.addEventListener('click', () => {
      void loadMessages()
    })

    demoTxForm.addEventListener('submit', async ev => {
      ev.preventDefault()
      if (!activeSession) {
        demoTxResult.textContent = 'Pair with the mock backend first.'
        return
      }
      if (flow.getState().paymentMode !== 'mock') {
        demoTxResult.textContent =
          'Mock simulated transfers are disabled because the backend is not in mock payment mode (simulation=true).'
        return
      }
      // M11 (docs/84): authoritative gate in the handler - mock transfers need the VERIFIED
      // simulation mode (snapshot + /health + authenticated /seller/readiness in agreement).
      const m11Gate = {
        previewMode: config.previewMode,
        hasSession: activeSession !== null,
        verified: m11VerifiedMode(flow.getState()),
      }
      if (!canOfferMockActions(m11Gate)) {
        demoTxResult.textContent = `[SIMULATION] Unavailable (fail closed): ${mockActionGateReason(m11Gate)}.`
        return
      }
      const code = demoCodeInput.value.trim()
      const amountNano = demoAmountInput.value.trim()
      btnDemoPay.disabled = true
      demoTxResult.textContent = '[SIMULATION] Enqueuing mock transfer...'
      try {
        const result = await submitDemoTransaction(config.apiBaseUrl, activeSession.token, {
          code,
          amount_nano: amountNano,
        })
        const formatted = isValidNanoString(amountNano)
          ? formatGram(amountNano, { includeAsset: true })
          : `${amountNano} nano`
        demoTxResult.textContent = `[SIMULATION] Enqueued ${formatted} for ${code}${
          result.tx_hash ? ` (mock tx ${result.tx_hash})` : ''
        }. Waiting for backend watcher snapshot.`
        void loadMessages()
      } catch (err) {
        if (err instanceof ApiError && err.unauthorized) {
          clearSession(config.apiBaseUrl)
          activeSession = null
          wsClient.disconnect()
          app.handleAuthRejected(err.message)
          exitToOnboarding('Session ended, pair again.')
        }
        demoTxResult.textContent =
          err instanceof Error ? err.message : 'Simulated transaction request failed'
      } finally {
        renderSessionMeta(flow.getState())
      }
    })

    renderDemoMessages(latestDemoMessages)
  }

  // -------------------------------------------------------------------------
  // M10 companion UI wiring (docs/77 §4.1-§4.4). All rendering is event-driven
  // from `renderCompanion` (app bar + the active panel); the onboarding state
  // machine and the dashboard caches live in the pure modules under src/ui/.
  // The companion NEVER sends prepare_charge, confirm or cancel; its only
  // requests are the read-only `list_orders` / `get_order` and, in developer
  // mode, the gated mock transfer through the existing submitDemoTransaction.
  // -------------------------------------------------------------------------
  htmlRoot.classList.add('companion-body')

  for (const el of document.querySelectorAll<HTMLElement>('[data-icon]')) {
    const name = el.dataset.icon as IconName
    el.innerHTML = renderIcon(name)
  }

  function setPill(el: HTMLElement, view: { label: string; tone: string }): void {
    el.textContent = view.label
    el.className = `pill pill-${view.tone}`
  }

  function snapshotTz(state: TillFlowState): string {
    return state.snapshot?.timezone ?? 'UTC'
  }

  function createOrderRow(order: OrderSnapshot, state: TillFlowState): HTMLButtonElement {
    const btn = document.createElement('button')
    btn.type = 'button'
    btn.className = 'list-row'
    btn.setAttribute('aria-label', `Open detail for order ${order.code}`)
    const avatar = document.createElement('span')
    avatar.className = 'row-avatar'
    avatar.textContent = order.customer.slice(0, 1) || '?'
    const main = document.createElement('span')
    main.className = 'row-main'
    const primary = document.createElement('span')
    primary.className = 'row-primary'
    primary.textContent = `@${order.customer}`
    const ref = state.displayRefs.get(order.code) ?? order.code
    const secondary = document.createElement('span')
    secondary.className = 'row-secondary'
    secondary.textContent = `${ref} · ${formatTimeInZone(order.created_at, snapshotTz(state))}`
    const pill = statusPill(order.status, order.remaining_nano)
    const trailing = document.createElement('span')
    trailing.className = 'row-trailing'
    const amount = document.createElement('span')
    amount.className = 'row-amount'
    amount.textContent = formatGram(order.amount_nano, { includeAsset: true })
    const pillEl = document.createElement('span')
    pillEl.className = `pill pill-${pill.tone}`
    pillEl.textContent = pill.label
    trailing.append(amount, pillEl)
    if (pill.remainingNano !== null) {
      const remaining = document.createElement('span')
      remaining.className = 'row-secondary'
      remaining.textContent = `${formatGram(pill.remainingNano, { includeAsset: true })} remaining`
      trailing.appendChild(remaining)
    }
    main.append(primary, secondary)
    btn.append(avatar, main, trailing)
    btn.addEventListener('click', () => openDetailByCode(order.code))
    return btn
  }

  function createProblemRow(problem: ResolvedProblem, state: TillFlowState): HTMLElement {
    const code = problem.fullCode
    const knownOrder =
      code !== null &&
      (state.openOrders.some(o => o.code === code) ||
        state.recentTerminalOrders.some(o => o.code === code) ||
        dashboardCache.history.orders.some(o => o.code === code))
    const row = document.createElement(
      code !== null && knownOrder ? 'button' : 'div',
    ) as HTMLElement & { type?: string }
    if (row instanceof HTMLButtonElement) row.type = 'button'
    row.className = 'list-row'
    const avatar = document.createElement('span')
    avatar.className = 'row-avatar'
    avatar.textContent = '!'
    const main = document.createElement('span')
    main.className = 'row-main'
    const primary = document.createElement('span')
    primary.className = 'row-primary'
    primary.textContent = problem.message ?? problem.kind
    const secondary = document.createElement('span')
    secondary.className = 'row-secondary'
    const bits: string[] = [problem.kind]
    if (problem.customer) bits.push(`@${problem.customer}`)
    if (problem.fullCode) bits.push(problem.fullCode)
    if (problem.observedAt) bits.push(formatTimeInZone(problem.observedAt, snapshotTz(state)))
    secondary.textContent = bits.join(' · ')
    const trailing = document.createElement('span')
    trailing.className = 'row-trailing'
    const pillEl = document.createElement('span')
    pillEl.className = 'pill pill-danger'
    pillEl.textContent = 'Needs attention'
    trailing.appendChild(pillEl)
    if (problem.amountNano) {
      const amount = document.createElement('span')
      amount.className = 'row-amount'
      amount.textContent = formatGram(problem.amountNano, { includeAsset: true })
      trailing.appendChild(amount)
    }
    main.append(primary, secondary)
    row.append(avatar, main, trailing)
    if (row instanceof HTMLButtonElement && code !== null) {
      row.setAttribute('aria-label', `Open detail for problem on order ${code}`)
      row.addEventListener('click', () => openDetailByCode(code, problem))
    }
    return row
  }

  function createCustomerRow(
    entry: { username: string },
    paidToday: string | null,
  ): HTMLElement {
    const row = document.createElement('div')
    row.className = 'list-row'
    const avatar = document.createElement('span')
    avatar.className = 'row-avatar'
    avatar.textContent = entry.username.slice(0, 1) || '?'
    const main = document.createElement('span')
    main.className = 'row-main'
    const primary = document.createElement('span')
    primary.className = 'row-primary'
    primary.textContent = `@${entry.username}`
    main.append(primary)
    const trailing = document.createElement('span')
    trailing.className = 'row-trailing'
    if (paidToday !== null) {
      const amount = document.createElement('span')
      amount.className = 'row-amount'
      amount.textContent = paidToday
      const caption = document.createElement('span')
      caption.className = 'row-secondary'
      caption.textContent = 'paid today'
      trailing.append(amount, caption)
    }
    row.append(avatar, main, trailing)
    return row
  }

  function detailLine(label: string, value: string, mono = false): HTMLElement {
    const line = document.createElement('div')
    line.className = 'detail-line'
    const dt = document.createElement('dt')
    dt.textContent = label
    const dd = document.createElement('dd')
    if (mono) dd.className = 'code-mono'
    dd.textContent = value
    line.append(dt, dd)
    return line
  }

  // ---- View switching (§4.1) ------------------------------------------------

  function showCompanionView(): void {
    const onboardingVisible = companionView === 'onboarding'
    setVisible(viewOnboarding, onboardingVisible)
    setVisible(viewDashboard, !onboardingVisible && activeTab !== 'developer')
    setVisible(viewDeveloper, !onboardingVisible && activeTab === 'developer')
    setVisible(mainNav, !onboardingVisible)
    htmlRoot.dataset.view = onboardingVisible ? 'onboarding' : activeTab
    if (config.previewMode) {
      // The dock sits beside the dashboard (and the developer view) at >=1280px.
      setVisible(developerDock, !onboardingVisible)
    }
    for (const name of Object.keys(navButtons) as DashboardTab[]) {
      const selected = !onboardingVisible && name === activeTab
      navButtons[name].setAttribute('aria-selected', String(selected))
      navButtons[name].tabIndex = selected ? 0 : -1
    }
    for (const name of Object.keys(panels) as Array<keyof typeof panels>) {
      panels[name].hidden = onboardingVisible || activeTab !== name
    }
  }

  function activateTab(tab: DashboardTab): void {
    activeTab = tab
    showCompanionView()
    if (tab !== 'developer') {
      renderActiveTab(flow.getState())
    }
  }

  function enterDashboard(): void {
    companionView = 'dashboard'
    // A fresh paired session starts with fresh caches (docs/77 §2.6).
    dashboardCache = emptyDashboardCache(flow.getState().merchant?.id ?? null)
    onboarding = initialOnboarding()
    obKeyText.textContent = ''
    // M11: a fresh session also drops any mirrored outstanding-order selection.
    demoCodeSelectionMirror = null
    // docs/77 §0: every new session lands on Glasses (the companion supports the glasses).
    activeTab = 'glasses'
    showCompanionView()
    renderActiveTab(flow.getState())
  }

  function exitToOnboarding(notice: string | null): void {
    companionView = 'onboarding'
    dashboardCache = emptyDashboardCache(null)
    // Review R-1: a session ended by any path (unpair, auth rejection, switch) also drops the
    // in-memory merchant key and profile, so the next pairing can never show a previous merchant.
    merchantConsole.clearKey()
    // M11 (docs/84): every session end drops the cached mode verification and the mirrored
    // outstanding-order selection; the pre-pair /health verification is re-fetched so the
    // first-merchant bootstrap stays available on a verified simulation backend.
    backendHealth = null
    backendReadiness = null
    demoCodeSelectionMirror = null
    void refreshBackendVerify()
    // Review R-2: no transient onboarding or search text survives into the next session.
    obName.value = ''
    obBusinessName = ''
    customerSearch.value = ''
    for (const note of obKey.querySelectorAll('.copied-note')) note.remove()
    onboarding = initialOnboarding(notice)
    obKeyText.textContent = '' // the one-time reveal is never allowed to survive
    closeDetailPanel()
    showCompanionView()
    renderOnboarding()
  }

  // ---- App bar + active panel rendering ------------------------------------

  function renderCompanion(appState: MerchantAppState): void {
    if (!companionReady) return
    const state = appState.flow
    let profile = merchantConsole.getState().profile
    if (profile !== null && state.merchant != null && profile.id !== state.merchant.id) {
      // Review R-1: the console key/profile belongs to a different merchant than this session.
      merchantConsole.clearKey()
      profile = null
    }
    appBarMerchant.textContent =
      state.merchant?.display_name ?? profile?.display_name ?? ''
    const env = envPill({ snapshot: state.snapshot, connected: state.connection === 'authenticated' })
    envPillEl.textContent = env.label
    envPillEl.className = `pill pill-${env.tone}`
    const conn = connectionHealth(state.connection)
    connDot.className = `conn-dot conn-${conn.tone}`
    connDot.setAttribute('aria-label', `Connection: ${conn.label}`)
    // Session isolation: drop every dashboard cache the moment the session
    // merchant id changes (switch merchant, logout, auth rejection, defensive
    // reset, fresh pair).
    dashboardCache = rebindDashboardCache(dashboardCache, state.merchant?.id ?? null)
    if (companionView === 'dashboard') {
      renderActiveTab(state)
      if (!orderDetailPanel.classList.contains('hidden')) renderDetailPanel(state)
    } else {
      renderOnboarding()
    }
  }

  function renderActiveTab(state: TillFlowState): void {
    const consoleState = merchantConsole.getState()
    switch (activeTab) {
      case 'overview':
        renderOverviewPanel(state)
        break
      case 'transactions':
        renderTransactionsPanel(state)
        break
      case 'customers':
        renderCustomersPanel(state, consoleState.profile)
        break
      case 'glasses':
        renderGlassesPanel(state)
        break
      case 'settings':
        renderSettingsPanel(state, consoleState.profile, consoleState.hasKey)
        break
      case 'developer':
        break // legacy diagnostics render themselves
    }
  }

  function renderOverviewPanel(state: TillFlowState): void {
    const ov = buildOverview({
      snapshot: state.snapshot,
      openOrders: state.openOrders,
      activeProblems: state.activeProblems,
    })
    clearElement(overviewIdentity)
    const merchant = state.merchant
    if (merchant) {
      for (const [index, text] of [
        merchant.display_name,
        merchant.wallet_short,
        merchant.timezone,
        ov.businessDate ?? 'business date unknown',
      ].entries()) {
        if (index > 0) {
          const sep = document.createElement('span')
          sep.className = 'sep'
          sep.textContent = '·'
          overviewIdentity.appendChild(sep)
        }
        const span = document.createElement('span')
        span.textContent = text
        overviewIdentity.appendChild(span)
      }
    } else {
      const span = document.createElement('span')
      span.textContent = 'Merchant: none reported by this backend (pre-M9 server or unpaired).'
      overviewIdentity.appendChild(span)
    }
    overviewToday.textContent = ov.todayGram ?? 'Unknown'
    overviewTodayCaption.textContent = ov.hasSnapshot
      ? `Paid orders today · ${ov.businessDate} · ${ov.timezone}`
      : "Today's revenue appears once a backend snapshot arrives."
    overviewPaidCount.textContent = ov.paidCount !== null ? String(ov.paidCount) : '—'
    overviewAwaiting.textContent = String(ov.awaitingCount)
    overviewAwaitingCaption.textContent =
      ov.awaitingCount > 0 ? `${ov.awaitingRemainingGram} remaining` : 'No payments awaiting.'
    setVisible(statAttention, ov.attentionCount > 0)
    overviewAttention.textContent = String(ov.attentionCount)
    clearElement(overviewRecent)
    const recent = recentActivity(state.openOrders, state.recentTerminalOrders, 6)
    for (const order of recent) {
      overviewRecent.appendChild(createOrderRow(order, state))
    }
    setVisible(overviewEmpty, recent.length === 0)
    clearElement(overviewHealth)
    const conn = connectionHealth(state.connection)
    const watcher = state.snapshot?.watcher
    const glassesConn = displayConnectionText(sdkTransportKind)
    const voice = voiceReadiness({
      previewMode: config.previewMode,
      gate: voiceGate(state, flow.hasNativeAudioHooks()),
    })
    overviewHealth.append(
      detailLine('Connection', conn.label),
      detailLine(
        'Payment watcher',
        watcher
          ? ({ healthy: 'Healthy', catching_up: 'Catching up', error: 'Error: charges paused' } as Record<string, string>)[watcher.status] ?? watcher.status
          : 'Unknown',
      ),
      detailLine(
        'Watcher last check',
        watcher?.last_checked_at ? formatTimeInZone(watcher.last_checked_at, snapshotTz(state)) : 'never',
      ),
      detailLine('Glasses', glassesConn.label),
      detailLine('Voice', voice.label),
    )
  }

  let txFiltersBuilt = false

  function ensureTxFilters(): void {
    if (txFiltersBuilt) return
    txFiltersBuilt = true
    for (const filter of DASHBOARD_FILTERS) {
      const btn = document.createElement('button')
      btn.type = 'button'
      btn.dataset.filter = filter.id
      btn.textContent = filter.label
      btn.setAttribute('aria-pressed', String(filter.id === dashboardCache.filter))
      btn.addEventListener('click', () => {
        dashboardCache = withDashboardFilter(dashboardCache, filter.id)
        for (const other of txFilters.querySelectorAll<HTMLButtonElement>('button')) {
          other.setAttribute('aria-pressed', String(other === btn))
        }
        renderTransactionsPanel(flow.getState())
      })
      txFilters.appendChild(btn)
    }
  }

  function renderTransactionsPanel(state: TillFlowState): void {
    ensureTxFilters()
    // Review R-2: the pressed filter always mirrors the cache (a reset returns to 'all').
    for (const btn of txFilters.querySelectorAll<HTMLButtonElement>('button')) {
      btn.setAttribute('aria-pressed', String(btn.dataset.filter === dashboardCache.filter))
    }
    const caps = backendCapabilities(state)
    const merged = mergeOrders(state.openOrders, state.recentTerminalOrders, dashboardCache.history.orders)
    const rows = transactionRows({
      orders: merged,
      problems: state.activeProblems,
      filter: dashboardCache.filter,
    })
    clearElement(txList)
    for (const row of rows) {
      txList.appendChild(
        row.kind === 'order' ? createOrderRow(row.order, state) : createProblemRow(row.problem, state),
      )
    }
    setVisible(txEmpty, rows.length === 0)
    if (rows.length === 0) txEmpty.textContent = transactionsEmptyText(dashboardCache.filter)
    const pending = dashboardCache.history.pending !== null
    setVisible(btnLoadEarlier, caps.listOrders && canLoadEarlierHistory(dashboardCache.history))
    btnLoadEarlier.textContent = pending ? 'Loading…' : 'Load earlier'
    btnLoadEarlier.disabled = pending
    txStatus.textContent = caps.listOrders
      ? `${rows.length} in view · times in ${snapshotTz(state)}`
      : 'Older history is unavailable on this backend (no list_orders capability).'
  }

  function renderCustomersPanel(state: TillFlowState, profile: MerchantProfile | null): void {
    const roster = fullCustomerRoster(state)
    // M10 integration: the search box mirrors the cache, so a reset (switch, logout, merchant change)
    // also clears the visible query instead of leaving the previous merchant's search text behind.
    if (customerSearch.value !== dashboardCache.customerQuery) customerSearch.value = dashboardCache.customerQuery
    const list = filterCustomers(roster, dashboardCache.customerQuery)
    clearElement(customersList)
    if (list !== null) {
      const paidToday = paidTodayGramByCustomer(state.recentTerminalOrders)
      for (const entry of list) {
        customersList.appendChild(createCustomerRow(entry, paidToday.get(entry.username) ?? null))
      }
    }
    const rosterAbsent = list === null
    const noMatch = list !== null && list.length === 0
    // M10 integration: an empty roster is "no customers yet", not "no search match".
    const emptyRoster = roster !== null && roster.length === 0
    setVisible(customersEmpty, rosterAbsent || noMatch)
    if (rosterAbsent) {
      customersEmpty.textContent = 'This backend does not provide a customer roster.'
    } else if (noMatch && !emptyRoster) {
      customersEmpty.textContent = 'No customers match this search.'
    } else {
      customersEmpty.textContent =
        'No customers yet. Share your invite link; customers appear here after they open it in Telegram.'
    }
    clearElement(inviteBody)
    if (profile) {
      if (profile.onboarding_link !== null) {
        const anchor = document.createElement('a')
        anchor.href = profile.onboarding_link
        anchor.target = '_blank'
        anchor.rel = 'noopener noreferrer'
        anchor.textContent = 'Open your Telegram invite link'
        const payload = document.createElement('code')
        payload.className = 'code-mono'
        payload.textContent = profile.onboarding_payload
        inviteBody.append(
          anchor,
          payload,
          statusNote('Customers who open this link join your roster and appear under Customers.'),
        )
        inviteCopyText = profile.onboarding_link
      } else {
        const payload = document.createElement('code')
        payload.className = 'code-mono'
        payload.textContent = profile.onboarding_payload
        inviteBody.append(
          statusNote(
            'A Telegram bot is not configured in this environment; this is the start payload customers would open.',
          ),
          payload,
        )
        inviteCopyText = profile.onboarding_payload
      }
      setVisible(btnInviteCopy, true)
    } else {
      inviteBody.appendChild(statusNote('Unlock with your merchant key to show your invite link.'))
      inviteCopyText = null
      setVisible(btnInviteCopy, false)
    }
  }

  function renderGlassesPanel(state: TillFlowState): void {
    const paired = activeSession !== null || state.merchant !== null
    const glassesConn = displayConnectionText(sdkTransportKind)
    const voice = voiceReadiness({
      previewMode: config.previewMode,
      gate: voiceGate(state, flow.hasNativeAudioHooks()),
    })
    clearElement(glassesPairing)
    glassesPairing.append(
      detailLine('Status', paired ? 'Paired' : 'Not paired'),
      detailLine(
        'Merchant on the glasses',
        state.merchant ? state.merchant.display_name : 'None reported by this backend',
      ),
    )
    clearElement(glassesConnection)
    glassesConnection.append(
      detailLine('Connection', glassesConn.label),
      detailLine('Detail', glassesConn.explanation),
    )
    clearElement(glassesVoice)
    glassesVoice.append(
      detailLine('Readiness', voice.label),
      detailLine(
        'Reason',
        voice.state === 'ready'
          ? 'Every voice gate is open for this device.'
          : voice.reason,
      ),
    )
  }

  function renderSettingsPanel(
    state: TillFlowState,
    profile: MerchantProfile | null,
    hasKey: boolean,
  ): void {
    if (hasKey && profile) {
      setVisible(settingsLocked, false)
      setVisible(settingsProfileForm, true)
      if (document.activeElement !== settingsName) settingsName.value = profile.display_name
      if (document.activeElement !== settingsTz) settingsTz.value = profile.timezone
      settingsWallet.textContent = profile.wallet_address
      btnSettingsForget.disabled = false
    } else {
      setVisible(settingsLocked, true)
      setVisible(settingsProfileForm, false)
      settingsWallet.textContent = state.merchant?.wallet_short ?? 'Unknown until paired.'
      btnSettingsForget.disabled = true
    }
    // M11 (docs/84): the Settings footer states the VERIFIED mode (TESTNET / SIMULATION),
    // not just the snapshot's claim.
    settingsVersion.textContent =
      `Till G2 companion · backend payment mode: ${state.paymentMode} · M11-verified: ${
        modeStatusCopy(m11VerifiedMode(state))
      }` + (config.previewMode ? ' · developer mode (?preview=1)' : '')
  }

  // ---- Transaction detail panel (§3.2 sheet / side panel) -------------------

  function openDetailByCode(code: string, problem: ResolvedProblem | null = null): void {
    const state = flow.getState()
    const merged = mergeOrders(state.openOrders, state.recentTerminalOrders, dashboardCache.history.orders)
    const order = merged.find(o => o.code === code)
    if (!order) return
    const caps = backendCapabilities(state)
    const getOrderSent = caps.getOrder ? flow.requestOrderDetail(code) : null
    dashboardCache = withDashboardDetail(dashboardCache, openDashboardDetail(order, getOrderSent, problem))
    detailTrigger = document.activeElement instanceof HTMLElement ? document.activeElement : null
    renderDetailPanel(state)
    setVisible(detailOverlay, true)
    setVisible(orderDetailPanel, true)
    btnDetailClose.focus()
  }

  function renderDetailPanel(state: TillFlowState): void {
    const d = dashboardCache.detail
    if (d === null) return
    // M10 integration: an open panel always shows the latest authoritative order (snapshot first,
    // then loaded history), so a payment that settles while it is open is shown at once and the
    // developer-mode mock action disappears once the order is no longer awaiting payment.
    const order =
      mergeOrders(state.openOrders, state.recentTerminalOrders, dashboardCache.history.orders).find(
        o => o.code === d.code,
      ) ?? d.order
    const tz = snapshotTz(state)
    detailTitle.textContent = `Order ${state.displayRefs.get(d.code) ?? d.code}`
    setPill(detailPill, statusPill(order.status, order.remaining_nano))
    clearElement(detailGrid)
    detailGrid.append(
      detailLine('Full code', order.code, true),
      detailLine('Customer', `@${order.customer}`),
      detailLine('Amount', formatGram(order.amount_nano, { includeAsset: true })),
      detailLine('Received', formatGram(order.received_nano, { includeAsset: true })),
      detailLine('Remaining', formatGram(order.remaining_nano, { includeAsset: true })),
      detailLine('Created', formatTimeInZone(order.created_at, tz)),
      detailLine('Expires', formatTimeInZone(order.expires_at, tz)),
    )
    if (order.paid_at) detailGrid.appendChild(detailLine('Paid', formatTimeInZone(order.paid_at, tz)))
    if (order.cancelled_at) {
      detailGrid.appendChild(detailLine('Cancelled', formatTimeInZone(order.cancelled_at, tz)))
    }
    detailReconciliation.textContent =
      d.audit === 'loaded' && d.reconciliation !== null
        ? // M12 (docs/88 §4.B): with exceptions, "Standard settlement" is replaced when
          // late or after-paid money exists; every other label and the no-exceptions
          // (older server) caption stay exactly as in M11.
          settlementCaption(d.reconciliation, d.exceptions)
        : d.audit === 'loading'
          ? 'Loading reconciliation from the payment watcher…'
          : d.audit === 'unavailable'
            ? 'Reconciliation unavailable right now (the request was not sent).'
            : 'Reconciliation: this backend does not provide get_order.'
    // M12 (docs/88 §2.1 + §4.B): the exceptions block — distinct merchant copy per state,
    // requested/applied/extra kept visually distinct, the payments list (kind, amount,
    // time, tx_ref), and the neutral refund note. Without `exceptions` (an older server)
    // the block stays hidden and the M11 detail is kept.
    clearElement(detailExceptions)
    if (d.audit === 'loaded' && d.exceptions !== null) {
      const view = buildExceptionDetail(d.exceptions, order, tz)
      const box = document.createElement('div')
      box.className = 'ex-title-row'
      const title = document.createElement('span')
      title.className = 'ex-title'
      title.textContent = view.title
      const pillEl = document.createElement('span')
      pillEl.className = `pill pill-${view.tone}`
      pillEl.textContent =
        view.attentionCount > 0 ? 'Needs attention' : view.state === 'normal' ? 'In order' : 'Exception'
      box.append(title, pillEl)
      detailExceptions.append(box)
      const amounts = document.createElement('div')
      amounts.className = 'ex-amounts'
      const amountEl = (label: string, gram: string | null, cls: string): HTMLElement => {
        const wrap = document.createElement('span')
        wrap.className = 'ex-amount'
        const l = document.createElement('span')
        l.className = 'ex-amt-label'
        l.textContent = label
        const v = document.createElement('span')
        v.className = cls
        v.textContent = gram ?? 'unknown'
        wrap.append(l, v)
        return wrap
      }
      amounts.append(
        amountEl('Requested', view.requestedGram, 'amt-requested'),
        amountEl('Applied', view.appliedGram, 'amt-applied'),
        amountEl('Extra', view.extraGram, 'amt-extra'),
      )
      detailExceptions.appendChild(amounts)
      for (const line of view.lines) {
        const p = document.createElement('p')
        p.className = 'ex-line'
        p.textContent = line
        detailExceptions.appendChild(p)
      }
      if (view.refundNote) {
        const note = document.createElement('p')
        note.className = 'ex-refund-note'
        note.textContent = 'Handle any refund outside Till.'
        detailExceptions.appendChild(note)
      }
      const list = document.createElement('ul')
      list.className = 'ex-pay-list'
      for (const p of view.payments) {
        const row = document.createElement('li')
        row.className = p.needsAttention ? 'ex-pay-row needs-attention' : 'ex-pay-row'
        const kind = document.createElement('span')
        kind.className = 'ex-pay-kind'
        kind.textContent = p.kindLabel
        const amount = document.createElement('span')
        amount.className = 'ex-pay-amount'
        amount.textContent = p.amountGram
        const time = document.createElement('span')
        time.className = 'ex-pay-time'
        time.textContent = p.time
        const ref = document.createElement('span')
        ref.className = 'ex-pay-ref'
        ref.textContent = p.txRef
        row.append(kind, amount, time, ref)
        list.appendChild(row)
      }
      detailExceptions.appendChild(list)
      if (view.truncated) {
        const more = document.createElement('p')
        more.className = 'ex-truncated'
        more.textContent = 'More payments exist than the backend lists here.'
        detailExceptions.appendChild(more)
      }
      setVisible(detailExceptions, true)
    } else {
      setVisible(detailExceptions, false)
    }
    setVisible(detailProblem, d.problem !== null)
    if (d.problem !== null) {
      const observed = d.problem.observedAt ? ` (observed ${formatTimeInZone(d.problem.observedAt, tz)})` : ''
      detailProblem.textContent = `${d.problem.kind}: ${d.problem.message ?? 'no detail'}${observed}`
    }
    // Developer-mode-only mock action (§4.3), gated on preview + simulation +
    // mock mode + an active session; bound only when ?preview=1 is present.
    // M11 (docs/84): additionally requires the VERIFIED simulation mode (snapshot +
    // /health + authenticated /seller/readiness in agreement) - fail closed otherwise.
    const gateInput = {
      previewMode: config.previewMode,
      simulation: state.snapshot?.simulation === true,
      mode: state.snapshot?.mode ?? '',
      hasSession: activeSession !== null,
    }
    const m11Gate = {
      previewMode: config.previewMode,
      hasSession: activeSession !== null,
      verified: m11VerifiedMode(state),
    }
    const awaiting = isAwaitingStatus(order.status)
    const allowed = canSimulateCustomerPayment(gateInput) && canOfferMockActions(m11Gate)
    setVisible(btnDetailMockPay, config.previewMode && allowed && awaiting)
    btnDetailMockPay.title =
      config.previewMode && awaiting && !allowed
        ? canSimulateCustomerPayment(gateInput)
          ? mockActionGateReason(m11Gate)
          : mockPaymentGateReason(gateInput)
        : ''
    if (!config.previewMode || !awaiting) {
      detailMockStatus.textContent = ''
    }
  }

  function closeDetailPanel(): void {
    if (!orderDetailPanel.classList.contains('hidden')) {
      setVisible(detailOverlay, false)
      setVisible(orderDetailPanel, false)
      const trigger = detailTrigger
      detailTrigger = null
      if (trigger && document.contains(trigger)) trigger.focus()
    }
    if (dashboardCache.detail !== null) {
      dashboardCache = withDashboardDetail(dashboardCache, null)
    }
  }

  btnDetailClose.addEventListener('click', () => closeDetailPanel())
  detailOverlay.addEventListener('click', () => closeDetailPanel())
  document.addEventListener('keydown', ev => {
    if (ev.key === 'Escape' && !orderDetailPanel.classList.contains('hidden')) {
      ev.preventDefault()
      closeDetailPanel()
    }
  })

  if (config.previewMode) {
    // The ONLY developer-mode addition to the merchant views (§4.3/§4.4): a
    // clearly labelled simulation action on awaiting orders in the detail
    // panel. Bound only with ?preview=1; hidden otherwise.
    btnDetailMockPay.addEventListener('click', () => {
      const d = dashboardCache.detail
      const session = activeSession
      if (d === null || session === null) return
      const state = flow.getState()
      const gateInput = {
        previewMode: config.previewMode,
        simulation: state.snapshot?.simulation === true,
        mode: state.snapshot?.mode ?? '',
        hasSession: session !== null,
      }
      // M11 (docs/84): authoritative gate in the handler - the mock action also needs the
      // VERIFIED simulation mode (fail closed on unknown/disconnect/switch/disagreement).
      const m11Gate = {
        previewMode: config.previewMode,
        hasSession: session !== null,
        verified: m11VerifiedMode(state),
      }
      if (!canOfferMockActions(m11Gate)) {
        detailMockStatus.textContent = `Simulation unavailable: ${mockActionGateReason(m11Gate)}`
        return
      }
      if (!canSimulateCustomerPayment(gateInput)) {
        detailMockStatus.textContent = `Simulation unavailable: ${mockPaymentGateReason(gateInput)}`
        return
      }
      // Use the latest authoritative order (a payment may already have landed while the panel was open).
      const latest =
        mergeOrders(state.openOrders, state.recentTerminalOrders, dashboardCache.history.orders).find(
          o => o.code === d.code,
        ) ?? d.order
      if (!isAwaitingStatus(latest.status)) {
        renderDetailPanel(state)
        return
      }
      const remaining = latest.remaining_nano
      btnDetailMockPay.disabled = true
      detailMockStatus.textContent = '[SIMULATION] Enqueuing the mock customer payment…'
      void (async () => {
        try {
          const result = await submitDemoTransaction(config.apiBaseUrl, session.token, {
            code: d.code,
            amount_nano: remaining,
          })
          detailMockStatus.textContent =
            `[SIMULATION] Enqueued ${formatGram(remaining, { includeAsset: true })} for ${d.code}` +
            `${result.tx_hash ? ` (mock tx ${result.tx_hash})` : ''}. Waiting for the backend watcher snapshot.`
        } catch (err) {
          if (err instanceof ApiError && err.unauthorized) {
            clearSession(config.apiBaseUrl)
            activeSession = null
            wsClient.disconnect()
            app.handleAuthRejected(err.message)
            exitToOnboarding('Session ended, pair again.')
          }
          detailMockStatus.textContent =
            err instanceof Error ? err.message : 'Simulated customer payment failed'
        } finally {
          btnDetailMockPay.disabled = false
          renderDetailPanel(flow.getState())
        }
      })()
    })
  }

  // ---- Dashboard interactions ------------------------------------------------

  statPaid.addEventListener('click', () => {
    activateTab('transactions')
    dashboardCache = withDashboardFilter(dashboardCache, 'paid')
    for (const other of txFilters.querySelectorAll<HTMLButtonElement>('button')) {
      other.setAttribute('aria-pressed', String(other.dataset.filter === 'paid'))
    }
    renderTransactionsPanel(flow.getState())
  })
  statAwaiting.addEventListener('click', () => {
    activateTab('transactions')
    dashboardCache = withDashboardFilter(dashboardCache, 'awaiting')
    for (const other of txFilters.querySelectorAll<HTMLButtonElement>('button')) {
      other.setAttribute('aria-pressed', String(other.dataset.filter === 'awaiting'))
    }
    renderTransactionsPanel(flow.getState())
  })
  statAttention.addEventListener('click', () => {
    activateTab('transactions')
    dashboardCache = withDashboardFilter(dashboardCache, 'attention')
    for (const other of txFilters.querySelectorAll<HTMLButtonElement>('button')) {
      other.setAttribute('aria-pressed', String(other.dataset.filter === 'attention'))
    }
    renderTransactionsPanel(flow.getState())
  })

  btnLoadEarlier.addEventListener('click', () => {
    const history = dashboardCache.history
    if (history.pending !== null) return
    const before = history.loaded ? history.nextBefore : null
    const sent = flow.requestOrdersPage(before, HISTORY_PAGE_LIMIT)
    dashboardCache = withDashboardHistory(
      dashboardCache,
      requestDashboardHistory(history, before, sent),
    )
    renderTransactionsPanel(flow.getState())
  })

  customerSearch.addEventListener('input', () => {
    dashboardCache = withCustomerQuery(dashboardCache, customerSearch.value)
    renderCustomersPanel(flow.getState(), merchantConsole.getState().profile)
  })

  btnInviteCopy.addEventListener('click', () => {
    const text = inviteCopyText
    if (text === null) return
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard
        .writeText(text)
        .then(() => {
          inviteBody.append(statusNote('Invite copied to the clipboard.'))
        })
        .catch(() => {
          inviteBody.append(statusNote('Clipboard unavailable; select and copy the invite manually.'))
        })
    } else {
      inviteBody.append(statusNote('Clipboard unavailable; select and copy the invite manually.'))
    }
  })

  function statusNote(message: string): HTMLElement {
    const note = document.createElement('p')
    note.className = 'stat-caption'
    note.style.margin = '0'
    note.textContent = message
    return note
  }

  // ---- Onboarding (§4.2) -----------------------------------------------------

  function dispatchOnboarding(event: Parameters<typeof onboardingReduce>[1]): void {
    onboarding = onboardingReduce(onboarding, event)
    renderOnboarding()
  }

  function renderOnboarding(): void {
    if (!companionReady) return
    const s = onboarding
    const screens: Record<OnboardingScreen, HTMLElement> = {
      welcome: obWelcome,
      'create-business': obBusiness,
      'create-wallet': obWallet,
      'create-key': obKey,
      'create-telegram': obTelegram,
      'create-pair': obPair,
      'create-done': obDone,
      'return-key': obReturnKey,
      'return-ready': obReturnReady,
      'pair-code': obPairCode,
    }
    for (const name of Object.keys(screens) as OnboardingScreen[]) {
      setVisible(screens[name], name === s.screen)
    }
    setVisible(obSteps, s.screen.startsWith('create-'))
    for (const li of obSteps.querySelectorAll<HTMLLIElement>('li')) {
      const step = Number(li.dataset.step)
      li.dataset.state = step < s.stepIndex ? 'done' : step === s.stepIndex ? 'current' : 'todo'
    }
    setVisible(obNotice, s.notice !== null)
    if (s.notice !== null) obNotice.textContent = s.notice
    btnObKeyContinue.disabled = !s.keyStoredConfirmed
    // M11 (docs/84): the create flow follows the VERIFIED backend mode, not a snapshot-only
    // claim. Only positively verified simulation offers registration; a verified TESTNET
    // backend presents the operator provisioning instructions instead (there is no HTTP
    // testnet registration path), keeping the existing merchant-key sign-in and pairing.
    const registrationMode = m11RegistrationMode(flow.getState())
    if (registrationMode.kind === 'mock') {
      obCreateLabel.textContent = 'Create a merchant account (simulation only)'
      obEnvNote.textContent =
        'SIMULATION (M11-verified): registering creates a demo merchant on the connected mock backend.'
      btnObCreate.disabled = false
      setVisible(btnObCreate, true)
      setVisible(obProvisioningNote, false)
    } else if (registrationMode.kind === 'testnet-demo') {
      obCreateLabel.textContent = 'Create a merchant account'
      obEnvNote.textContent =
        'TESTNET: this backend runs non-simulated testnet payments; new merchants are provisioned by the operator.'
      // Registration is never offered on a testnet backend (docs/84: no HTTP path).
      btnObCreate.disabled = true
      setVisible(btnObCreate, false)
      obProvisioningNote.textContent = TESTNET_PROVISIONING_NOTICE
      setVisible(obProvisioningNote, true)
    } else {
      obCreateLabel.textContent = 'Create a merchant account (unavailable)'
      obEnvNote.textContent =
        'Registration unavailable (fail closed): the backend mode is not verified. Pair with a provisioned merchant, or connect to a verified simulation backend.'
      btnObCreate.disabled = true
      setVisible(btnObCreate, true)
      setVisible(obProvisioningNote, false)
    }
    if (s.screen === 'create-telegram') {
      renderTelegramBody(s.registeredProfile)
    }
    if (s.screen === 'return-ready') {
      renderReturnProfile(s.registeredProfile)
    }
    if (s.screen === 'welcome') {
      // F-2: while the seller sits on Welcome still unverified (e.g. the backend was
      // unreachable at first load), retry the public /health verification so a backend
      // that came up later is picked up without a page reload. The pure policy is the
      // tight-loop guard (at most one attempt per interval, none while in flight or
      // already verified); a successful retry re-renders through refreshBackendVerify.
      // Never registration: that stays gated on a positive verification.
      retryBackendVerifyIfUnverified()
    }
  }

  function renderTelegramBody(profile: MerchantProfile | null): void {
    clearElement(obTelegramBody)
    if (profile === null) {
      obTelegramBody.appendChild(statusNote('The registered profile is unavailable.'))
      return
    }
    if (profile.onboarding_link !== null) {
      const anchor = document.createElement('a')
      anchor.href = profile.onboarding_link
      anchor.target = '_blank'
      anchor.rel = 'noopener noreferrer'
      anchor.textContent = 'Open your Telegram invite link'
      const copyBtn = document.createElement('button')
      copyBtn.type = 'button'
      copyBtn.className = 'btn btn-secondary'
      copyBtn.textContent = 'Copy invite'
      copyBtn.addEventListener('click', () => {
        void navigator.clipboard?.writeText(profile.onboarding_link ?? profile.onboarding_payload)
      })
      const note = statusNote(
        'Customers who open this link join your roster and appear under Customers once they join.',
      )
      const row = document.createElement('div')
      row.className = 'invite-row'
      row.append(anchor, copyBtn)
      obTelegramBody.append(row, note)
    } else {
      const note = statusNote(
        'A Telegram bot is not configured in this environment; this is the start payload customers would open.',
      )
      const payload = document.createElement('code')
      payload.className = 'code-mono'
      payload.textContent = profile.onboarding_payload
      const copyBtn = document.createElement('button')
      copyBtn.type = 'button'
      copyBtn.className = 'btn btn-secondary'
      copyBtn.textContent = 'Copy payload'
      copyBtn.addEventListener('click', () => {
        void navigator.clipboard?.writeText(profile.onboarding_payload)
      })
      const row = document.createElement('div')
      row.className = 'invite-row'
      row.append(payload, copyBtn)
      obTelegramBody.append(row, note)
    }
  }

  function renderReturnProfile(profile: MerchantProfile | null): void {
    clearElement(obReturnProfile)
    if (profile === null) return
    obReturnProfile.append(
      statusNote(
        `${profile.display_name} · ${profile.wallet_short} · ${profile.timezone} · status ${profile.status}`,
      ),
    )
  }

  btnObCreate.addEventListener('click', () => {
    // M11 (docs/84): authoritative gate in the handler itself (the button is also disabled
    // outside verified simulation) - only positively verified simulation may start a
    // registration; a testnet backend never exposes an HTTP registration path.
    if (!canOfferRegistration(m11RegistrationMode(flow.getState()))) {
      // F-2: the blocked click is also the natural retry trigger while the public
      // /health source is still unverified (rate-limited by the pure policy; the retry
      // only refetches evidence - registration itself stays gated and is never called).
      retryBackendVerifyIfUnverified()
      renderOnboarding()
      return
    }
    dispatchOnboarding({ type: 'start-create' })
  })
  btnObKey.addEventListener('click', () => dispatchOnboarding({ type: 'start-return-key' }))
  btnObPair.addEventListener('click', () => dispatchOnboarding({ type: 'start-pair-code' }))

  obBusinessForm.addEventListener('submit', ev => {
    ev.preventDefault()
    const name = obName.value.trim()
    if (name.length === 0 || name.length > 64) {
      obBusinessError.textContent = 'Enter a display name of 1-64 characters.'
      return
    }
    obBusinessError.textContent = ''
    obBusinessName = name
    dispatchOnboarding({ type: 'business-next' })
  })

  obWalletForm.addEventListener('submit', ev => {
    ev.preventDefault()
    // Cleared immediately: a refused seed phrase never lingers in the DOM (docs/72 §4).
    const wallet = obWalletInput.value
    obWalletInput.value = ''
    const timezone = obTzInput.value
    obWalletError.textContent = ''
    btnObKeyContinue.disabled = true
    void (async () => {
      // M11 (docs/84): authoritative gate in the handler - registration only in the
      // positively verified simulation mode (fail closed on unknown/switch/disagreement).
      if (!canOfferRegistration(m11RegistrationMode(flow.getState()))) {
        obWalletError.textContent =
          'Registration unavailable: the backend mode is not a verified simulation. Ask the operator to provision your merchant, or pair with a pairing code.'
        // F-2: retry the still-unverified public /health source from the blocked submit
        // (rate-limited; never registration).
        retryBackendVerifyIfUnverified()
        return
      }
      const result = await merchantConsole.register(
        { display_name: obBusinessName, wallet_address: wallet, timezone },
        { retainKey: true },
      )
      if (!result.ok) {
        // KEY_MATERIAL_MESSAGE and every merchant-api copy arrive verbatim here.
        obWalletError.textContent = result.message
        return
      }
      obKeyText.textContent = result.value.merchantKey
      obKeyStored.checked = false
      onboarding = onboardingReduce(onboarding, {
        type: 'wallet-submitted',
        profile: result.value.profile,
      })
      renderOnboarding()
    })()
  })

  btnObCopyKey.addEventListener('click', () => {
    const key = obKeyText.textContent ?? ''
    if (key.length === 0) return
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard
        .writeText(key)
        .then(() => {
          obWalletError.textContent = ''
          for (const note of obKey.querySelectorAll('.copied-note')) note.remove()
          const copied = statusNote('Key copied to the clipboard.')
          copied.classList.add('copied-note')
          obKey.append(copied)
        })
        .catch(() => {
          obKey.append(statusNote('Clipboard unavailable; select and copy the key manually.'))
        })
    } else {
      obKey.append(statusNote('Clipboard unavailable; select and copy the key manually.'))
    }
  })

  obKeyStored.addEventListener('change', () => {
    dispatchOnboarding({ type: 'key-stored-change', confirmed: obKeyStored.checked })
  })

  btnObKeyContinue.addEventListener('click', () => {
    const next = onboardingReduce(onboarding, { type: 'key-continue' })
    if (next === onboarding) return // gated on the stored-key checkbox
    // Destroy the one-time reveal from the DOM (docs/77 §2.7). The console keeps
    // the key in memory only, for the remaining onboarding steps.
    obKeyText.textContent = ''
    onboarding = next
    renderOnboarding()
  })

  btnObTgSkip.addEventListener('click', () => dispatchOnboarding({ type: 'telegram-skip' }))
  btnObTgContinue.addEventListener('click', () => dispatchOnboarding({ type: 'telegram-continue' }))

  /** M10 integration: the issued code as a large, readable block with a local expiry time. */
  function renderObPairCode(code: string, expiresAt: string): void {
    clearElement(obPairStatus)
    const big = document.createElement('div')
    big.className = 'pair-code'
    big.setAttribute('aria-label', `Pairing code ${code.split('').join(' ')}`)
    big.textContent = code
    const t = new Date(expiresAt)
    const at = Number.isNaN(t.getTime()) ? expiresAt : t.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    obPairStatus.append(
      big,
      statusNote(`Enter this code on the device that runs Till for your glasses, or choose "Pair this device". It works once and expires at ${at}.`),
    )
  }

  async function issueCodeForOnboarding(target: HTMLElement): Promise<boolean> {
    const existing = merchantConsole.getState().lastIssuedCode
    if (existing !== null) {
      renderObPairCode(existing.pairingCode, existing.expiresAt)
      return true
    }
    const issued = await merchantConsole.issuePairingCode()
    if (!issued.ok) {
      target.textContent = issued.message
      return false
    }
    renderObPairCode(issued.value.pairingCode, issued.value.expiresAt)
    return true
  }

  btnObIssueCode.addEventListener('click', () => {
    void (async () => {
      btnObIssueCode.disabled = true
      const ok = await issueCodeForOnboarding(obPairError)
      btnObIssueCode.disabled = false
      if (!ok) return
      obPairError.textContent = ''
    })()
  })

  async function pairThisCompanionNow(errorTarget: HTMLElement): Promise<boolean> {
    if (!(await issueCodeForOnboarding(errorTarget))) return false
    const result = await merchantConsole.pairThisCompanion(code => pairWithCode(code))
    if (!result.ok) {
      errorTarget.textContent = result.message
      return false
    }
    errorTarget.textContent = ''
    return true
  }

  btnObPairHere.addEventListener('click', () => {
    void (async () => {
      btnObPairHere.disabled = true
      const ok = await pairThisCompanionNow(obPairError)
      btnObPairHere.disabled = false
      if (!ok) return
      dispatchOnboarding({ type: 'pair-done' })
    })()
  })

  btnObFinish.addEventListener('click', () => enterDashboard())

  obReturnForm.addEventListener('submit', ev => {
    ev.preventDefault()
    const key = obReturnKeyInput.value
    // Cleared immediately so the key never lingers in the DOM.
    obReturnKeyInput.value = ''
    obReturnError.textContent = ''
    void (async () => {
      const result = await merchantConsole.useMerchantKey(key)
      if (!result.ok) {
        obReturnError.textContent = result.message
        return
      }
      onboarding = onboardingReduce(onboarding, {
        type: 'return-key-loaded',
        profile: result.value,
      })
      renderOnboarding()
    })()
  })

  btnObReturnPair.addEventListener('click', () => {
    void (async () => {
      btnObReturnPair.disabled = true
      const ok = await pairThisCompanionNow(obReturnReadyError)
      btnObReturnPair.disabled = false
      // Success: pairWithCode already entered the dashboard.
      void ok
    })()
  })

  btnObReturnDashboard.addEventListener('click', () => enterDashboard())

  obPairCodeForm.addEventListener('submit', ev => {
    ev.preventDefault()
    const code = obPairCodeInput.value
    // Cleared immediately so the pairing code never lingers in the DOM.
    obPairCodeInput.value = ''
    obPairCodeError.textContent = ''
    void (async () => {
      try {
        await pairWithCode(code)
        // pairWithCode enters the dashboard on success.
      } catch (err) {
        obPairCodeError.textContent = err instanceof Error ? err.message : 'Pairing failed'
      }
    })()
  })

  byId<HTMLButtonElement>('btn-ob-business-back').addEventListener('click', () => {
    obBusinessError.textContent = ''
    dispatchOnboarding({ type: 'restart' })
  })
  byId<HTMLButtonElement>('btn-ob-wallet-back').addEventListener('click', () => {
    obWalletError.textContent = ''
    dispatchOnboarding({ type: 'wallet-back' })
  })
  byId<HTMLButtonElement>('btn-ob-return-back').addEventListener('click', () =>
    dispatchOnboarding({ type: 'restart' }),
  )
  byId<HTMLButtonElement>('btn-ob-pair-code-back').addEventListener('click', () =>
    dispatchOnboarding({ type: 'restart' }),
  )

  // ---- Settings (§4.3) -------------------------------------------------------

  // M10 integration: Enter in the key field unlocks, like the other masked forms.
  settingsKeyInput.addEventListener('keydown', ev => {
    if (ev.key === 'Enter') {
      ev.preventDefault()
      btnSettingsUnlock.click()
    }
  })

  btnSettingsUnlock.addEventListener('click', () => {
    const key = settingsKeyInput.value
    settingsKeyInput.value = ''
    settingsUnlockError.textContent = ''
    void (async () => {
      const result = await merchantConsole.useMerchantKey(key)
      if (!result.ok) {
        settingsUnlockError.textContent = result.message
        return
      }
      settingsSaveStatus.textContent = ''
    })()
  })

  settingsProfileForm.addEventListener('submit', ev => {
    ev.preventDefault()
    const name = settingsName.value
    const tzValue = settingsTz.value
    settingsSaveStatus.textContent = ''
    settingsSaveStatus.className = 'field-error'
    void (async () => {
      const result = await merchantConsole.saveProfile({
        ...(name.trim().length > 0 ? { display_name: name } : {}),
        ...(tzValue.trim().length > 0 ? { timezone: tzValue } : {}),
      })
      if (!result.ok) {
        settingsSaveStatus.textContent = result.message
        return
      }
      settingsSaveStatus.className = 'field-help'
      settingsSaveStatus.textContent = `Profile saved: "${result.value.display_name}" (${result.value.timezone}).`
      renderSettingsPanel(flow.getState(), result.value, true)
    })()
  })

  btnSettingsForget.addEventListener('click', () => {
    merchantConsole.clearKey()
    settingsSaveStatus.textContent = ''
  })

  let switchArmed = false
  let switchArmTimer: number | null = null

  function disarmSettingsSwitch(): void {
    switchArmed = false
    btnSettingsSwitch.dataset.armed = 'false'
    btnSettingsSwitch.textContent = 'Switch merchant'
    if (switchArmTimer !== null) {
      window.clearTimeout(switchArmTimer)
      switchArmTimer = null
    }
  }

  btnSettingsSwitch.addEventListener('click', () => {
    if (!switchArmed) {
      // Confirm step (§4.3 Settings): destructive action, filled while armed.
      switchArmed = true
      btnSettingsSwitch.dataset.armed = 'true'
      btnSettingsSwitch.textContent = 'Confirm: sign out and reset'
      switchArmTimer = window.setTimeout(disarmSettingsSwitch, 5000)
      return
    }
    disarmSettingsSwitch()
    void doSwitchMerchant()
  })

  // ---- Tab list keyboard navigation (§3.2 role=tablist + arrow keys) ---------

  navTabs.addEventListener('keydown', ev => {
    const order: DashboardTab[] = [
      'glasses',
      'customers',
      'settings',
      'overview',
      'transactions',
      ...(config.previewMode ? (['developer'] as DashboardTab[]) : []),
    ]
    const forward = ev.key === 'ArrowRight' || ev.key === 'ArrowDown'
    const back = ev.key === 'ArrowLeft' || ev.key === 'ArrowUp'
    if (!forward && !back) return
    ev.preventDefault()
    const index = order.indexOf(activeTab)
    const next = order[(index + (forward ? 1 : -1) + order.length) % order.length]
    activateTab(next)
    navButtons[next].focus()
  })
  for (const name of Object.keys(navButtons) as DashboardTab[]) {
    navButtons[name].addEventListener('click', () => activateTab(name))
  }

  // ---- Developer view + simulated glasses dock (§4.4, ?preview=1 only) -------

  if (config.previewMode) {
    // Lift the developer-view gates. Without ?preview=1 the section stays
    // hidden + inert + aria-hidden in the shipped HTML and no listener below
    // (dock, mock payment) is ever bound.
    viewDeveloper.removeAttribute('inert')
    viewDeveloper.removeAttribute('aria-hidden')
    setVisible(navButtons.developer, true)
    setVisible(devPill, true)
    const wideDockQuery = window.matchMedia('(min-width: 1280px)')
    const layoutDock = (): void => {
      // The SAME nodes move between the narrow in-view slot and the fixed dock
      // beside the dashboard; every existing listener keeps working.
      if (wideDockQuery.matches) {
        dockBody.replaceChildren(previewLensCard, voicePreviewPanel)
      } else {
        dockSlotNarrow.replaceChildren(previewLensCard, voicePreviewPanel)
      }
    }
    if (typeof wideDockQuery.addEventListener === 'function') {
      wideDockQuery.addEventListener('change', layoutDock)
    } else if (typeof wideDockQuery.addListener === 'function') {
      wideDockQuery.addListener(layoutDock)
    }
    layoutDock()
    let dockCollapsed = false
    dockToggle.addEventListener('click', () => {
      dockCollapsed = !dockCollapsed
      developerDock.dataset.collapsed = String(dockCollapsed)
      dockToggle.textContent = dockCollapsed ? 'Show' : 'Hide'
      dockToggle.setAttribute('aria-expanded', String(!dockCollapsed))
    })
  }

  // ---- Time zone suggestions (§4.2 step 2) -----------------------------------

  {
    let resolvedZone: string | null = null
    try {
      const resolved = Intl.DateTimeFormat().resolvedOptions().timeZone
      if (typeof resolved === 'string' && resolved.length > 0) resolvedZone = resolved
    } catch {
      resolvedZone = null
    }
    const choices = timeZoneChoices(supportedTimeZones(), resolvedZone)
    for (const zone of choices.options) {
      const option = document.createElement('option')
      option.value = zone
      obTzList.appendChild(option)
    }
    obTzInput.value = choices.value
  }

  // ---- Entry decision (§4.1) --------------------------------------------------

  companionView = activeSession !== null ? 'dashboard' : 'onboarding'
  if (companionView === 'dashboard') {
    dashboardCache = emptyDashboardCache(null) // bound to the merchant on first snapshot
  }
  companionReady = true
  showCompanionView()
  renderOnboarding()
  renderCompanion(app.getState())

  // Initial state render & auto-connect if an unexpired origin-scoped session exists.
  if (activeSession) {
    wsClient.connect(activeSession)
  } else {
    // M11: pre-pair mode verification (public /health) for the first-merchant bootstrap.
    // F-2: started BEFORE the first render, so the Welcome-screen retry hook inside
    // `app.setUnpaired()`'s synchronous emit sees the attempt in flight (no duplicate
    // boot fetch) while the initial render still shows the fail-closed unverified state.
    void refreshBackendVerify()
    app.setUnpaired()
  }

  // 1-second local countdown display refresh only (never triggers any payment or network mutation).
  const countdownInterval = window.setInterval(() => {
    app.refreshCountdown()
  }, 1000)

  window.addEventListener('beforeunload', () => {
    window.clearInterval(countdownInterval)
    wsClient.disconnect()
    g2Controller?.dispose()
    app.dispose()
  })
}

void bootstrap()
