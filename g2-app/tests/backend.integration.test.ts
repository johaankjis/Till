/** Real localhost HTTP/WebSocket with mock Telegram/chain/SDK-independent lens state.
 * Opt in with TILL_RUN_INTEGRATION=1. Requires the repository's locked Python venv.
 * No credentials, external-service calls, browser, native simulator or hardware.
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { spawn, spawnSync, type ChildProcess } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { createServer } from 'node:net'
import { pairWithBackend, submitDemoTransaction, fetchDemoMessages } from '../src/api'
import { TillFlowStore } from '../src/flow-state'
import { TillWsClient, type WebSocketLike } from '../src/ws-client'
import type { StoredSession } from '../src/types'

const enabled = process.env.TILL_RUN_INTEGRATION === '1'
const delay = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))

async function until(predicate: () => boolean, label: string, timeout = 8000): Promise<void> {
  const deadline = Date.now() + timeout
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error(`Timed out: ${label}`)
    await delay(20)
  }
}

describe.skipIf(!enabled)('full G2 client over localhost backend WebSocket (external integrations MOCK)', () => {
  let dir: string, api: string, child: ChildProcess, session: StoredSession
  let client: TillWsClient | null = null
  let flow: TillFlowStore | null = null
  const sockets: WebSocket[] = []

  beforeAll(async () => {
    dir = mkdtempSync(join(tmpdir(), 'till-network-e2e-'))
    const backend = resolve(import.meta.dirname, '../../backend')
    const python = join(backend, '.venv/bin/python')
    const portServer = createServer()
    await new Promise<void>(resolve => portServer.listen(0, '127.0.0.1', resolve))
    const address = portServer.address()
    if (!address || typeof address === 'string') throw new Error('No local port')
    const port = address.port
    await new Promise<void>((resolve, reject) => portServer.close(error => error ? reject(error) : resolve()))
    api = `http://127.0.0.1:${port}`
    const env = {
      PATH: process.env.PATH ?? '', PYTHONPATH: backend,
      DATABASE_PATH: join(dir, 'demo.db'), TILL_MODE: 'mock', TON_NETWORK: 'testnet', PUBLIC_BASE_URL: api,
    }
    // Explicit local administration creates protocol credentials; no existing key/env is read.
    const provision = spawnSync(python, ['-c', [
      'import os', 'from app.orders import OrderEngine', 'from app.provision import provision_mock', 'from app.auth import Auth',
      'with OrderEngine(os.environ["DATABASE_PATH"]) as engine:', ' provision_mock(engine)', ' print(Auth(engine).issue_pairing_code())',
    ].join('\n')], { cwd: backend, env, encoding: 'utf8' })
    if (provision.status !== 0) throw new Error('Local fixture provisioning failed')
    const code = provision.stdout.trim()
    child = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(port), '--no-access-log', '--log-level', 'warning'],
      { cwd: backend, env, stdio: 'ignore' })
    let ready = false
    const deadline = Date.now() + 8000
    while (!ready && Date.now() < deadline) {
      try { ready = (await fetch(`${api}/health`)).ok } catch { /* bounded startup */ }
      if (!ready) await delay(40)
    }
    if (!ready) throw new Error('Local backend did not start')
    session = await pairWithBackend(api, code)
  }, 15000)

  afterAll(async () => {
    client?.disconnect()
    flow?.dispose()
    for (const socket of sockets) { try { socket.close() } catch { /* already closed */ } }
    if (child && child.exitCode === null) {
      child.kill('SIGTERM')
      await until(() => child.exitCode !== null || child.signalCode !== null, 'server shutdown', 5000)
    }
    if (dir) rmSync(dir, { recursive: true, force: true })
  })

  it('confirms one order, delivers partial/top-up PAID to lens state and hydrates offline settlement', async () => {
    const rendered: string[] = []
    client = new TillWsClient({
      wsUrl: api.replace('http:', 'ws:') + '/ws', reconnectBaseDelayMs: 1000,
      webSocketFactory: url => {
        const socket = new WebSocket(url)
        sockets.push(socket)
        return socket as unknown as WebSocketLike
      },
      callbacks: {
        onConnecting: () => flow!.setConnecting(), onAuthenticating: () => flow!.setAuthenticating(),
        onAuthenticatedSnapshot: (snapshot, first) => flow!.applySnapshot(snapshot, first),
        onConfirmDraft: draft => flow!.handleConfirmDraft(draft), onServerError: error => flow!.handleServerError(error),
        onDisconnected: reason => flow!.handleDisconnected(reason), onAuthRejected: reason => flow!.handleAuthRejected(reason),
      },
    })
    flow = new TillFlowStore({ sendCommand: command => client!.sendCommand(command), onChange: state => rendered.push(state.lensText) })
    client.connect(session)
    await until(() => flow!.getState().screen === 'IDLE', 'authenticated IDLE')
    flow.handleTap()
    await until(() => flow!.getState().screen === 'CONFIRM', 'hardcoded draft')
    const draft = flow.getState().draft!
    flow.handleTap()
    flow.handleTap() // one-shot in-flight guard, same draft id
    await until(() => flow!.getState().screen === 'WAITING', 'one confirmed order')
    const code = flow.getState().selectedOrderCode!
    client.sendCommand({ type: 'confirm', draft_id: draft.draft_id }) // server idempotence too
    await delay(80)
    expect(flow.getState().openOrders).toHaveLength(1)
    const log = await fetchDemoMessages(api, session.token)
    expect(log.simulation).toBe(true)
    expect(log.messages).toHaveLength(1)
    expect(log.messages[0].text).toContain(code)
    const pay = await (await fetch(`${api}/pay/${code}`)).text()
    expect(pay).toContain('amount=500000000')
    await submitDemoTransaction(api, session.token, { code, amount_nano: '200000000' })
    await until(() => flow!.getState().openOrders[0]?.remaining_nano === '300000000', 'partial payment')
    expect(flow.getState().screen).toBe('PROBLEM')
    await submitDemoTransaction(api, session.token, { code, amount_nano: '300000000' })
    await until(() => flow!.getState().screen === 'PAID', 'PAID delivered over WebSocket')
    expect(rendered.some(text => text.includes('PAID'))).toBe(true)
    expect(flow.getState().snapshot!.today).toEqual({ count: 1, total_nano: '500000000' })

    flow.handleTap() // dismiss result, begin a second sale
    flow.handleTap()
    await until(() => flow!.getState().screen === 'CONFIRM', 'second draft')
    flow.handleTap()
    await until(() => flow!.getState().screen === 'WAITING', 'second confirmed sale')
    const second = flow.getState().selectedOrderCode!
    expect(second).not.toBe(code)
    sockets.at(-1)!.close(1012, 'test reconnect')
    await until(() => flow!.getState().screen === 'OFFLINE', 'socket disconnect')
    await submitDemoTransaction(api, session.token, { code: second, amount_nano: '500000000' })
    await until(() => flow!.getState().screen === 'PAID' && flow!.getState().paidView?.order.code === second, 'offline settlement hydration')
    expect(flow.getState().paidView!.isCelebration).toBe(false)
    expect(flow.getState().snapshot!.today).toEqual({ count: 2, total_nano: '1000000000' })
  }, 20000)
})
