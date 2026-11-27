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
  silenceLine,
  voiceGate,
} from './merchant-model'
import { installMockNativeTransport, MOCK_TRANSPORT_LABEL, type MockNativeTransport } from './mock-transport'
import { formatGram, isPositiveNano, isValidNanoString } from './money'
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
import type { DemoMessageEntry, StoredSession } from './types'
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
      onAuthenticatedSnapshot: (snapshot, isFirst) => app.applySnapshot(snapshot, isFirst),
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
      onOrdersPage: page => app.handleOrdersPage(page),
      onOrderDetail: detail => app.handleOrderDetail(detail),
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
    const demoEnabled = config.previewMode && activeSession !== null && isMockPaymentBackend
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
    } else {
      demoModeNotice.textContent =
        'Mock payment mode active (simulation=true): calls authenticated POST /demo/transactions and GET /demo/messages only when clicked. No real transfers and no automatic payment timers.'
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
    const motionDesc =
      state.motion.transition !== 'none'
        ? `${state.motion.transition} (frame ${state.motion.frameIndex + 1}/${state.motion.totalFrames}, gen ${state.motion.generation}, ${state.motion.active ? 'in-progress' : 'settled'})`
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
      if (!demoCodeInput.value && state.selectedOrderCode) {
        demoCodeInput.value = state.selectedOrderCode
      }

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

  btnSwitchMerchant.addEventListener('click', () => {
    void (async () => {
      btnSwitchMerchant.disabled = true
      const session = activeSession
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
      setPairFeedback(
        'neutral',
        'Merchant switched: session logged out, token deleted, socket closed, all state cleared.',
      )
      setConsoleFeedback('neutral', 'Merchant console locked (key cleared).')
      renderSessionMeta(flow.getState())
    })()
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
      }
    })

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
        }
        demoTxResult.textContent =
          err instanceof Error ? err.message : 'Simulated transaction request failed'
      } finally {
        renderSessionMeta(flow.getState())
      }
    })

    renderDemoMessages(latestDemoMessages)
  }

  // Initial state render & auto-connect if an unexpired origin-scoped session exists.
  if (activeSession) {
    wsClient.connect(activeSession)
  } else {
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
