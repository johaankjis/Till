/** M9 (docs/72 §11): two (three) synthetic merchants over a REAL localhost backend.
 * Opt in with TILL_RUN_INTEGRATION=1. Requires the repository's locked Python venv.
 * Mock Telegram/chain, offline simulated voice; no credentials, network or hardware.
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { spawn, spawnSync, type ChildProcess } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { createServer } from 'node:net'
import { pairWithBackend, submitDemoTransaction, fetchDemoMessages } from '../src/api'
import {
  fetchMerchantMe, issueMerchantPairingCode, logoutSession, MerchantApiError, registerMerchant,
} from '../src/merchant-api'
import { createSimulatedPcmFrame } from '../src/voice-audio'

const enabled = process.env.TILL_RUN_INTEGRATION === '1'
const delay = (ms: number) => new Promise(r => setTimeout(r, ms))

type Frame = Record<string, any>

class Wire {
  frames: Frame[] = []
  closeCode: number | null = null
  socket: WebSocket
  constructor(url: string) {
    this.socket = new WebSocket(url)
    this.socket.binaryType = 'arraybuffer'
    this.socket.addEventListener('message', ev => {
      if (typeof ev.data === 'string') this.frames.push(JSON.parse(ev.data))
    })
    this.socket.addEventListener('close', ev => { this.closeCode = ev.code })
  }
  async open(token: string): Promise<Frame> {
    await until(() => this.socket.readyState === WebSocket.OPEN || this.closeCode !== null, 'socket open')
    this.send({ type: 'authenticate', token })
    return this.next(f => f.type === 'snapshot' || f.today !== undefined, 'snapshot')
  }
  send(frame: Frame): void { this.socket.send(JSON.stringify(frame)) }
  async next(pred: (f: Frame) => boolean, label: string, from = 0): Promise<Frame> {
    let found: Frame | undefined
    await until(() => (found = this.frames.slice(from).find(pred)) !== undefined, label)
    return found!
  }
  mark(): number { return this.frames.length }
}

async function until(predicate: () => boolean, label: string, timeout = 8000): Promise<void> {
  const deadline = Date.now() + timeout
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error(`Timed out: ${label}`)
    await delay(20)
  }
}

describe.skipIf(!enabled)('M9 multi-merchant over a real localhost backend (MOCK integrations)', () => {
  let dir: string, api: string, wsUrl: string, child: ChildProcess, python: string, backend: string
  let env: Record<string, string>
  const wires: Wire[] = []
  const wire = (): Wire => { const w = new Wire(wsUrl); wires.push(w); return w }

  beforeAll(async () => {
    dir = mkdtempSync(join(tmpdir(), 'till-m9-e2e-'))
    backend = resolve(import.meta.dirname, '../../backend')
    python = join(backend, '.venv/bin/python')
    const portServer = createServer()
    await new Promise<void>(r => portServer.listen(0, '127.0.0.1', r))
    const address = portServer.address()
    if (!address || typeof address === 'string') throw new Error('No local port')
    const port = address.port
    await new Promise<void>((r, j) => portServer.close(e => e ? j(e) : r()))
    api = `http://127.0.0.1:${port}`
    wsUrl = api.replace('http:', 'ws:') + '/ws'
    env = { PATH: process.env.PATH ?? '', PYTHONPATH: backend, DATABASE_PATH: join(dir, 'demo.db'),
      TILL_MODE: 'mock', TON_NETWORK: 'testnet', PUBLIC_BASE_URL: api }
    const run = (args: string[]) => {
      const r = spawnSync(python, args, { cwd: backend, env, encoding: 'utf8' })
      if (r.status !== 0) throw new Error(`fixture step failed: ${args.join(' ')}: ${r.stderr}`)
      return r.stdout
    }
    run(['-c', 'import os\nfrom app.orders import OrderEngine\nfrom app.provision import provision_mock\n'
      + 'with OrderEngine(os.environ["DATABASE_PATH"]) as e:\n provision_mock(e)'])
    run(['-m', 'app.demo_fixtures', '--database', env.DATABASE_PATH])
    run(['-m', 'app.demo_fixtures', '--database', env.DATABASE_PATH, '--two-merchants',
      '--key-file', join(dir, 'merchant2.key')])
    child = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(port),
      '--no-access-log', '--log-level', 'warning'], { cwd: backend, env, stdio: 'ignore' })
    let ready = false
    const deadline = Date.now() + 10000
    while (!ready && Date.now() < deadline) {
      try { ready = (await fetch(`${api}/health`)).ok } catch { /* bounded startup */ }
      if (!ready) await delay(40)
    }
    if (!ready) throw new Error('Local backend did not start')
  }, 30000)

  afterAll(async () => {
    for (const w of wires) { try { w.socket.close() } catch { /* closed */ } }
    if (child && child.exitCode === null) {
      child.kill('SIGTERM')
      await until(() => child.exitCode !== null || child.signalCode !== null, 'server shutdown', 5000)
    }
    if (dir) rmSync(dir, { recursive: true, force: true })
  })

  function cliPairCode(merchant: number): string {
    const r = spawnSync(python, ['-m', 'app.cli', 'pair', '--merchant', String(merchant), '--database', env.DATABASE_PATH],
      { cwd: backend, env, encoding: 'utf8' })
    const code = r.stdout.match(/\b(\d{6})\b/)?.[1]
    if (r.status !== 0 || !code) throw new Error('CLI pairing code failed')
    return code
  }

  async function charge(w: Wire, customerId: number, amountNano: string): Promise<string> {
    const at = w.mark()
    w.send({ type: 'prepare_charge', customer_id: customerId, amount_nano: amountNano })
    const confirm = await w.next(f => f.type === 'confirm', 'confirm card', at)
    const at2 = w.mark()
    w.send({ type: 'confirm', draft_id: confirm.draft_id })
    const snap = await w.next(f => Array.isArray(f.open_orders)
      && f.open_orders.some((o: Frame) => o.amount_nano === amountNano && o.customer_id === customerId), 'order created', at2)
    return snap.open_orders.find((o: Frame) => o.amount_nano === amountNano && o.customer_id === customerId).code
  }

  async function ask(w: Wire, said: string, customerId: number | null = null): Promise<Frame> {
    const at = w.mark()
    w.send({ type: 'listen_start', simulation: true, simulation_text: said, assistant: true,
      context: { customer_id: customerId, amount_nano: customerId === null ? null : '3000000000' } })
    await w.next(f => f.type === 'listening', `listening for ${said}`, at)
    w.socket.send(createSimulatedPcmFrame().pcm)
    w.send({ type: 'listen_stop' })
    return w.next(f => ['assistant_answer', 'assistant_clarify', 'voice_proposal', 'voice_error', 'error'].includes(f.type),
      `answer for ${said}`, at)
  }

  it('registers, pairs, isolates, routes payments per merchant and denies cross-merchant access', async () => {
    // Merchant 1: migrated/provisioned legacy merchant, paired by the local CLI.
    const s1 = await pairWithBackend(api, cliPairCode(1))
    expect(s1.merchant?.id).toBe(1)
    // Merchant 2: fixture merchant; the key comes from its 0600 key file, pairing via the console API.
    const key2 = readFileSync(join(dir, 'merchant2.key'), 'utf8').trim()
    const me2 = await fetchMerchantMe(api, key2)
    expect(me2.display_name).toBe('Noor Bakery (SIMULATION)')
    expect(me2.timezone).toBe('Europe/London')
    const s2 = await pairWithBackend(api, (await issueMerchantPairingCode(api, key2)).pairing_code)
    expect(s2.merchant?.id).toBe(me2.id)
    // Merchant 3: registered through the frontend registration client.
    const reg = await registerMerchant(api, { display_name: 'Kite Cafe (SIMULATION)',
      wallet_address: '0:' + '3'.repeat(64), timezone: 'Asia/Tokyo' })
    expect(reg.merchant_key.startsWith('till_mk_')).toBe(true)
    const s3 = await pairWithBackend(api, (await issueMerchantPairingCode(api, reg.merchant_key)).pairing_code)
    expect(s3.merchant?.id).toBe(reg.merchant.id)
    // Key material and duplicate wallets are refused by the backend too.
    await expect(registerMerchant(api, { display_name: 'Dup', wallet_address: '0:' + '3'.repeat(64), timezone: 'UTC' }))
      .rejects.toMatchObject({ code: 'wallet_in_use' })

    const w1 = wire(), w2 = wire(), w3 = wire()
    const [snap1, snap2, snap3] = await Promise.all([w1.open(s1.token), w2.open(s2.token), w3.open(s3.token)])
    expect(snap1.merchant.id).toBe(1)
    expect(snap2.merchant).toMatchObject({ id: me2.id, timezone: 'Europe/London' })
    expect(snap3.merchant.id).toBe(reg.merchant.id)
    expect(snap1.capabilities).toContain('merchants')
    const names = (s: Frame) => s.customers.map((c: Frame) => c.username).sort()
    expect(names(snap1)).toContain('bob')
    expect(names(snap2)).toEqual(['alex', 'lina_k', 'maria_santos'])
    expect(names(snap3)).toEqual([])
    expect(names(snap1)).not.toContain('lina_k')

    // The same customer (@alex, 1001) is charged by both merchants.
    const code1 = await charge(w1, 1001, '3000000000')
    const code2 = await charge(w2, 1001, '7000000000')
    // Cross-merchant: merchant 2 cannot see, pay or cancel merchant 1's order; a foreign customer is refused.
    let at = w2.mark()
    w2.send({ type: 'get_order', code: code1 })
    expect((await w2.next(f => f.type === 'error', 'foreign detail refused', at)).message).toMatch(/Unknown order/)
    at = w2.mark()
    w2.send({ type: 'prepare_charge', customer_id: 1003, amount_nano: '1000000000' }) // bob: merchant 1 only
    expect((await w2.next(f => f.type === 'error', 'foreign customer refused', at)).message).toMatch(/Invalid customer/)
    await expect(submitDemoTransaction(api, s2.token, { code: code1, amount_nano: '3000000000' })).rejects.toBeTruthy()
    at = w3.mark()
    w3.send({ type: 'cancel', code: code2 })
    await w3.next(f => f.type === 'error', 'foreign cancel refused', at)

    // Mock payments reconcile to the right merchant.
    await submitDemoTransaction(api, s1.token, { code: code1, amount_nano: '3000000000' })
    await submitDemoTransaction(api, s2.token, { code: code2, amount_nano: '7000000000' })
    await w1.next(f => f.today?.total_nano === '3000000000', 'merchant 1 paid total')
    await w2.next(f => f.today?.total_nano === '7000000000', 'merchant 2 paid total')
    // Mock Telegram log is merchant-scoped.
    const log1 = await fetchDemoMessages(api, s1.token), log2 = await fetchDemoMessages(api, s2.token)
    expect(log1.messages.some(m => m.text.includes(code1))).toBe(true)
    expect(log1.messages.some(m => m.text.includes(code2))).toBe(false)
    expect(log2.messages.some(m => m.text.includes(code1))).toBe(false)

    // Ask Till answers from each merchant's own ledger.
    const t1 = await ask(w1, 'How much did I make today?')
    const t2 = await ask(w2, 'How much did I make today?')
    const t3 = await ask(w3, 'How much did I make today?')
    expect([t1.type, t1.query]).toEqual(['assistant_answer', 'TODAY_SALES'])
    expect(t1.lines.join(' ')).toContain('3 GRAM')
    expect(t2.lines.join(' ')).toContain('7 GRAM')
    expect(t3.lines.join(' ')).toContain('0 GRAM')
    // S-1 over the wire, with @alex shown: an explicit unknown name never inherits @alex.
    for (const said of ['Carol, five grams', 'five grams Carol', 'charge customer carol five grams']) {
      const reply = await ask(w1, said, 1001)
      expect(reply.type, said).toBe('assistant_clarify')
      expect(reply.candidates.map((c: Frame) => c.customer_id), said).not.toContain(1001)
    }
    const carol = await ask(w1, 'charge carol five grams', 1001)
    expect([carol.reason, carol.heard, carol.amount_nano]).toEqual(['UNKNOWN_CUSTOMER', 'Carol', '5000000000'])
    // A pure correction still merges (amount-only proposal; the client keeps @alex).
    const fix = await ask(w1, 'Actually, make that five', 1001)
    expect(fix.type).toBe('voice_proposal')
    // Merchant 2's roster is not merchant 1's: bob is unknown there even though merchant 1 has him.
    const bob2 = await ask(w2, 'charge bob two grams')
    expect(bob2.type).toBe('assistant_clarify')

    // Denials: merchant key on /ws, session on the console, logged-out session.
    const bad = wire()
    await until(() => bad.socket.readyState === WebSocket.OPEN, 'bad socket open')
    bad.send({ type: 'authenticate', token: reg.merchant_key })
    await until(() => bad.closeCode !== null, 'merchant key refused on /ws')
    expect(bad.closeCode).toBe(4401)
    await expect(fetchMerchantMe(api, s3.token)).rejects.toBeInstanceOf(MerchantApiError)
    const noAuth = await fetch(`${api}/seller/today`)
    expect(noAuth.status).toBe(401)
    await logoutSession(api, s3.token)
    expect((await fetch(`${api}/seller/today`, { headers: { Authorization: `Bearer ${s3.token}` } })).status).toBe(401)
    // Merchant 1 is unaffected by merchant 3's logout.
    expect((await fetch(`${api}/seller/today`, { headers: { Authorization: `Bearer ${s1.token}` } })).status).toBe(200)
  }, 60000)
})
