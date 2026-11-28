/**
 * M10 phase 2 lens motion (docs/77 §5.9.3; M5C rules in docs/29). Drives the REAL MerchantApp
 * (and, for delivery identity, the real SDK bridge over the labelled mock transport) and checks:
 * - the three finite sequences (confirm card, request sent, paid): frame tables and timings;
 * - <= 2 extra decorative updates within 300 ms, then nothing (no timer left behind);
 * - complete financial data in the first frame, identical to the Animations-off frame;
 * - cancellation on navigation, replacement, disconnect/reconnect, preference off, reduced
 *   motion, exit, dispose and session reset;
 * - Animations off (default) and reduced motion on: every frame identical to static;
 * - rows, focus and commands identical with motion on and off; delivery identity independent
 *   of decoration (a Tap after an accent confirms exactly the delivered proposal);
 * - budgets: an accent that does not fit 28 characters is skipped (no update).
 * `TILL_DUMP_MOTION=1` prints the frame tables reproduced in docs/79 (Phase 2).
 */
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import type { MerchantAppOptions, MerchantAppState } from '../src/merchant-nav'
import { MERCHANT_MOTION_STEPS_MS, accentHeroLine } from '../src/merchant-lens'
import type { MockNativeTransport } from '../src/mock-transport'
import type { SnapshotMessage } from '../src/types'
import {
  HANDLE_32,
  OPEN_CODE,
  PAID_CODE,
  T0,
  boot,
  click,
  confirmFrame,
  createHarness,
  down,
  focusOf,
  iso,
  open,
  order,
  paidOrder,
  screenOf,
  standardSnapshot,
  up,
  type Harness,
} from './m7b-helpers'

interface Frame {
  readonly t: number
  readonly status: string
  readonly primary: string
  readonly footer: string
  readonly screen: string
  readonly focus: string | null
  readonly rows: string
  readonly identity: string | null
  readonly transition: string
}

interface Rec {
  readonly h: Harness
  readonly log: Frame[]
  /** Consecutive-distinct lens texts from `since` (what the bridge would actually write). */
  updatesSince(since: number): Frame[]
  /** The same, from a log index taken with `mark()` (frames emitted at one instant are ordered). */
  updatesFrom(index: number): Frame[]
  mark(): number
  pendingTimers(): number
}

function recorder(options: Partial<MerchantAppOptions> = {}): Rec {
  const log: Frame[] = []
  const holder: { h?: Harness } = {}
  const h = createHarness({
    ...options,
    onChange: (state: MerchantAppState) => {
      const v = state.lensView
      log.push({
        t: holder.h ? holder.h.clock.nowMs - T0 : 0,
        status: v.regions.status,
        primary: v.regions.primary,
        footer: v.regions.footer,
        screen: v.merchantScreen,
        focus: v.focusedRowId,
        rows: v.rowIds.join(','),
        identity: v.confirmDeliveryIdentity,
        transition: v.motion.transition,
      })
    },
  })
  holder.h = h
  const text = (f: Frame): string => `${f.status}\n${f.primary}\n${f.footer}`
  const distinct = (prev: Frame | undefined, frames: Frame[]): Frame[] => {
    const out: Frame[] = []
    let last = prev ? text(prev) : null
    for (const f of frames) {
      if (text(f) !== last) out.push(f)
      last = text(f)
    }
    return out
  }
  return {
    h,
    log,
    mark: () => log.length,
    updatesFrom: (index: number) => distinct(log[index - 1], log.slice(index)),
    updatesSince(since: number): Frame[] {
      const before = log.filter(f => f.t < since).at(-1)
      const out: Frame[] = []
      let last = before ? text(before) : null
      for (const f of log.filter(x => x.t >= since)) {
        if (text(f) !== last) out.push(f)
        last = text(f)
      }
      return out
    },
    pendingTimers(): number {
      return (h.clock as unknown as { timers: unknown[] }).timers.length
    },
  }
}

const ON: Partial<MerchantAppOptions> = { animationsEnabled: true }
const t = (r: Rec): number => r.h.clock.nowMs - T0
const lens = (r: Rec) => r.h.app.getState().lensView

/** Home -> hub -> Prepare -> server draft: the confirm card (Discard focused). Returns the log mark. */
function toConfirm(r: Rec, draftId = 'd-1', overrides: Parameters<typeof confirmFrame>[1] = {}): number {
  boot(r.h)
  open(r.h, 'new')
  click(r.h) // [Prepare Draft ->]
  const mark = r.mark()
  r.h.app.handleConfirmDraft(confirmFrame(draftId, overrides))
  return mark
}

/** The created order arrives after Send: the queue on the new order. */
const CREATED = 'TILL-CREATED00001'
function created(extra: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return standardSnapshot({ open_orders: [order(CREATED, { created_at: iso(T0 + 1) }), order(OPEN_CODE)], ...extra })
}

function paidSnapshot(code = OPEN_CODE, overrides: Parameters<typeof paidOrder>[1] = {}): SnapshotMessage {
  return standardSnapshot({
    today: { count: 2, total_nano: '1000000000' },
    open_orders: [],
    recent_terminal_orders: [
      paidOrder(code, { paid_at: iso(T0), terminal_at: iso(T0), created_at: iso(T0 - 20_000), ...overrides }),
      paidOrder(PAID_CODE),
    ],
  })
}

function frameTable(title: string, frames: readonly Frame[]): string {
  const rows = frames.map(f =>
    [`t=${String(f.t).padStart(3)}ms`, f.status, ...f.primary.split('\n'), ...f.footer.split('\n')].join(' | '),
  )
  return [`# ${title}`, ...rows].join('\n')
}

const dumps: string[] = []

describe('M10 motion: the three finite sequences (Animations on)', () => {
  it('confirm card: complete static card at t=0, hero accent at 150 ms, static again at 300 ms', () => {
    const r = recorder(ON)
    const m0 = toConfirm(r)
    const t0 = t(r)
    const first = lens(r)
    expect(first.merchantScreen).toBe('CONFIRM_CHARGE')
    expect(first.regions.primary).toBe('0.5 GRAM\n@alex') // complete financial data, first frame
    expect(first.focusedRowId).toBe('discard')
    r.h.clock.advance(1000)
    const frames = r.updatesFrom(m0)
    expect(frames.map(f => [f.t - t0, f.primary])).toEqual([
      [0, '0.5 GRAM\n@alex'],
      [150, '> 0.5 GRAM <\n@alex'],
      [300, '0.5 GRAM\n@alex'],
    ])
    // Only the hero line ever changes; status, footer, rows and focus are untouched.
    for (const f of frames) {
      expect(f.status).toBe('CONFIRM | GRAM ON SIM')
      expect(f.footer).toBe('1/2 > [Discard]\nDown: [Send Request]')
      expect(f.focus).toBe('discard')
      expect(f.rows).toBe('discard,send')
    }
    expect(frames[1].transition).toBe('idle_to_confirm')
    expect(r.pendingTimers()).toBe(0)
    dumps.push(frameTable('confirm_card (CONFIRM_CHARGE, 0.5 GRAM @alex)', frames))
  })

  it('request sent: the new order at t=0, DUE accent at 150 ms, static at 300 ms', () => {
    const r = recorder(ON)
    toConfirm(r)
    r.h.clock.advance(1000)
    down(r.h)
    click(r.h) // [Send Request]
    expect(r.h.sent.filter(c => c.type === 'confirm')).toEqual([{ type: 'confirm', draft_id: 'd-1' }])
    r.h.clock.advance(200)
    const t0 = t(r)
    const m0 = r.mark()
    r.h.app.applySnapshot(created(), false)
    expect(screenOf(r.h)).toBe('ACTIVE_ORDER_QUEUE')
    expect(r.h.app.getState().nav.queueCode).toBe(CREATED)
    r.h.clock.advance(1000)
    const frames = r.updatesFrom(m0)
    expect(frames.map(f => [f.t - t0, f.primary])).toEqual([
      [0, 'DUE 0.5 GRAM\n@alex'],
      [150, '> DUE 0.5 GRAM <\n@alex'],
      [300, 'DUE 0.5 GRAM\n@alex'],
    ])
    expect(frames[0].status).toMatch(/^WAITING 1\/2 \| \.\.\.D00001 \d+:\d\d$/)
    expect(frames[1].transition).toBe('confirm_to_waiting')
    expect(r.pendingTimers()).toBe(0)
    dumps.push(frameTable('request_sent (ACTIVE_ORDER_QUEUE, new order)', frames))
  })

  it('paid: [OK] PAID complete at t=0, * accent at 150 ms, static at 300 ms; the 4 s return is unchanged', () => {
    const r = recorder(ON)
    boot(r.h)
    open(r.h, 'queue')
    r.h.clock.advance(500)
    const t0 = t(r)
    r.h.app.applySnapshot(paidSnapshot(), false)
    expect(screenOf(r.h)).toBe('PAID_CELEBRATION')
    r.h.clock.advance(1000)
    const frames = r.updatesSince(t0)
    expect(frames.map(f => [f.t - t0, f.status, f.primary])).toEqual([
      [0, '[OK] PAID | ...2M6R8X | SIM', 'PAID 0.5 GRAM\n@alex'],
      [150, '[OK] PAID | ...2M6R8X | SIM', '* PAID 0.5 GRAM *\n@alex'],
      [300, '[OK] PAID | ...2M6R8X | SIM', 'PAID 0.5 GRAM\n@alex'],
    ])
    expect(frames[1].transition).toBe('waiting_to_paid')
    r.h.clock.advance(3000)
    expect(screenOf(r.h)).toBe('HOME_DASHBOARD') // docs48 6D: 4 s, empty queue
    dumps.push(frameTable('paid (PAID_CELEBRATION, 0.5 GRAM @alex)', frames.concat(r.updatesSince(t0 + 1000))))
  })

  it('prints the docs/79 motion frame tables with TILL_DUMP_MOTION=1', () => {
    if (process.env.TILL_DUMP_MOTION === '1') process.stdout.write(`\n${dumps.join('\n\n')}\n`)
    expect(dumps.length).toBe(3)
  })
})

describe('M10 motion: M5C rules', () => {
  it('finite: at most 2 extra updates, none after 300 ms, no timer left (each sequence)', () => {
    const runs: Array<(r: Rec) => void> = [
      r => toConfirm(r),
      r => {
        toConfirm(r)
        r.h.clock.advance(1000)
        down(r.h)
        click(r.h)
        r.h.app.applySnapshot(created(), false)
      },
      r => {
        boot(r.h)
        open(r.h, 'queue')
        r.h.app.applySnapshot(paidSnapshot(), false)
      },
    ]
    for (const run of runs) {
      const r = recorder(ON)
      run(r)
      const t0 = t(r)
      r.h.clock.advance(MERCHANT_MOTION_STEPS_MS[1])
      const extra = r.updatesSince(t0 + 1)
      expect(extra.length).toBeLessThanOrEqual(2)
      for (const f of extra) expect(f.t - t0).toBeLessThanOrEqual(300)
      const before = r.log.length
      // Long after: no more decorative frames (only the paid screen's own 4 s return may emit).
      r.h.clock.advance(3500)
      expect(r.log.slice(before).filter(f => f.transition !== 'none')).toEqual([])
      expect(MERCHANT_MOTION_STEPS_MS).toEqual([150, 300])
    }
  })

  it('Animations off (default) and reduced motion: every frame identical to static, no motion timer', () => {
    const script = (r: Rec): void => {
      toConfirm(r)
      r.h.clock.advance(400)
      down(r.h)
      click(r.h)
      r.h.clock.advance(400)
      r.h.app.applySnapshot(created(), false)
      r.h.clock.advance(400)
      r.h.app.applySnapshot(paidSnapshot(CREATED), false)
      r.h.clock.advance(400)
    }
    const off = recorder()
    const reduced = recorder({ animationsEnabled: true, reducedMotion: true })
    const on = recorder(ON)
    script(off)
    script(reduced)
    script(on)
    const strip = (r: Rec) => r.updatesSince(0).map(f => ({ ...f, t: 0 }))
    expect(strip(reduced)).toEqual(strip(off))
    for (const f of off.log) expect(f.transition).toBe('none')
    for (const f of off.log) expect(f.primary.startsWith('> ') || f.primary.startsWith('* ')).toBe(false)
    // With motion on, removing the accent frames leaves exactly the static sequence.
    const decor = (f: Frame) => /^(> .* <|\* .* \*)$/.test(f.primary.split('\n')[0])
    const onStatic = on.updatesSince(0).filter(f => !decor(f))
    const dedup = (fs: Frame[]) =>
      fs.filter((f, i) => i === 0 || `${f.status}${f.primary}${f.footer}` !== `${fs[i - 1].status}${fs[i - 1].primary}${fs[i - 1].footer}`)
    expect(dedup(onStatic).map(f => ({ ...f, t: 0, transition: 'none' }))).toEqual(
      strip(off).map(f => ({ ...f, transition: 'none' })),
    )
    // Same commands, same final screen and focus.
    expect(on.h.sent).toEqual(off.h.sent)
    expect(reduced.h.sent).toEqual(off.h.sent)
    expect(screenOf(on.h)).toBe(screenOf(off.h))
    expect(focusOf(on.h)).toBe(focusOf(off.h))
  })

  it('first frame: complete financial data, identical to the Animations-off frame (all three)', () => {
    const states: Array<(r: Rec) => void> = [
      r => toConfirm(r, 'd-x', { amount_nano: '19999999999', customer: HANDLE_32 }),
      r => {
        toConfirm(r)
        r.h.clock.advance(1000)
        down(r.h)
        click(r.h)
        r.h.app.applySnapshot(created(), false)
      },
      r => {
        boot(r.h)
        open(r.h, 'queue')
        r.h.app.applySnapshot(paidSnapshot(OPEN_CODE, { amount_nano: '19999999999', received_nano: '20499999999', extra_nano: '500000000', customer: HANDLE_32 }), false)
      },
    ]
    for (const run of states) {
      const on = recorder(ON)
      const off = recorder()
      run(on)
      run(off)
      expect(lens(on).regions).toEqual(lens(off).regions)
      expect(lens(on).budgetViolations).toEqual([])
    }
    const paid = recorder(ON)
    states[2](paid)
    expect(lens(paid).regions.primary).toBe('PAID 19.999999999 +0.5 EXTRA\n@merchant_vip_customer_dubai_2026')
  })

  it('an accent that does not fit 28 characters is skipped: zero extra updates', () => {
    expect(accentHeroLine('paid', 'PAID 19.999999999 +0.5 EXTRA')).toBeNull()
    expect(accentHeroLine('confirm_card', '19.999999999 GRAM')).toBe('> 19.999999999 GRAM <')
    expect(accentHeroLine('request_sent', 'DUE 10 OF 19.999999999 GRAM')).toBeNull()
    const r = recorder(ON)
    boot(r.h)
    open(r.h, 'queue')
    r.h.app.applySnapshot(
      paidSnapshot(OPEN_CODE, { amount_nano: '19999999999', received_nano: '20499999999', extra_nano: '500000000' }),
      false,
    )
    const t0 = t(r)
    r.h.clock.advance(1000)
    expect(r.updatesSince(t0 + 1)).toEqual([])
    expect(r.pendingTimers()).toBeGreaterThan(0) // only the 4 s celebration return
    r.h.clock.advance(4000)
    expect(r.pendingTimers()).toBe(0)
  })
})

describe('M10 motion: cancellation', () => {
  const accentShowing = (r: Rec): boolean => /^(> .* <|\* .* \*)$/.test(lens(r).regions.primary.split('\n')[0])

  it('navigation: Click during the paid accent goes Home at once; no later decorative frame', () => {
    const r = recorder(ON)
    boot(r.h)
    open(r.h, 'queue')
    r.h.app.applySnapshot(paidSnapshot(), false)
    r.h.clock.advance(160)
    expect(accentShowing(r)).toBe(true)
    const t1 = t(r)
    click(r.h) // [< Home]
    expect(screenOf(r.h)).toBe('HOME_DASHBOARD')
    r.h.clock.advance(1000)
    expect(r.log.filter(f => f.t >= t1 && f.transition !== 'none')).toEqual([])
    expect(r.updatesSince(t1 + 1)).toEqual([])
  })

  it('input wins: Down during the confirm accent moves focus to Send on a static frame; the 300 ms step never fires', () => {
    const r = recorder(ON)
    toConfirm(r)
    r.h.clock.advance(150)
    expect(accentShowing(r)).toBe(true)
    const identityAccent = lens(r).confirmDeliveryIdentity
    down(r.h)
    expect(focusOf(r.h)).toBe('send')
    expect(lens(r).regions.primary).toBe('0.5 GRAM\n@alex')
    expect(identityAccent).not.toBe(lens(r).confirmDeliveryIdentity) // focus changed, not decoration
    const t1 = t(r)
    r.h.clock.advance(1000)
    expect(r.updatesSince(t1 + 1)).toEqual([])
    click(r.h)
    expect(r.h.sent.filter(c => c.type === 'confirm')).toEqual([{ type: 'confirm', draft_id: 'd-1' }])
  })

  it('Click on [Discard] during the accent discards exactly as without motion (never confirms)', () => {
    for (const options of [ON, {}]) {
      const r = recorder(options)
      toConfirm(r)
      r.h.clock.advance(150)
      click(r.h)
      expect(screenOf(r.h)).toBe('NEW_CHARGE_HUB')
      expect(r.h.sent.map(c => c.type)).toEqual(['prepare_charge', 'discard_draft'])
    }
  })

  it('replacement: a new draft restarts the sequence; the old generation never writes', () => {
    const r = recorder(ON)
    toConfirm(r, 'd-old')
    r.h.clock.advance(100)
    click(r.h) // [Discard] -> hub (focus Prepare)
    click(r.h) // [Prepare Draft ->]
    r.h.clock.advance(20)
    const t1 = t(r)
    const m1 = r.mark()
    r.h.app.handleConfirmDraft(confirmFrame('d-new'))
    r.h.clock.advance(1000)
    // Only the new card's steps (t1+150, t1+300); the old generation's 150/300 ms never write.
    expect(r.updatesFrom(m1).map(f => [f.t - t1, f.primary.split('\n')[0]])).toEqual([
      [0, '0.5 GRAM'],
      [150, '> 0.5 GRAM <'],
      [300, '0.5 GRAM'],
    ])
    expect(r.log.filter(f => f.primary.startsWith('> ')).map(f => f.t)).toEqual([t1 + 150])
  })

  it('disconnect during the accent: blocked card, static; reconnect replays nothing', () => {
    const r = recorder(ON)
    toConfirm(r)
    r.h.clock.advance(150)
    expect(accentShowing(r)).toBe(true)
    r.h.connected = false
    r.h.app.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 })
    expect(screenOf(r.h)).toBe('CONFIRM_BLOCKED')
    const t1 = t(r)
    r.h.clock.advance(1000)
    r.h.connected = true
    r.h.app.setConnecting()
    r.h.app.applySnapshot(standardSnapshot(), true)
    r.h.clock.advance(1000)
    expect(r.log.filter(f => f.t > t1 && f.transition !== 'none')).toEqual([])
    expect(r.h.sent.some(c => c.type === 'confirm')).toBe(false)
  })

  it('reconnect after a paid order: the settled order never replays the paid sequence', () => {
    const r = recorder(ON)
    boot(r.h)
    r.h.connected = false
    r.h.app.handleDisconnected('socket closed', { attempt: 1, retryInMs: 500 })
    r.h.connected = true
    r.h.app.setConnecting()
    r.h.app.applySnapshot(paidSnapshot(), true)
    r.h.clock.advance(1000)
    expect(screenOf(r.h)).not.toBe('PAID_CELEBRATION')
    expect(r.log.filter(f => f.transition !== 'none')).toEqual([])
  })

  it('Animations switched off or reduced motion switched on mid-sequence: static at once, nothing later', () => {
    for (const flip of [
      (r: Rec) => r.h.app.store.setAnimationsEnabled(false),
      (r: Rec) => r.h.app.store.setReducedMotion(true),
    ]) {
      const r = recorder(ON)
      toConfirm(r)
      r.h.clock.advance(150)
      expect(accentShowing(r)).toBe(true)
      flip(r)
      expect(accentShowing(r)).toBe(false)
      expect(r.log.at(-1)?.primary).toBe('0.5 GRAM\n@alex')
      const t1 = t(r)
      r.h.clock.advance(1000)
      expect(r.updatesSince(t1 + 1)).toEqual([])
      // A later card stays static.
      click(r.h)
      click(r.h)
      r.h.app.handleConfirmDraft(confirmFrame('d-2'))
      const t2 = t(r)
      r.h.clock.advance(1000)
      expect(r.updatesSince(t2 + 1)).toEqual([])
    }
  })

  it('exit, system exit, dispose and session reset end the sequence (no later write)', () => {
    const exits: Array<(r: Rec) => void> = [
      r => r.h.app.handleDoubleTapExit(),
      r => r.h.app.markSystemExit('SYSTEM_EXIT_EVENT'),
      r => r.h.app.dispose(),
      r => r.h.app.resetSessionToUnpaired('Switch merchant'),
    ]
    for (const exit of exits) {
      const r = recorder(ON)
      toConfirm(r)
      r.h.clock.advance(150)
      exit(r)
      const n = r.log.length
      r.h.clock.advance(1000)
      expect(r.log.slice(n).filter(f => f.transition !== 'none' || f.primary.startsWith('> '))).toEqual([])
      expect(r.log.slice(n).filter(f => f.screen === 'CONFIRM_CHARGE')).toEqual([])
    }
  })
})

describe('M10 motion: behaviour parity (rows, focus, commands)', () => {
  it('a full charge with gestures between frames: identical rows, focus and commands with motion on and off', () => {
    const script = (r: Rec): Array<[string, string | null, string]> => {
      const seen: Array<[string, string | null, string]> = []
      const snap = () => {
        const v = lens(r)
        seen.push([v.merchantScreen, v.focusedRowId, v.rowIds.join(',')])
      }
      toConfirm(r)
      snap()
      for (const step of [50, 100, 160, 310]) {
        r.h.clock.advance(step)
        snap()
      }
      up(r.h)
      snap()
      down(r.h)
      snap()
      r.h.clock.advance(140)
      click(r.h)
      snap()
      r.h.app.applySnapshot(created(), false)
      snap()
      r.h.clock.advance(151)
      snap()
      focusRowSafe(r, 'cancel')
      snap()
      click(r.h)
      snap()
      down(r.h)
      snap()
      r.h.clock.advance(300)
      up(r.h)
      click(r.h) // [Keep Order]
      snap()
      r.h.app.applySnapshot(paidSnapshot(CREATED), false)
      snap()
      r.h.clock.advance(150)
      snap()
      down(r.h)
      snap()
      r.h.clock.advance(5000)
      snap()
      return seen
    }
    const on = recorder(ON)
    const off = recorder()
    expect(script(on)).toEqual(script(off))
    expect(on.h.sent).toEqual(off.h.sent)
  })
})

function focusRowSafe(r: Rec, rowId: string): void {
  for (let i = 0; i < 8 && focusOf(r.h) !== rowId; i += 1) down(r.h)
}

// ---------------------------------------------------------------------------
// Delivery identity over the real SDK bridge (labelled mock transport)
// ---------------------------------------------------------------------------

function installHeadlessWindow(): Record<string, unknown> {
  const listeners = new Map<string, Array<(ev: unknown) => void>>()
  const win: Record<string, unknown> = {
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
    setInterval: globalThis.setInterval.bind(globalThis),
    clearInterval: globalThis.clearInterval.bind(globalThis),
    addEventListener(type: string, fn: (ev: unknown) => void) {
      listeners.set(type, [...(listeners.get(type) ?? []), fn])
    },
    removeEventListener(type: string, fn: (ev: unknown) => void) {
      listeners.set(type, (listeners.get(type) ?? []).filter(existing => existing !== fn))
    },
    dispatchEvent(ev: { type: string }) {
      for (const fn of [...(listeners.get(ev.type) ?? [])]) fn(ev)
      return true
    },
  }
  ;(globalThis as Record<string, unknown>).window = win
  ;(globalThis as Record<string, unknown>).document = { readyState: 'complete', addEventListener() {} }
  ;(globalThis as Record<string, unknown>).CustomEvent = class MockCustomEvent {
    type: string
    detail: unknown
    constructor(type: string, init?: { detail?: unknown }) {
      this.type = type
      this.detail = init?.detail
    }
  }
  return win
}

describe('M10 motion: delivery identity independent of decoration (real SDK bridge)', () => {
  const mockWindow = installHeadlessWindow()
  let sdk: typeof import('@evenrealities/even_hub_sdk')
  let bridgeModule: typeof import('../src/sdk-bridge')
  let transport: MockNativeTransport
  let bridge: Awaited<ReturnType<typeof sdk.waitForEvenAppBridge>>

  beforeAll(async () => {
    const mockTransportMod = await import('../src/mock-transport')
    transport = mockTransportMod.installMockNativeTransport(mockWindow)
    sdk = await import('@evenrealities/even_hub_sdk')
    bridgeModule = await import('../src/sdk-bridge')
    bridge = await sdk.waitForEvenAppBridge()
  })

  beforeEach(() => {
    transport.reset()
  })

  const settle = async (controller: { flush(): Promise<void> }): Promise<void> => {
    for (let i = 0; i < 6; i += 1) {
      await Promise.resolve()
      await controller.flush()
    }
  }

  async function nativeHarness(options: Partial<MerchantAppOptions>) {
    let controller: ReturnType<typeof bridgeModule.createTillG2Controller> | null = null
    const h = createHarness({
      ...options,
      onChange: state => {
        void controller?.render(state.lensView)
      },
    })
    controller = bridgeModule.createTillG2Controller(bridge, h.app, { renderDebounceMs: 0 })
    expect(await controller.start()).toBe(sdk.StartUpPageCreateResult.success)
    return { h, controller }
  }

  it('the accent frame keeps the static identity; the delivered card stays confirmable through it', async () => {
    const { h, controller } = await nativeHarness(ON)
    boot(h)
    open(h, 'new')
    click(h)
    h.app.handleConfirmDraft(confirmFrame('d-native'))
    await settle(controller)
    const staticIdentity = h.app.getState().lensView.confirmDeliveryIdentity
    expect(controller.getRenderStats().committedConfirmDeliveryIdentity).toBe(staticIdentity)

    h.clock.advance(150) // accent frame
    await settle(controller)
    expect(transport.lastRenderedRegions.primary).toBe('> 0.5 GRAM <\n@alex')
    expect(h.app.getState().lensView.confirmDeliveryIdentity).toBe(staticIdentity)
    expect(controller.getRenderStats().committedConfirmDeliveryIdentity).toBe(staticIdentity)
    expect(h.app.getState().lensView.confirmationBlocked).toBe(false)

    // A native Tap on the delivered card (Discard focused) during the accent: discard only.
    h.sent.length = 0
    transport.emitTap()
    await settle(controller)
    expect(h.sent).toEqual([{ type: 'discard_draft' }])
    controller.dispose()
  })

  it('Down during an in-flight accent write: Send is confirmable only once its static frame is delivered, then confirms the same draft', async () => {
    const { h, controller } = await nativeHarness(ON)
    boot(h)
    open(h, 'new')
    click(h)
    h.app.handleConfirmDraft(confirmFrame('d-gated'))
    await settle(controller)

    let release!: () => void
    const gate = new Promise<void>(resolve => {
      release = resolve
    })
    transport.upgradeHandler = async () => {
      await gate
      return true
    }
    h.clock.advance(150) // the accent write is now in flight (held)
    await Promise.resolve()
    transport.emitScrollDown()
    await Promise.resolve()
    expect(focusOf(h)).toBe('send')
    expect(h.app.getState().lensView.regions.primary).toBe('0.5 GRAM\n@alex') // input settled the frame
    h.sent.length = 0
    transport.emitTap() // the Send-focused frame is not delivered yet
    await Promise.resolve()
    expect(h.sent).toEqual([])

    release()
    transport.upgradeHandler = null
    await settle(controller)
    h.clock.advance(1000) // the cancelled 300 ms step writes nothing
    await settle(controller)
    expect(transport.lastRenderedRegions.primary).toBe('0.5 GRAM\n@alex')
    transport.emitTap()
    await settle(controller)
    expect(h.sent).toEqual([{ type: 'confirm', draft_id: 'd-gated' }])
    controller.dispose()
  })

  it('motion off: the bridge writes exactly the static frames (no extra upgrade)', async () => {
    const counts: number[] = []
    for (const options of [{}, ON]) {
      transport.reset()
      const { h, controller } = await nativeHarness(options)
      boot(h)
      open(h, 'new')
      click(h)
      h.app.handleConfirmDraft(confirmFrame('d-count'))
      await settle(controller)
      const base = controller.getRenderStats().upgradeCalls
      h.clock.advance(1000)
      await settle(controller)
      counts.push(controller.getRenderStats().upgradeCalls - base)
      controller.dispose()
    }
    expect(counts).toEqual([0, 2]) // off: none; on: accent + restore (primary only)
  })
})
