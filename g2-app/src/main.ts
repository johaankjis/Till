/**
 * Till Milestone 2 & Milestone 3 G2 entrypoint.
 *
 * Modes:
 * - Default charge input mode is M2 hardcoded `prepare_charge` for regression/demo safety.
 * - Default runtime (no `?preview=1`): waits for the real Even Hub native bridge only. If unavailable,
 *   reports unavailability honestly without installing any mock transport or claiming hardware.
 *   Native microphone capture remains gated OFF by default until physical G2 PCM cadence is verified
 *   and an explicitly configured live voice backend is configured.
 * - Explicit `?preview=1`: installs the clearly labelled mock native transport so the real
 *   `@evenrealities/even_hub_sdk@0.0.16` runs in a desktop browser with simulated tap/scroll/exit
 *   controls, explicit voice simulation selector/text/optional labelled simulated PCM frames,
 *   and authenticated `/demo/*` mock controls (zero hidden auto-payment timers).
 */

import { StartUpPageCreateResult, waitForEvenAppBridge } from '@evenrealities/even_hub_sdk'
import { ApiError, fetchDemoMessages, pairWithBackend, submitDemoTransaction } from './api'
import { resolveRuntimeConfig } from './config'
import { TillFlowStore, type TillFlowState } from './flow-state'
import { installMockNativeTransport, MOCK_TRANSPORT_LABEL, type MockNativeTransport } from './mock-transport'
import { formatGram, isPositiveNano, isValidNanoString } from './money'
import {
  createTillG2Controller,
  DEFAULT_BLE_RENDER_DEBOUNCE_MS,
  waitForRealEvenBridge,
  type TillG2Controller,
} from './sdk-bridge'
import { clearSession, loadSession, saveSession } from './storage'
import type { ChargeInputMode, DemoMessageEntry, StoredSession } from './types'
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

async function bootstrap(): Promise<void> {
  const modeBanner = byId<HTMLDivElement>('mode-banner')
  const transportWarning = byId<HTMLDivElement>('transport-warning')
  const exitDialogBanner = byId<HTMLDivElement>('exit-dialog-banner')
  const previewLensCard = byId<HTMLElement>('preview-lens-card')
  const simLensText = byId<HTMLPreElement>('sim-lens-text')
  const simMeta = byId<HTMLDivElement>('sim-meta')
  const btnTap = byId<HTMLButtonElement>('btn-tap')
  const btnScrollUp = byId<HTMLButtonElement>('btn-scroll-up')
  const btnScrollDown = byId<HTMLButtonElement>('btn-scroll-down')
  const btnDoubleTap = byId<HTMLButtonElement>('btn-double-tap')

  const voicePreviewPanel = byId<HTMLElement>('voice-preview-panel')
  const inputModeSelect = byId<HTMLSelectElement>('input-mode-select')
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
  const btnUnpair = byId<HTMLButtonElement>('btn-unpair')
  const btnRefreshSnapshot = byId<HTMLButtonElement>('btn-refresh-snapshot')
  const pairFeedback = byId<HTMLDivElement>('pair-feedback')

  const stateSummary = byId<HTMLDivElement>('state-summary')
  const nativeVoiceStatus = byId<HTMLDivElement>('native-voice-status')
  const voiceMetricsBox = byId<HTMLDivElement>('voice-metrics-box')
  const companionLensMirror = byId<HTMLDivElement>('companion-lens-mirror')
  const btnDiscardDraft = byId<HTMLButtonElement>('btn-discard-draft')
  const btnRetryConfirm = byId<HTMLButtonElement>('btn-retry-confirm')
  const btnRestoreProblems = byId<HTMLButtonElement>('btn-restore-problems')
  const ordersContainer = byId<HTMLDivElement>('orders-container')
  const terminalContainer = byId<HTMLDivElement>('terminal-container')
  const problemsContainer = byId<HTMLDivElement>('problems-container')

  const demoPanel = byId<HTMLElement>('demo-panel')
  const demoTxForm = byId<HTMLFormElement>('demo-tx-form')
  const demoCodeInput = byId<HTMLInputElement>('demo-code-input')
  const demoAmountInput = byId<HTMLInputElement>('demo-amount-input')
  const btnDemoPay = byId<HTMLButtonElement>('btn-demo-pay')
  const btnUseSelectedCode = byId<HTMLButtonElement>('btn-use-selected-code')
  const demoTxResult = byId<HTMLDivElement>('demo-tx-result')
  const btnDemoMessages = byId<HTMLButtonElement>('btn-demo-messages')
  const demoMessagesList = byId<HTMLDivElement>('demo-messages-list')

  let config: ReturnType<typeof resolveRuntimeConfig>
  try {
    config = resolveRuntimeConfig(import.meta.env, window.location.search)
  } catch (err) {
    modeBanner.className = 'banner err'
    modeBanner.textContent = err instanceof Error ? err.message : 'Invalid API configuration'
    return
  }

  endpointInfo.textContent = `API: ${config.apiBaseUrl} | WS: ${config.wsUrl} | Mode: ${
    config.previewMode ? 'BROWSER SDK SIMULATION (?preview=1)' : 'Companion / Native Bridge'
  }`

  if (config.isInsecureRemote) {
    transportWarning.textContent =
      'Warning: non-loopback HTTP/WS origin configured. Production/remote companion connections require HTTPS/WSS.'
    setVisible(transportWarning, true)
  }

  let activeSession: StoredSession | null = loadSession(config.apiBaseUrl)
  let g2Controller: TillG2Controller | null = null
  let mockTransport: MockNativeTransport | null = null
  let latestDemoMessages: DemoMessageEntry[] = []

  const wsClient = new TillWsClient({
    wsUrl: config.wsUrl,
    callbacks: {
      onConnecting: () => flow.setConnecting(),
      onAuthenticating: () => flow.setAuthenticating(),
      onAuthenticatedSnapshot: (snapshot, isFirst) => flow.applySnapshot(snapshot, isFirst),
      onVoiceListening: msg => {
        flow.handleVoiceListening(msg)
        if (config.previewMode && msg.simulation && chkAutoSimPcm.checked) {
          const simFrame = createSimulatedPcmFrame()
          flow.sendVoiceAudioFrame(simFrame.pcm, { source: 'simulated' })
        }
      },
      onVoiceTranscript: msg => flow.handleVoiceTranscript(msg),
      onVoiceProcessing: msg => flow.handleVoiceProcessing(msg),
      onVoiceMetrics: msg => flow.handleVoiceMetrics(msg),
      onConfirmDraft: draft => flow.handleConfirmDraft(draft),
      onServerError: err => flow.handleServerError(err),
      onDisconnected: reason => flow.handleDisconnected(reason),
      onAuthRejected: reason => {
        clearSession(config.apiBaseUrl)
        activeSession = null
        flow.handleAuthRejected(reason)
        renderSessionMeta()
      },
    },
  })

  const flow = new TillFlowStore({
    sendCommand: cmd => wsClient.sendCommand(cmd),
    sendBinaryAudio: pcm => wsClient.sendBinaryAudio(pcm),
    initialInputMode: 'hardcoded_m2',
    onChange: state => {
      void g2Controller?.render(state.lensText)
      renderUi(state)
    },
  })

  function renderSessionMeta(): void {
    if (activeSession) {
      sessionStatus.textContent = `Session: paired (origin-scoped) | expires ${activeSession.expires_at}`
      btnUnpair.disabled = false
    } else {
      sessionStatus.textContent = 'Session: unpaired (no active token for this API origin)'
      btnUnpair.disabled = true
    }
    const demoEnabled = config.previewMode && activeSession !== null
    btnDemoPay.disabled = !demoEnabled
    btnDemoMessages.disabled = !demoEnabled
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

  function renderUi(state: TillFlowState): void {
    renderSessionMeta()

    const simTag = state.snapshot?.simulation ? ' [BACKEND SIMULATION / MOCK]' : ''
    const watcherText = state.snapshot
      ? `${state.snapshot.watcher.status} (checked: ${state.snapshot.watcher.last_checked_at ?? 'never'})`
      : 'n/a'
    const todayText = state.snapshot
      ? `${state.snapshot.business_date} (${state.snapshot.timezone}): ${state.snapshot.today.count} sales, ${formatGram(state.snapshot.today.total_nano, { includeAsset: true })}`
      : 'no snapshot yet'

    stateSummary.textContent = [
      `Screen: ${state.screen}${state.stale ? ' (STALE)' : ''}${simTag}`,
      `Input mode: ${state.inputMode}`,
      `Connection: ${state.connection}${state.connectionMessage ? ` — ${state.connectionMessage}` : ''}`,
      `Watcher: ${watcherText}`,
      `Today: ${todayText}`,
      `Last event: ${state.lastEventLabel}`,
    ].join('\n')

    nativeVoiceStatus.textContent =
      `Native G2 mic gate: verifiedFormatGate=${state.nativeVoiceGate.verifiedFormatGate}, ` +
      `liveBackendConfigured=${state.nativeVoiceGate.liveBackendConfigured} ` +
      `(physical G2 PCM cadence unverified; default mock backend refuses native mic)`

    if (state.lastVoiceMetrics) {
      const m = state.lastVoiceMetrics
      const label = m.simulation
        ? '[OFFLINE INSTRUMENTATION — NOT vendor STT/LLM latency]'
        : '[LIVE PROVIDER TIMINGS]'
      const pairs = Object.entries(m.metrics)
        .map(([k, v]) => `${k}=${v}ms`)
        .join(', ')
      voiceMetricsBox.textContent = `${label} voice_id=${m.voiceId}: ${pairs || 'no timings'}`
      setVisible(voiceMetricsBox, true)
    } else {
      setVisible(voiceMetricsBox, false)
    }

    companionLensMirror.textContent = `Lens mirror:\n${state.lensText}`
    btnRefreshSnapshot.disabled = state.connection !== 'authenticated'

    setVisible(
      btnDiscardDraft,
      state.voice !== null || state.draft !== null || state.prepareInFlight,
    )
    setVisible(btnRetryConfirm, state.screen === 'CONFIRM' && state.draft !== null && state.confirmTimedOut)
    setVisible(btnRestoreProblems, state.dismissedProblemKeys.size > 0)

    if (config.previewMode && mockTransport) {
      simMeta.textContent = `SDK calls: ${mockTransport.calls.length} | selected full code: ${state.selectedOrderCode ?? 'none'} | exited: ${state.exited}`
      const controlsDisabled = state.exited
      btnTap.disabled = controlsDisabled
      btnScrollUp.disabled = controlsDisabled
      btnScrollDown.disabled = controlsDisabled
      btnDoubleTap.disabled = controlsDisabled
      if (!demoCodeInput.value && state.selectedOrderCode) {
        demoCodeInput.value = state.selectedOrderCode
      }

      setVisible(voiceSimControls, state.inputMode === 'voice_simulation')
      btnSendSimPcm.disabled =
        controlsDisabled ||
        state.inputMode !== 'voice_simulation' ||
        state.voice?.phase !== 'listening'

      if (state.voice) {
        voiceStatusBox.textContent = [
          `Voice phase: ${state.voice.phase} | voice_id: ${state.voice.voiceId ?? 'waiting ACK'} | simulation: ${state.voice.simulation}`,
          `Transcript (${state.voice.isFinalTranscript ? 'final' : 'partial'}): ${state.voice.transcriptText || '(none yet)'}`,
          `Simulated PCM sent: ${state.voice.audioFramesSent} frames / ${state.voice.audioBytesSent} bytes (${SIMULATED_PCM_LABEL})`,
        ].join('\n')
      } else if (state.inputMode === 'voice_simulation') {
        voiceStatusBox.textContent =
          `Ready for simulated voice preview: Tap sends listen_start (simulation:true, simulation_text="${state.simulationText}"), waits for listening ACK, then next Tap sends listen_stop.`
      } else {
        voiceStatusBox.textContent =
          'M2 hardcoded fallback active: Tap sends prepare_charge (0.5 GRAM -> @alex). Switch selector above for M3 simulated voice preview.'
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
    modeBanner.className = 'banner warn'
    modeBanner.textContent = MOCK_TRANSPORT_LABEL
    setVisible(previewLensCard, true)
    setVisible(voicePreviewPanel, true)
    setVisible(demoPanel, true)

    mockTransport = installMockNativeTransport(window as unknown as Record<string, unknown>, {
      onRenderText: content => {
        simLensText.textContent = content
      },
      onShutDownRequested: exitMode => {
        showSimulatedExitBanner(exitMode)
      },
    })

    const bridge = await waitForEvenAppBridge()
    g2Controller = createTillG2Controller(bridge, flow, {
      renderDebounceMs: 0,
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
      g2Controller = createTillG2Controller(acquisition.bridge, flow, {
        renderDebounceMs: DEFAULT_BLE_RENDER_DEBOUNCE_MS,
        onExit: () => {
          wsClient.disconnect()
        },
      })
      const startResult = await g2Controller.start()
      if (startResult === StartUpPageCreateResult.success) {
        modeBanner.className = 'banner ok'
        modeBanner.textContent = 'Even Hub Companion WebView connected (SDK 0.0.16).'
      } else {
        modeBanner.className = 'banner err'
        modeBanner.textContent = `Even Hub bridge startup container failed (code ${startResult}). Native glasses display unavailable.`
      }
    }
  }

  // Pairing UI wiring (supported in both companion WebView and ?preview=1 preview).
  pairForm.addEventListener('submit', async ev => {
    ev.preventDefault()
    const code = pairCodeInput.value.trim()
    btnPair.disabled = true
    pairFeedback.textContent = 'Pairing...'
    try {
      const session = await pairWithBackend(config.apiBaseUrl, code)
      pairCodeInput.value = ''
      saveSession(config.apiBaseUrl, session)
      activeSession = session
      pairFeedback.textContent = `Paired successfully (expires ${session.expires_at}). Connecting WebSocket...`
      renderSessionMeta()
      wsClient.connect(session)
    } catch (err) {
      pairFeedback.textContent = err instanceof Error ? err.message : 'Pairing failed'
    } finally {
      btnPair.disabled = false
    }
  })

  btnUnpair.addEventListener('click', () => {
    wsClient.disconnect()
    clearSession(config.apiBaseUrl)
    activeSession = null
    flow.setUnpaired('Unpaired locally')
    pairFeedback.textContent = 'Local session cleared for this API origin.'
    renderSessionMeta()
  })

  btnRefreshSnapshot.addEventListener('click', () => {
    wsClient.sendCommand({ type: 'request_snapshot' })
  })

  btnDiscardDraft.addEventListener('click', () => {
    flow.discardDraft()
  })

  btnRetryConfirm.addEventListener('click', () => {
    flow.retryConfirm()
  })

  btnRestoreProblems.addEventListener('click', () => {
    flow.restoreDismissedProblems()
  })

  // Preview-only mock demo & voice simulation controls (strictly user-initiated; zero auto-payment timers).
  if (config.previewMode) {
    inputModeSelect.value = flow.getState().inputMode
    simVoiceTextInput.value = flow.getState().simulationText

    inputModeSelect.addEventListener('change', () => {
      const selected = inputModeSelect.value
      const mode: ChargeInputMode =
        selected === 'voice_simulation' ? 'voice_simulation' : 'hardcoded_m2'
      flow.setInputMode(mode)
    })

    simVoiceTextInput.addEventListener('input', () => {
      flow.setSimulationText(simVoiceTextInput.value)
    })

    for (const voicePresetBtn of document.querySelectorAll<HTMLButtonElement>('.voice-preset')) {
      voicePresetBtn.addEventListener('click', () => {
        const text = voicePresetBtn.dataset.voiceText
        if (text) {
          simVoiceTextInput.value = text
          flow.setSimulationText(text)
          if (flow.getState().inputMode !== 'voice_simulation') {
            inputModeSelect.value = 'voice_simulation'
            flow.setInputMode('voice_simulation')
          }
        }
      })
    }

    btnSendSimPcm.addEventListener('click', () => {
      const simFrame = createSimulatedPcmFrame()
      flow.sendVoiceAudioFrame(simFrame.pcm, { source: 'simulated' })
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
          flow.handleAuthRejected(err.message)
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
        btnDemoMessages.disabled = activeSession === null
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
          flow.handleAuthRejected(err.message)
        }
        demoTxResult.textContent =
          err instanceof Error ? err.message : 'Simulated transaction request failed'
      } finally {
        btnDemoPay.disabled = activeSession === null
      }
    })

    renderDemoMessages(latestDemoMessages)
  }

  // Initial state render & auto-connect if an unexpired origin-scoped session exists.
  if (activeSession) {
    wsClient.connect(activeSession)
  } else {
    flow.setUnpaired()
  }

  // 1-second local countdown display refresh only (never triggers any payment or network mutation).
  const countdownInterval = window.setInterval(() => {
    flow.refreshCountdown()
  }, 1000)

  window.addEventListener('beforeunload', () => {
    window.clearInterval(countdownInterval)
    wsClient.disconnect()
    g2Controller?.dispose()
    flow.dispose()
  })
}

void bootstrap()
