/**
 * Separate opt-in Milestone 3 frontend/backend voice integration test.
 *
 * Opt in with `TILL_RUN_M3_INTEGRATION=1` once the manager combines the M3 backend voice
 * WebSocket routes with this frontend and the repository's locked Python venv is available.
 * Skipped by default so offline `npm test` and M2 `TILL_RUN_INTEGRATION=1` remain unaffected.
 *
 * Exercises (M8 protocol, docs/57-59):
 * - Real localhost HTTP `/pair` + `/ws` WebSocket with offline simulated voice adapters
 * - `listen_start` (`simulation: true`, `simulation_text`) -> `listening` ACK -> labelled binary PCM
 *   -> `listen_stop` -> `transcript` + `processing` + `voice_proposal` (NO confirm draft) ->
 *   [Use in New Charge ->] fills the hub -> explicit [Prepare Draft ->] -> confirm card (Discard
 *   focused) -> Down -> [Send Request] -> order -> mock payment -> PAID
 * - Refusals (> 20 GRAM, "send it") leave the hub unchanged and create nothing
 *
 * External integrations (STT, parser, Telegram, chain, native SDK transport) remain simulated.
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { spawn, spawnSync, type ChildProcess } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { createServer } from 'node:net'
import { pairWithBackend, submitDemoTransaction } from '../src/api'
import { MerchantApp } from '../src/merchant-nav'
import { click, down, open, type Harness } from './m7b-helpers'
import { createSimulatedPcmFrame } from '../src/voice-audio'
import { TillWsClient, type WebSocketLike } from '../src/ws-client'
import type { ClientCommandMessage, StoredSession } from '../src/types'

const enabled = process.env.TILL_RUN_M3_INTEGRATION === '1'
const delay = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))

async function until(predicate: () => boolean, label: string, timeout = 8000): Promise<void> {
  const deadline = Date.now() + timeout
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error(`Timed out: ${label}`)
    await delay(20)
  }
}

describe.skipIf(!enabled)('M3 G2 voice frontend over localhost backend WebSocket (offline simulated adapters)', () => {
  let dir: string, api: string, child: ChildProcess, session: StoredSession
  let client: TillWsClient | null = null
  let merchant: MerchantApp | null = null
  const sockets: WebSocket[] = []

  beforeAll(async () => {
    dir = mkdtempSync(join(tmpdir(), 'till-m3-voice-e2e-'))
    const backend = resolve(import.meta.dirname, '../../backend')
    const python = join(backend, '.venv/bin/python')
    const portServer = createServer()
    await new Promise<void>(resolve => portServer.listen(0, '127.0.0.1', resolve))
    const address = portServer.address()
    if (!address || typeof address === 'string') throw new Error('No local port')
    const port = address.port
    await new Promise<void>((resolve, reject) =>
      portServer.close(error => (error ? reject(error) : resolve())),
    )
    api = `http://127.0.0.1:${port}`
    const env = {
      PATH: process.env.PATH ?? '',
      PYTHONPATH: backend,
      DATABASE_PATH: join(dir, 'demo.db'),
      TILL_MODE: 'mock',
      TON_NETWORK: 'testnet',
      PUBLIC_BASE_URL: api,
    }
    const provision = spawnSync(
      python,
      [
        '-c',
        [
          'import os',
          'from app.orders import OrderEngine',
          'from app.provision import provision_mock',
          'from app.auth import Auth',
          'with OrderEngine(os.environ["DATABASE_PATH"]) as engine:',
          ' provision_mock(engine)',
          ' print(Auth(engine).issue_pairing_code())',
        ].join('\n'),
      ],
      { cwd: backend, env, encoding: 'utf8' },
    )
    if (provision.status !== 0) throw new Error('Local fixture provisioning failed')
    const code = provision.stdout.trim()
    child = spawn(
      python,
      [
        '-m',
        'uvicorn',
        'app.main:app',
        '--host',
        '127.0.0.1',
        '--port',
        String(port),
        '--no-access-log',
        '--log-level',
        'warning',
      ],
      { cwd: backend, env, stdio: 'ignore' },
    )
    let ready = false
    const deadline = Date.now() + 8000
    while (!ready && Date.now() < deadline) {
      try {
        ready = (await fetch(`${api}/health`)).ok
      } catch {
        /* bounded startup */
      }
      if (!ready) await delay(40)
    }
    if (!ready) throw new Error('Local backend did not start')
    session = await pairWithBackend(api, code)
  }, 15000)

  afterAll(async () => {
    client?.disconnect()
    merchant?.dispose()
    for (const socket of sockets) {
      try {
        socket.close()
      } catch {
        /* already closed */
      }
    }
    if (child && child.exitCode === null) {
      child.kill('SIGTERM')
      await until(
        () => child.exitCode !== null || child.signalCode !== null,
        'server shutdown',
        5000,
      )
    }
    if (dir) rmSync(dir, { recursive: true, force: true })
  })

  it('M8: simulated voice -> voice_proposal -> Use fills the hub -> only Prepare + Down + Send creates the order -> PAID; refusals leave the hub unchanged', async () => {
    const sent: ClientCommandMessage[] = []
    let app: MerchantApp | null = null
    client = new TillWsClient({
      wsUrl: api.replace('http:', 'ws:') + '/ws',
      reconnectBaseDelayMs: 1000,
      webSocketFactory: url => {
        const socket = new WebSocket(url)
        sockets.push(socket)
        return socket as unknown as WebSocketLike
      },
      callbacks: {
        onConnecting: () => app!.setConnecting(),
        onAuthenticating: () => app!.setAuthenticating(),
        onAuthenticatedSnapshot: (snapshot, first) => app!.applySnapshot(snapshot, first),
        onVoiceListening: msg => app!.handleVoiceListening(msg),
        onVoiceTranscript: msg => app!.handleVoiceTranscript(msg),
        onVoiceProcessing: msg => app!.handleVoiceProcessing(msg),
        onVoiceMetrics: msg => app!.handleVoiceMetrics(msg),
        onVoiceProposal: msg => app!.handleVoiceProposal(msg),
        onVoiceNavigate: msg => app!.handleVoiceNavigate(msg),
        onAssistantAnswer: msg => app!.handleAssistantAnswer(msg),
        onAssistantClarify: msg => app!.handleAssistantClarify(msg),
        onCaptureStats: msg => app!.handleCaptureStats(msg),
        onConfirmDraft: draft => app!.handleConfirmDraft(draft),
        onServerError: error => app!.handleServerError(error),
        onDisconnected: reason => app!.handleDisconnected(reason),
        onAuthRejected: reason => app!.handleAuthRejected(reason),
      },
    })
    app = new MerchantApp({
      sendCommand: command => {
        const ok = client!.sendCommand(command)
        if (ok) sent.push(command)
        return ok
      },
      sendBinaryAudio: pcm => client!.sendBinaryAudio(pcm),
    })
    merchant = app
    const h = { app } as Harness
    const state = () => app!.getState()
    const financial = () => sent.filter(c => c.type === 'prepare_charge' || c.type === 'confirm')

    client.connect(session)
    await until(() => state().merchantScreen === 'HOME_DASHBOARD' && state().flow.snapshot !== null, 'merchant home')
    expect(state().flow.snapshot?.capabilities).toContain('voice_proposal')

    // The glasses Voice screen: no keys / no kit flag -> not configured, no mic (V-0).
    open(h, 'voice')
    expect(state().lensView.regions.primary.split('\n')[0]).toBe('Voice not configured')

    // 1) Companion-only simulated run: "Twelve gram to at Alex".
    expect(app.startSimulatedVoice('Twelve gram to at Alex').started).toBe(true)
    await until(() => state().flow.voice?.phase === 'listening', 'listening ACK')
    const simFrame = createSimulatedPcmFrame()
    expect(app.sendVoiceAudioFrame(simFrame.pcm, { source: 'simulated' }).sentBytes).toBe(simFrame.pcm.byteLength)
    expect(state().lensView.focusedRowId).toBe('stop')
    click(h) // [Stop Listening] -> listen_stop
    await until(() => state().nav.voice.phase === 'PROPOSAL', 'voice proposal')
    const p = state().nav.voice.proposal!
    expect(p.customer?.username).toBe('alex')
    expect(p.amountNano).toBe('12000000000')
    expect(p.simulation).toBe(true)
    expect(state().lensView.regions.status).toBe('ASK TILL | SIM SET BOTH')
    expect(screen()).toBe('VOICE_CHARGE') // a proposal screen, never a confirm card
    expect(financial()).toEqual([])

    click(h) // [Use in New Charge ->]: form prefilled, nothing sent
    expect(screen()).toBe('NEW_CHARGE_HUB')
    expect(state().lensView.focusedRowId).toBe('prepare')
    expect(state().nav.selection.amountNano).toBe('12000000000')
    expect(state().nav.selection.customer?.username).toBe('alex')
    expect(financial()).toEqual([])

    click(h) // explicit [Prepare Draft ->]
    expect(financial()).toEqual([{ type: 'prepare_charge', customer_id: p.customer!.customerId, amount_nano: '12000000000' }])
    await until(() => screen() === 'CONFIRM_CHARGE', 'confirm card')
    expect(state().lensView.focusedRowId).toBe('discard')
    expect(financial().some(c => c.type === 'confirm')).toBe(false)
    await delay(50)
    down(h)
    click(h) // [Send Request]
    expect(financial().filter(c => c.type === 'confirm')).toHaveLength(1)
    await until(() => state().flow.openOrders.length === 1, 'order created')
    const code = state().flow.openOrders[0].code
    expect(state().flow.openOrders[0].amount_nano).toBe('12000000000')
    await submitDemoTransaction(api, session.token, { code, amount_nano: '12000000000' })
    await until(() => state().flow.recentTerminalOrders.some(o => o.code === code && o.status === 'paid'), 'voice order PAID')

    // 2) Refusals (">20 GRAM", "send it") leave the hub unchanged and create nothing.
    await until(() => state().flow.openOrders.length === 0, 'queue empty')
    if (screen() === 'PAID_CELEBRATION') open(h, 'done')
    else if (screen() !== 'HOME_DASHBOARD') open(h, 'home')
    expect(screen()).toBe('HOME_DASHBOARD')
    const hubBefore = state().nav.selection
    for (const said of ['25 gram to at Alex', 'send it']) {
      expect(app.startSimulatedVoice(said).started).toBe(true)
      await until(() => state().flow.voice?.phase === 'listening', `listening ACK for ${said}`)
      click(h)
      await until(
        () => state().nav.voice.phase === 'REFUSED' || state().nav.voice.phase === 'ERROR',
        `refusal for ${said}`,
      )
      expect(state().nav.selection).toEqual(hubBefore)
      open(h, 'home')
    }
    const before = financial().length
    await delay(100)
    expect(financial().length).toBe(before)
    expect(state().flow.openOrders).toHaveLength(0)
    expect(state().flow.recentTerminalOrders.filter(o => o.status === 'paid')).toHaveLength(1)

    // 3) M8B/M8C: navigation phrases are matched by the real backend (no model) and only change the
    //    screen; Ask Till (from Home) is the only voice entry, so each run starts from Home.
    expect(state().flow.snapshot?.capabilities).toContain('voice_navigate')
    expect(state().flow.snapshot?.capabilities).toContain('assistant')
    for (const [said, target, ack] of [
      ["show today's sales", 'DAILY_SUMMARY', 'SIM VOICE -> TODAY'],
      ['show pending payments', 'ACTIVE_ORDER_QUEUE', 'SIM VOICE -> PENDING'],
      ['go home', 'HOME_DASHBOARD', 'SIM VOICE -> HOME'],
    ] as const) {
      if (screen() !== 'HOME_DASHBOARD') open(h, 'home')
      expect(app.startSimulatedVoice(said).started, said).toBe(true)
      await until(() => state().flow.voice?.phase === 'listening', `listening ACK for ${said}`)
      click(h)
      await until(() => screen() === target, `navigate for ${said}`)
      expect(state().lensView.regions.footer).toContain(ack)
      expect(state().nav.selection).toEqual(hubBefore)
    }
    async function ask(said: string): Promise<void> {
      if (screen() !== 'HOME_DASHBOARD' && screen() !== 'VOICE_CHARGE') open(h, 'home')
      expect(app!.startSimulatedVoice(said).started, said).toBe(true)
      await until(() => state().flow.voice?.phase === 'listening', `listening ACK for ${said}`)
      click(h)
      await until(() => state().flow.voice === null && state().nav.voice.phase !== 'ACTIVE', `result for ${said}`)
    }
    await ask('cancel pending payments')
    expect(['REFUSED', 'ERROR']).toContain(state().nav.voice.phase)
    expect(screen()).toBe('VOICE_CHARGE')

    // 4) M8C Ask Till over the real backend (offline grammar, read-only ledger answers).
    await ask('How much did I make today?')
    expect(state().nav.voice.phase).toBe('ANSWER')
    const today = state().nav.voice.answer!
    expect(today.query).toBe('TODAY_SALES')
    expect(today.lines.join(' ')).toContain('12 GRAM') // the one PAID 12 GRAM order above, from the ledger
    await ask('Has Alex paid?')
    expect(state().nav.voice.answer?.query).toBe('CUSTOMER_STATUS')
    const alex = state().nav.voice.answer!
    expect(alex.title).toMatch(/alex/i)
    expect(alex.lines.join(' ')).toContain('12 GRAM PAID') // the ledger's status, not model text
    await ask('charge Carol two grams')
    expect(state().nav.voice.phase).toBe('CLARIFY')
    expect(state().nav.voice.clarify?.reason).toBe('UNKNOWN_CUSTOMER')
    expect(state().nav.voice.clarify?.amountNano).toBe('2000000000')
    expect(state().nav.voice.proposal).toBeNull() // never a proposal carrying an old customer
    expect(state().flow.lastCaptureStats?.stats).toHaveProperty('stop_reason')
    await delay(100)
    expect(financial().length).toBe(before)
    expect(sent.some(c => c.type === 'cancel')).toBe(false)

    function screen() {
      return state().merchantScreen
    }
  })
})
