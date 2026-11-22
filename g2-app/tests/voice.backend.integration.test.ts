/**
 * Separate opt-in Milestone 3 frontend/backend voice integration test.
 *
 * Opt in with `TILL_RUN_M3_INTEGRATION=1` once the manager combines the M3 backend voice
 * WebSocket routes with this frontend and the repository's locked Python venv is available.
 * Skipped by default so offline `npm test` and M2 `TILL_RUN_INTEGRATION=1` remain unaffected.
 *
 * Exercises:
 * - Real localhost HTTP `/pair` + `/ws` WebSocket with offline simulated voice adapters
 * - `listen_start` (`simulation: true`, `simulation_text`) -> `listening` ACK -> labelled binary PCM
 *   -> `listen_stop` -> `transcript` + `processing` + voice-scoped `confirm` -> existing M2 `confirm`
 *   -> `WAITING` -> mock payment -> `PAID`
 * - Voice error repeat recovery (e.g., > 20 GRAM rejected -> `PROBLEM` -> dismiss -> repeat valid charge -> `discard_draft`)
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
import { TillFlowStore } from '../src/flow-state'
import { createSimulatedPcmFrame } from '../src/voice-audio'
import { TillWsClient, type WebSocketLike } from '../src/ws-client'
import type { StoredSession } from '../src/types'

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
  let flow: TillFlowStore | null = null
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
    flow?.dispose()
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

  it('runs simulated voice -> binary PCM -> confirm -> WAITING -> PAID and voice error repeat recovery', async () => {
    client = new TillWsClient({
      wsUrl: api.replace('http:', 'ws:') + '/ws',
      reconnectBaseDelayMs: 1000,
      webSocketFactory: url => {
        const socket = new WebSocket(url)
        sockets.push(socket)
        return socket as unknown as WebSocketLike
      },
      callbacks: {
        onConnecting: () => flow!.setConnecting(),
        onAuthenticating: () => flow!.setAuthenticating(),
        onAuthenticatedSnapshot: (snapshot, first) => flow!.applySnapshot(snapshot, first),
        onVoiceListening: msg => flow!.handleVoiceListening(msg),
        onVoiceTranscript: msg => flow!.handleVoiceTranscript(msg),
        onVoiceProcessing: msg => flow!.handleVoiceProcessing(msg),
        onVoiceMetrics: msg => flow!.handleVoiceMetrics(msg),
        onConfirmDraft: draft => flow!.handleConfirmDraft(draft),
        onServerError: error => flow!.handleServerError(error),
        onDisconnected: reason => flow!.handleDisconnected(reason),
        onAuthRejected: reason => flow!.handleAuthRejected(reason),
      },
    })
    flow = new TillFlowStore({
      sendCommand: command => client!.sendCommand(command),
      sendBinaryAudio: pcm => client!.sendBinaryAudio(pcm),
    })

    client.connect(session)
    await until(() => flow!.getState().screen === 'IDLE', 'authenticated IDLE')

    // 1) Simulated voice flow: "Twelve gram to at Alex"
    flow.setInputMode('voice_simulation')
    flow.setSimulationText('Twelve gram to at Alex')
    flow.handleTap()
    await until(() => flow!.getState().voice?.phase === 'listening', 'listening ACK')

    const simFrame = createSimulatedPcmFrame()
    expect(flow.sendVoiceAudioFrame(simFrame.pcm, { source: 'simulated' }).sentBytes).toBe(
      simFrame.pcm.byteLength,
    )

    flow.handleTap() // listen_stop
    await until(() => flow!.getState().screen === 'CONFIRM', 'voice confirm draft')
    expect(flow.getState().draft?.amount_nano).toBe('12000000000')
    expect(flow.getState().draft?.customer).toBe('alex')
    expect(flow.getState().draft?.simulation).toBe(true)

    // Existing explicit M2 confirmation creates persisted order
    flow.handleTap()
    await until(() => flow!.getState().screen === 'WAITING', 'confirmed voice order WAITING')
    const code = flow.getState().selectedOrderCode!
    await submitDemoTransaction(api, session.token, { code, amount_nano: '12000000000' })
    await until(() => flow!.getState().screen === 'PAID', 'voice order PAID')

    // Dismiss PAID celebration back to IDLE
    flow.handleTap()
    await until(() => flow!.getState().screen === 'IDLE', 'back to IDLE')

    // 2) Voice error (>20 GRAM) -> dismiss -> repeat valid utterance -> discard_draft
    flow.setSimulationText('25 gram to at Alex')
    flow.handleTap()
    await until(() => flow!.getState().voice?.phase === 'listening', 'listening ACK for invalid')
    flow.handleTap()
    await until(() => flow!.getState().screen === 'PROBLEM', 'voice error on >20 GRAM')
    expect(flow.getState().lensText).toContain('Voice error')

    flow.handleTap() // dismiss voice error
    await until(() => flow!.getState().screen === 'IDLE', 'recovered to IDLE')

    flow.setSimulationText('Three point five gram to at Alex')
    flow.handleTap()
    await until(() => flow!.getState().voice?.phase === 'listening', 'listening ACK for repeat')
    flow.handleTap()
    await until(() => flow!.getState().screen === 'CONFIRM', 'repeat confirm draft')
    expect(flow.getState().draft?.amount_nano).toBe('3500000000')

    flow.discardDraft()
    expect(flow.getState().screen).toBe('IDLE')
    expect(flow.getState().draft).toBeNull()
  })
})
