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
import { MerchantApp } from '../src/merchant-nav'
import { TillWsClient, type WebSocketLike } from '../src/ws-client'
import type { ClientCommandMessage, StoredSession } from '../src/types'
import { click, down, focusRow, open, up, type Harness } from './m7b-helpers'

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
  let merchantClient: TillWsClient | null = null
  let merchant: MerchantApp | null = null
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
    // M7C: the mock-only demo roster (refuses anything but the provisioned mock seller).
    const fixtures = spawnSync(python, ['-m', 'app.demo_fixtures', '--database', env.DATABASE_PATH],
      { cwd: backend, env, encoding: 'utf8' })
    if (fixtures.status !== 0 || !fixtures.stdout.includes('@merchant_vip_customer_dubai_2026')) {
      throw new Error('Mock demo roster fixtures failed')
    }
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
    merchantClient?.disconnect()
    merchant?.dispose()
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
    sockets.at(-1)!.close(4000, 'test reconnect')
    await until(() => flow!.getState().screen === 'OFFLINE', 'socket disconnect')
    await submitDemoTransaction(api, session.token, { code: second, amount_nano: '500000000' })
    await until(() => flow!.getState().screen === 'PAID' && flow!.getState().paidView?.order.code === second, 'offline settlement hydration')
    expect(flow.getState().paidView!.isCelebration).toBe(false)
    expect(flow.getState().snapshot!.today).toEqual({ count: 2, total_nano: '1000000000' })
  }, 20000)

  it('M7C: native navigation picks a non-default customer and a custom amount, confirms, pays, then pages history and reads detail', async () => {
    const sent: ClientCommandMessage[] = []
    merchantClient = new TillWsClient({
      wsUrl: api.replace('http:', 'ws:') + '/ws', reconnectBaseDelayMs: 1000,
      webSocketFactory: url => {
        const socket = new WebSocket(url)
        sockets.push(socket)
        return socket as unknown as WebSocketLike
      },
      callbacks: {
        onConnecting: () => merchant!.setConnecting(), onAuthenticating: () => merchant!.setAuthenticating(),
        onAuthenticatedSnapshot: (snapshot, first) => merchant!.applySnapshot(snapshot, first),
        onConfirmDraft: draft => merchant!.handleConfirmDraft(draft), onServerError: error => merchant!.handleServerError(error),
        onDisconnected: reason => merchant!.handleDisconnected(reason), onAuthRejected: reason => merchant!.handleAuthRejected(reason),
        onOrdersPage: page => merchant!.handleOrdersPage(page), onOrderDetail: detail => merchant!.handleOrderDetail(detail),
      },
    })
    merchant = new MerchantApp({
      sendCommand: command => {
        const ok = merchantClient!.sendCommand(command)
        if (ok) sent.push(command)
        return ok
      },
    })
    const app = merchant
    const h = { app } as Harness
    const screen = () => app.getState().merchantScreen
    merchantClient.connect(session)
    await until(() => screen() === 'HOME_DASHBOARD' && app.getState().flow.snapshot !== null, 'merchant home')
    const snap = app.getState().flow.snapshot!
    // M8 backend: voice proposes form values only (docs/57); the merchant client detects it at runtime.
    expect(snap.capabilities).toEqual(['prepare_params', 'customers', 'list_orders', 'get_order', 'voice_proposal', 'voice_navigate', 'assistant', 'merchants'])
    expect(snap.voice).toEqual({ live_configured: false, stack: 'offline', endpoint_ms: 1500, endpoint: { silence_ms: 1500, no_speech_ms: 6000, max_ms: 30000, mode: 'rms-adaptive' } })
    expect(snap.customers!.map(c => c.username)).toEqual(['alex', 'bob', 'maria_coffee_roasters', 'merchant_vip_customer_dubai_2026'])
    expect(JSON.stringify(snap.customers)).not.toContain('chat')

    open(h, 'new')
    open(h, 'customer')
    focusRow(h, 'customer:1002')
    click(h)
    open(h, 'amount')
    open(h, 'custom') // editing from 0.5 GRAM, coarse stage (M7D)
    click(h) // -> WHOLE
    up(h) // 1 GRAM
    click(h) // -> TENTHS
    for (let i = 0; i < 5; i += 1) up(h) // 1.5 GRAM
    click(h) // done: lock 1.5 GRAM
    click(h) // [Use 1.5 GRAM]
    expect(screen()).toBe('NEW_CHARGE_HUB')
    focusRow(h, 'prepare')
    click(h)
    expect(sent.at(-1)).toEqual({ type: 'prepare_charge', customer_id: 1002, amount_nano: '1500000000' })
    await until(() => screen() === 'CONFIRM_CHARGE', 'server-resolved confirm card')
    const card = app.getState().lensView
    expect(card.regions.primary).toBe('1.5 GRAM\n@maria_coffee_roasters')
    expect(card.focusedRowId).toBe('discard')
    down(h)
    click(h)
    await until(() => screen() === 'ACTIVE_ORDER_QUEUE', 'order created')
    const created = app.getState().flow.openOrders.find(o => o.code === app.getState().nav.queueCode)!
    expect([created.customer_id, created.customer, created.amount_nano]).toEqual([1002, 'maria_coffee_roasters', '1500000000'])
    expect(sent.filter(c => c.type === 'confirm')).toHaveLength(1)

    const log = await fetchDemoMessages(api, session.token)
    expect(log.messages.some(m => m.text.includes(created.code))).toBe(true)
    await submitDemoTransaction(api, session.token, { code: created.code, amount_nano: '1500000000' })
    await until(() => screen() === 'PAID_CELEBRATION', 'paid celebration')
    const paid = app.getState().flow.recentTerminalOrders.find(o => o.code === created.code)!
    expect([paid.status, paid.received_nano, paid.customer]).toEqual(['paid', '1500000000', 'maria_coffee_roasters'])
    expect(app.getState().flow.snapshot!.today).toEqual({ count: 3, total_nano: '2500000000' })

    // History paging (list_orders) across everything this database holds.
    focusRow(h, 'done')
    click(h)
    if (screen() !== 'HOME_DASHBOARD') open(h, 'home')
    open(h, 'history')
    focusRow(h, 'older')
    click(h)
    expect(sent.at(-1)).toEqual({ type: 'list_orders', limit: 20 })
    await until(() => app.getState().nav.history.loaded, 'orders_page')
    const paging = app.getState().nav.history
    expect(paging.nextBefore).toBeNull()
    expect(paging.orders.map(o => o.code)[0]).toBe(created.code) // newest first
    expect(paging.orders).toHaveLength(3)
    for (const o of paging.orders) expect(Object.keys(o)).not.toContain('telegram_chat_id')
    expect(app.getState().lensView.rowIds).not.toContain('older')

    // Detail with read-only provenance (get_order).
    focusRow(h, `order:${created.code}`)
    click(h)
    expect(sent.at(-1)).toEqual({ type: 'get_order', code: created.code })
    await until(() => app.getState().nav.detail?.audit === 'loaded', 'order_detail')
    expect(app.getState().nav.detail!.reconciliation).toEqual({ kind: 'standard' })
    expect(app.getState().nav.detail!.order.amount_nano).toBe('1500000000')
    open(h, 'page')
    expect(app.getState().lensView.regions.primary.split('\n')[0]).toBe('1.5 GRAM')
    expect(app.getState().lensView.budgetViolations).toEqual([])
    expect(sent.filter(c => c.type === 'confirm' || c.type === 'cancel')).toHaveLength(1)
  }, 20000)
})
